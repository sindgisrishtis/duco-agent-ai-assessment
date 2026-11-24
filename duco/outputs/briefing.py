"""Plain-language audio briefing for the patients.

* The script avoids jargon, reads rupee amounts as words ("one lakh ten thousand rupees") and is short enough
  to listen to in ~2 minutes.
* Audio is produced with the first available TTS engine: gTTS (internet) -> pyttsx3 -> espeak-ng.
  If none is installed only the script is written (and the result says so) - nothing is faked.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from ..cob import COB_METHODS, money

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen",
        "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _below_100(n: int) -> str:
    return ONES[n] if n < 20 else TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")


def indian_words(n: int) -> str:
    """Whole rupees in Indian number words: 450000 -> 'four lakh fifty thousand'."""
    if n == 0:
        return "zero"
    parts = []
    for div, name in ((10 ** 7, "crore"), (10 ** 5, "lakh"), (1000, "thousand")):
        q, n = divmod(n, div)
        if q:
            parts.append(f"{_below_100(q)} {name}")
    h, n = divmod(n, 100)
    if h:
        parts.append(f"{ONES[h]} hundred")
    if n:
        parts.append(("and " if parts else "") + _below_100(n))
    return " ".join(parts)


def rupees(x: Decimal) -> str:
    x = money(x)
    whole = int(x)
    paise = int((x - whole) * 100)
    s = f"{indian_words(whole)} rupees"
    return s + (f" and {_below_100(paise)} paise" if paise else "")


def build_script(f: dict) -> str:
    best = f["optimization"]["best"]
    ins = {k: p["policy"]["insurer"] for k, p in f["plans"].items()}
    r = {x.claim.id: x for x in best.claims}
    sx, pt = r["SX"], r["PT"]
    sens = [f["optimization"]["cob_sensitivity"][m].total_oop for m in COB_METHODS]
    lo, hi = min(sens), max(sens)
    no_pre = f["optimization"]["scenarios"]["no_surgery_preauth"].total_oop
    alerts = {(a["claim"], a["type"]): a for a in f["preauth"]["alerts"]}
    retro = alerts.get(("PT", "retro-auth"))
    lines = [
        "Hello Aarav and Priya. Here is a short summary of your insurance, in plain words.",
        "",
        f"First, who pays first. The rule is simple: the insurance you get through your own job always pays first. "
        f"So for Aarav's knee surgery, {ins[sx.primary.plan]} pays first, and {ins[sx.secondary.plan]} pays second. "
        f"For Priya's physiotherapy bills, it is the other way round: {ins[pt.primary.plan]} pays first, and {ins[pt.secondary.plan]} pays second.",
        "",
        f"Now the money. Your two bills add up to {rupees(best.total_billed)}. "
        f"Our best estimate is that the insurers will pay about {rupees(best.total_billed - best.total_oop)}, "
        f"and you will have to pay about {rupees(best.total_oop)} from your own pocket.",
        f"For the surgery, that is {rupees(sx.patient_oop)} from you. For the physiotherapy, it is {rupees(pt.patient_oop)}.",
        "",
        f"One thing to be careful about. The second insurer's rules decide how much extra it adds. "
        f"Depending on those rules, your total could be as low as {rupees(lo)} or as high as {rupees(hi)}. "
        f"Please ask Insurer1 and Insurer2 to confirm in writing how they pay as the second insurer.",
        "",
        "What you need to do now.",
        f"Number one. Send the pre-authorisation letters for the surgery to both insurers this week. "
        f"If the surgery goes ahead without approval, the insurers may refuse to pay, and you could be left with up to {rupees(no_pre)}.",
        "Number two. Ask Doctor Mehta to fill in the highlighted clinical details in the letters, then sign them.",
    ]
    if retro:
        lines.append(f"Number three. Priya, your last {indian_words(len(retro['visits']))} physiotherapy visits need late approval from {ins[retro['plan']]}. "
                     f"Please send the third letter before {date.fromisoformat(retro['deadline']).strftime('%d %B')}. You have about {indian_words(retro['days_left'])} days left.")
    lines += ["Number four. Keep every bill and every payment letter. When the first insurer pays, send its payment letter to the second insurer.",
              "",
              "These numbers are estimates based on your plan details and the documents you shared. They are not a final decision by the insurers. "
              "Please check them with your insurers before the surgery. Take care, and I hope the recovery goes well."]
    return "\n".join(lines)


def generate_briefing(facts: dict, out_dir: Path) -> dict:
    """Write the script and (if any offline TTS engine works) a validated audio file. Details go to facts['audio']."""
    from . import tts
    script = build_script(facts)
    sp = out_dir / "patient_briefing_script.txt"
    sp.write_text(script + "\n", encoding="utf-8")
    res = tts.synthesize(script, out_dir)
    facts["audio"] = res.as_dict()
    facts["audio_engine"] = res.engine
    out = {"briefing_script": sp}
    if res.path:
        out["briefing_audio"] = res.path
    return out
