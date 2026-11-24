"""UI-facing service layer.

The Streamlit app (app.py) contains NO business logic: it only calls this module, which wraps the existing agent.
Everything here is plain Python (dicts / lists / Decimals) so it is unit-tested without a browser.

Workflow:  AnalysisSession(files, config).start()  -> stage "review"  (agent paused at the human-review checkpoint)
           .submit_review(edits)                  -> stage "complete" (agent re-plans downstream facts and finishes)
"""
from __future__ import annotations

import copy
import io
import tempfile
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from .agent import DuCOAgent
from .cob import COB_METHODS, inr
from .mock_data import generate_all
from .outputs import sankey_html
from .tools.coding import CPT_DB
from .tools.insurer_api import load_config

ROOT = Path(__file__).resolve().parent.parent
CANON = {"invoice": "priya_pt_invoice.png", "estimate": "surgeon_estimate.jpg", "mri": "aarav_mri_report.pdf", "query": "user_query.txt"}
DISCLAIMER = ("All insurance figures are **estimates** computed from **configurable MOCK policy assumptions** "
              "(deductibles, co-insurance, out-of-pocket caps, COB clauses, pre-auth thresholds) - not from real policy documents. "
              "They are not a coverage decision. Confirm every number with your insurers before the surgery.")

ACL_OPTIONS = ["complete tear", "partial tear", "high-grade tear", "none"]
MENISCUS_OPTIONS = ["medial", "lateral", "none"]


# --------------------------------------------------------------------------- configuration helpers
def default_config() -> dict:
    return load_config()


def sample_files() -> dict[str, Path]:
    data = ROOT / "data"
    if not all((data / f).exists() for f in CANON.values()) or not (data / "priya_pt_invoice.png.ocr.txt").exists():
        generate_all(data)
    return {k: data / f for k, f in CANON.items()}


def editable_assumptions(cfg: dict) -> dict:
    """Flat view of the parameters the dashboard lets the user change."""
    out = {}
    for k, p in cfg["plans"].items():
        out[k] = {"insurer": p["insurer"], "policyholder": p["policyholder"], "sum_insured": p["sum_insured"],
                  "family_deductible": p["family_deductible"], "insurer_coinsurance": p["insurer_coinsurance"],
                  "family_oop_max": p["family_oop_max"], "cob_method": p["cob_method"], "pt_visit_limit": p["pt_visit_limit"],
                  "pt_preauth_after_visits": p["preauth"]["pt_preauth_after_visits"],
                  "deductible_met": p["accumulators"]["deductible_met"], "oop_met": p["accumulators"]["oop_met"]}
    return out


def apply_assumptions(cfg: dict, flat: dict) -> dict:
    cfg = copy.deepcopy(cfg)
    for k, v in flat.items():
        p = cfg["plans"][k]
        p["sum_insured"], p["family_deductible"] = v["sum_insured"], v["family_deductible"]
        p["insurer_coinsurance"], p["family_oop_max"] = v["insurer_coinsurance"], v["family_oop_max"]
        assert v["cob_method"] in COB_METHODS
        p["cob_method"], p["pt_visit_limit"] = v["cob_method"], v["pt_visit_limit"]
        p["preauth"]["pt_preauth_after_visits"] = v["pt_preauth_after_visits"]
        p["accumulators"]["deductible_met"], p["accumulators"]["oop_met"] = v["deductible_met"], v["oop_met"]
    return cfg


