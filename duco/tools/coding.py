"""Clinical-code lookup tool (CPT / ICD-10-CM subset used by this case).

The invoice does NOT print codes, so the agent *infers* them from the line descriptions and from
clinical context (MRI findings, hand-written notes).  Every inference carries a confidence and a
rationale so that the reflection step can flag low-confidence mappings for human coder review.

NOTE: this is a small curated lookup for the assessment, not a licensed CPT/ICD database.
Always have a certified coder confirm codes before real submission.
"""
from __future__ import annotations

CPT_DB = {
    "97161": {"desc": "Physical therapy evaluation: low complexity", "category": "pt_eval",
              "keywords": ["physical therapy evaluation", "pt evaluation", "physiotherapy evaluation", "evaluation"],
              "dx_prefixes": ["M54.5", "M54.4", "G89"]},
    "97110": {"desc": "Therapeutic procedure, 1 or more areas, each 15 minutes; therapeutic exercises",
              "category": "pt_treatment",
              "keywords": ["therapeutic exercise", "exercise session", "therapeutic exercises", "therapy session"],
              "dx_prefixes": ["M54.5", "M54.4", "G89"]},
    "29888": {"desc": "Arthroscopically aided anterior cruciate ligament repair/augmentation or reconstruction",
              "category": "surgery", "keywords": ["acl reconstruction", "anterior cruciate"],
              "dx_prefixes": ["S83.5"]},
    "29881": {"desc": "Arthroscopy, knee, surgical; with meniscectomy (medial OR lateral, incl. debridement/shaving of articular cartilage)",
              "category": "surgery", "keywords": ["meniscectomy"],
              "dx_prefixes": ["S83.2", "M23.2"]},
}


def lookup_cpt(code: str) -> dict | None:
    return CPT_DB.get(code)


def map_description_to_cpt(description: str) -> dict:
    """Infer a CPT code from a free-text billing description."""
    d = description.lower()
    best = None
    for code, info in CPT_DB.items():
        hits = [k for k in info["keywords"] if k in d]
        if not hits:
            continue
        score = max(len(k.split()) for k in hits) / 3 + 0.35  # longer phrase match => higher confidence
        if "physical therapy" in d or "physiotherapy" in d:
            score += 0.1
        if best is None or score > best["confidence"]:
            best = {"cpt": code, "description": info["desc"], "confidence": round(min(score, 0.92), 2),
                    "rationale": f"description matched {hits}"}
    if best is None:
        return {"cpt": None, "confidence": 0.0, "rationale": "no keyword match - needs manual coding"}
    if best["cpt"] == "97161":
        best["assumption"] = ("Invoice does not state evaluation complexity; low complexity (97161) assumed. "
                              "97162/97163 apply for moderate/high complexity.")
    return best


def icd10_from_mri(mri: dict) -> list[dict]:
    side = mri.get("laterality", "right")
    n = "1" if side == "right" else "2"
    f = mri.get("findings", {})
    out = []
    if f.get("acl", {}).get("present"):
        status = f["acl"]["status"]
        out.append({"icd10": f"S83.51{n}A",
                    "description": f"Sprain of anterior cruciate ligament of {side} knee, initial encounter",
                    "source": f"MRI: {status} of ACL", "supports": ["29888"], "confidence": 0.9,
                    "note": "ICD-10-CM classifies a complete ACL tear under 'sprain of anterior cruciate ligament'."})
    m = f.get("meniscus", {})
    if m.get("present") and m.get("compartment") in ("medial", "lateral"):
        comp = m["compartment"]
        base = "S83.24" if comp == "medial" else "S83.25"          # S83.24- other tear of MEDIAL meniscus, S83.25- of LATERAL meniscus
        out.append({"icd10": f"{base}{n}A",
                    "description": f"Other tear of {comp} meniscus, current injury, {side} knee, initial encounter",
                    "source": f"MRI: {comp} meniscus tear ({m.get('location')})", "supports": ["29881"], "confidence": 0.8,
                    "note": "MRI describes 'oblique/complex' morphology; surgeon/coder may refine (complex / bucket-handle / peripheral codes)."})
    if f.get("effusion", {}).get("present"):
        out.append({"icd10": f"M25.46{n}", "description": f"Effusion, {side} knee",
                    "source": "MRI: joint effusion", "supports": [], "confidence": 0.85, "note": "secondary diagnosis"})
    return out


def icd10_for_pt(notes: list[str], description_hint: str = "") -> list[dict]:
    blob = " ".join(notes).lower() + " " + description_hint.lower()
    if "back" in blob:
        out = [{"icd10": "M54.50", "description": "Low back pain, unspecified", "source": "invoice margin note: 'chronic low back pain'",
                "supports": ["97161", "97110"], "confidence": 0.8}]
        if "chronic" in blob:
            out.append({"icd10": "G89.29", "description": "Other chronic pain", "source": "invoice margin note: 'chronic'",
                        "supports": ["97161", "97110"], "confidence": 0.6, "note": "optional secondary code"})
        return out
    return [{"icd10": "M54.50", "description": "Low back pain, unspecified",
             "source": "ASSUMED from case brief ('chronic back pain'); not legible on the invoice",
             "supports": ["97161", "97110"], "confidence": 0.5}]


def check_medical_necessity(cpt: str, dx_codes: list[str]) -> dict:
    """Does at least one diagnosis plausibly support the procedure code?"""
    prefixes = CPT_DB[cpt]["dx_prefixes"]
    matched = [d for d in dx_codes if any(d.startswith(p) for p in prefixes)]
    return {"cpt": cpt, "supported": bool(matched), "matched_dx": matched}
