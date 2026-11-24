import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from duco import validate
from duco.mock_data import generate_all
from duco.tools import coding, extraction


class TestExtraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.paths = generate_all(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_invoice_ocr(self):
        inv = extraction.parse_invoice(extraction.ocr_image(self.paths["invoice"], 1).text)
        self.assertEqual(inv["total"], D("30000.00"))
        self.assertEqual(len(inv["service_dates"]), 12)
        self.assertEqual(len(inv["lines"]), 2)
        self.assertEqual(inv["patient"], "Priya Sen")
        self.assertTrue(any("back" in n.lower() for n in inv["handwritten_notes"]))

    def test_estimate_ocr(self):
        est = extraction.parse_estimate(extraction.ocr_image(self.paths["estimate"]).text)
        self.assertEqual({l["cpt"] for l in est["lines"]}, {"29888", "29881"})
        self.assertEqual(est["total"], D(450000))
        self.assertEqual(est["laterality"], "right")

    def test_mri_pdf(self):
        text, method = extraction.read_pdf_text(self.paths["mri"])
        mri = extraction.parse_mri(text)
        self.assertEqual(method, "pdf_text_layer")
        self.assertEqual(mri["findings"]["acl"]["status"], "complete tear")
        self.assertEqual(mri["findings"]["meniscus"]["compartment"], "medial")

    def test_query_intents(self):
        q = extraction.parse_query(self.paths["query"].read_text())
        self.assertTrue(all(q["intents"].values()))

    def test_amount_parsing_indian_format(self):
        self.assertEqual(extraction.to_decimal("1,00,000"), D(100000))
        self.assertEqual(extraction.to_decimal("Rs. 4,50,000"), D(450000))


class TestValidation(unittest.TestCase):
    def inv(self, qty, amount="27000.00", total="30000.00"):
        return {"lines": [{"description": "Physical Therapy Evaluation", "qty_ocr": 1, "rate": D("3000"), "amount": D("3000")},
                          {"description": "Therapeutic Exercise Session", "qty_ocr": qty, "rate": D("2250"), "amount": D(amount)}],
                "total": D(total), "service_dates": ["x"] * 12, "patient": "Priya Sen"}

    def test_garbled_qty_is_repaired_and_flagged_for_retry(self):
        fixed, issues = validate.validate_invoice(self.inv(None))
        self.assertEqual(fixed["lines"][1]["qty"], 12)
        self.assertTrue(any(i["retry"] for i in issues))

    def test_total_mismatch_is_error(self):
        _, issues = validate.validate_invoice(self.inv(12, total="31000.00"))
        self.assertTrue(any(i["severity"] == "error" for i in issues))

    def test_cross_validation_detects_laterality_mismatch(self):
        est = {"lines": [{"cpt": "29888"}], "laterality": "left", "patient": "A"}
        mri = {"findings": {"acl": {"present": True}}, "laterality": "right", "patient": "A"}
        self.assertTrue(any("laterality" in i["msg"] for i in validate.cross_validate(est, mri)))


class TestCoding(unittest.TestCase):
    def test_invoice_descriptions_map_to_cpt(self):
        self.assertEqual(coding.map_description_to_cpt("Physical Therapy Evaluation")["cpt"], "97161")
        self.assertEqual(coding.map_description_to_cpt("Therapeutic Exercise Session")["cpt"], "97110")
        self.assertIsNone(coding.map_description_to_cpt("Parking charges")["cpt"])

    def test_icd_from_mri(self):
        dx = coding.icd10_from_mri({"laterality": "right", "findings": {"acl": {"present": True, "status": "complete tear"},
                                                                        "meniscus": {"present": True, "compartment": "medial", "location": "posterior horn"}}})
        self.assertEqual([d["icd10"] for d in dx], ["S83.511A", "S83.241A"])


if __name__ == "__main__":
    unittest.main()