# --------------------------------------------------------------------------- session
class AnalysisSession:
    def __init__(self, files: dict, config: dict | None = None, workdir: str | Path | None = None,
                 today: str | None = None, inject_faults: bool = True, fault_failures: int = 1):
        self.cfg = config or default_config()
        self.work = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="duco_"))
        (self.work / "inputs").mkdir(parents=True, exist_ok=True)
        self.paths = {}
        for k, name in CANON.items():
            src = files[k]
            dst = self.work / "inputs" / name
            dst.write_bytes(Path(src).read_bytes() if isinstance(src, (str, Path)) else bytes(src))
            if isinstance(src, (str, Path)) and Path(str(src) + ".ocr.txt").exists():          # mock-data sidecar transcript (fallback only)
                Path(str(dst) + ".ocr.txt").write_bytes(Path(str(src) + ".ocr.txt").read_bytes())
            self.paths[k] = dst
        self.today = today or "2026-11-23"        # demo "today": the sample invoice/estimate dates are anchored to it
        self.agent = DuCOAgent(None, self.work / "output", today=self.today, inject_faults=inject_faults, verbose=False,
                               config=self.cfg, paths=self.paths, pause_for_review=True, fault_failures=fault_failures)
        self.stage = "new"
        self.error: str | None = None

    # ---- lifecycle
    @property
    def state(self):
        return self.agent.s

    @property
    def facts(self) -> dict:
        return self.agent.s.facts

    def start(self) -> str:
        self.agent.run()
        self.stage = "review" if self.state.awaiting_review else "error"
        if self.stage == "error":
            self.error = self._last_error() or "The agent could not validate the uploaded documents."
        return self.stage

    def submit_review(self, edits: dict | None = None) -> str:
        assert self.stage == "review", "no review pending"
        self.agent.apply_review(self._changed_edits(edits) if edits else None)
        self.agent.run()
        self.stage = "complete" if "outputs" in self.facts else "error"
        if self.stage == "error":
            self.error = self._last_error() or "The agent could not finish the analysis."
        return self.stage

    def _changed_edits(self, ui: dict) -> dict:
        """UI payload -> agent edits containing ONLY the fields that really differ from what the agent extracted."""
        full = edits_from_ui(ui, self.facts)
        out = {}
        norm = lambda v: "" if v is None else v
        sig = lambda ls: [(l["description"], int(l.get("qty") or l.get("qty_ocr") or 0), Decimal(str(l["rate"])), Decimal(str(l["amount"])), l.get("cpt_override", "")) for l in ls]
        for doc, new in full.items():
            orig, diff = self.facts[doc], {}
            for k, v in new.items():
                if k == "lines" and doc == "invoice":
                    if sig(v) != sig(orig["lines"]):
                        diff[k] = v
                elif k == "lines":
                    if [(l["cpt"], l["amount"]) for l in v] != [(l["cpt"], l["amount"]) for l in orig["lines"]]:
                        diff[k] = v
                elif k == "total" and doc == "estimate":
                    continue
                elif norm(orig.get(k)) != norm(v):
                    diff[k] = v
            if diff:
                if doc == "estimate" and "lines" in diff:
                    diff["total"] = new["total"]
                out[doc] = diff
        return out

    def _last_error(self) -> str | None:
        errs = [t["msg"] for t in self.state.trace if t["kind"] == "error" and t["skill"] != "scheduler"] or \
               [t["msg"] for t in self.state.trace if t["kind"] == "error"]
        return errs[-1] if errs else None

    # ---- review checkpoint
    def review_payload(self) -> dict:
        f = self.facts
        inv, est, mri = f["invoice"], f["estimate"], f["mri"]
        fx = mri.get("findings", {})
        return {
            "invoice": {"patient": inv.get("patient", ""), "provider": inv.get("provider", ""), "invoice_no": inv.get("invoice_no", ""),
                        "total": float(inv.get("total", 0)), "service_dates": list(inv.get("service_dates", [])),
                        "lines": [{"description": l["description"], "qty": int(l.get("qty") or l.get("qty_ocr") or 0), "rate": float(l["rate"]),
                                   "amount": float(l["amount"]), "cpt_override": l.get("cpt_override", "")} for l in inv["lines"]]},
            "estimate": {"patient": est.get("patient", ""), "surgeon": est.get("surgeon", ""), "facility": est.get("facility", ""),
                         "laterality": est.get("laterality", "right"), "proposed_dos": est.get("proposed_dos", ""),
                         "lines": [{"cpt": l["cpt"], "description": l["description"], "amount": float(l["amount"])} for l in est["lines"]]},
            "mri": {"patient": mri.get("patient", ""), "study_date": mri.get("study_date", ""), "laterality": mri.get("laterality", "right"),
                    "acl_status": fx.get("acl", {}).get("status", "none") if fx.get("acl", {}).get("present") else "none",
                    "meniscus": fx.get("meniscus", {}).get("compartment", "none") if fx.get("meniscus", {}).get("present") else "none",
                    "impression": list(mri.get("impression", []))},
            "review_items": f.get("review_items", []),
            "ocr": {k: [{"strategy": a["name"], "confidence": a["confidence"], "score": a["score"]} for a in v] for k, v in self.state.attempts.items()},
            "cpt_choices": [""] + sorted(CPT_DB),
        }

    # ---- results
    def headline(self) -> dict:
        best = self.facts["optimization"]["best"]
        return {"billed": best.total_billed, "insurers": best.total_billed - best.total_oop, "oop": best.total_oop,
                "order": best.order, "audit_ok": self.facts["audit"]["ok"]}

    def _ins(self) -> dict:
        return {k: p["policy"]["insurer"] for k, p in self.facts["plans"].items()}

    def cob_rows(self) -> list[dict]:
        ins, rows = self._ins(), []
        by = {r.claim.id: r for r in self.facts["optimization"]["best"].claims}
        for cid, label in (("SX", "Aarav - ACL surgery"), ("PT", "Priya - physiotherapy")):
            d = self.facts["roles"][cid]
            rows.append({"claim": label, "primary": f"{ins[d['primary']]} (Plan {d['primary']})", "secondary": f"{ins[d['secondary']]} (Plan {d['secondary']})",
                         "rule": d["rule_applied"], "why": d["rationale"], "primary_pays": inr(by[cid].primary.paid),
                         "secondary_pays": inr(by[cid].secondary.paid), "you_pay": inr(by[cid].patient_oop), "trace": d["trace"]})
        return rows

    def claim_breakdown(self, cid: str) -> dict:
        ins = self._ins()
        r = next(x for x in self.facts["optimization"]["best"].claims if x.claim.id == cid)
        rows = []
        for leg in (r.primary, r.secondary):
            c = leg.calc
            who = f"{ins[leg.plan]} ({leg.role})"
            rows.append({"Step": who, "Item": "Allowed amount", "Amount": inr(c.allowed)})
            if c.denied:
                rows.append({"Step": who, "Item": f"Not covered: {'; '.join(c.denial_reasons)}", "Amount": inr(c.denied)})
            rows.append({"Step": who, "Item": "Deductible applied", "Amount": inr(c.deductible_applied)})
            rows.append({"Step": who, "Item": "Co-insurance you would bear", "Amount": inr(c.coinsurance_patient)})
            if c.oop_cap_relief:
                rows.append({"Step": who, "Item": "Out-of-pocket cap reached - plan covers extra", "Amount": inr(c.oop_cap_relief)})
            rows.append({"Step": who, "Item": "Normal benefit of this plan", "Amount": inr(c.benefit)})
            if leg.role == "secondary":
                rows.append({"Step": who, "Item": f"Balance left by primary", "Amount": inr(leg.patient_balance_in)})
                rows.append({"Step": who, "Item": f"COB clause '{leg.cob_method}': {leg.cob_explanation}", "Amount": ""})
            rows.append({"Step": who, "Item": "ACTUALLY PAYS", "Amount": inr(leg.paid)})
        rows.append({"Step": "You", "Item": "Out-of-pocket for this bill", "Amount": inr(r.patient_oop)})
        return {"billed": r.claim.billed, "oop": r.patient_oop, "primary_paid": r.primary.paid, "secondary_paid": r.secondary.paid,
                "rows": rows, "lines": [{"CPT": l.cpt, "Description": l.description, "Date": l.date or r.claim.dos, "Billed": inr(l.billed)} for l in r.claim.lines]}

    def what_if_rows(self) -> dict:
        o = self.facts["optimization"]
        labels = {"traditional": "Second insurer pays the whole remaining balance", "standard": "Second insurer pays the lesser of its normal benefit and the balance",
                  "non_duplication": "Second insurer pays its normal benefit minus what the first paid"}
        return {"order": [{"Processing order": " -> ".join(s.order), "Out-of-pocket": inr(s.total_oop), "Chosen": s.order == o["best"].order, "value": float(s.total_oop)} for s in o["all"]],
                "cob_clause": [{"If the secondary insurer's rule is...": labels[m], "Out-of-pocket": inr(o["cob_sensitivity"][m].total_oop), "value": float(o["cob_sensitivity"][m].total_oop)} for m in COB_METHODS],
                "risks": [{"Scenario": "Surgery done WITHOUT pre-authorization (worst case: claim denied)", "Out-of-pocket": inr(o["scenarios"]["no_surgery_preauth"].total_oop), "value": float(o["scenarios"]["no_surgery_preauth"].total_oop)},
                          {"Scenario": "PT retro-authorization refused", "Out-of-pocket": inr(o["scenarios"]["no_pt_retro_auth"].total_oop), "value": float(o["scenarios"]["no_pt_retro_auth"].total_oop)}]}

    def preauth_rows(self) -> list[dict]:
        ins, f, rows = self._ins(), self.facts, []
        letters = f["outputs"]
        for a in f["preauth"]["alerts"]:
            if a["type"] == "pre-auth":
                letter = "letter_primary" if a["plan"] == f["roles"]["SX"]["primary"] else "letter_secondary"
                role = "primary" if letter == "letter_primary" else "secondary"
                rows.append({"insurer": ins[a["plan"]], "for": f"Aarav's ACL surgery ({role} insurer)", "requirement": "Prior authorization before surgery",
                             "status": "Required - letter ready, not yet sent" if letter in letters else "Required", "lead_time_ok": a.get("lead_time_ok"),
                             "deadline": f["estimate"].get("proposed_dos", ""), "days_left": None, "note": a["text"], "letter": letter if letter in letters else None})
            else:
                rows.append({"insurer": ins[a["plan"]], "for": f"Priya's PT visits {a['visits']}", "requirement": "Retrospective authorization",
                             "status": "Required - letter ready, not yet sent" if "letter_pt_retro" in letters else "Required", "lead_time_ok": a["days_left"] > 0,
                             "deadline": a["deadline"], "days_left": a["days_left"], "note": a["text"], "letter": "letter_pt_retro" if "letter_pt_retro" in letters else None})
        return rows

    def letters(self) -> dict[str, Path]:
        names = {"letter_primary": "Pre-authorization - primary insurer (surgery)", "letter_secondary": "Pre-authorization / COB notice - secondary insurer (surgery)",
                 "letter_pt_retro": "Retro-authorization - physiotherapy visits"}
        return {names[k]: Path(v) for k, v in self.facts["outputs"].items() if k in names}

    def letters_zip(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in self.letters().values():
                z.write(p, p.name)
        return buf.getvalue()

    def audio_info(self) -> dict:
        a = dict(self.facts.get("audio", {}))
        a["script"] = Path(self.facts["outputs"]["briefing_script"]).read_text(encoding="utf-8")
        return a

    def speak_html(self) -> str:
        from .outputs import speak_html
        return speak_html.render(self.audio_info()["script"])

    def sankey_html(self) -> str:
        return sankey_html.render_html(sankey_html.sankey_data(self.facts))

    def coding_rows(self) -> dict:
        c = self.facts["coding"]
        return {"cpt": [{"Source": l["description"], "CPT": l["cpt"], "Meaning": l["cpt_desc"], "Confidence": l["confidence"]} for l in c["pt_lines"]]
                        + [{"Source": "Surgeon estimate", "CPT": l["cpt"], "Meaning": l["description"], "Confidence": "read directly"} for l in self.facts["estimate"]["lines"]],
                "icd": [{"ICD-10-CM": d["icd10"], "Diagnosis": d["description"], "Evidence": d["source"]} for d in c["dx_surgery"] + c["dx_pt"]],
                "flags": c["flags"]}

    def trace_rows(self) -> list[dict]:
        return [{"#": t["n"], "t (s)": t.get("t"), "Phase": t.get("phase"), "Kind": t["kind"], "Skill": t["skill"], "Message": t["msg"]} for t in self.state.trace]

    def plan_view(self) -> dict:
        p = self.state.plan
        return {"version": p.version, "history": list(p.history), "steps": p.as_rows(), "components": dict(p.components),
                "transitions": [{"From": t["from"], "To": t["to"], "Reason": t["reason"]} for t in self.state.transitions]}

    def audit_rows(self) -> list[dict]:
        return [{"Check": c["check"], "Passed": c["ok"], "Detail": c["detail"]} for c in self.facts["audit"]["checks"]]

    def warnings(self) -> list[str]:
        w = []
        st = self.state
        for k in st.flags.get("degraded_plan_data", []):
            w.append(f"Insurer API for Plan {k} was unavailable - cached policy snapshot used. Treat the numbers as unverified.")
        if st.flags.get("document_errors"):
            w += [f"Unresolved document issue: {m}" for m in st.flags["document_errors"]]
        if st.flags.get("needs_human_review"):
            w.append("Internal audit failed even after fallback - results need human review.")
        w += list(self.facts.get("coding", {}).get("flags", []))
        return w


def eval_summary(path: Path | None = None) -> dict | None:
    """Latest evaluation results (docs/eval/eval_results.json) for the dashboard, or None if the evaluation has not been run."""
    import json
    p = Path(path) if path else ROOT / "docs" / "eval" / "eval_results.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text())
    rows = [{"Case": r["id"], "What it tests": r["title"], "Result": "pass" if r["passed"] else "FAIL",
             **{c.title(): f"{v['passed']}/{v['total']}" for c, v in r["categories"].items()}} for r in d["results"]]
    return {"summary": d["summary"], "mode": d["mode"], "rows": rows}


# --------------------------------------------------------------------------- UI edits -> agent edits
def edits_from_ui(ui: dict, facts: dict | None = None) -> dict:
    """Convert the dashboard's editable payload into the structures the agent merges into its documents."""
    out: dict = {}
    if "invoice" in ui:
        i = ui["invoice"]
        lines = []
        for l in i["lines"]:
            ln = {"description": l["description"], "qty_ocr": int(l["qty"]), "qty": int(l["qty"]), "rate": Decimal(str(l["rate"])),
                  "amount": Decimal(str(l["amount"]))}
            if l.get("cpt_override"):
                ln["cpt_override"] = l["cpt_override"]
            lines.append(ln)
        out["invoice"] = {"patient": i["patient"], "provider": i.get("provider", ""), "invoice_no": i.get("invoice_no", ""),
                          "total": Decimal(str(i["total"])), "service_dates": [d.strip() for d in i["service_dates"] if str(d).strip()], "lines": lines}
    if "estimate" in ui:
        e = ui["estimate"]
        lines = [{"cpt": str(l["cpt"]).strip(), "description": l["description"], "amount": Decimal(str(l["amount"]))} for l in e["lines"] if str(l["cpt"]).strip()]
        out["estimate"] = {"patient": e["patient"], "surgeon": e.get("surgeon", ""), "facility": e.get("facility", ""), "laterality": e["laterality"],
                           "proposed_dos": e["proposed_dos"], "lines": lines, "total": sum((l["amount"] for l in lines), Decimal(0))}
    if "mri" in ui:
        m = ui["mri"]
        findings = copy.deepcopy((facts or {}).get("mri", {}).get("findings", {}))     # keep findings the UI does not edit (effusion...)
        if m["acl_status"] == "none":
            findings.pop("acl", None)
        else:
            findings["acl"] = {**findings.get("acl", {}), "status": m["acl_status"], "present": True}
        if m["meniscus"] == "none":
            findings.pop("meniscus", None)
        else:
            findings["meniscus"] = {"location": "posterior horn", **findings.get("meniscus", {}), "compartment": m["meniscus"], "present": True}
        out["mri"] = {"patient": m["patient"], "laterality": m["laterality"], "findings": findings, "study_date": m["study_date"]}
    return out
