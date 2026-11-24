import math
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from duco.outputs import speak_html, tts


def write_wav(path: Path, seconds: float, amp: int):
    rate = 16000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * 440 * i / rate))) for i in range(int(rate * seconds))))


class TestAudioValidation(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_good_wav_passes(self):
        p = self.d / "ok.wav"; write_wav(p, 6, 8000)
        ok, dur, _ = tts.validate_audio(p)
        self.assertTrue(ok); self.assertAlmostEqual(dur, 6, delta=0.1)

    def test_silent_and_short_wavs_are_rejected(self):
        write_wav(self.d / "silent.wav", 6, 0)
        write_wav(self.d / "short.wav", 1, 8000)
        self.assertIn("silent", tts.validate_audio(self.d / "silent.wav")[2])
        self.assertIn("short", tts.validate_audio(self.d / "short.wav")[2])
        self.assertFalse(tts.validate_audio(self.d / "missing.wav")[0])


class TestEngineSelection(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def fake_engines(self):
        def boom(text, out, work): raise RuntimeError("not installed")
        def silent(text, out, work): write_wav(out, 6, 0); return out, "v"
        def good(text, out, work): write_wav(out, 6, 8000); return out, "voice-x"
        return {"say": boom, "espeak": silent, "flite": good, "ffmpeg-flite": boom, "pyttsx3": boom, "gtts": boom}

    def test_falls_through_failed_and_silent_engines_to_first_valid(self):
        with mock.patch.dict(tts.ENGINES, self.fake_engines(), clear=True), mock.patch.dict(os.environ, {"DUCO_TTS": "auto"}):
            r = tts.synthesize("Hello there. This is a test.", self.d)
        self.assertEqual(r.engine, "flite")
        self.assertEqual([t["engine"] for t in r.tried], ["say", "espeak", "flite"])
        self.assertEqual([t["ok"] for t in r.tried], [False, False, True])
        self.assertTrue(r.path.exists())

    def test_all_engines_failing_returns_no_audio_and_keeps_reasons(self):
        def boom(text, out, work): raise RuntimeError("nope")
        with mock.patch.dict(tts.ENGINES, {k: boom for k in tts.ENGINE_ORDER}, clear=True):
            r = tts.synthesize("x", self.d)
        self.assertFalse(r.ok)
        self.assertEqual(len(r.tried), len(tts.ENGINE_ORDER))

    def test_off_switch(self):
        r = tts.synthesize("x", self.d, prefer="off")
        self.assertFalse(r.ok); self.assertIn("disabled", r.tried[0]["detail"])

    def test_network_tts_is_blocked_unless_explicitly_enabled(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DUCO_ALLOW_NETWORK_TTS", None); os.environ.pop("DUCO_TTS", None)
            with self.assertRaises(RuntimeError) as cm:
                tts._engine_gtts("hi", self.d / "x.wav", self.d)
        self.assertIn("privacy", str(cm.exception))

    @unittest.skipUnless(tts.available_engines() and set(tts.available_engines()) - {"gtts"}, "no offline TTS engine on this machine")
    def test_real_engine_produces_valid_audio(self):
        r = tts.synthesize("Your insurer will pay first. You pay about sixty six thousand five hundred rupees.", self.d)
        self.assertTrue(r.ok, r.tried)
        self.assertTrue(tts.validate_audio(r.path)[0])


class TestRelativePaths(unittest.TestCase):
    @unittest.skipUnless(set(tts.available_engines()) - {"gtts"}, "no offline TTS engine on this machine")
    def test_relative_output_dir_works(self):
        """Regression: engines run in a temp cwd, so a relative out_dir (the CLI default 'output/') used to lose the file."""
        cwd = os.getcwd()
        base = tempfile.mkdtemp()
        try:
            os.chdir(base)
            r = tts.synthesize("Your insurer will pay first, and then your second insurer will pay a part of the remaining balance. You pay a small amount yourself.", Path("rel_out"))
            self.assertTrue(r.ok, r.tried)
            self.assertTrue((Path(base) / "rel_out" / r.path.name).exists())
        finally:
            os.chdir(cwd)


class TestSpeakable(unittest.TestCase):
    def test_insurer_names_are_spoken_as_words(self):
        self.assertEqual(tts.speakable("Insurer1 pays, then Insurer2."), "Insurer one pays, then Insurer two.")

    def test_browser_player_has_sentences_and_spoken_form(self):
        html = speak_html.render("Insurer1 pays first. You pay a little.")
        self.assertIn("Insurer one pays first.", html)       # spoken version
        self.assertIn("Insurer1 pays first.", html)          # shown version
        self.assertIn("speechSynthesis", html)


if __name__ == "__main__":
    unittest.main()
