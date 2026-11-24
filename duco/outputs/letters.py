"""Pre-authorization / COB letters (PDF).

Letters are populated ONLY from facts the agent extracted or verified (MRI, estimate, plan APIs).
Anything the documents do not contain (surgeon's conservative-treatment history, patient DOB, ...) is left
as a highlighted [field] for the surgeon / patient to complete - the agent never invents clinical facts.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..cob import inr
from ..fonts import find_font
from ..tools.coding import CPT_DB

BASE, BOLD = "Helvetica", "Helvetica-Bold"
try:
    pdfmetrics.registerFont(TTFont("DV", str(find_font("DejaVuSans.ttf"))))
    pdfmetrics.registerFont(TTFont("DV-B", str(find_font("DejaVuSans-Bold.ttf"))))
    pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV", boldItalic="DV-B")
    BASE, BOLD = "DV", "DV-B"          # DejaVu has the rupee glyph
except Exception:  # pragma: no cover - fall back to Helvetica (rupee shown as 'Rs.')
    pass

NAVY = colors.HexColor("#0f2a52")
GREY = colors.HexColor("#475569")


def D(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %B %Y").lstrip("0")


def _money(x) -> str:
    s = inr(x)
    return s if BASE == "DV" else s.replace("₹", "Rs. ")


def fld(text: str) -> str:
    """Highlighted fill-in field."""
    return f'<font backColor="#fde68a">[{text}]</font>'


def _styles():
    ss = getSampleStyleSheet()
    return {
        "body": ParagraphStyle("body", parent=ss["Normal"], fontName=BASE, fontSize=9.6, leading=14, spaceAfter=5),
        "h": ParagraphStyle("h", parent=ss["Normal"], fontName=BOLD, fontSize=10.5, textColor=NAVY, spaceBefore=8, spaceAfter=4),
        "title": ParagraphStyle("title", parent=ss["Normal"], fontName=BOLD, fontSize=14, textColor=NAVY, leading=18, spaceAfter=2),
        "small": ParagraphStyle("small", parent=ss["Normal"], fontName=BASE, fontSize=8, leading=11, textColor=GREY),
        "cell": ParagraphStyle("cell", parent=ss["Normal"], fontName=BASE, fontSize=8.8, leading=11.5),
        "cellb": ParagraphStyle("cellb", parent=ss["Normal"], fontName=BOLD, fontSize=8.8, leading=11.5),
    }


def _table(rows, widths, st, header=True):
    data = [[Paragraph(str(c), st["cellb" if (header and i == 0) else "cell"]) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")))
    t.setStyle(TableStyle(style))
    return t


def _kv(rows, st):
    return _table([[f"<b>{k}</b>", v] for k, v in rows], [48 * mm, 122 * mm], st, header=False)


def _build(path: Path, story_fn):
    st = _styles()
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=path.stem, author="DuCO-Agent")
    story = story_fn(st)
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont(BASE, 7.5)
    canvas.setFillColor(GREY)
    canvas.drawString(20 * mm, 9 * mm, "Prepared with DuCO-Agent. Amounts are estimates, not a coverage determination.")
    canvas.drawRightString(190 * mm, 9 * mm, f"Page {doc.page}")
    canvas.restoreState()


# --------------------------------------------------------------------------- shared pieces
def _ctx(facts: dict) -> dict:
    f = facts
    sx = next(c for c in f["claims"] if c.id == "SX")
    res = next(r for r in f["optimization"]["best"].claims if r.claim.id == "SX")
    pp, sp = f["roles"]["SX"]["primary"], f["roles"]["SX"]["secondary"]
    P = {k: f["plans"][k]["policy"] for k in f["plans"]}
    return dict(sx=sx, res=res, pp=pp, sp=sp, P=P, est=f["estimate"], mri=f["mri"], dx=f["coding"]["dx_surgery"],
                today=D(f["today"]), side=f["estimate"].get("laterality", "right"))


def _id_rows(c, plan_key, member="Aarav"):
    pol = c["P"][plan_key]
    m = pol["members"][member]
    holder = pol["policyholder"]
    rel = "Policyholder (self)" if member == holder else f"Dependent ({m['relationship']} of {holder} Sen)"
    return [("Patient", f"{member} Sen, age 36 (per MRI report)   DOB: {fld('DOB')}"), ("Insurer / plan", f"{pol['insurer']} - {pol['plan_name']}"),
            ("Policy no. / member ID", f"{pol['policy_no']}  /  {m['member_id']}"), ("Patient's status on this policy", rel)]


def _clinical_block(c, st):
    mri, est = c["mri"], c["est"]
    s = [Paragraph("Clinical summary", st["h"]),
         Paragraph(f"MRI of the {c['side']} knee dated <b>{D(mri['study_date'])}</b> (reported by {mri.get('radiologist', 'consultant radiologist')}, "
                   f"referred by {mri.get('referring_physician', est.get('surgeon'))}) shows: "
                   + "; ".join(f"({i + 1}) {t.rstrip('.')}" for i, t in enumerate(mri.get("impression", []))) + ". "
                   "The clinical history on the report records a twisting injury while playing football with pain, swelling and instability.", st["body"]),
         Paragraph(f"Surgeon's clinical notes: {fld('Surgeon to add: current instability / giving-way episodes, examination findings (Lachman, pivot-shift), '
                   'conservative management or prehabilitation tried, functional limitation')}", st["body"])]
    return s


def _dx_table(c, st):
    rows = [["ICD-10-CM", "Diagnosis", "Evidence"]] + [[d["icd10"], d["description"], d["source"]] for d in c["dx"] if d["supports"]]
    return _table(rows, [24 * mm, 84 * mm, 62 * mm], st)


def _proc_table(c, st):
    rows = [["CPT", "Procedure", "Estimated charge"]]
    for l in c["est"]["lines"]:
        rows.append([l["cpt"], CPT_DB[l["cpt"]]["desc"], _money(l["amount"])])
    rows.append(["", "<b>Total estimated charges</b>", f"<b>{_money(c['sx'].billed)}</b>"])
    return _table(rows, [20 * mm, 110 * mm, 40 * mm], st)


def _setting_rows(c):
    est = c["est"]
    return [("Treating surgeon", f"{est.get('surgeon', '')}   Reg. No. {est.get('surgeon_reg_no', '')}"),
            ("Facility", est.get("facility", "")), ("Proposed date of surgery", D(est["proposed_dos"])),
            ("Setting", "Day-care / 1-night observation (per surgeon's estimate) " + fld("confirm admission type and expected length of stay"))]


def _sign(st, who="Aarav Sen"):
    return [Spacer(1, 6), Paragraph("Yours faithfully,", st["body"]), Spacer(1, 14),
            Paragraph(f"<b>{who}</b><br/>Mumbai   |   Phone: {fld('phone')}   Email: {fld('email')}", st["body"]),
            Spacer(1, 6), Paragraph("<b>Treating surgeon's certification</b> (medical necessity as stated above):", st["body"]),
            Spacer(1, 14), Paragraph("Dr. Kunal Mehta  ______________________   Signature &amp; seal   Date: __________", st["body"])]


def _header(st, to_lines, subject, c):
    return [Paragraph("Aarav Sen &amp; Priya Sen", st["title"]), Paragraph("Mumbai, Maharashtra", st["small"]), Spacer(1, 8),
            Paragraph(f"Date: {c['today']}", st["body"]), Paragraph("<br/>".join(to_lines), st["body"]),
            Paragraph(f"<b>Subject: {subject}</b>", st["body"]), Paragraph("Dear Sir / Madam,", st["body"])]


# --------------------------------------------------------------------------- letters
def letter_primary(facts, path):
    c = _ctx(facts)
    pp, sp = c["pp"], c["sp"]
    P = c["P"]
    r = c["res"]

    def story(st):
        s = _header(st, [f"The Pre-Authorization Department", f"{P[pp]['insurer']} - {P[pp]['plan_name']}", "Mumbai"],
                    f"Request for prior authorization - planned arthroscopic ACL reconstruction with medial meniscectomy "
                    f"(CPT 29888, 29881) - Policy {P[pp]['policy_no']}", c)
        s += [Paragraph(f"I request prior authorization / cashless approval for the planned procedures below, to be performed on "
                        f"<b>{D(c['est']['proposed_dos'])}</b>. The treating surgeon's estimate and the supporting MRI report are enclosed.", st["body"]),
              _kv(_id_rows(c, pp), st), Spacer(1, 4),
              Paragraph("Coordination of benefits (dual coverage)", st["h"]),
              Paragraph(f"The patient is covered under two group health policies. <b>This policy ({P[pp]['insurer']}) is the PRIMARY plan</b> because the patient "
                        f"is the policyholder (employee) on it; the patient is only a dependent on the other policy, "
                        f"<b>{P[sp]['insurer']}, Policy {P[sp]['policy_no']}</b> (member ID {P[sp]['members']['Aarav']['member_id']}), which is the SECONDARY plan. "
                        f"A parallel intimation has been sent to {P[sp]['insurer']}. We will forward your claim settlement advice to the secondary insurer after adjudication.", st["body"])]
        s += _clinical_block(c, st)
        s += [Paragraph("Diagnoses", st["h"]), _dx_table(c, st), Paragraph("Procedures requested", st["h"]), _proc_table(c, st), Spacer(1, 4),
              _kv(_setting_rows(c), st),
              Paragraph("Request", st["h"]),
              Paragraph("Kindly (1) issue a written authorization with reference number and the approved amount / procedure codes, (2) confirm cashless eligibility "
                        "at the facility above, and (3) confirm that no further documents are needed. As a courtesy to speed up processing: based on the plan terms "
                        f"available to us, we estimate your plan's payment at about <b>{_money(r.primary.paid)}</b>, with the remainder to be coordinated with the secondary insurer. "
                        "This is our estimate, not a request for a specific payout.", st["body"]),
              Paragraph("Coding note", st["h"]),
              Paragraph("CPT 29881 is reported with CPT 29888 on the same knee. Please advise if a distinct-procedure modifier or any multiple-procedure "
                        "reduction applies under your policy terms, so the surgeon's billing office can align the final claim.", st["body"]),
              Paragraph("Enclosures: (1) MRI report dated " + D(c["mri"]["study_date"]) + "; (2) surgeon's estimate / proforma bill; (3) policy e-card / ID of the patient; "
                        "(4) KYC; (5) completed pre-authorization form of your plan " + fld("attach insurer's form") + ".", st["body"])]
        s += _sign(st)
        return s
    _build(path, story)


def letter_secondary(facts, path):
    c = _ctx(facts)
    pp, sp = c["pp"], c["sp"]
    P = c["P"]
    r = c["res"]
    sec = r.secondary

    def story(st):
        s = _header(st, [f"The Pre-Authorization / COB Desk", f"{P[sp]['insurer']} - {P[sp]['plan_name']}", "Mumbai"],
                    f"Intimation of planned surgery and pre-authorization request as SECONDARY payer (Coordination of Benefits) - "
                    f"Policy {P[sp]['policy_no']}", c)
        s += [Paragraph(f"The patient named below is covered as a <b>dependent</b> under your policy (policyholder: {P[sp]['policyholder']} Sen) and is also covered "
                        f"as the <b>policyholder</b> under another group policy. Under the order of benefits, the other policy is primary and <b>your plan is secondary</b>. "
                        f"Planned surgery date: <b>{D(c['est']['proposed_dos'])}</b>. We request prior authorization / acknowledgement so that the balance claim is not rejected "
                        f"for want of intimation.", st["body"]),
              _kv(_id_rows(c, sp), st), Spacer(1, 4),
              Paragraph("Primary plan details", st["h"]),
              _kv([("Primary insurer", f"{P[pp]['insurer']} - {P[pp]['plan_name']}"), ("Policy no. / member ID", f"{P[pp]['policy_no']}  /  {P[pp]['members']['Aarav']['member_id']}"),
                   ("Primary pre-authorization", f"Requested on {c['today']}.  Reference no.: {fld('Insurer2 reference once issued')}"),
                   ("Estimated primary payment", f"about {_money(r.primary.paid)} (estimate; final amount per primary's settlement advice)"),
                   ("Estimated balance after primary", f"about {_money(sec.patient_balance_in)} (patient responsibility under the primary plan: deductible, co-insurance and any exclusions)")], st)]
        s += _clinical_block(c, st)
        s += [Paragraph("Diagnoses", st["h"]), _dx_table(c, st), Paragraph("Procedures planned", st["h"]), _proc_table(c, st), Spacer(1, 4), _kv(_setting_rows(c), st),
              Paragraph("Request", st["h"]),
              Paragraph("Please (1) record this intimation and issue a pre-authorization / reference number for secondary processing, (2) confirm the documents you need "
                        "to process the balance claim (we will provide the primary insurer's settlement advice / EOB, the final itemised bill, the discharge summary and "
                        "investigation reports), and (3) confirm how your policy computes secondary benefits (whether it pays the balance, the lesser of balance and normal benefit, "
                        f"or normal benefit less primary payment). Based on the plan terms available to us, we estimate your payment at about <b>{_money(sec.paid)}</b>.", st["body"]),
              Paragraph("Enclosures: (1) MRI report dated " + D(c["mri"]["study_date"]) + "; (2) surgeon's estimate; (3) copy of the pre-authorization request sent to the primary insurer; "
                        "(4) policy e-card; (5) your plan's pre-authorization form " + fld("attach insurer's form") + ".", st["body"])]
        s += _sign(st)
        return s
    _build(path, story)


def letter_pt_retro(facts, path):
    f = facts
    alerts = [a for a in f["preauth"]["alerts"] if a["type"] == "retro-auth"]
    if not alerts:
        return None
    a = alerts[0]
    k = a["plan"]
    pol = f["plans"][k]["policy"]
    other = next(x for x in f["plans"] if x != k)
    opol = f["plans"][other]["policy"]
    c = {"today": D(f["today"])}
    pt = next(cl for cl in f["claims"] if cl.id == "PT")
    visits = [ln for ln in pt.lines if ln.cpt == "97110" and ln.visit_no in a["visits"]]
    inv = f["invoice"]
    dx = f["coding"]["dx_pt"]
    m = pol["members"]["Priya"]
    total_visits = len({l.visit_no for l in pt.lines})

    def story(st):
        s = _header(st, ["The Claims / Pre-Authorization Department", f"{pol['insurer']} - {pol['plan_name']}", "Mumbai"],
                    f"Request for retrospective authorization - physiotherapy visits {a['visits'][0]}-{a['visits'][-1]} (CPT 97110) - Policy {pol['policy_no']}", c)
        s += [Paragraph(f"I am the policyholder under this policy. I completed a course of <b>{total_visits} physiotherapy visits</b> between {D(pt.lines[0].date)} and "
                        f"{D(pt.lines[-1].date)} for chronic low back pain. Your plan requires authorization beyond visit {visits[0].visit_no - 1}; "
                        f"visits <b>{', '.join(str(v) for v in a['visits'])}</b> exceeded that threshold before authorization was obtained. "
                        f"I request retrospective authorization within your retro-authorization window (by <b>{D(a['deadline'])}</b>).", st["body"]),
              _kv([("Patient", "Priya Sen"), ("Policy no. / member ID", f"{pol['policy_no']}  /  {m['member_id']}"), ("Status", "Policyholder (self)"),
                   ("Provider", f"{inv.get('provider', 'Spine & Motion Physiotherapy Clinic')}, invoice {inv.get('invoice_no')} dated {D(inv['invoice_date'])}"),
                   ("Referred by", "Dr. A. Rao (Orthopaedics) - per invoice")], st), Spacer(1, 4),
              Paragraph("Diagnosis and services", st["h"]),
              _table([["ICD-10-CM", "Diagnosis", "Source"]] + [[d["icd10"], d["description"], d["source"]] for d in dx if d["confidence"] >= 0.6], [24 * mm, 70 * mm, 76 * mm], st), Spacer(1, 4),
              _table([["Visit", "Date", "CPT", "Service", "Charge"]] + [[str(v.visit_no), D(v.date), v.cpt, CPT_DB[v.cpt]["desc"], _money(v.billed)] for v in visits],
                     [14 * mm, 30 * mm, 16 * mm, 78 * mm, 32 * mm], st), Spacer(1, 4),
              Paragraph("Clinical justification", st["h"]),
              Paragraph(f"{fld('Treating physiotherapist / Dr. A. Rao to add: functional outcome scores (e.g. ODI) before/after, goals achieved, reason further visits were clinically necessary')}", st["body"]),
              Paragraph("Coordination of benefits", st["h"]),
              Paragraph(f"I am also covered as a dependent under {opol['insurer']} (Policy {opol['policy_no']}, policyholder {opol['policyholder']} Sen). As the policyholder on your policy, "
                        f"<b>your plan is primary</b> for these services and {opol['insurer']} is secondary. Your settlement advice will be forwarded to the secondary insurer.", st["body"]),
              Paragraph("Enclosures: invoice " + str(inv.get("invoice_no")) + "; physiotherapy progress notes " + fld("attach") + "; referral from Dr. A. Rao " + fld("attach") + ".", st["body"])]
        s += _sign(st, "Priya Sen")[:-3]
        return s
    _build(path, story)
    return path


def generate_letters(facts: dict, out_dir: Path) -> dict:
    out = {}
    p1 = out_dir / "letter_1_preauth_primary_insurer_surgery.pdf"
    p2 = out_dir / "letter_2_preauth_secondary_insurer_surgery.pdf"
    p3 = out_dir / "letter_3_retro_auth_pt_visits.pdf"
    letter_primary(facts, p1)
    letter_secondary(facts, p2)
    out["letter_primary"], out["letter_secondary"] = p1, p2
    if letter_pt_retro(facts, p3):
        out["letter_pt_retro"] = p3
    return out
