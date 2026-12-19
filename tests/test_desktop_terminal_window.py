"""The window with the agents' terminals, against a tmux server of its own. Never touches the user's agents."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("tmux"), "needs tmux")
class TerminalWindow(unittest.TestCase):
    def test_type_paste_resize_theme_and_close(self):
        with tempfile.TemporaryDirectory() as folder:
            for _ in range(4):  # see test_desktop_theme.py: without a screen Chromium sometimes takes the process down
                run = subprocess.run([sys.executable, "-B", "qa/terminal_window.py", folder], cwd=ROOT, capture_output=True,
                                     text=True, timeout=90, env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu"))
                if run.stdout or run.returncode >= 0:
                    break
            self.assertIn("Terminal window passed", run.stdout, run.stdout + run.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
