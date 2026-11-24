"""Evaluation cases. Documents are generated from the specs (so the ground truth is known) and the expected result is
computed by eval/oracle.py from the SAME specs. Cases with `hand_oop` additionally carry a hand-calculated golden value.

ocr_only=True (default): the simulated sidecar transcripts are NOT shipped, so extraction must come from real OCR/PDF text.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal as D

from duco.mock_data import EstimateSpec, InvoiceSpec, MRISpec


@dataclass
class Case:
    id: str
    title: str
    tags: tuple = ()
    invoice: InvoiceSpec = field(default_factory=InvoiceSpec)
    estimate: EstimateSpec = field(default_factory=EstimateSpec)
    mri: MRISpec = field(default_factory=MRISpec)
    plans: dict = field(default_factory=dict)       # overrides of the flat plan assumptions, e.g. {"A": {"cob_method": "traditional"}}
    fault_failures: int = 1                         # insurer API failures before it answers (99 = persistent outage)
    hand_oop: D | None = None                       # hand-calculated total out-of-pocket (independent of both engine and oracle)
    note: str = ""


CASES = [
    Case("baseline", "The sample case from the brief", ("baseline",), hand_oop=D("66500"),
         note="Hand-verified: PT first -> PT 21,500 + surgery 45,000."),
    Case("pt_8_visits", "8 PT visits: no retro-auth needed; best order flips to surgery-first", ("order", "authorization"),
         invoice=InvoiceSpec(visits=8), hand_oop=D("67500"),
         note="Hand-verified: surgery-first 67,500 beats PT-first 69,600 (chronological order is NOT optimal here)."),
    Case("pt_22_visits", "22 PT visits: exceeds both plans' annual PT limits (20 / 15)", ("limits", "authorization"),
         invoice=InvoiceSpec(visits=22)),
    Case("left_knee_lateral", "Left knee, lateral meniscus, different surgeon amounts", ("extraction", "coding"),
         estimate=EstimateSpec(lines=(("29888", 280000), ("29881", 70000)), side="LEFT"), mri=MRISpec(side="left", meniscus="lateral")),
    Case("acl_only", "ACL reconstruction only (no meniscus tear)", ("extraction", "coding"),
         estimate=EstimateSpec(lines=(("29888", 350000),)), mri=MRISpec(meniscus=None)),
    Case("cob_traditional", "Both secondaries pay the full balance (traditional COB)", ("cob_clause",),
         plans={"A": {"cob_method": "traditional"}, "B": {"cob_method": "traditional"}}, hand_oop=D("0")),
    Case("cob_non_duplication", "Both secondaries use non-duplication COB", ("cob_clause",),
         plans={"A": {"cob_method": "non_duplication"}, "B": {"cob_method": "non_duplication"}}),
    Case("high_deductible_low_cap", "High deductibles, low out-of-pocket maximums", ("accumulators",),
         plans={"A": {"family_deductible": 60000, "family_oop_max": 70000, "deductible_met": 10000, "oop_met": 10000},
                "B": {"family_deductible": 50000, "family_oop_max": 40000}}),
    Case("sum_insured_exhausted", "Plan B sum insured only 2,00,000; Plan A pays 'standard' as secondary", ("limits",),
         plans={"B": {"sum_insured": 200000}, "A": {"cob_method": "standard"}}),
    Case("low_coinsurance", "Plans pay only 70% / 60% after deductible", ("coinsurance",),
         plans={"A": {"insurer_coinsurance": 0.7}, "B": {"insurer_coinsurance": 0.6}}),
    Case("noisy_scans", "Low-resolution, skewed, blurry scans (real OCR only)", ("extraction", "robustness"),
         invoice=InvoiceSpec(scale=0.7, rotate=3.2, blur=1.3), estimate=EstimateSpec(scale=0.75, rotate=2.4, blur=1.0)),
    Case("insurer_api_outage", "Persistent insurer API outage -> degraded mode", ("resilience",), fault_failures=99, hand_oop=D("66500"),
         note="Degraded mode uses the cached snapshot, so the numbers equal the baseline but must be flagged as unverified."),
]

# pure order-of-benefits cases (no documents): (id, title, eligibility by plan, expected primary, expected rule prefix)
_e = lambda rel, dob=None, start="2020-01-01", holder=False: {"is_policyholder": holder, "relationship": rel, "coverage_start": start, "policyholder_dob": dob}
ORDER_CASES = [
    ("spouse_own_plan_first", "Spouse: own-employer plan is primary", {"A": _e("spouse"), "B": _e("self", holder=True)}, "B", "1."),
    ("both_policyholder_longer_coverage", "Employed on both plans: longer coverage is primary",
     {"A": _e("self", start="2022-01-01", holder=True), "B": _e("self", start="2019-06-01", holder=True)}, "B", "3."),
    ("child_birthday_rule", "Child on both parents' plans: earlier birthday (month/day) is primary",
     {"A": _e("child", "1985-09-10"), "B": _e("child", "1983-03-22")}, "B", "2."),
    ("child_same_birthday_falls_to_coverage", "Child, parents share a birthday: longer coverage decides",
     {"A": _e("child", "1985-03-22", "2019-01-01"), "B": _e("child", "1983-03-22", "2021-01-01")}, "A", "3."),
    ("child_missing_dob_falls_to_coverage", "Child, birthdays unknown: falls through to longer coverage",
     {"A": _e("child", None, "2018-01-01"), "B": _e("child", None, "2021-01-01")}, "A", "3."),
]
