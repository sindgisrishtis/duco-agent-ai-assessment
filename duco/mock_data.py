"""Generates the four mock input files described in the assessment.

    data/priya_pt_invoice.png    scanned, slightly rotated/noisy PT invoice (no CPT / ICD codes printed)
    data/aarav_mri_report.pdf    radiology report (text PDF)
    data/surgeon_estimate.jpg    surgeon's billing sheet (image)
    data/user_query.txt          raw voice-to-text transcript

Run:  python -m duco.mock_data
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .fonts import find_font

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

USER_QUERY = (
    "Hi DuCO-Agent, I need to get my knee operated on soon, and Priya has some physical "
    "therapy bills lying around. We have Insurer1 (Plan A) and Insurer2 (Plan B). Can you "
    "help us figure out which plan pays first for my surgery and her bills? How much will we "
    "actually have to pay out of our own pocket? Also, we need the pre-auth letters generated "
    "for both insurers so we don't end up with a claim rejection. Please help!"
)

PT_SESSION_DATES = ["06/10/2026", "09/10/2026", "13/10/2026", "16/10/2026", "20/10/2026", "23/10/2026",
                    "27/10/2026", "30/10/2026", "03/11/2026", "06/11/2026", "10/11/2026", "13/11/2026"]


def _font(name: str, size: int):
    p = find_font(name)
    try:
        return ImageFont.truetype(str(p), size) if p else ImageFont.load_default(size)
    except (OSError, TypeError):  # very old Pillow: load_default() takes no size
        return ImageFont.load_default()


def _paper(w: int, h: int, tint=(250, 247, 238), seed=7) -> Image.Image:
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h), tint)
    px = img.load()
    for _ in range(w * h // 40):  # fine paper grain
        x, y = rnd.randrange(w), rnd.randrange(h)
        d = rnd.randint(-14, 6)
        r, g, b = px[x, y]
        px[x, y] = (max(0, r + d), max(0, g + d), max(0, b + d))
    return img



@dataclass
class InvoiceSpec:
    visits: int = 12
    rate: int = 2250
    eval_fee: int = 3000
    rotate: float = 1.6          # scan skew (degrees)
    blur: float = 0.8
    scale: float = 1.0           # <1.0 simulates a low-resolution scan

    @property
    def total(self) -> int:
        return self.eval_fee + self.visits * self.rate

    @property
    def dates(self) -> list[str]:
        if self.visits <= 12:
            return PT_SESSION_DATES[: self.visits]
        d, extra = date(2026, 10, 6), []
        for k in range(self.visits - 12):          # earlier visits, stepping back 3-4 days
            d -= timedelta(days=3 if k % 2 == 0 else 4)
            extra.append(d.strftime("%d/%m/%Y"))
        return extra[::-1] + PT_SESSION_DATES


@dataclass
class EstimateSpec:
    lines: tuple = (("29888", 350000), ("29881", 100000))
    side: str = "RIGHT"
    dos: str = "15/12/2026"
    rotate: float = -0.7
    blur: float = 0.6
    scale: float = 1.0

    @property
    def total(self) -> int:
        return sum(a for _, a in self.lines)


@dataclass
class MRISpec:
    side: str = "right"
    acl: str = "complete"            # complete | partial
    meniscus: str | None = "medial"  # medial | lateral | None


CPT_TEXT = {"29888": "Arthroscopically aided ACL reconstruction", "29881": "Arthroscopy, knee, surgical; with meniscectomy"}


def grp(n: int, decimals: bool = False) -> str:
    """Indian digit grouping: 450000 -> '4,50,000' (optionally '.00')."""
    s = str(int(n))
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:]); head = head[:-2]
    if head:
        parts.insert(0, head)
    out = ",".join(parts + [tail]) if parts else tail
    return out + (".00" if decimals else "")


def make_invoice(path: Path, spec: InvoiceSpec | None = None) -> None:
    spec = spec or InvoiceSpec()
    w, h = 1300, 1500 + 40 * max(0, (len(spec.dates) + 5) // 6 - 2)
    img = _paper(w, h)
    d = ImageDraw.Draw(img)
    f_h, f_b, f_s = _font("DejaVuSans-Bold.ttf", 40), _font("DejaVuSans.ttf", 28), _font("DejaVuSans.ttf", 24)
    f_bb = _font("DejaVuSans-Bold.ttf", 30)
    f_hand = _font("DejaVuSans-Oblique.ttf", 30)

    d.text((70, 60), "SPINE & MOTION PHYSIOTHERAPY CLINIC", font=f_h, fill=(20, 20, 60))
    d.text((70, 115), "Linking Road, Bandra West, Mumbai 400050   |   GSTIN 27AAAXX0000X1Z5", font=f_s, fill=(60, 60, 60))
    d.line((70, 160, w - 70, 160), fill=(20, 20, 60), width=3)
    d.text((70, 185), "TAX INVOICE   No. SM/2026/1187        Date: 14/11/2026", font=f_bb, fill=(0, 0, 0))
    d.text((70, 240), "Patient: Priya Sen        Age/Sex: 34 / F", font=f_b, fill=(0, 0, 0))
    d.text((70, 285), "Referred by: Dr. A. Rao (Orthopaedics)", font=f_b, fill=(0, 0, 0))

    # table
    y0 = 370
    d.rectangle((70, y0, w - 70, y0 + 60), fill=(225, 225, 235))
    d.text((90, y0 + 14), "Description", font=f_bb, fill=(0, 0, 0))
    d.text((690, y0 + 14), "Qty", font=f_bb, fill=(0, 0, 0))
    d.text((800, y0 + 14), "Rate (Rs.)", font=f_bb, fill=(0, 0, 0))
    d.text((1020, y0 + 14), "Amount (Rs.)", font=f_bb, fill=(0, 0, 0))
    rows = [
        ("Physical Therapy Evaluation", "1", grp(spec.eval_fee, True), grp(spec.eval_fee, True)),
        ("Therapeutic Exercise Session", str(spec.visits), grp(spec.rate, True), grp(spec.visits * spec.rate, True)),
    ]
    y = y0 + 85
    for desc, qty, rate, amt in rows:
        d.text((90, y), desc, font=f_b, fill=(0, 0, 0))
        d.text((705, y), qty, font=f_b, fill=(0, 0, 0))
        d.text((810, y), rate, font=f_b, fill=(0, 0, 0))
        d.text((1060, y), amt, font=f_b, fill=(0, 0, 0))
        y += 60
    d.line((70, y + 5, w - 70, y + 5), fill=(0, 0, 0), width=2)
    d.text((690, y + 30), f"TOTAL  Rs. {grp(spec.total, True)}", font=f_bb, fill=(0, 0, 0))
    d.text((70, y + 100), "Dates of service:", font=f_bb, fill=(0, 0, 0))
    dts = spec.dates
    for r in range(0, len(dts), 6):
        d.text((70, y + 145 + 40 * (r // 6)), "  ".join(dts[r:r + 6]), font=f_s, fill=(0, 0, 0))
    y += 40 * max(0, (len(dts) + 5) // 6 - 2)
    d.text((70, y + 250), "Payment status: UNPAID. Please settle on receipt.", font=f_b, fill=(120, 0, 0))

    # hand-written notes (blue ink, tilted)
    note = Image.new("RGBA", (1100, 330), (0, 0, 0, 0))
    nd = ImageDraw.Draw(note)
    ink = (20, 40, 150, 255)
    nd.text((10, 10), f"Chronic low back pain - {spec.visits} visits done", font=f_hand, fill=ink)
    nd.text((10, 70), f"Balance Rs {grp(spec.total)} pending - pls clear by 30/11", font=f_hand, fill=ink)
    nd.text((10, 130), "Rate card checked & total verified - Sunita (billing)", font=f_hand, fill=ink)
    nd.text((10, 190), "Insurance claim form given to patient", font=f_hand, fill=ink)
    note = note.rotate(-2.0, expand=True, resample=Image.BICUBIC)
    img.paste(note, (90, y + 330), note)

    # crumple: soft diagonal creases + slight global rotation + noise/blur
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for (x1, y1, x2, y2) in [(0, 420, w, 620), (300, 0, 520, h), (0, 1100, w, 1010)]:
        sd.line((x1, y1, x2, y2), fill=(0, 0, 0, 38), width=5)
        sd.line((x1 + 6, y1 + 6, x2 + 6, y2 + 6), fill=(255, 255, 255, 60), width=3)
    img = Image.alpha_composite(img.convert("RGBA"), shade).convert("RGB")
    img = img.rotate(spec.rotate, expand=True, fillcolor=(205, 205, 205), resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(spec.blur))
    if spec.scale != 1.0:
        img = img.resize((int(img.width * spec.scale), int(img.height * spec.scale)), Image.LANCZOS)
    img.save(path)


def make_estimate(path: Path, spec: EstimateSpec | None = None) -> None:
    spec = spec or EstimateSpec()
    w, h = 1500, 900
    img = _paper(w, h, tint=(244, 248, 252), seed=11)
    d = ImageDraw.Draw(img)
    f_h, f_b, f_bb = _font("DejaVuSans-Bold.ttf", 38), _font("DejaVuSans.ttf", 25), _font("DejaVuSans-Bold.ttf", 28)
    d.text((60, 40), "HARBOURVIEW ORTHOPAEDIC & SPORTS INJURY CENTRE, ANDHERI (W), MUMBAI", font=_font("DejaVuSans-Bold.ttf", 28), fill=(10, 40, 90))
    d.text((60, 95), "Surgeon: Dr. Kunal Mehta, MS Ortho (Sports Medicine)   Reg. No. MMC-2011-05-1234", font=_font("DejaVuSans.ttf", 22), fill=(40, 40, 40))
    d.line((60, 140, w - 60, 140), fill=(10, 40, 90), width=3)
    d.text((60, 165), "ESTIMATE / PROFORMA BILL - PLANNED PROCEDURE", font=f_h, fill=(0, 0, 0))
    d.text((60, 235), f"Patient: Aarav Sen      Side: {spec.side} knee      Proposed date of surgery: {spec.dos}", font=f_b, fill=(0, 0, 0))
    d.text((60, 290), "Admission type: Day-care / 1 night observation", font=f_b, fill=(0, 0, 0))
    y = 370
    d.rectangle((60, y, w - 60, y + 55), fill=(215, 225, 240))
    d.text((80, y + 12), "Code & description", font=f_bb, fill=(0, 0, 0))
    d.text((1230, y + 12), "Amount (Rs.)", font=f_bb, fill=(0, 0, 0))
    lines = [(f"CPT {c}  {CPT_TEXT[c]}", grp(a)) for c, a in spec.lines]
    y += 80
    for text, amt in lines:
        d.text((80, y), text, font=f_b, fill=(0, 0, 0))
        d.text((1270, y), amt, font=f_b, fill=(0, 0, 0))
        y += 62
    d.line((60, y + 5, w - 60, y + 5), fill=(0, 0, 0), width=2)
    d.text((880, y + 25), f"ESTIMATED TOTAL  Rs. {grp(spec.total)}", font=f_bb, fill=(0, 0, 0))
    d.text((60, y + 110), "Estimate valid for 30 days. Implants/consumables included. Subject to final billing.", font=_font("DejaVuSans.ttf", 21), fill=(80, 80, 80))
    img = img.rotate(spec.rotate, expand=True, fillcolor=(210, 210, 210), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(spec.blur))
    if spec.scale != 1.0:
        img = img.resize((int(img.width * spec.scale), int(img.height * spec.scale)), Image.LANCZOS)
    img.save(path, quality=82)


def make_mri_pdf(path: Path, spec: MRISpec | None = None) -> None:
    spec = spec or MRISpec()
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    y = H - 25 * mm

    def line(txt, size=10.5, bold=False, gap=6.2):
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(20 * mm, y, txt)
        y -= gap * mm

    line("CITY DIAGNOSTIC IMAGING CENTRE - MUMBAI", 14, True, 8)
    line("Department of Musculoskeletal Radiology", 10, False, 9)
    line(f"MRI REPORT - KNEE ({spec.side.upper()}), NON-CONTRAST", 12, True, 9)
    line("Patient: Aarav Sen        Age/Sex: 36 / M        Study date: 28/10/2026", gap=5.5)
    line("Referring physician: Dr. Kunal Mehta        Accession: MR-2026-045512", gap=8)
    line("CLINICAL HISTORY:", bold=True)
    line(f"Twisting injury to the {spec.side} knee while playing football. Pain, swelling and instability.", gap=8)
    line("TECHNIQUE:", bold=True)
    line(f"Multiplanar, multisequence MRI of the {spec.side} knee on a 1.5T scanner.", gap=8)
    line("FINDINGS:", bold=True)
    men_lines = ([f"Menisci: Tear of the posterior horn of the {spec.meniscus} meniscus (oblique/complex morphology).",
                  f"  {'Lateral' if spec.meniscus == 'medial' else 'Medial'} meniscus is intact."] if spec.meniscus else ["Menisci: Both menisci are intact."])
    for t in [
        f"Anterior cruciate ligament: {spec.acl.capitalize()} tear of the anterior cruciate ligament (ACL) with",
        "  discontinuity of fibres and a wavy, lax appearance of the residual stump.",
        *men_lines,
        "Collateral ligaments and PCL: Intact.",
        "Articular cartilage: No full-thickness chondral defect.",
        "Joint: Moderate joint effusion with bone-marrow oedema in the lateral femoral condyle and",
        "  posterolateral tibial plateau (pivot-shift pattern).",
    ]:
        line(t, gap=5.2)
    y -= 3 * mm
    line("IMPRESSION:", bold=True)
    n = 1
    line(f"{n}. {spec.acl.capitalize()} tear of the anterior cruciate ligament (ACL), {spec.side} knee.", gap=5.5); n += 1
    if spec.meniscus:
        line(f"{n}. {spec.meniscus.capitalize()} meniscus tear (posterior horn), {spec.side} knee.", gap=5.5); n += 1
    line(f"{n}. Moderate joint effusion.", gap=12)
    line("Dr. S. Iyer, MD (Radiodiagnosis) - Consultant Radiologist", 10)
    c.save()


def invoice_transcript(spec: InvoiceSpec | None = None) -> str:
    spec = spec or InvoiceSpec()
    dts = spec.dates
    return "\n".join([
        "SPINE & MOTION PHYSIOTHERAPY CLINIC", "Linking Road, Bandra West, Mumbai 400050   |   GSTIN 27AAAXX0000X1Z5",
        "TAX INVOICE   No. SM/2026/1187        Date: 14/11/2026", "Patient: Priya Sen        Age/Sex: 34 / F",
        "Referred by: Dr. A. Rao (Orthopaedics)", "Description Qty Rate (Rs.) Amount (Rs.)",
        f"Physical Therapy Evaluation 1 {grp(spec.eval_fee, True)} {grp(spec.eval_fee, True)}",
        f"Therapeutic Exercise Session {spec.visits} {grp(spec.rate, True)} {grp(spec.visits * spec.rate, True)}",
        f"TOTAL  Rs. {grp(spec.total, True)}", "Dates of service:", *["  ".join(dts[r:r + 6]) for r in range(0, len(dts), 6)],
        "Payment status: UNPAID. Please settle on receipt.", f"Chronic low back pain - {spec.visits} visits done",
        f"Balance Rs {grp(spec.total)} pending - pls clear by 30/11", "Rate card checked & total verified - Sunita (billing)",
        "Insurance claim form given to patient"])


def estimate_transcript(spec: EstimateSpec | None = None) -> str:
    spec = spec or EstimateSpec()
    return "\n".join([
        "HARBOURVIEW ORTHOPAEDIC & SPORTS INJURY CENTRE, ANDHERI (W), MUMBAI",
        "Surgeon: Dr. Kunal Mehta, MS Ortho (Sports Medicine)   Reg. No. MMC-2011-05-1234",
        "ESTIMATE / PROFORMA BILL - PLANNED PROCEDURE",
        f"Patient: Aarav Sen      Side: {spec.side} knee      Proposed date of surgery: {spec.dos}",
        *[f"CPT {c}  {CPT_TEXT[c]} {grp(a)}" for c, a in spec.lines], f"ESTIMATED TOTAL  Rs. {grp(spec.total)}"])


def generate_all(data_dir: Path = DATA_DIR, invoice: InvoiceSpec | None = None, estimate: EstimateSpec | None = None,
                 mri: MRISpec | None = None, sidecars: bool = True) -> dict[str, Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "invoice": data_dir / "priya_pt_invoice.png",
        "mri": data_dir / "aarav_mri_report.pdf",
        "estimate": data_dir / "surgeon_estimate.jpg",
        "query": data_dir / "user_query.txt",
    }
    make_invoice(paths["invoice"], invoice)
    make_mri_pdf(paths["mri"], mri)
    make_estimate(paths["estimate"], estimate)
    paths["query"].write_text(USER_QUERY + "\n", encoding="utf-8")
    # SIMULATION FALLBACK: a plain-text transcript of what is printed on each image. The agent only uses it if every real OCR
    # strategy fails (e.g. Tesseract missing/misreading on this machine) and says so loudly in the trace and review items.
    if sidecars:
        (data_dir / "priya_pt_invoice.png.ocr.txt").write_text(invoice_transcript(invoice) + "\n", encoding="utf-8")
        (data_dir / "surgeon_estimate.jpg.ocr.txt").write_text(estimate_transcript(estimate) + "\n", encoding="utf-8")
    return paths


if __name__ == "__main__":
    for k, p in generate_all().items():
        print(f"generated {k:9s} -> {p}")
