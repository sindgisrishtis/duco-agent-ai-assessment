"""Generates the four mock input files described in the assessment.

    data/priya_pt_invoice.png    scanned, slightly rotated/noisy PT invoice (no CPT / ICD codes printed)
    data/aarav_mri_report.pdf    radiology report (text PDF)
    data/surgeon_estimate.jpg    surgeon's billing sheet (image)
    data/user_query.txt          raw voice-to-text transcript

Run:  python -m duco.mock_data
"""
from __future__ import annotations

import random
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


def make_invoice(path: Path) -> None:
    w, h = 1300, 1500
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
        ("Physical Therapy Evaluation", "1", "3,000.00", "3,000.00"),
        ("Therapeutic Exercise Session", "12", "2,250.00", "27,000.00"),
    ]
    y = y0 + 85
    for desc, qty, rate, amt in rows:
        d.text((90, y), desc, font=f_b, fill=(0, 0, 0))
        d.text((705, y), qty, font=f_b, fill=(0, 0, 0))
        d.text((810, y), rate, font=f_b, fill=(0, 0, 0))
        d.text((1060, y), amt, font=f_b, fill=(0, 0, 0))
        y += 60
    d.line((70, y + 5, w - 70, y + 5), fill=(0, 0, 0), width=2)
    d.text((690, y + 30), "TOTAL  Rs. 30,000.00", font=f_bb, fill=(0, 0, 0))
    d.text((70, y + 100), "Dates of service:", font=f_bb, fill=(0, 0, 0))
    d.text((70, y + 145), "  ".join(PT_SESSION_DATES[:6]), font=f_s, fill=(0, 0, 0))
    d.text((70, y + 185), "  ".join(PT_SESSION_DATES[6:]), font=f_s, fill=(0, 0, 0))
    d.text((70, y + 250), "Payment status: UNPAID. Please settle on receipt.", font=f_b, fill=(120, 0, 0))

    # hand-written notes (blue ink, tilted)
    note = Image.new("RGBA", (1100, 330), (0, 0, 0, 0))
    nd = ImageDraw.Draw(note)
    ink = (20, 40, 150, 255)
    nd.text((10, 10), "Chronic low back pain - 12 visits done", font=f_hand, fill=ink)
    nd.text((10, 70), "Balance Rs 30,000 pending - pls clear by 30/11", font=f_hand, fill=ink)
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
    img = img.rotate(1.6, expand=True, fillcolor=(205, 205, 205), resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(0.8))
    img.save(path)


def make_estimate(path: Path) -> None:
    w, h = 1500, 900
    img = _paper(w, h, tint=(244, 248, 252), seed=11)
    d = ImageDraw.Draw(img)
    f_h, f_b, f_bb = _font("DejaVuSans-Bold.ttf", 38), _font("DejaVuSans.ttf", 25), _font("DejaVuSans-Bold.ttf", 28)
    d.text((60, 40), "HARBOURVIEW ORTHOPAEDIC & SPORTS INJURY CENTRE, ANDHERI (W), MUMBAI", font=_font("DejaVuSans-Bold.ttf", 28), fill=(10, 40, 90))
    d.text((60, 95), "Surgeon: Dr. Kunal Mehta, MS Ortho (Sports Medicine)   Reg. No. MMC-2011-05-1234", font=_font("DejaVuSans.ttf", 22), fill=(40, 40, 40))
    d.line((60, 140, w - 60, 140), fill=(10, 40, 90), width=3)
    d.text((60, 165), "ESTIMATE / PROFORMA BILL - PLANNED PROCEDURE", font=f_h, fill=(0, 0, 0))
    d.text((60, 235), "Patient: Aarav Sen      Side: RIGHT knee      Proposed date of surgery: 15/12/2026", font=f_b, fill=(0, 0, 0))
    d.text((60, 290), "Admission type: Day-care / 1 night observation", font=f_b, fill=(0, 0, 0))
    y = 370
    d.rectangle((60, y, w - 60, y + 55), fill=(215, 225, 240))
    d.text((80, y + 12), "Code & description", font=f_bb, fill=(0, 0, 0))
    d.text((1230, y + 12), "Amount (Rs.)", font=f_bb, fill=(0, 0, 0))
    lines = [
        ("CPT 29888  Arthroscopically aided ACL reconstruction", "3,50,000"),
        ("CPT 29881  Arthroscopy, knee, surgical; with meniscectomy", "1,00,000"),
    ]
    y += 80
    for text, amt in lines:
        d.text((80, y), text, font=f_b, fill=(0, 0, 0))
        d.text((1270, y), amt, font=f_b, fill=(0, 0, 0))
        y += 62
    d.line((60, y + 5, w - 60, y + 5), fill=(0, 0, 0), width=2)
    d.text((880, y + 25), "ESTIMATED TOTAL  Rs. 4,50,000", font=f_bb, fill=(0, 0, 0))
    d.text((60, y + 110), "Estimate valid for 30 days. Implants/consumables included. Subject to final billing.", font=_font("DejaVuSans.ttf", 21), fill=(80, 80, 80))
    img = img.rotate(-0.7, expand=True, fillcolor=(210, 210, 210), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))
    img.save(path, quality=82)


