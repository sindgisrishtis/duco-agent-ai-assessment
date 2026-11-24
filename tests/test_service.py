import copy
import tempfile
import unittest
from decimal import Decimal as D

from duco import service as svc


class TestSession(unittest.TestCase):
    def new(self, **kw):
        s = svc.AnalysisSession(svc.sample_files(), workdir=tempfile.mkdtemp(), **kw)
        s.start()
        return s

    def test_pauses_at_review_then_completes(self):
        s = self.new()
        self.assertEqual(s.stage, "review")
        self.assertTrue(s.state.awaiting_review)
        self.assertNotIn("claims", s.facts)                      # nothing downstream computed before approval
        self.assertEqual(s.submit_review(s.review_payload()), "complete")   # approve unchanged
        self.assertEqual(s.headline()["oop"], D("66500.00"))
        self.assertTrue(any(t["kind"] == "human" and "without changes" in t["msg"] for t in s.state.trace))
        self.assertEqual(s.state.phase, "DONE")

    def test_human_edit_triggers_replan_and_recompute(self):
        s = self.new()
        pl = s.review_payload()
        pl["estimate"]["lines"][0]["amount"] = 300000.0           # surgeon says 3,00,000 instead of 3,50,000
        s.submit_review(pl)
        self.assertEqual(s.headline()["billed"], D("430000.00"))
        self.assertLess(s.headline()["oop"], D("66500.00"))
        plans = [t["msg"] for t in s.state.trace if t["kind"] == "plan"]
        self.assertTrue(any("human edits" in m for m in plans))
        self.assertGreaterEqual(s.state.plan.version, 3)

    def test_cpt_override_is_honoured(self):
        s = self.new()
        pl = s.review_payload()
        pl["invoice"]["lines"][0]["cpt_override"] = "97161"
        s.submit_review(pl)
        row = next(r for r in s.coding_rows()["cpt"] if r["Source"] == "Physical Therapy Evaluation")
        self.assertEqual(row["Confidence"], 1.0)

    def test_laterality_error_is_flagged_not_hidden(self):
        s = self.new()
        pl = s.review_payload()
        pl["mri"]["laterality"] = "left"
        s.submit_review(pl)
        self.assertTrue(any("laterality" in w for w in s.warnings()))

    def test_assumptions_change_results(self):
        flat = svc.editable_assumptions(svc.default_config())
        flat["A"]["cob_method"] = "traditional"
        flat["B"]["cob_method"] = "traditional"
        s = self.new(config=svc.apply_assumptions(svc.default_config(), flat))
        s.submit_review(s.review_payload())
        self.assertEqual(s.headline()["oop"], D("0.00"))

    def test_persistent_api_outage_uses_degraded_mode_and_warns(self):
        s = self.new(inject_faults=True, fault_failures=99)
        s.submit_review(None)
        self.assertEqual(s.stage, "complete")
        self.assertEqual(sorted(s.state.flags["degraded_plan_data"]), ["A", "B"])
        self.assertTrue(any("unverified" in w for w in s.warnings()))
        self.assertTrue(any(t["kind"] == "replan" and "degraded mode" in t["msg"] for t in s.state.trace))

    def test_sample_files_carry_fallback_transcripts(self):
        for k in ("invoice", "estimate"):
            self.assertTrue(svc.Path(str(svc.sample_files()[k]) + ".ocr.txt").exists())

    def test_empty_extraction_gives_clear_error_not_crash(self):
        s = self.new()
        pl = s.review_payload()
        pl["invoice"]["lines"], pl["invoice"]["service_dates"] = [], []
        self.assertEqual(s.submit_review(pl), "error")
        self.assertIn("No usable bill data", s.error)

    def test_ui_tables(self):
        s = self.new()
        s.submit_review(None)
        self.assertEqual(len(s.cob_rows()), 2)
        self.assertEqual(s.cob_rows()[0]["primary"], "Insurer2 (Plan B)")
        self.assertTrue(s.claim_breakdown("SX")["rows"])
        self.assertEqual(len(s.letters()), 3)
        self.assertGreater(len(s.letters_zip()), 1000)
        self.assertTrue(all(r["letter"] for r in s.preauth_rows()))
        self.assertIn("Cost flow diagram", s.sankey_html())
        self.assertTrue(all(c["Passed"] for c in s.audit_rows()))
        kinds = {r["Kind"] for r in s.trace_rows()}
        self.assertTrue({"plan", "select", "transition", "state", "tool", "reflect", "human", "skill"} <= kinds)

    def test_disclaimer_mentions_mock_assumptions(self):
        self.assertIn("MOCK", svc.DISCLAIMER)
        self.assertIn("configurable", svc.DISCLAIMER)


if __name__ == "__main__":
    unittest.main()
