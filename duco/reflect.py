"""Reflection / audit layer: independent checks on the COB simulation.

The auditor does NOT reuse the adjudication code path for its arithmetic: it re-derives invariants
(money conservation, indemnity principle, accumulator caps) and re-computes the first processed claim's
primary leg in closed form.  If any check fails the orchestrator re-plans (see agent.py).
"""
from __future__ import annotations

from decimal import Decimal

from .cob import ZERO, Claim, PlanState, Simulation, money, simulate


def audit(sim: Simulation, claims: list[Claim], states0: dict[str, PlanState], roles: dict, auth_required: dict,
          auth_obtained: dict | None = None, cob_override: dict | None = None) -> list[dict]:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = ""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    for r in sim.claims:
        b = r.claim.billed
        add(f"[{r.claim.id}] conservation: primary + secondary + patient = billed",
            money(r.primary.paid + r.secondary.paid + r.patient_oop) == b,
            f"{r.primary.paid} + {r.secondary.paid} + {r.patient_oop} vs {b}")
        add(f"[{r.claim.id}] no negative payments", r.primary.paid >= 0 and r.secondary.paid >= 0 and r.patient_oop >= 0)
        add(f"[{r.claim.id}] indemnity: insurers never pay more than billed", r.primary.paid + r.secondary.paid <= b)
        add(f"[{r.claim.id}] secondary pays no more than the balance it faced", r.secondary.paid <= r.secondary.patient_balance_in,
            f"paid {r.secondary.paid} vs balance {r.secondary.patient_balance_in}")
        add(f"[{r.claim.id}] primary plan role matches COB determination", r.primary.plan == roles[r.claim.id]["primary"])

    for key, st0 in states0.items():
        ded_used = sum((r.primary.calc.deductible_applied for r in sim.claims if r.primary.plan == key), ZERO) + \
                   sum((r.secondary.calc.deductible_applied for r in sim.claims if r.secondary.plan == key), ZERO)
        add(f"[Plan {key}] deductible applied <= remaining deductible", ded_used <= st0.deductible_remaining,
            f"{ded_used} vs {st0.deductible_remaining}")
        share = sum((r.primary.calc.patient_share for r in sim.claims if r.primary.plan == key), ZERO) + \
                sum((r.secondary.calc.patient_share for r in sim.claims if r.secondary.plan == key), ZERO)
        add(f"[Plan {key}] out-of-pocket maximum respected", share <= st0.oop_remaining, f"{share} vs {st0.oop_remaining}")
        paid = sum((r.primary.paid for r in sim.claims if r.primary.plan == key), ZERO) + \
               sum((r.secondary.paid for r in sim.claims if r.secondary.plan == key), ZERO)
        add(f"[Plan {key}] sum insured not exceeded", paid <= st0.si_remaining, f"{paid} vs {st0.si_remaining}")

    # independent closed-form re-computation of the FIRST processed claim's primary leg (accumulators untouched yet)
    first = sim.claims[0]
    p = states0[first.primary.plan]
    if not first.primary.calc.denied:
        allowed = money(first.claim.billed * p.rules["allowed_ratio"])
        ded = min(p.deductible_remaining, allowed)
        patient = ded + (allowed - ded) * (1 - p.rules["insurer_coinsurance"])
        patient = min(patient, p.oop_remaining)
        expected = money(min(allowed - patient, p.si_remaining))
        add(f"[{first.claim.id}] independent closed-form primary payment matches", expected == first.primary.paid,
            f"closed-form {expected} vs engine {first.primary.paid}")

    # determinism
    again = simulate(claims, sim.order, states0, roles, auth_required, auth_obtained, cob_override)
    add("simulation is deterministic", again.total_oop == sim.total_oop)
    return checks


def all_ok(checks: list[dict]) -> bool:
    return all(c["ok"] for c in checks)
