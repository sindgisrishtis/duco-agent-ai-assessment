"""DuCO-Agent orchestrator.

Control flow is NOT a fixed chain.  The agent keeps a *blackboard* of facts.  Each Skill declares which facts
it `requires` and which it `provides`; the scheduler repeatedly runs the highest-priority skill whose
preconditions are satisfied and whose outputs are still missing.  Skills can therefore be re-queued:

    * validate_documents  --(error with retry=True)-->  deletes the OCR facts and bumps the OCR strategy
                                                          => extract_* runs again with a different preprocessing strategy
    * fetch_plan_data     --(API timeout)-->            tool call retried (with trace), 3 attempts
    * audit               --(invariant violated)-->     deletes the simulation, switches to a conservative fallback
                                                          (chronological order), re-audits, else flags human review
    * infer_codes         --(low confidence)-->         flagged for human coder review in the outputs

Every step (plan, tool selection, tool call, decision, reflection, replan, state transition, human review) is written to a
trace that ends up in output/agent_trace.md.

v2 additions (see planner.py):
    * explicit versioned PLAN (goals -> steps) that is refined after the request is understood and re-planned on failures
    * dynamic selection of the next skill and of the OCR strategy (from measured image quality / failure profile)
    * phase state machine with logged transitions (including back-transitions caused by re-planning)
    * shared-state diffs after every skill (which facts were added / invalidated)
    * best-attempt selection when every OCR strategy leaves some issue
    * degraded mode: if an insurer API stays down after retries, use the last-known policy snapshot and flag it
    * human-in-the-loop checkpoint: pause after validation, accept edited fields, re-validate, invalidate downstream facts
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

from . import validate
from .planner import Plan, Planner
from .cob import (COB_METHODS, ZERO, Claim, ClaimLine, PlanState, determine_order, inr, money, optimize_order,
                  simulate)
from .reflect import all_ok, audit
from .tools import coding, extraction
from .tools.insurer_api import InsurerAPIError, MockInsurerAPI, load_config

MAX_STEPS = 80

PHASES = {"read_query": "INTAKE", "extract_invoice": "EXTRACTION", "extract_estimate": "EXTRACTION", "extract_mri": "EXTRACTION",
          "validate_documents": "VALIDATION", "infer_codes": "CODING", "build_claims": "CODING", "fetch_plan_data": "PLAN_DATA",
          "determine_cob_order": "COB", "check_preauth": "AUTHORIZATION", "optimize": "OPTIMIZATION", "audit": "AUDIT",
          "generate_outputs": "REPORTING"}
# facts that must be recomputed whenever a human edits an extracted document
DOWNSTREAM = ["coding", "claims", "plans", "roles", "eligibility", "auth_required", "preauth", "role_pairs",
              "optimization", "audit", "outputs"]


# --------------------------------------------------------------------------- state & skills
@dataclass
class Skill:
    name: str
    requires: set
    provides: set
    run: Callable
    priority: int = 0
    max_failures: int = 2


@dataclass
class AgentState:
    facts: dict = field(default_factory=dict)
    trace: list = field(default_factory=list)
    strategy: dict = field(default_factory=lambda: {"invoice": 0, "estimate": 0})
    failures: dict = field(default_factory=dict)
    flags: dict = field(default_factory=dict)
    verbose: bool = True
    plan: Plan | None = None
    phase: str = "START"
    attempts: dict = field(default_factory=dict)       # OCR attempts per document (strategy, confidence, score, issues)
    transitions: list = field(default_factory=list)
    awaiting_review: bool = False
    review_done: bool = False
    _t0: float = field(default_factory=time.time)

    def log(self, kind: str, skill: str, msg: str, **data):
        entry = {"n": len(self.trace) + 1, "t": round(time.time() - self._t0, 3), "phase": self.phase,
                 "kind": kind, "skill": skill, "msg": msg, **data}
        self.trace.append(entry)
        if self.verbose:
            icon = {"skill": "▶", "tool": "🔧", "reflect": "🔍", "replan": "↩", "error": "⚠", "decision": "◆", "select": "🧭",
                    "plan": "🗺", "state": "💾", "human": "🧑", "transition": "⇢"}.get(kind, "•")
            print(f"  {icon} [{self.phase}/{skill}] {msg}")

    def set_phase(self, new: str, reason: str = ""):
        if new != self.phase:
            old, self.phase = self.phase, new
            self.transitions.append({"from": old, "to": new, "reason": reason, "n": len(self.trace) + 1})
            self.log("transition", "state_machine", f"{old} -> {new}" + (f" ({reason})" if reason else ""))


# --------------------------------------------------------------------------- the agent
class DuCOAgent:
    def __init__(self, data_dir: str | Path | None, out_dir: str | Path, today: str = "2026-11-23",
                 inject_faults: bool = True, verbose: bool = True, config: dict | None = None,
                 paths: dict | None = None, pause_for_review: bool = False, fault_failures: int = 1):
        self.data = Path(data_dir) if data_dir else None
        self.out = Path(out_dir)
        self.today = today
        self.cfg = config or load_config()
        default = {"invoice": "priya_pt_invoice.png", "estimate": "surgeon_estimate.jpg",
                   "mri": "aarav_mri_report.pdf", "query": "user_query.txt"}
        self.paths = {k: Path(v) for k, v in (paths or {k: self.data / f for k, f in default.items()}).items()}
        self.apis = {k: MockInsurerAPI(k, self.cfg, inject_faults=inject_faults, fault_failures=fault_failures)
                     for k in self.cfg["plans"]}
        self.pause_for_review = pause_for_review
        self.planner = Planner()
        self.s = AgentState(verbose=verbose)
        self.skills: list[Skill] = self._register_skills()

    # ------------------------------------------------------------------ scheduler
    def _sync_plan(self):
        st = self.s
        for step in st.plan.steps.values():
            sk = next(k for k in self.skills if k.name == step.skill)
            if sk.provides <= st.facts.keys():
                if step.runs:
                    step.status = "done"
            elif step.status == "done":
                step.status = "redo"

    def run(self, until: set | None = None) -> AgentState:
        """Run the scheduler. `until` = stop as soon as these facts exist. If pause_for_review is set the run also stops
        at the human-review checkpoint (after document validation) and resumes after apply_review()."""
        s = self.s
        if s.plan is None:
            s.plan = self.planner.make_plan()
            s.set_phase("PLANNING", "build initial plan")
            s.log("plan", "planner", s.plan.history[-1], goals=s.plan.goals, steps=s.plan.as_rows())
            if s.verbose:
                print("DuCO-Agent starting (planner + dependency-driven scheduler)\n")
        for _ in range(MAX_STEPS):
            if until and until <= s.facts.keys():
                break
            if self.pause_for_review and "docs_validated" in s.facts and not s.review_done:
                if not s.awaiting_review:
                    s.awaiting_review = True
                    s.set_phase("REVIEW", "human-review checkpoint")
                    s.log("human", "checkpoint", f"paused for human review: {len(s.facts.get('review_items', []))} item(s) flagged")
                return s
            ready = [k for k in self.skills
                     if k.name in s.plan.steps and k.requires <= s.facts.keys() and not k.provides <= s.facts.keys()
                     and s.failures.get(k.name, 0) < k.max_failures]
            if not ready:
                break
            skill, why = self.planner.select(ready, self.skills, s.facts, s.plan, s.failures)
            s.set_phase(PHASES[skill.name], f"next skill: {skill.name}")
            s.log("select", skill.name, why)
            step = s.plan.steps[skill.name]
            step.status, step.runs = "running", step.runs + 1
            before = set(s.facts)
            s.log("skill", skill.name, f"running (needs {sorted(skill.requires) or '-'} -> gives {sorted(skill.provides)})")
            try:
                skill.run(s)
            except Exception as e:  # noqa: BLE001 - the agent must survive tool failures
                s.failures[skill.name] = s.failures.get(skill.name, 0) + 1
                step.status = "failed" if s.failures[skill.name] >= skill.max_failures else "redo"
                s.log("error", skill.name, f"{type(e).__name__}: {e} (failure {s.failures[skill.name]}/{skill.max_failures})")
            else:
                added, removed = sorted(set(s.facts) - before), sorted(before - set(s.facts))
                diff = (f"+{added} " if added else "") + (f"-{removed}" if removed else "")
                s.log("state", skill.name, "shared state: " + (diff.strip() or "no change"))
            self._sync_plan()
        else:
            s.log("error", "scheduler", "MAX_STEPS exceeded")
        missing = [k.name for k in self.skills if k.name in s.plan.steps and not k.provides <= s.facts.keys()]
        if missing:
            s.set_phase("ERROR", "unfinished skills")
            s.log("error", "scheduler", f"finished with unfinished skills: {missing}")
        elif "outputs" in s.facts:
            s.set_phase("DONE", "all goals satisfied")
        return s

    # ------------------------------------------------------------------ tool-calling wrapper
    def call(self, st: AgentState, skill: str, api: MockInsurerAPI, endpoint: str, *args, retries: int = 3, _log: bool = True, **kw):
        for attempt in range(1, retries + 1):
            try:
                res = getattr(api, endpoint)(*args, **kw)
                if _log or attempt > 1:
                    st.log("tool", skill, f"{api._p['insurer']}.{endpoint}({', '.join(map(str, args))}) -> ok" +
                           (f" (attempt {attempt})" if attempt > 1 else ""))
                return res
            except InsurerAPIError as e:
                st.log("error", skill, str(e))
                if attempt < retries:
                    st.log("replan", skill, f"retrying {endpoint} ({attempt + 1}/{retries}) after simulated backoff {0.2 * 2 ** (attempt - 1):.1f}s")
                else:
                    raise

    # ------------------------------------------------------------------ skills
    def _register_skills(self) -> list[Skill]:
        S = Skill
        return [
            S("read_query", set(), {"query"}, self.read_query, 100),
            S("extract_invoice", {"query"}, {"invoice_raw"}, self.extract_invoice, 90),
            S("extract_estimate", {"query"}, {"estimate_raw"}, self.extract_estimate, 90),
            S("extract_mri", {"query"}, {"mri_raw"}, self.extract_mri, 90),
            S("validate_documents", {"invoice_raw", "estimate_raw", "mri_raw"}, {"docs_validated"}, self.validate_documents, 80),
            S("infer_codes", {"docs_validated"}, {"coding"}, self.infer_codes, 70),
            S("build_claims", {"coding"}, {"claims"}, self.build_claims, 60),
            S("fetch_plan_data", {"claims"}, {"plans"}, self.fetch_plan_data, 50),
            S("determine_cob_order", {"plans"}, {"roles"}, self.determine_cob_order, 40),
            S("check_preauth", {"roles"}, {"preauth"}, self.check_preauth, 30),
            S("optimize", {"preauth"}, {"optimization"}, self.optimize, 20),
            S("audit", {"optimization"}, {"audit"}, self.audit_step, 10),
            S("generate_outputs", {"audit"}, {"outputs"}, self.generate_outputs, 0),
        ]

    # 1 ------------------------------------------------------------- inputs
    def read_query(self, st: AgentState):
        q = extraction.parse_query(self.paths["query"].read_text(encoding="utf-8"))
        st.facts["query"] = q
        st.log("decision", "read_query", f"intents detected: {[k for k, v in q['intents'].items() if v]}; requester={q['requester']}")
        msg = self.planner.refine(st.plan, q)
        if msg:
            st.log("plan", "planner", msg, components=dict(st.plan.components))

    def _ocr(self, st, key: str, parser):
        path = self.paths[key]
        hist = st.attempts.setdefault(key, [])
        if not hist:                                           # dynamic tool selection from measured image quality
            quality = extraction.assess_image_quality(path)
            idx, why = self.planner.initial_strategy(quality)
            st.strategy[key] = idx
            st.log("select", f"extract_{key}", f"OCR strategy {idx} '{extraction.OCR_STRATEGIES[idx]['name']}': {why}", quality=quality)
        idx = st.strategy[key]
        res = extraction.ocr_image(path, idx)
        parsed = parser(res.text)
        parsed["_ocr"] = {"strategy": res.strategy, "confidence": round(res.confidence, 1), "note": res.note}
        hist.append({"idx": idx, "name": res.strategy, "confidence": round(res.confidence, 1), "raw": parsed, "score": None, "issues": []})
        st.log("tool", f"extract_{key}", f"OCR strategy '{res.strategy}' mean confidence {res.confidence:.1f}; "
                                          f"parsed {len(parsed.get('lines', []))} line items (attempt {len(hist)})")
        st.facts[f"{key}_raw"] = parsed

    def extract_invoice(self, st):  self._ocr(st, "invoice", extraction.parse_invoice)
    def extract_estimate(self, st): self._ocr(st, "estimate", extraction.parse_estimate)

    def extract_mri(self, st):
        text, method = extraction.read_pdf_text(self.paths["mri"])
        mri = extraction.parse_mri(text)
        mri["_ocr"] = {"strategy": method, "confidence": None}
        st.log("select", "extract_mri", f"PDF reader '{method}' ({'text layer present' if method == 'pdf_text_layer' else 'no text layer -> OCR of rendered page'})")
        st.log("tool", "extract_mri", f"PDF read via {method}; ACL={mri['findings'].get('acl', {}).get('status')}, "
                                      f"meniscus={mri['findings'].get('meniscus', {}).get('compartment')}")
        st.facts["mri_raw"] = mri

    # 2 ------------------------------------------------------------- reflection on documents
    def _eval(self, st, key: str):
        raw = st.facts[f"{key}_raw"]
        if key == "invoice":
            return validate.validate_invoice(raw)
        return raw, validate.validate_estimate(raw, None)

    def validate_documents(self, st):
        f = st.facts
        decided, redo = {}, []
        for key in ("invoice", "estimate"):
            doc, issues = self._eval(st, key)
            att = st.attempts[key][-1]
            att["score"], att["issues"] = self.planner.score_attempt(issues), [i["msg"] for i in issues]
            for i in issues:
                st.log("reflect", "validate_documents", f"{key}: [{i['severity']}] {i['msg']} (attempt {len(st.attempts[key])}, score {att['score']})")
            if any(i["retry"] for i in issues):
                tried = {a["idx"] for a in st.attempts[key]}
                n_strat = len(extraction.OCR_STRATEGIES) + (1 if extraction.sidecar_path(self.paths[key]).exists() else 0)
                nxt, why = self.planner.next_strategy(issues, tried, n_strat)
                if nxt is not None:
                    redo.append((key, nxt, why))
                    continue
                best = max(st.attempts[key], key=lambda a: (a["score"], -a["idx"]))   # exhausted: keep the best attempt
                if best is not att:
                    f[f"{key}_raw"] = best["raw"]
                    doc, issues = self._eval(st, key)
                st.log("decision", "validate_documents", f"{key}: all {len(st.attempts[key])} OCR attempts imperfect -> keeping best attempt "
                                                         f"(strategy '{best['name']}', score {best['score']})")
            decided[key] = (doc, issues)
        if redo:                                         # ---- re-plan: back-transition to extraction
            for key, nxt, why in redo:
                st.strategy[key] = nxt
                del f[f"{key}_raw"]
                name = extraction.SIDECAR_NAME if nxt == extraction.SIDECAR_IDX else extraction.OCR_STRATEGIES[nxt]["name"]
                st.log("replan", "validate_documents", f"{key}: validation failed -> re-running OCR with strategy '{name}' ({why})")
                if nxt == extraction.SIDECAR_IDX:
                    st.log("decision", "validate_documents", f"{key}: every real OCR strategy failed -> falling back to the SIMULATED transcript shipped with the mock data")
            st.log("plan", "planner", self.planner.replan_note(st.plan, "re-extract " + ", ".join(k for k, _, _ in redo) + " with a different OCR strategy"))
            return                                       # docs_validated NOT provided -> scheduler loops back to extraction
        (inv, inv_issues), (est, est_issues) = decided["invoice"], decided["estimate"]
        self._finish_validation(st, inv, est, f["mri_raw"], inv_issues, est_issues)

    def _finish_validation(self, st, inv, est, mri, inv_issues, est_issues, human: bool = False):
        f = st.facts
        mri_issues = validate.validate_mri(mri)
        cross = validate.cross_validate(est, mri)
        if not human:
            for label, issues in (("mri", mri_issues), ("cross-doc", cross)):
                for i in issues:
                    st.log("reflect", "validate_documents", f"{label}: [{i['severity']}] {i['msg']}")
        errors = [i for i in inv_issues + est_issues + mri_issues + cross if i["severity"] == "error"]
        st.flags.pop("document_errors", None)
        if errors:
            st.flags["document_errors"] = [e["msg"] for e in errors]
            st.log("decision", "validate_documents", f"{len(errors)} unresolved error(s) carried forward as human-review flags")
        f["invoice"], f["estimate"], f["mri"] = inv, est, mri
        f["validation"] = {"invoice": inv_issues, "estimate": est_issues, "mri": mri_issues, "cross_document": cross,
                           "ocr_strategies_used": dict(st.strategy),
                           "ocr_attempts": {k: [{"strategy": a["name"], "confidence": a["confidence"], "score": a["score"], "issues": a["issues"]}
                                                for a in v] for k, v in st.attempts.items()}}
        f["review_items"] = self._review_items(st, inv, est, mri, inv_issues, est_issues, mri_issues, cross)
        f["docs_validated"] = True

    def _review_items(self, st, inv, est, mri, *issue_lists) -> list[dict]:
        items = []
        for doc, hist in st.attempts.items():
            if hist[-1]["name"] == extraction.SIDECAR_NAME:
                items.append({"doc": doc, "severity": "warn", "message": "Real OCR could not read this image on this machine, so a SIMULATED text transcript of the mock "
                                                                        "document was used. Check Tesseract is installed (and see the OCR attempts tab)."})
            conf = hist[-1]["confidence"]
            if conf is not None and conf < 85:
                items.append({"doc": doc, "severity": "warn", "message": f"OCR confidence is only {conf}% - please check the numbers against the original."})
        for label, issues in zip(("invoice", "estimate", "mri", "cross-document"), issue_lists):
            for i in issues:
                if i["severity"] in ("warn", "error"):
                    items.append({"doc": label, "severity": i["severity"], "message": i["msg"]})
        for l in inv.get("lines", []):
            m = coding.map_description_to_cpt(l["description"])
            if m.get("assumption") or m["confidence"] < 0.9:
                items.append({"doc": "invoice", "severity": "info",
                              "message": f"'{l['description']}' was mapped to CPT {m['cpt']} (confidence {m['confidence']}). "
                                         + (m.get("assumption") or "Please confirm the code.")})
        if inv.get("handwritten_notes"):
            items.append({"doc": "invoice", "severity": "info", "message": "Hand-written notes were read by OCR and are only used as a hint for the diagnosis: "
                                                                         + " | ".join(inv["handwritten_notes"][:3])})
        return items

    # 2b ------------------------------------------------------------ human-in-the-loop
    def apply_review(self, edits: dict | None = None, reviewer: str = "patient") -> list[str]:
        """Apply human corrections (dicts merged into invoice/estimate/mri), re-validate, invalidate downstream facts."""
        st, f = self.s, self.s.facts
        changed = []
        for key in ("invoice", "estimate", "mri"):
            if edits and key in edits and edits[key]:
                before = {k: f[key].get(k) for k in edits[key]}
                if before != edits[key]:
                    f[key] = {**f[key], **edits[key]}
                    changed.append(key)
        if changed:
            inv, inv_issues = validate.validate_invoice(f["invoice"]) if "invoice" in changed else (f["invoice"], f["validation"]["invoice"])
            est_issues = validate.validate_estimate(f["estimate"], None) if "estimate" in changed else f["validation"]["estimate"]
            st.log("human", "review", f"{reviewer} edited {changed}; re-validating")
            self._finish_validation(st, inv, f["estimate"], f["mri"], inv_issues, est_issues, human=True)
            for i in f["validation"]["invoice"] + f["validation"]["estimate"] + f["validation"]["mri"] + f["validation"]["cross_document"]:
                if i["severity"] in ("warn", "error"):
                    st.log("reflect", "review", f"after edit: [{i['severity']}] {i['msg']}")
            for k in DOWNSTREAM:
                f.pop(k, None)
            st.log("plan", "planner", self.planner.replan_note(st.plan, f"human edits to {changed} -> recompute coding, claims, COB, authorizations and optimisation"))
        else:
            st.log("human", "review", f"{reviewer} approved the extracted data without changes")
        st.review_done, st.awaiting_review = True, False
        self._sync_plan()
        return changed

    # 3 ------------------------------------------------------------- clinical coding
    def infer_codes(self, st):
        f = st.facts
        inv, est, mri = f["invoice"], f["estimate"], f["mri"]
        pt_lines = []
        for l in inv["lines"]:
            m = coding.map_description_to_cpt(l["description"])
            if l.get("cpt_override") and l["cpt_override"] in coding.CPT_DB:
                ov = l["cpt_override"]
                m = {"cpt": ov, "description": coding.CPT_DB[ov]["desc"], "confidence": 1.0, "rationale": "code confirmed by human reviewer"}
            pt_lines.append({**l, **{"cpt": m["cpt"], "cpt_desc": m.get("description"), "confidence": m["confidence"],
                                     "rationale": m["rationale"], "assumption": m.get("assumption")}})
            st.log("decision", "infer_codes", f"invoice line '{l['description']}' -> CPT {m['cpt']} (confidence {m['confidence']})")
        dx_pt = coding.icd10_for_pt(inv.get("handwritten_notes", []), " ".join(l["description"] for l in inv["lines"]))
        dx_sx = coding.icd10_from_mri(mri)
        for d in dx_pt + dx_sx:
            st.log("decision", "infer_codes", f"ICD-10 {d['icd10']} {d['description']} ({d['source']})")
        necessity = [coding.check_medical_necessity(l["cpt"], [d["icd10"] for d in dx_sx]) for l in est["lines"]] + \
                    [coding.check_medical_necessity(l["cpt"], [d["icd10"] for d in dx_pt]) for l in pt_lines if l["cpt"]]
        for n in necessity:
            st.log("reflect", "infer_codes", f"medical-necessity check CPT {n['cpt']}: {'supported by ' + str(n['matched_dx']) if n['supported'] else 'NOT SUPPORTED'}")
        flags = []
        if any(l["confidence"] < 0.6 or not l["cpt"] for l in pt_lines):
            flags.append("Low-confidence CPT mapping on the PT invoice - certified coder should confirm.")
        if any(not n["supported"] for n in necessity):
            flags.append("At least one CPT has no supporting diagnosis.")
        codes = {l["cpt"] for l in est["lines"]}
        if {"29888", "29881"} <= codes:
            flags.append("29881 is billed together with 29888 on the same knee: payers commonly apply bundling/multiple-procedure "
                         "edits to arthroscopic knee codes. Ask the surgeon's billing office whether a distinct-procedure modifier "
                         "(e.g. -59/XS) is required and whether Insurer1/Insurer2 reduce the second procedure. (Not verified against "
                         "current edits; mock payers here apply no reduction.)")
        if any(l.get("assumption") for l in pt_lines):
            flags.append("PT evaluation complexity not stated: 97161 (low complexity) assumed.")
        st.facts["coding"] = {"pt_lines": pt_lines, "dx_pt": dx_pt, "dx_surgery": dx_sx, "necessity": necessity, "flags": flags}

    # 4 ------------------------------------------------------------- claims
    def build_claims(self, st):
        f = st.facts
        inv, est, coding_ = f["invoice"], f["estimate"], f["coding"]
        dates = inv["service_dates"]
        if not dates or not inv.get("lines") or not est.get("lines"):
            raise ValueError("No usable bill data was extracted (invoice lines / service dates / estimate lines are empty). "
                             "Add or correct them in the review step, or check that Tesseract OCR is installed.")
        cat = lambda l: coding.CPT_DB.get(l["cpt"], {}).get("category")
        eval_line = next((l for l in coding_["pt_lines"] if cat(l) == "pt_eval"), None)
        ex_line = next((l for l in coding_["pt_lines"] if cat(l) == "pt_treatment"), None)
        lines = []
        for i, d in enumerate(dates, 1):
            if i == 1 and eval_line:
                lines.append(ClaimLine(eval_line["cpt"], eval_line["description"], eval_line["amount"], 1, d))
            if ex_line:
                lines.append(ClaimLine(ex_line["cpt"], ex_line["description"], ex_line["rate"], i, d))
        pt_total = money(sum((l.billed for l in lines), ZERO))
        if pt_total != inv.get("total"):
            st.flags.setdefault("document_errors", []).append(f"expanded PT visits total {pt_total} != invoice total {inv.get('total')}")
        pt = Claim("PT", inv["patient"].split()[0], "pt", dates[0], lines)
        sx = Claim("SX", est["patient"].split()[0], "surgery", est["proposed_dos"],
                   [ClaimLine(l["cpt"], l["description"], l["amount"]) for l in est["lines"]])
        st.facts["claims"] = [pt, sx]
        st.log("decision", "build_claims", f"PT claim: {len(dates)} visits, {inr(pt.billed)}; surgery claim: {len(sx.lines)} procedures, {inr(sx.billed)}")

    # 5 ------------------------------------------------------------- tool use: insurer APIs
    def fetch_plan_data(self, st):
        plans = {}
        for k, api in self.apis.items():
            try:
                plans[k] = {"policy": self.call(st, "fetch_plan_data", api, "get_policy"),
                            "rules": self.call(st, "fetch_plan_data", api, "get_benefit_rules"),
                            "accumulators": self.call(st, "fetch_plan_data", api, "get_accumulators"),   # fault-injected
                            "cob_clause": self.call(st, "fetch_plan_data", api, "get_cob_clause")}
            except InsurerAPIError as e:                       # re-plan: degraded mode with the last-known policy snapshot
                snap = MockInsurerAPI(k, self.cfg, inject_faults=False)
                st.log("replan", "fetch_plan_data", f"{api._p['insurer']} API still failing after retries ({e}) -> degraded mode: "
                                                    f"using cached policy snapshot; results flagged 'unverified'")
                st.log("plan", "planner", self.planner.replan_note(st.plan, f"{api._p['insurer']} unavailable -> use cached snapshot, flag output"))
                st.flags.setdefault("degraded_plan_data", []).append(k)
                plans[k] = {"policy": snap.get_policy(), "rules": snap.get_benefit_rules(),
                            "accumulators": snap.get_accumulators(), "cob_clause": snap.get_cob_clause()}
        st.facts["plans"] = plans
        for k, p in plans.items():
            st.log("decision", "fetch_plan_data", f"Plan {k} ({p['policy']['insurer']}): deductible {inr(p['rules']['family_deductible'])} "
                                                f"(met {inr(p['accumulators']['deductible_met'])}), insurer pays {int(p['rules']['insurer_coinsurance'] * 100)}%, "
                                                f"OOP max {inr(p['rules']['family_oop_max'])}, COB clause '{p['cob_clause']['method']}'")

    # 6 ------------------------------------------------------------- COB order
    def determine_cob_order(self, st):
        roles, elig_all = {}, {}
        for c in st.facts["claims"]:
            elig = {k: self.call(st, "determine_cob_order", api, "get_eligibility", c.patient, c.dos) for k, api in self.apis.items()}
            for k, e in elig.items():
                if not e["active"]:
                    raise RuntimeError(f"{c.patient} not active on plan {k} at {c.dos}")
            d = determine_order(c.patient, elig)
            roles[c.id] = d
            elig_all[c.id] = elig
            st.log("decision", "determine_cob_order", f"{c.id} ({c.patient}): Plan {d['primary']} primary, Plan {d['secondary']} secondary - {d['rationale']}")
        st.facts["eligibility"] = elig_all
        st.facts["roles"] = roles

    # 7 ------------------------------------------------------------- pre-auth
    def check_preauth(self, st):
        auth_required, detail = {}, {}
        for c in st.facts["claims"]:
            for k, api in self.apis.items():
                used = st.facts["plans"][k]["accumulators"]["pt_visits_used"].get(c.patient, 0)
                req, items = set(), []
                for l in c.lines:
                    r = self.call(st, "check_preauth", api, "check_preauth", l.cpt, c.patient, l.date or c.dos,
                                  (used + l.visit_no) if l.visit_no else None, self.today, _log=False)
                    if r["required"]:
                        req.add(0 if c.kind == "surgery" else used + l.visit_no)
                        items.append({**r, "visit_no": (used + l.visit_no) if l.visit_no else None, "date": l.date or c.dos})
                st.log("tool", "check_preauth", f"{api._p['insurer']}.check_preauth x{len(c.lines)} line(s) for {c.id} -> {len(items)} need authorization")
                if req:
                    auth_required[(k, c.id)] = req
                    detail[(k, c.id)] = items
                    st.log("decision", "check_preauth", f"Plan {k} / {c.id}: authorization required for {sorted(req) if c.kind == 'pt' else [l.cpt for l in c.lines]}")
        # deadlines / lead-time flags
        alerts = []
        for (k, cid), items in detail.items():
            if cid == "SX":
                it = items[0]
                alerts.append({"plan": k, "claim": cid, "type": "pre-auth",
                               "text": f"Plan {k}: submit pre-auth now - needs >= {it['min_working_days_notice']} working days; "
                                       f"{it.get('working_days_to_service')} available before {it['date']}.",
                               "lead_time_ok": it["lead_time_ok"]})
            else:
                first = items[0]
                dl = date.fromisoformat(first["date"]).toordinal() + first["retro_window_days"]
                dl_iso = date.fromordinal(dl).isoformat()
                alerts.append({"plan": k, "claim": cid, "type": "retro-auth", "visits": [i["visit_no"] for i in items],
                               "deadline": dl_iso, "days_left": dl - date.fromisoformat(self.today).toordinal(),
                               "text": f"Plan {k}: PT visits {[i['visit_no'] for i in items]} exceed the no-auth limit; request retro-authorization by {dl_iso}."})
        for a in alerts:
            st.log("reflect", "check_preauth", a["text"])
        st.facts["auth_required"] = auth_required
        st.facts["preauth"] = {"detail": detail, "alerts": alerts}

    # 8 ------------------------------------------------------------- optimisation
    def _states(self, st):
        p = st.facts["plans"]
        return {k: PlanState.from_api(k, p[k]["rules"], p[k]["accumulators"]) for k in p}

    def optimize(self, st):
        f = st.facts
        claims, roles, ar, states = f["claims"], f["roles"], f["auth_required"], self._states(st)
        role_pairs = {cid: {"primary": r["primary"], "secondary": r["secondary"]} for cid, r in roles.items()}
        if st.flags.get("fallback_chronological"):
            order = [c.id for c in sorted(claims, key=lambda c: c.dos)]
            best = simulate(claims, order, states, role_pairs, ar)
            sims = [best]
            st.log("replan", "optimize", f"fallback mode: chronological order {order} (no optimisation)")
        else:
            best, sims = optimize_order(claims, states, role_pairs, ar)
            for s_ in sims:
                st.log("tool", "optimize", f"order {s_.order}: total out-of-pocket {inr(s_.total_oop)}")
            st.log("decision", "optimize", f"best processing order {best.order} -> out-of-pocket {inr(best.total_oop)}")
        scen = {
            "no_surgery_preauth": simulate(claims, best.order, states, role_pairs, ar, {"SX": False}),
            "no_pt_retro_auth": simulate(claims, best.order, states, role_pairs, ar, {"PT": False}),
        }
        sens = {m: simulate(claims, best.order, states, role_pairs, ar, cob_override={k: m for k in states}) for m in COB_METHODS}
        f["role_pairs"] = role_pairs
        f["optimization"] = {"best": best, "all": sims, "scenarios": scen, "cob_sensitivity": sens}

    # 9 ------------------------------------------------------------- reflection on the math
    def audit_step(self, st):
        f = st.facts
        o = f["optimization"]
        checks = audit(o["best"], f["claims"], self._states(st), f["role_pairs"], f["auth_required"])
        bad = [c for c in checks if not c["ok"]]
        st.log("reflect", "audit", f"{len(checks) - len(bad)}/{len(checks)} audit checks passed")
        for b in bad:
            st.log("error", "audit", f"FAILED: {b['check']} - {b['detail']}")
        if bad and not st.flags.get("fallback_chronological"):
            st.flags["fallback_chronological"] = True
            del f["optimization"]
            st.log("replan", "audit", "audit failed -> discarding optimisation, re-simulating in chronological fallback mode")
            st.log("plan", "planner", self.planner.replan_note(st.plan, "audit failed -> chronological fallback, human review flag if it persists"))
            return
        if bad:
            st.flags["needs_human_review"] = True
        f["audit"] = {"checks": checks, "ok": all_ok(checks)}

    # 10 ------------------------------------------------------------ deliverables
    def generate_outputs(self, st):
        from .outputs import briefing, letters, report, sankey, sankey_html
        self.out.mkdir(parents=True, exist_ok=True)
        facts = st.facts
        paths = {}
        facts["today"] = self.today
        paths["cost_flow_png"], paths["cost_flow_svg"] = sankey.draw_cost_flow(facts, self.out)
        paths["cost_flow_interactive"] = sankey_html.write_interactive(facts, self.out)
        if st.plan.components.get("letters", True):
            paths.update(letters.generate_letters(facts, self.out))
        else:
            st.log("decision", "generate_outputs", "letters skipped (not requested in the plan)")
        paths.update(briefing.generate_briefing(facts, self.out))
        st.log("tool", "generate_outputs", f"cost-flow diagram, {len([k for k in paths if k.startswith('letter')])} letters, audio briefing script written")
        au = facts.get("audio", {})
        for t in au.get("tried", []):
            st.log("tool", "generate_outputs", f"TTS engine '{t['engine']}': {'OK' if t['ok'] else 'skipped'} - {t['detail']}")
        if au.get("engine"):
            st.log("decision", "generate_outputs", f"audio briefing produced with '{au['engine']}' ({au.get('duration_s')}s) and validated (not silent)")
        else:
            st.log("decision", "generate_outputs", "no offline TTS engine worked -> audio briefing falls back to script + in-browser speech in the dashboard")
        facts["outputs"] = paths
        paths.update(report.write_reports(facts, st, self.out))
        (self.out / "agent_trace.md").write_text(report.trace_markdown(st), encoding="utf-8")
        (self.out / "agent_trace.json").write_text(json.dumps(st.trace, indent=2, default=str), encoding="utf-8")
