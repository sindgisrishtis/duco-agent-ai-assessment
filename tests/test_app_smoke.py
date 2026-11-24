"""Smoke test of app.py against a recording FAKE `streamlit` module (the real package is not needed to run the suite).

It executes the real script top-to-bottom for every rerun, scripts button presses, and follows st.rerun() the way Streamlit does:
upload page -> 'Use sample case' -> review checkpoint -> 'Approve and calculate' -> results (all 7 tabs rendered).
It proves the UI code paths and the integration with the backend; it does NOT prove real Streamlit rendering.
"""
import runpy
import sys
import types
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

APP = Path(__file__).resolve().parent.parent / "app.py"


class Rerun(Exception):
    pass


_ST = None   # the active FakeStreamlit; layout objects (columns, tabs, sidebar...) delegate widget calls to it


class Ctx:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def __getattr__(self, n):
        if n.startswith("__"): raise AttributeError(n)
        return getattr(_ST, n)


class FakeStreamlit(types.ModuleType):
    def __init__(self):
        global _ST
        super().__init__("streamlit")
        _ST = self
        self.calls, self.session_state, self.pressed = Counter(), {}, set()
        self.sidebar, self.html, self.texts, self.downloads = Ctx(), [], [], []
        self.column_config = SimpleNamespace(**{n: (lambda *a, **k: None) for n in ("TextColumn", "NumberColumn", "SelectboxColumn")})
        comp = types.ModuleType("streamlit.components"); v1 = types.ModuleType("streamlit.components.v1")
        v1.html = lambda html, **k: self.html.append(html)
        comp.v1, self.components = v1, comp
        sys.modules.update({"streamlit": self, "streamlit.components": comp, "streamlit.components.v1": v1})

    def __getattr__(self, name):
        if name.startswith("__"): raise AttributeError(name)
        def f(*a, **k):
            self.calls[name] += 1
            if a and isinstance(a[0], str) and name in ("markdown", "write", "warning", "info", "error", "success", "caption", "metric", "subheader"):
                self.texts.append(a[0])
            return Ctx()
        return f

    # widgets with real return values
    def button(self, label, **k): self.calls["button"] += 1; return label in self.pressed and not k.get("disabled")
    def download_button(self, label, data, **k): self.calls["download_button"] += 1; self.downloads.append((label, len(data))); return False
    def file_uploader(self, *a, **k): self.calls["file_uploader"] += 1; return None
    def text_input(self, label, value="", **k): return value
    def text_area(self, label, value="", **k): return value
    def number_input(self, label, min_value=None, max_value=None, value=0, *a, **k): return value
    def slider(self, label, min_value=None, max_value=None, value=0, *a, **k): return value
    def selectbox(self, label, options, index=0, **k): self.calls["selectbox"] += 1; return list(options)[index]
    def multiselect(self, label, options, default=None, **k): return default if default is not None else []
    def checkbox(self, *a, **k): return False
    def data_editor(self, data, **k): self.calls["data_editor"] += 1; return data
    def columns(self, spec, **k): return [Ctx() for _ in range(spec if isinstance(spec, int) else len(spec))]
    def tabs(self, labels): return [Ctx() for _ in labels]
    def rerun(self): raise Rerun()
    def set_page_config(self, **k): self.calls["set_page_config"] += 1


class TestAppSmoke(unittest.TestCase):
    def run_script(self, st, presses=()):
        st.pressed = set(presses)
        for _ in range(6):                      # follow reruns like Streamlit does
            try:
                runpy.run_path(str(APP), run_name="__main__")
                return
            except Rerun:
                st.pressed = set()
        self.fail("too many reruns")

    def test_full_workflow(self):
        saved = {k: sys.modules.get(k) for k in ("streamlit", "streamlit.components", "streamlit.components.v1")}
        st = FakeStreamlit()
        try:
            self.run_script(st)
            self.assertEqual(st.session_state["stage"], "upload")
            self.assertIn("Four inputs are needed", " ".join(st.texts))

            self.run_script(st, presses={"Use sample case"})
            self.assertEqual(st.session_state["stage"], "review")
            self.assertEqual(st.session_state["sess"].stage, "review")
            self.assertGreater(st.calls["data_editor"], 0)          # editable extracted fields rendered
            self.assertTrue(any("Human-review checkpoint" in t for t in st.texts))

            self.run_script(st, presses={"✅ Approve and calculate"})
            self.assertEqual(st.session_state["stage"], "complete")
            sess = st.session_state["sess"]
            self.assertEqual(str(sess.headline()["oop"]), "66500.00")
            self.assertEqual(len(st.html), 2)                        # browser read-aloud player + interactive Sankey
            self.assertTrue(any("speechSynthesis" in h for h in st.html))
            self.assertTrue(any("Cost flow diagram" in h for h in st.html))
            labels = [d[0] for d in st.downloads]
            self.assertTrue(any("primary insurer" in l for l in labels) and any("zip" in l for l in labels))
            self.assertGreaterEqual(len([l for l in labels if l.startswith("⬇")]), 7)
            joined = " ".join(st.texts)
            self.assertIn("mock", joined.lower())                    # disclaimer visible on results
        finally:
            for k, v in saved.items():
                if v is None: sys.modules.pop(k, None)
                else: sys.modules[k] = v


if __name__ == "__main__":
    unittest.main()
