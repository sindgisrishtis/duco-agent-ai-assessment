import random
import unittest
from decimal import Decimal as D

from duco.cob import (Claim, ClaimLine, PlanState, adjudicate_primary, determine_order, inr, money, optimize_order,
                      simulate)
from duco.reflect import all_ok, audit
from duco.tools.insurer_api import MockInsurerAPI


def mk_states():
    out = {}
    for k in "AB":
        api = MockInsurerAPI(k)
        out[k] = PlanState.from_api(k, api.get_benefit_rules(), api.get_accumulators())
    return out


def mk_claims():
    dates = ["2026-10-06", "2026-10-09", "2026-10-13", "2026-10-16", "2026-10-20", "2026-10-23",
             "2026-10-27", "2026-10-30", "2026-11-03", "2026-11-06", "2026-11-10", "2026-11-13"]
    lines = []
    for i, d in enumerate(dates, 1):
        if i == 1:
            lines.append(ClaimLine("97161", "eval", D(3000), 1, d))
        lines.append(ClaimLine("97110", "ex", D(2250), i, d))
    pt = Claim("PT", "Priya", "pt", dates[0], lines)
    sx = Claim("SX", "Aarav", "surgery", "2026-12-15", [ClaimLine("29888", "acl", D(350000)), ClaimLine("29881", "men", D(100000))])
    return pt, sx


ROLES = {"PT": {"primary": "A", "secondary": "B"}, "SX": {"primary": "B", "secondary": "A"}}
AUTH = {("A", "PT"): {11, 12}, ("B", "SX"): {0}, ("A", "SX"): {0}}


class TestFormatting(unittest.TestCase):
    def test_indian_grouping(self):
        self.assertEqual(inr(D(450000)), "₹4,50,000")
        self.assertEqual(inr(D(30000)), "₹30,000")
        self.assertEqual(inr(D("12345.5")), "₹12,345.50")
        self.assertEqual(inr(D(1234567)), "₹12,34,567")
        self.assertEqual(inr(D(0)), "₹0")


class TestOrderOfBenefits(unittest.TestCase):
    def e(self, holder, rel="spouse", start="2020-04-01"):
        return {"is_policyholder": holder, "relationship": "self" if holder else rel, "coverage_start": start}

    def test_own_plan_is_primary(self):
        d = determine_order("Aarav", {"A": self.e(False), "B": self.e(True)})
        self.assertEqual((d["primary"], d["secondary"]), ("B", "A"))
        d = determine_order("Priya", {"A": self.e(True), "B": self.e(False)})
        self.assertEqual((d["primary"], d["secondary"]), ("A", "B"))

    def test_longer_coverage_fallback(self):
        d = determine_order("X", {"A": self.e(True, start="2022-01-01"), "B": self.e(True, start="2019-01-01")})
        self.assertEqual(d["primary"], "B")