def make_mri_pdf(path: Path) -> None:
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
    line("MRI REPORT - KNEE (RIGHT), NON-CONTRAST", 12, True, 9)
    line("Patient: Aarav Sen        Age/Sex: 36 / M        Study date: 28/10/2026", gap=5.5)
    line("Referring physician: Dr. Kunal Mehta        Accession: MR-2026-045512", gap=8)
    line("CLINICAL HISTORY:", bold=True)
    line("Twisting injury to the right knee while playing football. Pain, swelling and instability.", gap=8)
    line("TECHNIQUE:", bold=True)
    line("Multiplanar, multisequence MRI of the right knee on a 1.5T scanner.", gap=8)
    line("FINDINGS:", bold=True)
    for t in [
        "Anterior cruciate ligament: Complete tear of the anterior cruciate ligament (ACL) with",
        "  discontinuity of fibres and a wavy, lax appearance of the residual stump.",
        "Menisci: Tear of the posterior horn of the medial meniscus (oblique/complex morphology).",
        "  Lateral meniscus is intact.",
        "Collateral ligaments and PCL: Intact.",
        "Articular cartilage: No full-thickness chondral defect.",
        "Joint: Moderate joint effusion with bone-marrow oedema in the lateral femoral condyle and",
        "  posterolateral tibial plateau (pivot-shift pattern).",
    ]:
        line(t, gap=5.2)
    y -= 3 * mm
    line("IMPRESSION:", bold=True)
    line("1. Complete tear of the anterior cruciate ligament (ACL), right knee.", gap=5.5)
    line("2. Medial meniscus tear (posterior horn), right knee.", gap=5.5)
    line("3. Moderate joint effusion.", gap=12)
    line("Dr. S. Iyer, MD (Radiodiagnosis) - Consultant Radiologist", 10)
    c.save()


def invoice_transcript() -> str:
    return "\n".join([
        "SPINE & MOTION PHYSIOTHERAPY CLINIC", "Linking Road, Bandra West, Mumbai 400050   |   GSTIN 27AAAXX0000X1Z5",
        "TAX INVOICE   No. SM/2026/1187        Date: 14/11/2026", "Patient: Priya Sen        Age/Sex: 34 / F",
        "Referred by: Dr. A. Rao (Orthopaedics)", "Description Qty Rate (Rs.) Amount (Rs.)",
        "Physical Therapy Evaluation 1 3,000.00 3,000.00", "Therapeutic Exercise Session 12 2,250.00 27,000.00",
        "TOTAL  Rs. 30,000.00", "Dates of service:", "  ".join(PT_SESSION_DATES[:6]), "  ".join(PT_SESSION_DATES[6:]),
        "Payment status: UNPAID. Please settle on receipt.", "Chronic low back pain - 12 visits done",
        "Balance Rs 30,000 pending - pls clear by 30/11", "Rate card checked & total verified - Sunita (billing)",
        "Insurance claim form given to patient"])


def estimate_transcript() -> str:
    return "\n".join([
        "HARBOURVIEW ORTHOPAEDIC & SPORTS INJURY CENTRE, ANDHERI (W), MUMBAI",
        "Surgeon: Dr. Kunal Mehta, MS Ortho (Sports Medicine)   Reg. No. MMC-2011-05-1234",
        "ESTIMATE / PROFORMA BILL - PLANNED PROCEDURE",
        "Patient: Aarav Sen      Side: RIGHT knee      Proposed date of surgery: 15/12/2026",
        "CPT 29888  Arthroscopically aided ACL reconstruction 3,50,000",
        "CPT 29881  Arthroscopy, knee, surgical; with meniscectomy 1,00,000", "ESTIMATED TOTAL  Rs. 4,50,000"])


def generate_all(data_dir: Path = DATA_DIR) -> dict[str, Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "invoice": data_dir / "priya_pt_invoice.png",
        "mri": data_dir / "aarav_mri_report.pdf",
        "estimate": data_dir / "surgeon_estimate.jpg",
        "query": data_dir / "user_query.txt",
    }
    make_invoice(paths["invoice"])
    make_mri_pdf(paths["mri"])
    make_estimate(paths["estimate"])
    paths["query"].write_text(USER_QUERY + "\n", encoding="utf-8")
    # SIMULATION FALLBACK: a plain-text transcript of what is printed on each image. The agent only uses it if every real OCR
    # strategy fails (e.g. Tesseract missing/misreading on this machine) and says so loudly in the trace and review items.
    (data_dir / "priya_pt_invoice.png.ocr.txt").write_text(invoice_transcript() + "\n", encoding="utf-8")
    (data_dir / "surgeon_estimate.jpg.ocr.txt").write_text(estimate_transcript() + "\n", encoding="utf-8")
    return paths


if __name__ == "__main__":
    for k, p in generate_all().items():
        print(f"generated {k:9s} -> {p}")
