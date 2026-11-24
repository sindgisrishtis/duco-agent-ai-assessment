"""Human-readable report (report.md), machine-readable breakdown (financial_breakdown.json) and agent trace."""
from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from pathlib import Path

from ..cob import COB_METHODS, ClaimResult, Leg, inr


def _j(o):
    if isinstance(o, Decimal):
        return str(o)
    if is_dataclass(o):
        return asdict(o)
    if isinstance(o, set):
        return sorted(o)
    return str(o)


def _leg_rows(leg: Leg, ins: str) -> list[str]:
    c = leg.calc
    rows = [f"| Allowed amount (billed × plan allowed-ratio) | {inr(c.allowed)} |"]
    if c.denied:
        rows.append(f"| Not covered ({'; '.join(c.denial_reasons)}) | {inr(c.denied)} |")
    rows += [f"| Deductible applied | {inr(c.deductible_applied)} |",
             f"| Co-insurance borne by patient (after deductible) | {inr(c.coinsurance_patient)} |"]
    if c.oop_cap_relief:
        rows.append(f"| Out-of-pocket maximum reached → plan covers excess | {inr(c.oop_cap_relief)} |")
    rows.append(f"| **{ins}'s normal benefit** | **{inr(c.benefit)}** |")
    if leg.role == "secondary":
        rows += [f"| Patient balance left by primary | {inr(leg.patient_balance_in)} |",
                 f"| COB clause `{leg.cob_method}`: {leg.cob_explanation} | |",
                 f"| **{ins} actually pays (secondary)** | **{inr(leg.paid)}** |"]
    return rows


