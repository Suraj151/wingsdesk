"""Every window of the app starts from the base classes in theme.py, so all of them follow the chosen theme."""
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OneTheme(unittest.TestCase):
    def test_no_window_starts_from_the_plain_qt_classes(self):
        for path in (ROOT / "wingsdesk").rglob("*.py"):
            if path.name == "theme.py":
                continue
            with self.subTest(path.name):
                code = re.sub(r'"[^"\n]*"', '""', path.read_text("utf-8"))
                self.assertNotRegex(code, r"(?<!platform\.)\bQ(Dialog|MessageBox|FileDialog|InputDialog|ColorDialog)\b")
                self.assertNotRegex(code, r"dialog\.setStyleSheet|setPalette")

    def test_only_plain_colours_reach_a_style_sheet(self):
        try:
            from wingsdesk.desktop.theme import DARK, colors, contrast, style_sheet
        except ImportError:
            self.skipTest("needs the desktop packages")
        good = DARK.split("|")
        self.assertEqual(colors(DARK), good)
        for bad in ("", None, 5, DARK + "|#000000", DARK.replace("#14141f", "red"), DARK.replace("#14141f", "#14141f;"),
                    "|".join(["#14141f\n"] + good[1:])):
            self.assertIsNone(colors(bad))
        self.assertNotIn("%(", style_sheet(good))
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21)

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_windows_in_all_six_themes(self):
        try:
            import PySide6.QtWebEngineWidgets  # noqa: F401
        except ImportError:
            self.skipTest("needs the desktop packages")
        run = subprocess.run([sys.executable, "-B", "qa/window_theme.py"], cwd=ROOT, capture_output=True, text=True,
                             timeout=90, env=dict(os.environ, QT_QPA_PLATFORM="offscreen",
                                                  # Without a real screen Chromium's graphics process loses its context and crashes.
                                                  QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu"))
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        self.assertIn("Six themes, accent, dialogs, frame", run.stdout, run.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