class TestAdjudication(unittest.TestCase):
    def setUp(self):
        self.states = mk_states()
        self.pt, self.sx = mk_claims()

    def test_surgery_alone_hand_calculation(self):
        # Plan B: deductible 25,000; 20% co-ins on 4,25,000 = 85,000; patient share 1,10,000 > OOP max 1,00,000 -> plan pays 3,50,000
        s = simulate([self.sx], ["SX"], self.states, ROLES, AUTH)
        r = s.claims[0]
        self.assertEqual(r.primary.paid, D("350000.00"))
        self.assertEqual(r.primary.calc.oop_cap_relief, D("10000.00"))
        self.assertEqual(r.primary.patient_balance_out, D("100000.00"))
        # Plan A (non-duplication): normal = (4,50,000 - 25,000) * 90% = 3,82,500; minus 3,50,000 = 32,500
        self.assertEqual(r.secondary.calc.benefit, D("382500.00"))
        self.assertEqual(r.secondary.paid, D("32500.00"))
        self.assertEqual(r.patient_oop, D("67500.00"))

    def test_cob_methods_on_surgery(self):
        for method, expected_oop in (("traditional", "0.00"), ("standard", "0.00"), ("non_duplication", "67500.00")):
            s = simulate([self.sx], ["SX"], self.states, ROLES, AUTH, cob_override={"A": method})
            self.assertEqual(s.total_oop, D(expected_oop), method)

    def test_pt_alone(self):
        # Plan A: deductible left 25,000 (30,000 - 5,000 met); 10% co-ins on 5,000 = 500 -> pays 4,500
        s = simulate([self.pt], ["PT"], self.states, ROLES, AUTH)
        r = s.claims[0]
        self.assertEqual(r.primary.paid, D("4500.00"))
        # Plan B standard: normal = (30,000-25,000)*80% = 4,000 -> pays 4,000
        self.assertEqual(r.secondary.paid, D("4000.00"))
        self.assertEqual(r.patient_oop, D("21500.00"))

    def test_claim_order_changes_result_and_optimizer_picks_best(self):
        best, sims = optimize_order([self.pt, self.sx], self.states, ROLES, AUTH)
        totals = {tuple(s.order): s.total_oop for s in sims}
        self.assertEqual(totals[("PT", "SX")], D("66500.00"))
        self.assertEqual(totals[("SX", "PT")], D("67500.00"))
        self.assertEqual(best.order, ["PT", "SX"])

    def test_missing_surgery_preauth_denies_claim(self):
        s = simulate([self.pt, self.sx], ["PT", "SX"], self.states, ROLES, AUTH, {"SX": False})
        sx = next(r for r in s.claims if r.claim.id == "SX")
        self.assertEqual(sx.primary.paid, 0)
        self.assertEqual(sx.patient_oop, D("450000.00"))

    def test_pt_retro_auth_denied_only_for_flagged_visits(self):
        s = simulate([self.pt], ["PT"], self.states, ROLES, AUTH, {"PT": False})
        leg = s.claims[0].primary
        self.assertEqual(leg.calc.denied, D("4500.00"))   # visits 11 & 12 = 2 x 2,250

    def test_pt_visit_limit(self):
        self.states["A"].pt_visits_used["Priya"] = 15      # limit 20 -> visits 6..12 exceed
        s = simulate([self.pt], ["PT"], self.states, ROLES, {})
        self.assertIn("annual PT limit", " ".join(s.claims[0].primary.calc.denial_reasons))
        self.assertGreater(s.claims[0].primary.calc.denied, 0)

    def test_sum_insured_cap(self):
        self.states["B"].si_remaining = D(100000)
        s = simulate([self.sx], ["SX"], self.states, ROLES, AUTH)
        self.assertEqual(s.claims[0].primary.paid, D("100000.00"))

    def test_audit_passes_on_base_case_and_catches_corruption(self):
        best, _ = optimize_order([self.pt, self.sx], self.states, ROLES, AUTH)
        self.assertTrue(all_ok(audit(best, [self.pt, self.sx], self.states, ROLES, AUTH)))
        best.claims[0].primary.paid += D(1)               # tamper
        self.assertFalse(all_ok(audit(best, [self.pt, self.sx], self.states, ROLES, AUTH)))

    def test_random_invariants(self):
        rnd = random.Random(42)
        pt, sx = mk_claims()
        for _ in range(200):
            states = mk_states()
            for st in states.values():
                st.deductible_remaining = money(rnd.randint(0, 60000))
                st.oop_remaining = money(rnd.randint(0, 200000))
                st.si_remaining = money(rnd.randint(0, 1200000))
            for method in ("traditional", "standard", "non_duplication"):
                for order in (["PT", "SX"], ["SX", "PT"]):
                    s = simulate([pt, sx], order, states, ROLES, AUTH, cob_override={"A": method, "B": method})
                    for r in s.claims:
                        self.assertEqual(r.primary.paid + r.secondary.paid + r.patient_oop, r.claim.billed)
                        self.assertGreaterEqual(r.patient_oop, 0)
                        self.assertLessEqual(r.secondary.paid, r.secondary.patient_balance_in)


if __name__ == "__main__":
    unittest.main()
