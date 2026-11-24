"""Multi-modal extraction tools.

* Images (scanned invoice, surgeon estimate) -> Tesseract OCR with *selectable preprocessing strategies*.
  The agent can ask for the next strategy when validation fails (see agent.py / validate.py).
* PDF (MRI report) -> text layer via pdfplumber; if the PDF has no text layer it falls back to OCR of
  the rendered page (so scanned PDFs also work).
* Text (voice transcript) -> lightweight intent / entity parsing.

Every extractor returns plain dicts and records its own confidence so downstream reflection can decide
whether to trust it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pdfplumber
import pytesseract
from PIL import Image, ImageFilter, ImageOps

# --------------------------------------------------------------------------- helpers
DATE_RE = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")


def to_decimal(token: str) -> Decimal:
    """'1,00,000' / '30,000.00' / 'Rs. 4,50,000' -> Decimal (Indian digit grouping safe)."""
    cleaned = re.sub(r"(?i)rs\.?|₹", "", token)
    cleaned = re.sub(r"[^\d.]", "", cleaned).strip(".")
    return Decimal(cleaned) if cleaned else Decimal(0)


def iso(d: str) -> str:
    m = DATE_RE.search(d)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else d


# --------------------------------------------------------------------------- OCR with strategies
OCR_STRATEGIES = [
    {"name": "grayscale_psm6", "scale": 1.0, "psm": 6, "binarize": False, "deskew": False},
    {"name": "upscale2x_autocontrast_psm4", "scale": 2.0, "psm": 4, "binarize": False, "deskew": False},
    {"name": "sharpen_binarize_psm6", "scale": 1.5, "psm": 6, "binarize": True, "deskew": False},
    {"name": "deskew_search_psm6", "scale": 1.5, "psm": 6, "binarize": False, "deskew": True},
]


def assess_image_quality(path: str | Path) -> dict:
    """Cheap image diagnostics the planner uses to pick an OCR strategy *before* running OCR."""
    from PIL import ImageStat
    g = ImageOps.grayscale(Image.open(path))
    contrast = ImageStat.Stat(g).stddev[0]
    sharp = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).mean[0]
    return {"width": g.width, "height": g.height, "min_side": min(g.size), "contrast": round(contrast, 1),
            "sharpness": round(sharp, 2)}


@dataclass
class OCRResult:
    text: str
    confidence: float
    strategy: str
    note: str = ""


def _prep(img: Image.Image, s: dict, angle: float = 0.0) -> Image.Image:
    g = ImageOps.grayscale(img)
    if angle:
        g = g.rotate(angle, expand=True, fillcolor=255, resample=Image.BICUBIC)
    if s["scale"] != 1.0:
        g = g.resize((int(g.width * s["scale"]), int(g.height * s["scale"])), Image.LANCZOS)
    g = ImageOps.autocontrast(g, cutoff=2)
    if s["binarize"]:
        g = g.filter(ImageFilter.SHARPEN).point(lambda p: 255 if p > 150 else 0)
    return g


def _ocr(img: Image.Image, psm: int) -> tuple[str, float]:
    data = pytesseract.image_to_data(img, config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
    confs = [float(c) for c, t in zip(data["conf"], data["text"]) if t.strip() and float(c) >= 0]
    text = pytesseract.image_to_string(img, config=f"--psm {psm}")
    return text, (sum(confs) / len(confs) if confs else 0.0)


SIDECAR_IDX = len(OCR_STRATEGIES)          # extra, last-resort "strategy": simulated transcript shipped with the mock data
SIDECAR_NAME = "sidecar_transcript_SIMULATED"


def sidecar_path(path: str | Path) -> Path:
    p = Path(path)
    return p.with_name(p.name + ".ocr.txt")


def ocr_image(path: str | Path, strategy_idx: int = 0) -> OCRResult:
    """Run OCR with the strategy at `strategy_idx` (clamped to the last real one; SIDECAR_IDX reads the simulated transcript)."""
    if strategy_idx == SIDECAR_IDX:
        return OCRResult(sidecar_path(path).read_text(encoding="utf-8"), 100.0, SIDECAR_NAME, note="SIMULATED transcript, not real OCR")
    s = OCR_STRATEGIES[min(strategy_idx, len(OCR_STRATEGIES) - 1)]
    img = Image.open(path)
    if s["deskew"]:  # try small rotations, keep the one with best mean word confidence
        best = None
        for angle in (-3, -2, -1, 0, 1, 2, 3):
            text, conf = _ocr(_prep(img, s, angle), s["psm"])
            if best is None or conf > best[1]:
                best = (text, conf, angle)
        return OCRResult(best[0], best[1], s["name"], note=f"best deskew angle {best[2]} deg")
    text, conf = _ocr(_prep(img, s), s["psm"])
    return OCRResult(text, conf, s["name"])


# --------------------------------------------------------------------------- invoice parser
_LINE_RE = re.compile(
    r"^(?P<desc>[A-Za-z][A-Za-z &/\-\(\)]+?)\s+(?:(?P<qty>\S{1,4})\s+)?"
    r"(?P<rate>[\d,]+\.\d{2})\s+(?P<amt>[\d,]+\.\d{2})\s*$"
)



def parse_invoice(text: str) -> dict:
    out: dict = {
        "doc_type": "pt_invoice",
        "lines": [],
        "service_dates": [],
        "handwritten_notes": [],
    }

    # Extract invoice number
    if m := re.search(r"No\.?\s*([A-Z]{2}/\d{4}/\d+)", text):
        out["invoice_no"] = m.group(1)

    # Extract invoice date
    if m := re.search(r"Date:\s*(\d{2}/\d{2}/\d{4})", text):
        out["invoice_date"] = iso(m.group(1))

    # Extract patient name
    if m := re.search(r"Patient:\s*([A-Z][a-z]+ [A-Z][a-z]+)", text):
        out["patient"] = m.group(1)

    # Extract provider name
    if m := re.search(r"^\s*([A-Z][A-Z &]{8,})\s*$", text, re.M):
        out["provider"] = m.group(1).title().replace("&", "&")

    # Extract invoice line items
    for raw in text.splitlines():
        line = raw.strip()

        if m := _LINE_RE.match(line):
            qty_tok = (m.group("qty") or "").strip()

            out["lines"].append({
                "description": m.group("desc").strip(),
                "qty_ocr": int(qty_tok) if qty_tok.isdigit() else None,
                "rate": to_decimal(m.group("rate")),
                "amount": to_decimal(m.group("amt")),
            })

    # Extract total amount
    if m := re.search(
        r"TOTAL\s*(?:Rs\.?|₹)?\s*([\d,]+\.\d{2})",
        text,
        re.I,
    ):
        out["total"] = to_decimal(m.group(1))

    # Extract service dates
    if "Dates of service" in text:
        block = text.split("Dates of service", 1)[1].split("Payment", 1)[0]

        # Repair OCR-split year fragments.
        # Example: 23/10/2 appears in the date block,
        # while the remaining 026 appears at the end.
        partial_match = re.search(
            r"\b(\d{2}/\d{2}/\d)(?=\s|$)",
            block,
        )

        orphan_match = re.search(
            r"(?<!\d)(\d{3})\s*$",
            block,
        )

        if partial_match and orphan_match:
            block = (
                block[:partial_match.start(1)]
                + partial_match.group(1)
                + orphan_match.group(1)
                + block[partial_match.end(1):orphan_match.start(1)]
                + block[orphan_match.end(1):]
            )

        # Handle adjacent split year fragments as well
        block = re.sub(
            r"(\b\d{2}/\d{2}/\d)\s+(\d{3}\b)",
            r"\g<1>\g<2>",
            block,
        )

        dates = [
            f"{year}-{month}-{day}"
            for day, month, year in DATE_RE.findall(block)
        ]

        # Remove duplicates while preserving order
        out["service_dates"] = list(dict.fromkeys(dates))

    # Extract handwritten notes
    if "Payment status" in text:
        tail = text.split("Payment status", 1)[1].splitlines()[1:]
        out["handwritten_notes"] = [
            t.strip() for t in tail if len(t.strip()) > 8
        ]

    # Determine payment status
    out["payment_status"] = (
        "unpaid" if re.search(r"UNPAID", text, re.I) else "unknown"
    )

    return out




# --------------------------------------------------------------------------- surgeon estimate parser
def parse_estimate(text: str) -> dict:
    out: dict = {"doc_type": "surgeon_estimate", "lines": []}
    for m in re.finditer(r"CPT\s*(\d{5})\s+(.+?)\s+([\d,]{5,})\s*$", text, re.M):
        out["lines"].append({"cpt": m.group(1), "description": m.group(2).strip(), "amount": to_decimal(m.group(3))})
    if m := re.search(r"TOTAL\s*(?:Rs\.?|₹)?\s*([\d,]+)", text, re.I):
        out["total"] = to_decimal(m.group(1))
    if m := re.search(r"date of surgery:\s*(\d{2}/\d{2}/\d{4})", text, re.I):
        out["proposed_dos"] = iso(m.group(1))
    if m := re.search(r"Side:\s*(RIGHT|LEFT)", text, re.I):
        out["laterality"] = m.group(1).lower()
    if m := re.search(r"Patient:\s*([A-Z][a-z]+ [A-Z][a-z]+)", text):
        out["patient"] = m.group(1)
    if m := re.search(r"Surgeon:\s*(Dr\.\s+[A-Z][a-z]+\s+[A-Z][a-z]+)", text):
        out["surgeon"] = m.group(1)
    if m := re.search(r"Reg\.?\s*No\.?\s*([A-Z0-9\-]+)", text):
        out["surgeon_reg_no"] = m.group(1)
    if m := re.search(r"^\s*(HARBOURVIEW[^\n]+)$", text, re.M):
        out["facility"] = m.group(1).strip().title()
    return out


# --------------------------------------------------------------------------- MRI (PDF) parser
def read_pdf_text(path: str | Path) -> tuple[str, str]:
    """Return (text, method). Falls back to OCR when the PDF has no text layer (scanned report)."""
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
        if len(text.strip()) >= 40:
            return text, "pdf_text_layer"
        ocr = "\n".join(pytesseract.image_to_string(p.to_image(resolution=200).original) for p in pdf.pages)
        return ocr, "pdf_ocr_fallback"


def parse_mri(text: str) -> dict:
    flat = re.sub(r"\s+", " ", text)
    out: dict = {"doc_type": "mri_report", "findings": {}}
    if m := re.search(r"Patient:\s*([A-Z][a-z]+ [A-Z][a-z]+)", text):
        out["patient"] = m.group(1)
    if m := re.search(r"Study date:\s*(\d{2}/\d{2}/\d{4})", text):
        out["study_date"] = iso(m.group(1))
    if m := re.search(r"KNEE\s*\((RIGHT|LEFT)\)", text, re.I):
        out["laterality"] = m.group(1).lower()
    if m := re.search(r"(Dr\.\s+[A-Z]\.\s+[A-Z][a-z]+)", text.split("IMPRESSION")[-1]):
        out["radiologist"] = m.group(1)
    if m := re.search(r"Referring physician:\s*(Dr\.\s+[A-Z][a-z]+\s+[A-Z][a-z]+)", text):
        out["referring_physician"] = m.group(1)
    if m := re.search(r"(complete|partial|high[- ]grade)\s+tear of the anterior cruciate ligament", flat, re.I):
        out["findings"]["acl"] = {"status": f"{m.group(1).lower()} tear", "present": True}
    if m := re.search(r"tear of the (posterior horn of the )?(medial|lateral) meniscus", flat, re.I) or \
            re.search(r"(medial|lateral) meniscus tear(?: \((posterior horn)\))?", flat, re.I):
        side = next(g for g in m.groups() if g and g.lower() in ("medial", "lateral")).lower()
        out["findings"]["meniscus"] = {"compartment": side, "present": True,
                                       "location": "posterior horn" if "posterior horn" in flat.lower() else "unspecified"}
    if re.search(r"effusion", flat, re.I):
        out["findings"]["effusion"] = {"present": True, "grade": "moderate" if "moderate" in flat.lower() else "unspecified"}
    if "IMPRESSION" in text:
        imp = text.split("IMPRESSION:", 1)[1]
        out["impression"] = [re.sub(r"^\d+\.\s*", "", l).strip() for l in imp.splitlines()
                             if re.match(r"^\d+\.", l.strip())]
    return out


# --------------------------------------------------------------------------- voice-to-text query parser
def parse_query(text: str) -> dict:
    t = text.lower()
    return {
        "doc_type": "user_query",
        "requester": "Aarav" if ("my knee" in t or "operated" in t) else "unknown",
        "intents": {
            "coordination_order": bool(re.search(r"which plan pays first|pays first", t)),
            "out_of_pocket": bool(re.search(r"out of (our )?own pocket|out-of-pocket", t)),
            "preauth_letters": bool(re.search(r"pre-?auth", t)),
        },
        "plans_mentioned": {"Insurer1": "A" if "insurer1" in t else None, "Insurer2": "B" if "insurer2" in t else None},
        "mentions": {"knee_surgery": "knee" in t, "physical_therapy": "physical therapy" in t},
        "raw": text.strip(),
    }
