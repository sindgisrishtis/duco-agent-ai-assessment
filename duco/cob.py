"""Coordination-of-Benefits (COB) engine. Pure functions, Decimal arithmetic in INR, fully unit-tested.

Pipeline for one claim
    1. determine_order()      -> which plan is primary / secondary (NAIC-style rule chain, with rationale)
    2. adjudicate primary     -> allowed amount, visit limits, pre-auth, deductible, co-insurance, OOP max, sum insured
    3. adjudicate secondary   -> computes its *normal* benefit on its own accumulators, then applies the
                                 plan's COB clause (traditional / standard / non_duplication) against the
                                 remaining patient balance
    4. patient out-of-pocket  = billed - primary paid - secondary paid

Because deductibles and OOP maximums are shared across claims inside a plan (family floater), the ORDER in
which claims are processed changes the answer.  optimize_order() simulates every ordering.

ASSUMPTIONS (documented in README): allowed amount = billed x plan.allowed_ratio; deductible/OOP accumulators
are family-floater; a secondary plan credits the deductible and co-insurance it applied in its normal-benefit
calculation toward its own accumulators; the same pre-auth outcome applies to both plans.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

Q = Decimal("0.01")
ZERO = Decimal("0.00")
COB_METHODS = ("traditional", "standard", "non_duplication")


def money(x) -> Decimal:
    return Decimal(x).quantize(Q, rounding=ROUND_HALF_UP)


def inr(x: Decimal) -> str:
    """Indian digit grouping: 450000 -> '₹4,50,000'."""
    x = money(x)
    neg = x < 0
    whole, frac = f"{abs(x):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    if head:
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts) + "," + tail
    s = f"₹{whole}" + (f".{frac}" if frac != "00" else "")
    return "-" + s if neg else s


# --------------------------------------------------------------------------- data classes
@dataclass
class ClaimLine:
    cpt: str
    description: str
    billed: Decimal
    visit_no: int | None = None
    date: str | None = None


@dataclass
class Claim:
    id: str
    patient: str
    kind: str                       # 'surgery' | 'pt'
    dos: str                        # (first) date of service, ISO
    lines: list[ClaimLine]

    @property
    def billed(self) -> Decimal:
        return money(sum((l.billed for l in self.lines), ZERO))


@dataclass
class PlanState:
    key: str
    rules: dict
    deductible_remaining: Decimal
    oop_remaining: Decimal
    si_remaining: Decimal
    pt_visits_used: dict

    @classmethod
    def from_api(cls, key: str, rules: dict, acc: dict) -> "PlanState":
        return cls(key, rules,
                   max(ZERO, rules["family_deductible"] - acc["deductible_met"]),
                   max(ZERO, rules["family_oop_max"] - acc["oop_met"]),
                   max(ZERO, rules["sum_insured"] - acc["sum_insured_used"]),
                   dict(acc["pt_visits_used"]))

    def clone(self) -> "PlanState":
        return PlanState(self.key, self.rules, self.deductible_remaining, self.oop_remaining,
                         self.si_remaining, dict(self.pt_visits_used))


@dataclass
class NormalCalc:
    """What a plan would pay for a claim in isolation, on its current accumulators."""
    plan: str
    billed: Decimal
    allowed: Decimal
    denied: Decimal = ZERO
    denial_reasons: list[str] = field(default_factory=list)
    covered: Decimal = ZERO
    deductible_applied: Decimal = ZERO
    coinsurance_patient: Decimal = ZERO
    oop_cap_relief: Decimal = ZERO
    patient_share: Decimal = ZERO
    benefit_before_si: Decimal = ZERO
    si_excess: Decimal = ZERO
    benefit: Decimal = ZERO
    visits_counted: int = 0


@dataclass
class Leg:
    """Outcome of one plan adjudicating one claim."""
    plan: str
    role: str                       # 'primary' | 'secondary'
    calc: NormalCalc
    paid: Decimal
    cob_method: str | None = None
    cob_explanation: str = ""
    patient_balance_in: Decimal = ZERO     # balance the plan faced (secondary only)
    patient_balance_out: Decimal = ZERO


@dataclass
class ClaimResult:
    claim: Claim
    primary: Leg
    secondary: Leg
    patient_oop: Decimal
    breakdown: dict


@dataclass
class Simulation:
    order: list[str]
    claims: list[ClaimResult]
    total_oop: Decimal
    total_billed: Decimal
    final_states: dict


# --------------------------------------------------------------------------- step 1: who is primary?
def determine_order(patient: str, eligibility: dict[str, dict]) -> dict:
    """NAIC-style COB rule chain for ONE patient. `eligibility` = {plan_key: eligibility-API record}.

    Rule 1  The plan that covers the patient as policyholder/employee is primary over a plan that covers
            the patient as a dependent.
    Rule 2  (children of two parents) Birthday rule - NOT applicable to spouses; evaluated for completeness.
    Rule 3  Longer-standing coverage is primary.
    """
    keys = list(eligibility)
    assert len(keys) == 2, "COB engine handles exactly two plans"
    a, b = keys
    trace = []

    holders = [k for k in keys if eligibility[k]["is_policyholder"]]
    r1 = {"rule": "1. Own-employer plan (policyholder) is primary over dependent coverage",
          "applicable": len(holders) == 1,
          "detail": {k: ("policyholder" if eligibility[k]["is_policyholder"] else f"dependent ({eligibility[k]['relationship']})")
                     for k in keys}}
    trace.append(r1)
    if len(holders) == 1:
        p = holders[0]
        s = b if p == a else a
        return {"patient": patient, "primary": p, "secondary": s, "rule_applied": r1["rule"], "trace": trace,
                "rationale": f"{patient} is the policyholder on Plan {p} and only a dependent on Plan {s}, so Plan {p} pays first."}

    is_child = all(eligibility[k]["relationship"] == "child" for k in keys)
    dobs = {k: eligibility[k].get("policyholder_dob") for k in keys}
    if is_child and all(dobs.values()):
        md = {k: tuple(int(x) for x in dobs[k].split("-")[1:3]) for k in keys}       # (month, day) - the year is ignored
        r2 = {"rule": "2. Birthday rule (dependent children of both parents)", "applicable": True,
              "detail": {k: f"policyholder birthday {md[k][1]:02d}/{md[k][0]:02d}" for k in keys}}
        trace.append(r2)
        if md[a] != md[b]:
            p = min(keys, key=lambda k: md[k])
            s = b if p == a else a
            return {"patient": patient, "primary": p, "secondary": s, "rule_applied": r2["rule"], "trace": trace,
                    "rationale": f"{patient} is a dependent child on both plans; the policyholder whose birthday falls earlier in the calendar year "
                                 f"(Plan {p}) is primary (birthday rule)."}
        r2["detail"]["result"] = "same birthday - falls through to rule 3"
    else:
        trace.append({"rule": "2. Birthday rule (dependent children of both parents)", "applicable": False,
                      "detail": "not applicable - patient is a spouse/adult" if not is_child else "needs both policyholders' dates of birth"})

    starts = {k: eligibility[k]["coverage_start"] for k in keys}
    p = min(keys, key=lambda k: starts[k])
    s = b if p == a else a
    trace.append({"rule": "3. Longer-standing coverage is primary", "applicable": True, "detail": starts})
    return {"patient": patient, "primary": p, "secondary": s, "rule_applied": trace[-1]["rule"], "trace": trace,
            "rationale": f"Rules 1-2 did not decide; Plan {p} has covered {patient} longer."}


# --------------------------------------------------------------------------- step 2/3: adjudication
def _normal_calc(state: PlanState, claim: Claim, auth_required: set, auth_obtained: bool,
                 allowed_fn=None) -> NormalCalc:
    rules = state.rules
    ratio = rules["allowed_ratio"]
    allowed_of = allowed_fn or (lambda l: money(l.billed * ratio))
    calc = NormalCalc(plan=state.key, billed=claim.billed, allowed=ZERO)
    covered = ZERO
    used = state.pt_visits_used.get(claim.patient, 0)
    visits_ok: set[int] = set()
    for line in claim.lines:
        allowed = allowed_of(line)
        calc.allowed += allowed
        if claim.kind == "surgery":
            if 0 in auth_required and not auth_obtained:
                calc.denied += allowed
                if "pre-authorization not obtained" not in calc.denial_reasons:
                    calc.denial_reasons.append("pre-authorization not obtained")
                continue
            covered += allowed
        else:
            n = used + line.visit_no
            if n > rules["pt_visit_limit"]:
                calc.denied += allowed
                reason = f"visit #{n} exceeds annual PT limit of {rules['pt_visit_limit']}"
                if reason not in calc.denial_reasons:
                    calc.denial_reasons.append(reason)
                continue
            if n in auth_required and not auth_obtained:
                calc.denied += allowed
                reason = f"visit #{n} needs (retro-)authorization that was not obtained"
                if reason not in calc.denial_reasons:
                    calc.denial_reasons.append(reason)
                continue
            covered += allowed
            visits_ok.add(line.visit_no)
    calc.allowed, calc.denied, calc.covered = money(calc.allowed), money(calc.denied), money(covered)
    calc.visits_counted = len(visits_ok)

    calc.deductible_applied = money(min(state.deductible_remaining, calc.covered))
    after_ded = calc.covered - calc.deductible_applied
    calc.coinsurance_patient = money(after_ded * (Decimal(1) - rules["insurer_coinsurance"]))
    share = calc.deductible_applied + calc.coinsurance_patient
    calc.oop_cap_relief = money(max(ZERO, share - state.oop_remaining))
    calc.patient_share = money(share - calc.oop_cap_relief)
    calc.benefit_before_si = money(calc.covered - calc.patient_share)
    calc.benefit = money(min(calc.benefit_before_si, state.si_remaining))
    calc.si_excess = money(calc.benefit_before_si - calc.benefit)
    return calc


def _commit(state: PlanState, claim: Claim, calc: NormalCalc, paid: Decimal) -> None:
    state.deductible_remaining = max(ZERO, state.deductible_remaining - calc.deductible_applied)
    state.oop_remaining = max(ZERO, state.oop_remaining - calc.patient_share)
    state.si_remaining = max(ZERO, state.si_remaining - paid)
    if claim.kind == "pt":
        state.pt_visits_used[claim.patient] = state.pt_visits_used.get(claim.patient, 0) + calc.visits_counted


def adjudicate_primary(state: PlanState, claim: Claim, auth_required: set, auth_obtained: bool) -> Leg:
    calc = _normal_calc(state, claim, auth_required, auth_obtained)
    leg = Leg(plan=state.key, role="primary", calc=calc, paid=calc.benefit)
    leg.patient_balance_out = money(claim.billed - calc.benefit)
    _commit(state, claim, calc, calc.benefit)
    return leg


def adjudicate_secondary(state: PlanState, claim: Claim, primary: Leg, method: str,
                         auth_required: set, auth_obtained: bool) -> Leg:
    assert method in COB_METHODS, method
    calc = _normal_calc(state, claim, auth_required, auth_obtained)
    balance = primary.patient_balance_out
    eligible_balance = money(max(ZERO, balance - calc.denied))   # secondary never pays what *it* excludes
    if method == "traditional":
        raw, expl = eligible_balance, "pays the entire remaining balance (up to sum insured)"
    elif method == "standard":
        raw = min(calc.benefit, eligible_balance)
        expl = f"pays lesser of its normal benefit ({inr(calc.benefit)}) and remaining balance ({inr(eligible_balance)})"
    else:
        raw = min(max(ZERO, calc.benefit - primary.paid), eligible_balance)
        expl = (f"normal benefit {inr(calc.benefit)} minus primary payment {inr(primary.paid)} "
                f"= {inr(max(ZERO, calc.benefit - primary.paid))}, capped at remaining balance {inr(eligible_balance)}")
    paid = money(min(raw, state.si_remaining))
    leg = Leg(plan=state.key, role="secondary", calc=calc, paid=paid, cob_method=method, cob_explanation=expl,
              patient_balance_in=balance, patient_balance_out=money(balance - paid))
    _commit(state, claim, calc, paid)
    return leg


# --------------------------------------------------------------------------- step 4: simulate / optimise
def simulate(claims: list[Claim], order: list[str], states: dict[str, PlanState], roles: dict[str, dict],
             auth_required: dict, auth_obtained: dict[str, bool] | None = None,
             cob_override: dict[str, str] | None = None) -> Simulation:
    """Process `claims` in `order` (list of claim ids) on cloned accumulators."""
    st = {k: v.clone() for k, v in states.items()}
    by_id = {c.id: c for c in claims}
    auth_obtained = auth_obtained or {}
    results = []
    for cid in order:
        c = by_id[cid]
        p, s = roles[cid]["primary"], roles[cid]["secondary"]
        ok = auth_obtained.get(cid, True)
        leg1 = adjudicate_primary(st[p], c, auth_required.get((p, cid), set()), ok)
        method = (cob_override or {}).get(s, st[s].rules["cob_method"])
        leg2 = adjudicate_secondary(st[s], c, leg1, method, auth_required.get((s, cid), set()), ok)
        oop = money(c.billed - leg1.paid - leg2.paid)
        results.append(ClaimResult(c, leg1, leg2, oop, {
            "billed": c.billed, "primary_paid": leg1.paid, "secondary_paid": leg2.paid, "patient_oop": oop,
            "patient_owes_primary_ded_and_coins": money(leg1.calc.deductible_applied + leg1.calc.coinsurance_patient),
        }))
    total_oop = money(sum((r.patient_oop for r in results), ZERO))
    return Simulation(list(order), results, total_oop, money(sum((c.billed for c in claims), ZERO)), st)


def optimize_order(claims: list[Claim], states, roles, auth_required, auth_obtained=None, cob_override=None):
    """Try every processing order; return (best, all_sims). Ties are broken chronologically (earliest DOS first)."""
    sims = [simulate(claims, list(p), states, roles, auth_required, auth_obtained, cob_override)
            for p in itertools.permutations([c.id for c in claims])]
    dos = {c.id: c.dos for c in claims}
    sims.sort(key=lambda s: (s.total_oop, [dos[i] for i in s.order]))
    return sims[0], sims
