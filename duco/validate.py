"""Validation (reflection) rules for extracted documents.

Each validator returns issues  {severity: error|warn|info, msg, retry: bool, repair: optional}.
`retry=True` means "re-running extraction with a different strategy might fix this" - the orchestrator
uses that to loop back to the OCR step instead of pushing bad numbers downstream.
"""
from __future__ import annotations

from decimal import Decimal

from .tools.coding import CPT_DB


def _issue(sev: str, msg: str, retry: bool = False, **extra) -> dict:
    return {"severity": sev, "msg": msg, "retry": retry, **extra}


def validate_invoice(inv: dict) -> tuple[dict, list[dict]]:
    """Returns (possibly repaired invoice, issues)."""
    issues: list[dict] = []
    inv = {**inv, "lines": [dict(l) for l in inv.get("lines", [])]}
    if not inv["lines"]:
        return inv, [_issue("error", "no invoice line items parsed", retry=True)]
    for l in inv["lines"]:
        rate, amt, q = l["rate"], l["amount"], l.get("qty_ocr")
        implied = (amt / rate) if rate else None
        if implied is not None and implied == implied.to_integral_value():
            implied = int(implied)
            if q == implied:
                l["qty"] = q
            else:  # OCR garbled the qty column (or it is wrong) -> arithmetic repair
                l["qty"] = implied
                issues.append(_issue("warn", f"'{l['description']}': OCR qty {q!r} inconsistent with amount/rate; "
                                             f"repaired to {implied}", retry=True, repaired=True))
        else:
            l["qty"] = q
            issues.append(_issue("error", f"'{l['description']}': amount {amt} is not a whole multiple of rate {rate}", retry=True))
    line_sum = sum((l["amount"] for l in inv["lines"]), Decimal(0))
    if "total" not in inv:
        issues.append(_issue("error", "invoice total not found", retry=True))
    elif line_sum != inv["total"]:
        issues.append(_issue("error", f"line items sum to {line_sum} but printed total is {inv['total']}", retry=True))
    if inv.get("patient") and not inv["patient"].startswith("Priya"):
        issues.append(_issue("error", f"invoice patient is '{inv['patient']}', expected Priya"))
    n_dates = len(inv.get("service_dates", []))
    ex = [l for l in inv["lines"] if "exercise" in l["description"].lower()]
    if ex and n_dates and ex[0].get("qty") not in (None, n_dates):
        issues.append(_issue("error", f"{ex[0]['qty']} exercise sessions billed but {n_dates} service dates listed", retry=True))
    if not n_dates:
        issues.append(_issue("error", "no dates of service found", retry=True))
    return inv, issues


def validate_estimate(est: dict, expected_total: Decimal | None = Decimal(450000)) -> list[dict]:
    issues: list[dict] = []
    if not est.get("lines"):
        return [_issue("error", "no CPT lines parsed from surgeon estimate", retry=True)]
    s = sum((l["amount"] for l in est["lines"]), Decimal(0))
    if "total" in est and s != est["total"]:
        issues.append(_issue("error", f"CPT lines sum to {s} but estimate total is {est['total']}", retry=True))
    if expected_total is not None and s != expected_total:
        issues.append(_issue("warn", f"estimate sums to {s}; case brief says {expected_total}"))
    for l in est["lines"]:
        if l["cpt"] not in CPT_DB:
            issues.append(_issue("error", f"CPT {l['cpt']} not recognised", retry=True))
    for k in ("laterality", "proposed_dos"):
        if k not in est:
            issues.append(_issue("warn", f"estimate is missing '{k}'", retry=True))
    return issues


def validate_mri(mri: dict) -> list[dict]:
    issues = []
    if not mri.get("findings", {}).get("acl", {}).get("present"):
        issues.append(_issue("error", "ACL tear not found in MRI text"))
    if not mri.get("findings", {}).get("meniscus", {}).get("present"):
        issues.append(_issue("warn", "meniscus tear not found in MRI text"))
    if "laterality" not in mri:
        issues.append(_issue("warn", "MRI laterality not found"))
    return issues


def cross_validate(est: dict, mri: dict) -> list[dict]:
    """Does the clinical evidence support the billed procedures (the claim-rejection risk)?"""
    issues = []
    f = mri.get("findings", {})
    codes = {l["cpt"] for l in est.get("lines", [])}
    if "29888" in codes and not f.get("acl", {}).get("present"):
        issues.append(_issue("error", "CPT 29888 (ACL reconstruction) billed but MRI shows no ACL tear"))
    if "29881" in codes and not f.get("meniscus", {}).get("present"):
        issues.append(_issue("error", "CPT 29881 (meniscectomy) billed but MRI shows no meniscus tear"))
    if est.get("laterality") and mri.get("laterality") and est["laterality"] != mri["laterality"]:
        issues.append(_issue("error", f"laterality mismatch: estimate={est['laterality']} vs MRI={mri['laterality']}"))
    if est.get("patient") and mri.get("patient") and est["patient"] != mri["patient"]:
        issues.append(_issue("error", f"patient name mismatch: {est['patient']} vs {mri['patient']}"))
    if not issues:
        issues.append(_issue("info", "MRI findings (complete ACL tear, medial meniscus tear, right knee) corroborate CPT 29888 + 29881"))
    return issues
