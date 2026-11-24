"""Offline text-to-speech with automatic engine selection and output validation.

Engines are tried in this order (first one that works wins):

    say          macOS built-in (no install; prefers an Indian-English voice such as Rishi when present)
    espeak-ng    Linux / Windows / brew    (voice en-in)
    flite        flite CLI
    ffmpeg-flite ffmpeg built with --enable-libflite
    pyttsx3      Windows SAPI / macOS NSSpeech / Linux espeak via the pyttsx3 package
    gtts         Google TTS - ONLY if explicitly enabled, because it sends the briefing text (health information) to a web service

Environment:  DUCO_TTS = auto (default) | off | say | espeak | flite | ffmpeg-flite | pyttsx3 | gtts
              DUCO_ALLOW_NETWORK_TTS=1   allow gTTS in auto mode

Every produced file is validated (duration + not-silent for WAV) before it is reported as success, so a broken engine
can never produce a "successful" empty audio file.  All attempts are returned for the agent trace.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path

MIN_SECONDS = 5.0
ENGINE_ORDER = ["say", "espeak", "flite", "ffmpeg-flite", "pyttsx3", "gtts"]


@dataclass
class TTSResult:
    engine: str | None = None
    voice: str | None = None
    path: Path | None = None
    duration_s: float | None = None
    tried: list = field(default_factory=list)       # [{"engine":..., "ok": bool, "detail": str}]

    @property
    def ok(self) -> bool:
        return self.path is not None

    def as_dict(self) -> dict:
        return {"engine": self.engine, "voice": self.voice, "path": str(self.path) if self.path else None,
                "duration_s": self.duration_s, "tried": self.tried}


def speakable(text: str) -> str:
    """Make the script TTS-friendly ('Insurer1' is read as 'Insurer one')."""
    t = re.sub(r"\bInsurer\s*1\b", "Insurer one", text)
    t = re.sub(r"\bInsurer\s*2\b", "Insurer two", t)
    t = t.replace("PT", "physiotherapy").replace("OOP", "out of pocket")
    return re.sub(r"[ \t]+", " ", t)


# --------------------------------------------------------------------------- validation
def inspect_wav(path: Path) -> dict:
    """Duration and loudness (RMS, 16-bit) of a PCM WAV file."""
    with wave.open(str(path), "rb") as w:
        n, rate, width, ch = w.getnframes(), w.getframerate(), w.getsampwidth(), w.getnchannels()
        frames = w.readframes(min(n, rate * 60))
    dur = n / rate if rate else 0.0
    rms = 0.0
    if width == 2 and frames:
        samples = struct.unpack("<" + "h" * (len(frames) // 2), frames[: (len(frames) // 2) * 2])
        rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    return {"duration_s": round(dur, 2), "rms": round(rms, 1), "rate": rate, "channels": ch}


def validate_audio(path: Path) -> tuple[bool, float | None, str]:
    if not path.exists() or path.stat().st_size < 2000:
        return False, None, "output missing or tiny"
    if path.suffix.lower() == ".wav":
        try:
            info = inspect_wav(path)
        except Exception as e:  # noqa: BLE001
            return False, None, f"unreadable WAV: {e}"
        if info["duration_s"] < MIN_SECONDS:
            return False, info["duration_s"], f"too short ({info['duration_s']}s)"
        if info["rms"] < 50:
            return False, info["duration_s"], f"silent (rms {info['rms']})"
        return True, info["duration_s"], f"{info['duration_s']}s, rms {info['rms']}"
    return True, None, f"{path.suffix} file, {path.stat().st_size} bytes (duration not checked)"


# --------------------------------------------------------------------------- engines
def _run(cmd: list[str], **kw):
    return subprocess.run(cmd, check=True, capture_output=True, timeout=300, **kw)


def _say_voice() -> str | None:
    try:
        out = _run(["say", "-v", "?"]).stdout.decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return None
    for locale in ("en_IN", "en_GB", "en_US"):
        for line in out.splitlines():
            m = re.match(r"^(\S+(?: \(.*?\))?)\s+" + locale + r"\b", line)
            if m:
                return m.group(1)
    return None


def _convert_to_wav(src: Path, dst: Path) -> bool:
    for cmd in (["afconvert", "-f", "WAVE", "-d", "LEI16@22050", str(src), str(dst)],
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ar", "22050", "-ac", "1", str(dst)]):
        if shutil.which(cmd[0]):
            try:
                _run(cmd)
                return dst.exists()
            except Exception:  # noqa: BLE001
                continue
    return False


def _engine_say(text: str, out: Path, work: Path):
    if sys.platform != "darwin" or not shutil.which("say"):
        raise RuntimeError("macOS `say` not available")
    voice = _say_voice()
    txt, aiff = work / "t.txt", work / "t.aiff"
    txt.write_text(text, encoding="utf-8")
    _run(["say", *(["-v", voice] if voice else []), "-r", "170", "-o", str(aiff), "-f", str(txt)])
    if _convert_to_wav(aiff, out):
        return out, voice
    alt = out.with_suffix(".aiff")
    shutil.copy(aiff, alt)
    return alt, voice


def _engine_espeak(text: str, out: Path, work: Path):
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        raise RuntimeError("espeak-ng not installed")
    txt = work / "t.txt"
    txt.write_text(text, encoding="utf-8")
    try:
        _run([exe, "-v", "en-in", "-s", "150", "-f", str(txt), "-w", str(out)])
        return out, "en-in"
    except subprocess.CalledProcessError:
        _run([exe, "-s", "150", "-f", str(txt), "-w", str(out)])
        return out, "default"


def _engine_flite(text: str, out: Path, work: Path):
    if not shutil.which("flite"):
        raise RuntimeError("flite not installed")
    txt = work / "t.txt"
    txt.write_text(text, encoding="utf-8")
    _run(["flite", "-f", str(txt), "-o", str(out)])
    return out, "flite default"


def _engine_ffmpeg_flite(text: str, out: Path, work: Path):
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not installed")
    if b"flite" not in _run(["ffmpeg", "-hide_banner", "-filters"]).stdout:
        raise RuntimeError("ffmpeg lacks the flite filter")
    (work / "t.txt").write_text(text, encoding="utf-8")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "flite=textfile=t.txt:voice=slt", "-ar", "22050", "-ac", "1", str(out)], cwd=str(work))
    return out, "slt"


def _engine_pyttsx3(text: str, out: Path, work: Path):
    import pyttsx3  # type: ignore
    eng = pyttsx3.init()
    eng.setProperty("rate", 160)
    eng.save_to_file(text, str(out))
    eng.runAndWait()
    return out, "system default"


def _engine_gtts(text: str, out: Path, work: Path):
    if os.environ.get("DUCO_ALLOW_NETWORK_TTS") != "1" and os.environ.get("DUCO_TTS") != "gtts":
        raise RuntimeError("network TTS disabled (privacy) - set DUCO_ALLOW_NETWORK_TTS=1 to enable")
    from gtts import gTTS  # type: ignore
    mp3 = out.with_suffix(".mp3")
    gTTS(text, lang="en", tld="co.in").save(str(mp3))
    return mp3, "gTTS en-IN"


ENGINES = {"say": _engine_say, "espeak": _engine_espeak, "flite": _engine_flite, "ffmpeg-flite": _engine_ffmpeg_flite,
           "pyttsx3": _engine_pyttsx3, "gtts": _engine_gtts}


def synthesize(text: str, out_dir: Path, basename: str = "patient_briefing", prefer: str | None = None) -> TTSResult:
    """Speak `text` into out_dir/<basename>.wav|mp3|aiff using the first engine that works and validates."""
    mode = (prefer or os.environ.get("DUCO_TTS", "auto")).lower()
    res = TTSResult()
    if mode == "off":
        res.tried.append({"engine": "-", "ok": False, "detail": "disabled via DUCO_TTS=off"})
        return res
    order = ENGINE_ORDER if mode == "auto" else [mode]
    out_dir = Path(out_dir).resolve()          # engines may run in a temp cwd, so the target must be absolute
    out_dir.mkdir(parents=True, exist_ok=True)
    spoken = speakable(text)
    for name in order:
        fn = ENGINES.get(name)
        if not fn:
            res.tried.append({"engine": name, "ok": False, "detail": "unknown engine"})
            continue
        with tempfile.TemporaryDirectory() as td:
            try:
                path, voice = fn(spoken, out_dir / f"{basename}.wav", Path(td))
                ok, dur, detail = validate_audio(path)
            except Exception as e:  # noqa: BLE001 - any engine problem just means "try the next one"
                res.tried.append({"engine": name, "ok": False, "detail": f"{type(e).__name__}: {str(e)[:160]}"})
                continue
        res.tried.append({"engine": name, "ok": ok, "detail": detail})
        if ok:
            res.engine, res.voice, res.path, res.duration_s = name, voice, path, dur
            return res
        path.unlink(missing_ok=True)
    return res


def available_engines() -> list[str]:
    """Cheap capability probe (no synthesis) for diagnostics."""
    out = []
    if sys.platform == "darwin" and shutil.which("say"): out.append("say")
    if shutil.which("espeak-ng") or shutil.which("espeak"): out.append("espeak")
    if shutil.which("flite"): out.append("flite")
    if shutil.which("ffmpeg"):
        try:
            if b"flite" in _run(["ffmpeg", "-hide_banner", "-filters"]).stdout: out.append("ffmpeg-flite")
        except Exception:  # noqa: BLE001
            pass
    for mod in ("pyttsx3", "gtts"):
        try:
            __import__(mod); out.append(mod)
        except Exception:  # noqa: BLE001
            pass
    return out
