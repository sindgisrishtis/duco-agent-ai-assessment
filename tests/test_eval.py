import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

import duco.cob as cob
from eval import oracle, run_eval
from eval.cases import CASES, ORDER_CASES


class TestOracleAgainstHandCalculations(unittest.TestCase):
    """The oracle itself is checked against numbers worked out by hand (see eval/cases.py notes)."""

    def flat(self, case):
        return run_eval.flat_for(case)

    def test_baseline_hand_value(self):
        c = CASES[0]
        e = oracle.expected(12, 2250, 3000, [350000, 100000], self.flat(c))
        self.assertEqual(e["best"]["order"], ["PT", "SX"])
        self.assertEqual(run_eval.dec(e["best"]["total_oop"]), D("66500"))

    def test_8_visits_surgery_first_is_cheaper_than_chronological(self):
        c = next(x for x in CASES if x.id == "pt_8_visits")
        e = oracle.expected(8, 2250, 3000, [350000, 100000], self.flat(c))
        totals = {tuple(r["order"]): run_eval.dec(r["total_oop"]) for r in e["all"]}
        self.assertEqual(totals[("SX", "PT")], D("67500"))
        self.assertEqual(totals[("PT", "SX")], D("69600"))
        self.assertEqual(e["best"]["order"], ["SX", "PT"])

    def test_traditional_cob_hand_value_zero(self):
        c = next(x for x in CASES if x.id == "cob_traditional")
        e = oracle.expected(12, 2250, 3000, [350000, 100000], self.flat(c))
        self.assertEqual(run_eval.dec(e["best"]["total_oop"]), D("0"))


class TestOrderCases(unittest.TestCase):
    def test_all_order_of_benefit_cases_pass(self):
        for cid, title, elig, want, rule in ORDER_CASES:
            with self.subTest(cid):
                self.assertTrue(run_eval.run_order_case(cid, title, elig, want, rule)["passed"])


class TestEndToEndEval(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())

    def test_baseline_and_outage_cases_pass_with_real_ocr_only(self):
        for cid in ("baseline", "insurer_api_outage"):
            with self.subTest(cid):
                r = run_eval.run_case(next(c for c in CASES if c.id == cid), self.work)
                self.assertTrue(r["passed"], r["checks"])
                self.assertFalse(r["used_fallback_transcript"])

    def test_evaluation_detects_a_broken_engine(self):
        """Mutation test: if the engine overpays by Rs 1,000 per leg, the evaluation must fail the case."""
        orig = cob._normal_calc

        def mutant(*a, **k):
            calc = orig(*a, **k)
            calc.benefit += D(1000)
            return calc

        with mock.patch.object(cob, "_normal_calc", mutant):
            r = run_eval.run_case(CASES[0], self.work)
        self.assertFalse(r["passed"])
        self.assertTrue(any(not i["ok"] for i in r["checks"]["math"]))


if __name__ == "__main__":
    unittest.main()
