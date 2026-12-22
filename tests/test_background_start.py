"""An agent starts without a terminal window. The app shows its terminal only if it needs the owner."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

CLAUDE = "✻ Welcome\n\n────────\n❯ Try \"fix typecheck errors\"\n────────\n  ? for shortcuts"
CODEX = ">_ OpenAI Codex\n\n› Ask Codex to do anything\n\n  100% context left"


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
class BackgroundStart(unittest.TestCase):
    def setUp(self):
        from qtpy import QtWidgets
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.ui = SimpleNamespace(data_dir=self.folder, quitting=False, window=SimpleNamespace(native=None),
                                  stop_bridge=SimpleNamespace(terminal=Mock()))

    def test_input_line(self):
        from wingsdesk.desktop.background_start import waits_for_input as ready
        self.assertTrue(ready("claude", CLAUDE))
        self.assertTrue(ready("claude", "── Task (Branch) ─\n❯\n────────\nauto mode on"))
        self.assertTrue(ready("codex", CODEX))
        for provider, screen in (
                ("claude", ""), ("codex", "Starting…"),
                ("claude", "Trust this folder?\n ❯ No, exit\n   Yes, I trust this folder\n enter to confirm · esc to cancel"),
                ("claude", "Select login method:\n ❯ 1. Claude account with subscription\n   2. Anthropic Console account"),
                ("codex", "› 1. Sign in with ChatGPT\n  2. Provide your own API key\n  Press enter to continue"),
                ("codex", "Do you trust this directory?\n› 1. Yes, continue\n  2. No, quit\n  Press enter to continue")):
            self.assertFalse(ready(provider, screen), screen)

    def run_start(self, command, seconds, found=(), screen=""):
        from wingsdesk.desktop import background_start as start
        failed = Mock()  # not on the Qt class itself: that crashes PySide
        with patch.multiple(start, live_instances=lambda d: {}, targets=lambda d: list(found), screen_of=lambda d, t: screen, READY=1):
            start.start_background(self.ui, "codex", command)
            item = next(iter(self.ui.starting))
            item.failed = failed
            end = time.monotonic() + seconds
            while time.monotonic() < end and self.ui.starting:
                self.app.processEvents()
                time.sleep(.02)
            if item.process.poll() is None:
                item.process.kill()
            item.process.wait()
        del item.failed
        return item, failed

    def test_ready_agent_opens_nothing(self):
        agent = SimpleNamespace(name="codex", provider="codex")
        item, failed = self.run_start(["sleep", "20"], 5, [agent], CODEX)
        self.assertFalse(self.ui.starting)
        self.ui.stop_bridge.terminal.emit.assert_not_called()
        failed.assert_not_called()

    def test_question_opens_its_terminal_once(self):
        agent = SimpleNamespace(name="codex-2", provider="codex")
        self.run_start(["sleep", "20"], 6, [agent], "› 1. Sign in\n  Press enter to continue")
        self.ui.stop_bridge.terminal.emit.assert_called_once_with("codex-2")

    def test_failed_start_is_told_with_its_words(self):
        from wingsdesk.desktop.theme import MessageBox
        item, failed = self.run_start([sys.executable, "-c", "print('  no such model'); raise SystemExit(1)"], 6)
        failed.assert_called_once()
        self.assertEqual(Path(item.log).stat().st_mode & 0o777, 0o600)
        with patch.object(MessageBox, "exec") as shown, patch.object(MessageBox, "setInformativeText") as text:
            item.failed()
        shown.assert_called_once()
        self.assertIn("no such model", text.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