def write_reports(facts: dict, st, out: Path) -> dict:
    f = facts
    opt = f["optimization"]
    best = opt["best"]
    ins = {k: p["policy"]["insurer"] for k, p in f["plans"].items()}
    who = {"SX": "Aarav - ACL reconstruction + medial meniscectomy", "PT": "Priya - physiotherapy"}
    by = {r.claim.id: r for r in best.claims}
    L: list[str] = []
    a = L.append

    a("# DuCO-Agent report: Priya & Aarav Sen\n")
    a(f"_Generated for {f['today']} · all amounts in INR · based on MOCK plan data and the four input files_\n")
    a("## 1. The answer\n")
    a(f"| Bill | Billed | Pays first | Pays second | Insurers pay | **You pay** |\n|---|---|---|---|---|---|")
    for cid in ("SX", "PT"):
        r = by[cid]
        a(f"| {who[cid]} | {inr(r.claim.billed)} | {ins[r.primary.plan]} ({inr(r.primary.paid)}) | {ins[r.secondary.plan]} ({inr(r.secondary.paid)}) | "
          f"{inr(r.primary.paid + r.secondary.paid)} | **{inr(r.patient_oop)}** |")
    a(f"| **Total** | **{inr(best.total_billed)}** | | | **{inr(best.total_billed - best.total_oop)}** | **{inr(best.total_oop)}** |\n")
    a("![cost flow](cost_flow.png)\n")

    a("## 2. Which plan is primary? (COB determination)\n")
    for cid in ("SX", "PT"):
        d = f["roles"][cid]
        a(f"**{who[cid]}** → Plan {d['primary']} ({ins[d['primary']]}) primary, Plan {d['secondary']} ({ins[d['secondary']]}) secondary.  \n{d['rationale']}\n")
        for t in d["trace"]:
            det = ", ".join(f"Plan {k}: {v}" for k, v in t["detail"].items()) if isinstance(t["detail"], dict) else t["detail"]
            a(f"- {t['rule']}: {'applies' if t['applicable'] else 'not applicable'} - {det}")
        a("")
    a("> Note: in India COB is largely contractual (IRDAI does not prescribe a single order-of-benefits rule like the US NAIC model). "
      "This system applies the NAIC-style chain requested in the brief; confirm each insurer's own COB/\"other insurance\" clause.\n")

    a("## 3. How each number was calculated\n")
    a(f"Claims are processed in the order **{' → '.join(best.order)}** (chosen by simulating every order, see §4). Deductibles and OOP maximums are shared by the whole family within a plan, so order matters.\n")
    for cid in best.order:
        r: ClaimResult = by[cid]
        a(f"### {who[cid]} - billed {inr(r.claim.billed)}\n")
        a(f"**Step 1 - {ins[r.primary.plan]} (primary)**\n\n| Item | Amount |\n|---|---|")
        L.extend(_leg_rows(r.primary, ins[r.primary.plan]))
        a(f"| Patient balance after primary | {inr(r.primary.patient_balance_out)} |\n")
        a(f"**Step 2 - {ins[r.secondary.plan]} (secondary)**\n\n| Item | Amount |\n|---|---|")
        L.extend(_leg_rows(r.secondary, ins[r.secondary.plan]))
        a(f"| **Patient pays** | **{inr(r.patient_oop)}** |\n")

    a("## 4. What-ifs and risks\n")
    a("**Processing order** (same plans, same bills):\n\n| Order | Total out-of-pocket |\n|---|---|")
    for s in opt["all"]:
        a(f"| {' → '.join(s.order)}{' ← chosen' if s.order == best.order else ''} | {inr(s.total_oop)} |")
    a("")
    a("**Sensitivity to the secondary insurers' COB clause** (applied to both plans):\n\n| Secondary pays… | Total out-of-pocket |\n|---|---|")
    labels = {"traditional": "the full remaining balance", "standard": "lesser of its normal benefit and the balance",
              "non_duplication": "its normal benefit minus the primary's payment"}
    for m in COB_METHODS:
        a(f"| {labels[m]} (`{m}`) | {inr(opt['cob_sensitivity'][m].total_oop)} |")
    a("\n_Mock plans: " + ", ".join(f"{ins[k]} = `{p['cob_clause']['method']}`" for k, p in f["plans"].items()) +
      ". Get the real clause in writing - it moves the answer more than anything else._\n")
    sc = opt["scenarios"]
    a("**If authorizations are missed** (insurers deny the affected services outright - worst case):\n")
    a(f"- Surgery done without pre-authorization: out-of-pocket becomes **{inr(sc['no_surgery_preauth'].total_oop)}** (vs {inr(best.total_oop)}).")
    a(f"- PT retro-authorization refused: out-of-pocket becomes **{inr(sc['no_pt_retro_auth'].total_oop)}** (vs {inr(best.total_oop)}).\n")

    a("## 5. Authorizations & deadlines\n")
    for al in f["preauth"]["alerts"]:
        a(f"- {al['text']}" + (f" ({al['days_left']} days left)" if "days_left" in al else ""))
    a("")

    a("## 6. Clinical coding (inferred - confirm with a certified coder)\n")
    a("| Source line | CPT | Description | Confidence |\n|---|---|---|---|")
    for l in f["coding"]["pt_lines"]:
        a(f"| {l['description']} | {l['cpt']} | {l['cpt_desc']} | {l['confidence']} |")
    for l in f["estimate"]["lines"]:
        a(f"| (surgeon estimate) | {l['cpt']} | {l['description']} | read directly |")
    a("\n| ICD-10-CM | Description | Evidence |\n|---|---|---|")
    for d in f["coding"]["dx_surgery"] + f["coding"]["dx_pt"]:
        a(f"| {d['icd10']} | {d['description']} | {d['source']} |")
    a("")
    for fl in f["coding"]["flags"]:
        a(f"- ⚠ {fl}")
    a("")

    a("## 7. Document extraction & validation\n")
    v = f["validation"]
    for doc, atts in v.get("ocr_attempts", {}).items():
        for n, at in enumerate(atts, 1):
            a(f"- {doc} OCR attempt {n}: strategy `{at['strategy']}`, confidence {at['confidence']}, validation score {at['score']}")
    a("")
    for label in ("invoice", "estimate", "mri", "cross_document"):
        for i in v[label]:
            a(f"- {label}: **{i['severity']}** - {i['msg']}")
    a("")

    a("## 8. Self-audit of the arithmetic\n")
    for c in f["audit"]["checks"]:
        a(f"- {'✅' if c['ok'] else '❌'} {c['check']}")
    a("")
    a("## 9. Assumptions & limitations\n")
    for t in [
        "Plan parameters (deductibles, co-insurance, OOP caps, COB clauses, pre-auth thresholds) are **mock values** in `config/plans.json`, served through a mock insurer API.",
        "Allowed amount = billed amount (allowed_ratio 1.0); no network discounts, GST, room-rent proportionate deductions or non-payable items are modelled.",
        "Deductible/OOP accumulators are family-floater. A secondary plan credits the deductible and co-insurance it applied in its normal-benefit calculation.",
        "Pre-authorization outcomes are assumed granted in the base case; §4 shows the downside if they are not.",
        "CPT/ICD codes are inferred from a small curated lookup; ICD-10-CM codes are US-style and Indian insurers may expect WHO ICD-10 / their own procedure lists.",
        "Document extraction uses local OCR (Tesseract) + pdfplumber; a production system would add a vision-LLM extractor and human review of low-confidence fields.",
        "The planner is deterministic and rule-based (no LLM calls), so it runs offline and is reproducible; an LLM planner could replace `DuCOAgent.run`'s scheduler without changing the tools.",
    ]:
        a(f"- {t}")
    a("\n## 10. Files\n")
    for k, p in f["outputs"].items():
        a(f"- `{Path(p).name}` - {k}")
    au = f.get("audio", {})
    if au.get("engine"):
        a(f"- Audio briefing: engine `{au['engine']}` (voice {au.get('voice')}), {au.get('duration_s')} s, validated not-silent.")
    else:
        a("- _No offline TTS engine worked here, so only the audio **script** was written (`patient_briefing_script.txt`). On macOS the built-in `say` is used automatically; "
          "on Linux install `espeak-ng`; the dashboard can also read the script aloud in the browser._")
    md = out / "report.md"
    md.write_text("\n".join(L) + "\n", encoding="utf-8")

    summary = {
        "generated_for_date": f["today"],
        "order_of_benefits": {cid: {"primary": ins[f["roles"][cid]["primary"]], "secondary": ins[f["roles"][cid]["secondary"]],
                                    "rule": f["roles"][cid]["rule_applied"]} for cid in f["roles"]},
        "processing_order": best.order,
        "claims": {r.claim.id: {"patient": r.claim.patient, "billed": r.claim.billed,
                                "primary": {"plan": r.primary.plan, "paid": r.primary.paid, "deductible_applied": r.primary.calc.deductible_applied,
                                            "coinsurance_patient": r.primary.calc.coinsurance_patient, "oop_cap_relief": r.primary.calc.oop_cap_relief},
                                "secondary": {"plan": r.secondary.plan, "paid": r.secondary.paid, "cob_method": r.secondary.cob_method,
                                              "normal_benefit": r.secondary.calc.benefit, "balance_faced": r.secondary.patient_balance_in},
                                "patient_out_of_pocket": r.patient_oop} for r in best.claims},
        "totals": {"billed": best.total_billed, "insurers_pay": best.total_billed - best.total_oop, "out_of_pocket": best.total_oop},
        "what_if": {"order": {" -> ".join(s.order): s.total_oop for s in opt["all"]},
                    "cob_clause": {m: opt["cob_sensitivity"][m].total_oop for m in COB_METHODS},
                    "no_surgery_preauth": opt["scenarios"]["no_surgery_preauth"].total_oop,
                    "no_pt_retro_auth": opt["scenarios"]["no_pt_retro_auth"].total_oop},
        "alerts": f["preauth"]["alerts"],
        "flags": {"coding": f["coding"]["flags"], "agent": st.flags},
        "audit_ok": f["audit"]["ok"],
    }
    js = out / "financial_breakdown.json"
    js.write_text(json.dumps(summary, indent=2, default=_j, ensure_ascii=False), encoding="utf-8")
    return {"report": md, "financial_breakdown": js}


def trace_markdown(st) -> str:
    rows = ["# Agent trace\n", "Every plan, tool selection, tool call, validation, retry, re-plan, state transition and human review, in order.\n"]
    if st.plan:
        rows += ["## Plan history\n"] + [f"- {h}" for h in st.plan.history] + [""]
        rows += ["## State transitions\n"] + [f"- {t['from']} → {t['to']} ({t['reason']})" for t in st.transitions] + [""]
    rows += ["## Events\n", "| # | t(s) | phase | kind | skill | message |", "|---|---|---|---|---|---|"]
    for t in st.trace:
        rows.append(f"| {t['n']} | {t.get('t', '')} | {t.get('phase', '')} | {t['kind']} | {t['skill']} | {str(t['msg']).replace('|', '/')} |")
    return "\n".join(rows) + "\n"
