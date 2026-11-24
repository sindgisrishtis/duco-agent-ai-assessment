"""Independent reference calculator ("oracle") for the evaluation set.

It re-derives the expected answer from the CASE SPECIFICATION (amounts, visits, plan parameters) - it never looks at the
documents, the OCR output or the agent. It uses exact Fractions and a deliberately different structure (a small ledger
machine) from duco/cob.py. Limits of this independence: the same author wrote both, so a *misreading of the rules* would
be shared; that is why a few cases also carry HAND-CALCULATED goldens (see cases.py) that are checked as well.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction as F
from itertools import permutations

PT_PRIMARY, PT_SECONDARY = "A", "B"       # Priya is policyholder on A
SX_PRIMARY, SX_SECONDARY = "B", "A"       # Aarav is policyholder on B
ROLES = {"PT": (PT_PRIMARY, PT_SECONDARY), "SX": (SX_PRIMARY, SX_SECONDARY)}


@dataclass
class Ledger:
    ded: F
    oop: F
    si: F
    visits: int = 0


def _ledger(p: dict) -> Ledger:
    return Ledger(F(max(0, p["family_deductible"] - p["deductible_met"])), F(max(0, p["family_oop_max"] - p["oop_met"])), F(p["sum_insured"]))


def _normal(led: Ledger, p: dict, lines: list[F], is_pt: bool):
    """-> (covered, denied, benefit, ded_applied, patient_share, visits_ok). `lines` = billed amount per visit (PT) or one entry (surgery)."""
    covered = denied = F(0)
    ok = 0
    for i, amt in enumerate(lines, 1):
        if is_pt and led.visits + i > p["pt_visit_limit"]:
            denied += amt
        else:
            covered += amt
            ok += 1
    ded = min(led.ded, covered)
    share = ded + (covered - ded) * (1 - F(str(p["insurer_coinsurance"])))
    share = min(share, led.oop)                                   # plan pays 100% once the OOP maximum is reached
    benefit = min(covered - share, led.si)
    return covered, denied, benefit, ded, share, ok


def _commit(led: Ledger, ded, share, paid, visits, is_pt):
    led.ded -= ded
    led.oop -= share
    led.si -= paid
    if is_pt:
        led.visits += visits


def run_order(order: list[str], claims: dict, flat: dict) -> dict:
    led = {k: _ledger(flat[k]) for k in flat}
    out = {}
    for cid in order:
        lines, is_pt = claims[cid], cid == "PT"
        billed = sum(lines)
        prim, sec = ROLES[cid]
        _, _, b1, d1, s1, v1 = _normal(led[prim], flat[prim], lines, is_pt)
        _commit(led[prim], d1, s1, b1, v1, is_pt)
        balance = billed - b1
        _, den2, b2, d2, s2, v2 = _normal(led[sec], flat[sec], lines, is_pt)
        eligible = max(F(0), balance - den2)
        method = flat[sec]["cob_method"]
        raw = {"traditional": eligible, "standard": min(b2, eligible), "non_duplication": min(max(F(0), b2 - b1), eligible)}[method]
        paid2 = min(raw, led[sec].si)
        _commit(led[sec], d2, s2, paid2, v2, is_pt)
        out[cid] = {"billed": billed, "primary_paid": b1, "secondary_paid": paid2, "oop": billed - b1 - paid2}
    return {"order": order, "claims": out, "total_oop": sum(c["oop"] for c in out.values())}


def expected(inv_visits: int, rate: int, eval_fee: int, sx_lines: list[int], flat: dict) -> dict:
    pt = [F(rate + (eval_fee if v == 1 else 0)) for v in range(1, inv_visits + 1)]
    claims = {"PT": pt, "SX": [F(sum(sx_lines))]}
    dos = {"PT": "2026-10-06", "SX": "2026-12-15"}
    runs = [run_order(list(o), claims, flat) for o in permutations(["PT", "SX"])]
    runs.sort(key=lambda r: (r["total_oop"], [dos[c] for c in r["order"]]))      # cheapest; tie -> chronological
    best = runs[0]
    alerts = set()
    for k in flat:
        over = [v for v in range(1, inv_visits + 1) if v > flat[k]["pt_preauth_after_visits"]]
        if over:
            alerts.add((k, "retro-auth", tuple(over)))
        alerts.add((k, "pre-auth", ()))                                  # planned surgery needs prior authorization on both plans
    return {"best": best, "all": runs, "alerts": alerts, "roles": {"SX": SX_PRIMARY, "PT": PT_PRIMARY}}
