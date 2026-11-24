"""Evaluation harness.   python -m eval.run_eval [--only id1,id2] [--allow-fallback] [--out docs/eval]

For each case: generate documents from the spec -> run the full agent -> compare with the oracle (and hand goldens) on
  extraction  field-level accuracy of what was read from the documents (and the codes inferred from them)
  cob         primary/secondary roles and chosen processing order
  math        every payment and the out-of-pocket amounts, to the paisa
  auth        the set of authorization requirements (pre-auth / retro-auth with visit numbers)
  outputs     letters / diagram / report / audio-script produced, audit passed
  resilience  degraded-mode flags when an insurer API stays down
A case passes only if every category passes.
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from decimal import Decimal as D
from pathlib import Path

from duco import service as svc
from duco.agent import DuCOAgent
from duco.cob import determine_order
from duco.mock_data import generate_all
from eval import oracle
from eval.cases import CASES, ORDER_CASES, Case


def dec(x) -> D:
    return D(x.numerator) / D(x.denominator) if hasattr(x, "numerator") else D(str(x))


def same(a, b) -> bool:
    return abs(dec(a) - dec(b)) < D("0.005")


def flat_for(case: Case) -> dict:
    flat = svc.editable_assumptions(svc.default_config())
    for k, o in case.plans.items():
        flat[k].update(o)
    return flat


# --------------------------------------------------------------------------- checks
def check_extraction(case: Case, f: dict) -> list[tuple[str, bool, str]]:
    r = []
    add = lambda n, ok, d="": r.append((n, bool(ok), d))
    inv, est, mri = f.get("invoice", {}), f.get("estimate", {}), f.get("mri", {})
    iv, ev = case.invoice, case.estimate
    add("invoice.total", inv.get("total") is not None and same(inv["total"], iv.total), f"{inv.get('total')} vs {iv.total}")
    add("invoice.lines", len(inv.get("lines", [])) == 2)
    ex = next((l for l in inv.get("lines", []) if "xercise" in l["description"]), None)
    add("invoice.visit_qty", ex is not None and ex.get("qty") == iv.visits, f"{ex and ex.get('qty')} vs {iv.visits}")
    add("invoice.rate", ex is not None and same(ex["rate"], iv.rate))
    add("invoice.service_dates", len(inv.get("service_dates", [])) == iv.visits, f"{len(inv.get('service_dates', []))} vs {iv.visits}")
    add("invoice.patient", inv.get("patient") == "Priya Sen")
    add("estimate.lines", {(l["cpt"], int(l["amount"])) for l in est.get("lines", [])} == set(ev.lines), str([(l["cpt"], int(l["amount"])) for l in est.get("lines", [])]))
    add("estimate.total", est.get("total") is not None and same(est["total"], ev.total))
    add("estimate.laterality", est.get("laterality") == ev.side.lower())
    add("estimate.dos", est.get("proposed_dos") == "2026-12-15")
    fx = mri.get("findings", {})
    add("mri.laterality", mri.get("laterality") == case.mri.side)
    add("mri.acl", fx.get("acl", {}).get("status") == f"{case.mri.acl} tear")
    add("mri.meniscus", (fx.get("meniscus", {}).get("compartment") if case.mri.meniscus else "none") == (case.mri.meniscus or "none"))
    cpts = {l["cpt"] for l in f.get("coding", {}).get("pt_lines", [])}
    add("coding.pt_cpt", cpts == {"97161", "97110"}, str(cpts))
    n = "1" if case.mri.side == "right" else "2"
    want = {f"S83.51{n}A"} | ({f"S83.2{4 if case.mri.meniscus == 'medial' else 5}{n}A"} if case.mri.meniscus else set())
    got = {d["icd10"] for d in f.get("coding", {}).get("dx_surgery", []) if d["supports"]}
    add("coding.icd10", got == want, f"{sorted(got)} vs {sorted(want)}")
    nec = f.get("coding", {}).get("necessity", [])
    add("coding.necessity", nec and all(x["supported"] for x in nec))
    return r


def check_cob_math(case: Case, f: dict, exp: dict) -> tuple[list, list]:
    cob, math = [], []
    best = f["optimization"]["best"]
    for cid, prim in exp["roles"].items():
        cob.append((f"role.{cid}.primary", f["roles"][cid]["primary"] == prim, f"{f['roles'][cid]['primary']} vs {prim}"))
    cob.append(("processing_order", best.order == exp["best"]["order"], f"{best.order} vs {exp['best']['order']}"))
    by = {r.claim.id: r for r in best.claims}
    for cid, e in exp["best"]["claims"].items():
        r = by[cid]
        for key, got in (("billed", r.claim.billed), ("primary_paid", r.primary.paid), ("secondary_paid", r.secondary.paid), ("oop", r.patient_oop)):
            math.append((f"{cid}.{key}", same(got, e[key]), f"{got} vs {dec(e[key]):.2f}"))
    math.append(("total_oop", same(best.total_oop, exp["best"]["total_oop"]), f"{best.total_oop} vs {dec(exp['best']['total_oop']):.2f}"))
    if case.hand_oop is not None:
        math.append(("hand_golden_oop", same(best.total_oop, case.hand_oop), f"{best.total_oop} vs hand {case.hand_oop}"))
    return cob, math


def check_auth(f: dict, exp: dict) -> list:
    got = {(a["plan"], a["type"], tuple(a.get("visits", []))) for a in f["preauth"]["alerts"]}
    return [("alert_set", got == exp["alerts"], f"missing {sorted(exp['alerts'] - got)} extra {sorted(got - exp['alerts'])}")]


def check_outputs(case: Case, f: dict, out: Path, exp: dict) -> list:
    r = []
    need_retro = any(a[1] == "retro-auth" for a in exp["alerts"])
    files = ["cost_flow.png", "cost_flow.svg", "cost_flow_interactive.html", "report.md", "financial_breakdown.json", "patient_briefing_script.txt",
             "letter_1_preauth_primary_insurer_surgery.pdf", "letter_2_preauth_secondary_insurer_surgery.pdf"] + (["letter_3_retro_auth_pt_visits.pdf"] if need_retro else [])
    for n in files:
        r.append((f"file.{n}", (out / n).exists() and (out / n).stat().st_size > 500, ""))
    if not need_retro:
        r.append(("no_unneeded_retro_letter", not (out / "letter_3_retro_auth_pt_visits.pdf").exists(), ""))
    r.append(("audit_passed", f["audit"]["ok"], ""))
    return r


def check_resilience(case: Case, st) -> list:
    if case.fault_failures < 3:
        return []
    return [("degraded_flag", sorted(st.flags.get("degraded_plan_data", [])) == ["A", "B"], str(st.flags.get("degraded_plan_data"))),
            ("degraded_replan_logged", any(t["kind"] == "replan" and "degraded mode" in t["msg"] for t in st.trace), "")]


# --------------------------------------------------------------------------- runners
def run_case(case: Case, work: Path, allow_fallback: bool = False) -> dict:
    t0 = time.time()
    d = work / case.id
    generate_all(d / "data", case.invoice, case.estimate, case.mri, sidecars=allow_fallback)
    flat = flat_for(case)
    cfg = svc.apply_assumptions(svc.default_config(), flat)
    agent = DuCOAgent(d / "data", d / "out", config=cfg, verbose=False, inject_faults=True, fault_failures=case.fault_failures)
    res = {"id": case.id, "title": case.title, "tags": list(case.tags), "note": case.note, "categories": {}, "checks": {}}
    try:
        st = agent.run()
        f = st.facts
        if "outputs" not in f:
            raise RuntimeError("agent did not finish: " + "; ".join(t["msg"] for t in st.trace if t["kind"] == "error")[-300:])
        exp = oracle.expected(case.invoice.visits, case.invoice.rate, case.invoice.eval_fee, [a for _, a in case.estimate.lines], flat)
        cob, math = check_cob_math(case, f, exp)
        checks = {"extraction": check_extraction(case, f), "cob": cob, "math": math, "auth": check_auth(f, exp),
                  "outputs": check_outputs(case, f, d / "out", exp), "resilience": check_resilience(case, st)}
        att = f["validation"]["ocr_attempts"]
        res["ocr"] = {k: [a["strategy"] for a in v] for k, v in att.items()}
        res["used_fallback_transcript"] = any(a["strategy"].startswith("sidecar") for v in att.values() for a in v)
        res["flags"] = sorted(st.flags)
        res["oop"] = str(f["optimization"]["best"].total_oop)
        res["expected_oop"] = f"{dec(exp['best']['total_oop']):.2f}"
    except Exception as e:  # noqa: BLE001
        res["crash"] = f"{type(e).__name__}: {e}"
        checks = {"extraction": [("agent_run", False, res["crash"])], "cob": [], "math": [], "auth": [], "outputs": [], "resilience": []}
    for cat, items in checks.items():
        if items:
            res["categories"][cat] = {"passed": sum(1 for _, ok, _ in items if ok), "total": len(items)}
            res["checks"][cat] = [{"name": n, "ok": ok, "detail": dt} for n, ok, dt in items]
    res["passed"] = all(c["passed"] == c["total"] for c in res["categories"].values()) and "crash" not in res
    res["seconds"] = round(time.time() - t0, 1)
    return res


def run_order_case(cid, title, elig, want, rule) -> dict:
    d = determine_order("Child" if any(e["relationship"] == "child" for e in elig.values()) else "Patient", elig)
    ok = d["primary"] == want and d["rule_applied"].startswith(rule)
    return {"id": cid, "title": title, "tags": ["cob_order"], "categories": {"cob": {"passed": int(ok), "total": 1}},
            "checks": {"cob": [{"name": "primary_and_rule", "ok": ok, "detail": f"{d['primary']} via '{d['rule_applied'][:40]}' (wanted {want}, rule {rule})"}]},
            "passed": ok, "seconds": 0.0, "note": ""}


def summarize(results: list[dict]) -> dict:
    cats: dict = {}
    for r in results:
        for c, v in r["categories"].items():
            t = cats.setdefault(c, [0, 0])
            t[0] += v["passed"]; t[1] += v["total"]
    return {"cases": len(results), "cases_passed": sum(r["passed"] for r in results),
            "checks_passed": sum(v[0] for v in cats.values()), "checks_total": sum(v[1] for v in cats.values()),
            "by_category": {c: {"passed": v[0], "total": v[1], "rate": round(100 * v[0] / v[1], 1)} for c, v in cats.items()},
            "fallback_transcript_cases": [r["id"] for r in results if r.get("used_fallback_transcript")]}


def render_md(results, summ, allow_fallback) -> str:
    L = ["# DuCO-Agent evaluation report\n",
         f"Mode: **{'real OCR with simulated-transcript fallback allowed' if allow_fallback else 'real OCR / PDF text only (no fallback transcripts)'}**  \n"
         f"Cases passed: **{summ['cases_passed']}/{summ['cases']}** · checks passed: **{summ['checks_passed']}/{summ['checks_total']}**\n",
         "| Category | Passed | Total | Rate |\n|---|---|---|---|"]
    L += [f"| {c} | {v['passed']} | {v['total']} | {v['rate']}% |" for c, v in summ["by_category"].items()]
    L += ["", "| Case | Result | OOP (agent / expected) | Extraction | COB | Math | Auth | Outputs | s |", "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        c = r["categories"]
        cell = lambda k: f"{c[k]['passed']}/{c[k]['total']}" if k in c else "-"
        L.append(f"| {r['id']} | {'✅' if r['passed'] else '❌'} | {r.get('oop', '-')} / {r.get('expected_oop', '-')} | {cell('extraction')} | {cell('cob')} | {cell('math')} | {cell('auth')} | {cell('outputs')} | {r['seconds']} |")
    fails = [r for r in results if not r["passed"]]
    if fails:
        L += ["", "## Failures\n"]
        for r in fails:
            L.append(f"### {r['id']} - {r['title']}")
            if r.get("crash"):
                L.append(f"- crash: `{r['crash']}`")
            for cat, items in r["checks"].items():
                L += [f"- [{cat}] {i['name']}: {i['detail']}" for i in items if not i["ok"]]
            L.append("")
    L += ["", "## How to read this\n",
          "- Expected values come from `eval/oracle.py` (an independent re-implementation fed only with the case *specification*) plus hand-calculated goldens for cases that carry `hand_oop`.",
          "- Extraction is measured against the ground truth used to draw the documents; OCR-only mode means no simulated transcript may rescue a misread.",
          "- All documents are synthetic and the plan parameters are mock assumptions: this measures internal correctness and robustness, not real-world accuracy.",
          "- Order-of-benefits unit cases need no documents."]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--allow-fallback", action="store_true")
    ap.add_argument("--out", default="docs/eval")
    a = ap.parse_args(argv)
    only = {x for x in a.only.split(",") if x}
    work = Path(tempfile.mkdtemp(prefix="duco_eval_"))
    results = []
    for c in CASES:
        if only and c.id not in only:
            continue
        r = run_case(c, work, a.allow_fallback)
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {c.id:28s} {r['seconds']:>5}s  oop {r.get('oop', '-')} (expected {r.get('expected_oop', '-')})")
        results.append(r)
    for cid, title, elig, want, rule in ORDER_CASES:
        if only and cid not in only:
            continue
        r = run_order_case(cid, title, elig, want, rule)
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {cid}")
        results.append(r)
    summ = summarize(results)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "eval_results.json").write_text(json.dumps({"summary": summ, "mode": "fallback_allowed" if a.allow_fallback else "ocr_only", "results": results}, indent=2))
    (out / "eval_report.md").write_text(render_md(results, summ, a.allow_fallback), encoding="utf-8")
    print(f"\n{summ['cases_passed']}/{summ['cases']} cases, {summ['checks_passed']}/{summ['checks_total']} checks -> {out}/eval_report.md")
    return 0 if summ["cases_passed"] == summ["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
