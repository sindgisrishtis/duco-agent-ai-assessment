import json
import tempfile
from turtle import st
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from PIL.Image import item

from duco import agent as agent_mod
from duco.agent import DuCOAgent
from duco.mock_data import generate_all
from duco.tools import extraction


class TestAgentEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / "data"
        generate_all(cls.data)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_agent(self, name="out"):
        out = Path(self.tmp.name) / name
        a = DuCOAgent(self.data, out, verbose=False)
        return a, a.run(), out

    def test_full_run_produces_all_deliverables_and_correct_totals(self):
        _, st, out = self.run_agent()
        self.assertIn("outputs", st.facts)
        best = st.facts["optimization"]["best"]
        self.assertEqual(best.total_oop, D("66500.00"))
        for f in ("cost_flow.png", "cost_flow.svg", "report.md", "financial_breakdown.json", "patient_briefing_script.txt",
                  "letter_1_preauth_primary_insurer_surgery.pdf", "letter_2_preauth_secondary_insurer_surgery.pdf",
                  "letter_3_retro_auth_pt_visits.pdf", "agent_trace.md"):
            self.assertTrue((out / f).exists() and (out / f).stat().st_size > 500, f)
        data = json.loads((out / "financial_breakdown.json").read_text())
        self.assertEqual(data["totals"]["out_of_pocket"], "66500.00")
        self.assertTrue(data["audit_ok"])

    def test_primary_secondary_roles(self):
        _, st, _ = self.run_agent()
        self.assertEqual(st.facts["roles"]["SX"]["primary"], "B")   # Aarav's own plan = Insurer2
        self.assertEqual(st.facts["roles"]["PT"]["primary"], "A")   # Priya's own plan = Insurer1

    def test_api_timeout_is_retried(self):
        _, st, _ = self.run_agent()
        kinds = [(t["kind"], t["msg"]) for t in st.trace]
        self.assertTrue(any(k == "error" and "504" in m for k, m in kinds))
        self.assertTrue(any(k == "replan" and "retrying" in m for k, m in kinds))

    def test_ocr_validation_failure_triggers_replan_with_new_strategy(self):
        orig = extraction.ocr_image

        def flaky(path, idx=0):
            r = orig(path, idx)
            if "invoice" in str(path) and idx == 0:
                r.text = r.text.replace("27,000.00", "21,000.00")     # corrupt the amount on the first attempt only
            return r

        with mock.patch.object(extraction, "ocr_image", flaky):
            _, st, _ = self.run_agent("replan")
        self.assertEqual(st.strategy["invoice"], 1)
        self.assertEqual(
            [attempt["idx"] for attempt in st.attempts["invoice"]],
            [0, 1]
        )
        self.assertEqual(len(st.facts["invoice"]["service_dates"]), 12)
        self.assertTrue(any(t["kind"] == "replan" and "re-running OCR" in t["msg"] for t in st.trace))
        self.assertEqual(st.facts["invoice"]["total"], D("30000.00"))
        self.assertEqual(st.facts["optimization"]["best"].total_oop, D("66500.00"))

    def test_dynamic_ocr_strategy_selected_from_image_quality(self):
        from PIL import Image
        d = Path(self.tmp.name) / "small"
        d.mkdir(exist_ok=True)
        for f in self.data.iterdir():
            (d / f.name).write_bytes(f.read_bytes())
        im = Image.open(d / "priya_pt_invoice.png")
        im.resize((int(im.width * 0.65), int(im.height * 0.65))).save(d / "priya_pt_invoice.png")      # low-resolution scan
        a = DuCOAgent(d, Path(self.tmp.name) / "o_small", verbose=False)
        st = a.run()
        sel = [t for t in st.trace if t["kind"] == "select" and t["skill"] == "extract_invoice" and t["msg"].startswith("OCR strategy")]
        self.assertTrue(sel and "low resolution" in sel[0]["msg"])
        self.assertIn("docs_validated", st.facts)

    def test_trace_has_plan_transitions_and_state_diffs(self):
        _, st, out = self.run_agent("trace")
        kinds = {t["kind"] for t in st.trace}
        self.assertTrue({"plan", "select", "transition", "state", "reflect", "tool", "decision"} <= kinds)
        self.assertEqual(st.phase, "DONE")
        phases = [t["to"] for t in st.transitions]
        self.assertEqual(phases[0], "PLANNING")
        self.assertIn("OPTIMIZATION", phases)
        self.assertTrue(any("shared state: +['invoice_raw']" in t["msg"] for t in st.trace))
        self.assertEqual(st.plan.version, 2)                       # v1 initial, v2 refined after reading the request
        self.assertIn("## Plan history", (out / "agent_trace.md").read_text())

    def test_letters_skipped_when_not_requested(self):
        q = self.data / "user_query.txt"
        orig = q.read_text()
        try:
            q.write_text("Which plan pays first and how much will we pay out of our own pocket?")
            _, st, out = self.run_agent("noletters")
        finally:
            q.write_text(orig)
        self.assertFalse((out / "letter_1_preauth_primary_insurer_surgery.pdf").exists())
        self.assertTrue(any("letters skipped" in t["msg"] for t in st.trace))

    def test_unreadable_scans_fall_back_to_simulated_transcript_and_say_so(self):
        from PIL import Image
        d = Path(self.tmp.name) / "blank"
        d.mkdir(exist_ok=True)
        for f in self.data.iterdir():
            (d / f.name).write_bytes(f.read_bytes())
        for name in ("priya_pt_invoice.png", "surgeon_estimate.jpg"):
            Image.new("RGB", (1300, 1500), "white").save(d / name)            # OCR can read nothing from these
        a = DuCOAgent(d, Path(self.tmp.name) / "o_blank", verbose=False)
        st = a.run()
        self.assertIn("outputs", st.facts)
        self.assertEqual(st.facts["optimization"]["best"].total_oop, D("66500.00"))
        self.assertTrue(any("SIMULATED transcript" in t["msg"] for t in st.trace))
        self.assertTrue(any("SIMULATED" in i["message"] for i in st.facts["review_items"]))

    def test_audit_failure_triggers_fallback_replan(self):
        real = agent_mod.audit
        calls = {"n": 0}

        def failing_once(*a, **k):
            calls["n"] += 1
            checks = real(*a, **k)
            if calls["n"] == 1:
                checks.append({"check": "injected failure", "ok": False, "detail": "test"})
            return checks

        with mock.patch.object(agent_mod, "audit", failing_once):
            _, st, _ = self.run_agent("audit")
        self.assertTrue(st.flags.get("fallback_chronological"))
        self.assertTrue(any(t["kind"] == "replan" and "chronological fallback" in t["msg"] for t in st.trace))
        #print("\nFACT KEYS:", list(st.facts.keys()))

        #print("\nATTEMPTS:")
        #for key, attempts in st.attempts.items():
        #    print(key, [(a.get("idx"), a.get("name"), a.get("issues")) for a in attempts])

       # print("\nTRACE:")
        #for item in st.trace:
            #print(item)

      #  print("\nSIDECARS:")
      #  for key in ("invoice", "estimate"):
       #     p = extraction.sidecar_path(a.paths[key])
       #     print(key, p, p.exists())
        self.assertIn("outputs", st.facts)


if __name__ == "__main__":
    unittest.main()
