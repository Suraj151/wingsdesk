import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import config as config_loader
from wingsdesk.desktop import first_run as setup


class FirstRun(unittest.TestCase):
    def test_cancel_then_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tool = root / 'codex'
            tool.touch(mode=0o700)
            with patch.object(setup.deps, 'TOOLS', root / '.tools'), patch.object(
                setup.deps, 'detect', return_value={'codex': None}
            ), patch.object(setup.deps, 'install', return_value=str(tool)) as install, patch.object(
                setup.deps, 'works', return_value=True
            ), patch.object(config_loader, 'ROOT', root), patch.dict(os.environ, PATH=os.defpath):
                self.assertFalse(setup.prepare(print, lambda names: False))
                install.assert_not_called()
                self.assertFalse(config_loader.desktop_tools())
                self.assertTrue(setup.prepare(print, lambda names: names == ['codex']))
                self.assertEqual(config_loader.desktop_tools(), {'codex': str(tool)})
                tool.unlink()
                self.assertFalse(config_loader.desktop_tools())


class MissingTools(unittest.TestCase):
    """A computer without Claude Code and Codex: the installation must end with the icon and the command, or say why not."""
    def install(self, *flags, child):
        import contextlib
        import io
        import sys
        from wingsdesk.desktop import installer
        made, out = [], io.StringIO()
        def run(cmd, **_):
            code = child if "wingsdesk.desktop.first_run" in cmd else 0
            return __import__("subprocess").CompletedProcess(cmd, code)
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "argv", ["install", "--here", *flags]), \
                patch.object(installer, "ENV", Path(tmp)), patch.object(installer.subprocess, "run", run), \
                patch.object(installer.venv, "create"), patch.object(installer, "dedicated_room"), \
                patch("wingsdesk.desktop.sandbox.check_codex"), patch("wingsdesk.approvals.setup.refresh_alerts"), \
                patch.object(installer, "shortcut", lambda *a, **k: made.append(a) or Path(tmp) / "icon"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = installer.main() or 0
            except SystemExit as end:
                code = end.code
        return code, len(made), out.getvalue()

    def test_without_a_window_it_finishes(self):
        code, icons, text = self.install("--no-launch", child=setup.TOOLS_MISSING)
        self.assertEqual((code, icons), (0, 1), text)

    def test_a_setup_that_was_closed_or_crashed_says_how_to_go_on(self):
        for flags in ((), ("--no-launch",)):
            for child, wanted in ((1, 1), (2, 2), (-9, 1), *(() if flags else ((setup.TOOLS_MISSING, setup.TOOLS_MISSING),))):
                with self.subTest(flags=flags, child=child):
                    code, icons, text = self.install(*flags, child=child)
                    self.assertEqual((code, icons), (wanted, 0), text)
                    self.assertIn("Run the installation again", text)

    def test_the_missing_tools_are_named(self):
        import contextlib
        import io
        import sys
        out = io.StringIO()
        with patch.object(sys, "argv", ["first_run", "--no-launch"]), contextlib.redirect_stdout(out), patch.object(
                setup.deps, "detect", return_value={"claude": "/c", "codex": None, "tmux": None}):
            self.assertEqual(setup.main(), setup.TOOLS_MISSING)
        self.assertIn("Still missing: codex, tmux.", out.getvalue())

    def test_a_broken_tool_is_an_error_and_says_so(self):
        import contextlib
        import io
        import sys
        out = io.StringIO()
        with patch.object(sys, "argv", ["first_run", "--no-launch"]), contextlib.redirect_stderr(out), patch.object(
                setup.deps, "detect", return_value={"codex": "/x"}), patch.object(setup.deps, "works", return_value=False):
            self.assertEqual(setup.main(), 1)
        self.assertIn("codex did not start", out.getvalue())


class ApprovalOfferTests(unittest.TestCase):
    def test_never_offered_unattended(self):
        from wingsdesk.desktop import first_run as desktop_first_run
        self.assertFalse(desktop_first_run.offer_approvals(no_launch=True))

    @patch.dict(os.environ, WINGSDESK_UPDATING="1")
    def test_update_never_waits_for_approval_setup(self):
        from wingsdesk.approvals import setup as desktop_setup
        with patch.object(desktop_setup, "available", return_value=True), patch.object(
                desktop_setup, "MARKER", Path("/nonexistent/marker")):
            self.assertFalse(setup.offer_approvals())

    @patch.dict(os.environ, WINGSDESK_UPDATING="")
    def test_offered_once_on_capable_desktop(self):
        from unittest import mock
        from wingsdesk.desktop import first_run as desktop_first_run
        from wingsdesk.approvals import setup as desktop_setup
        with mock.patch.object(desktop_setup, "available", return_value=True):
            with mock.patch.object(desktop_setup, "MARKER", Path("/nonexistent/marker")):
                self.assertTrue(desktop_first_run.offer_approvals())
            with mock.patch.object(desktop_setup, "MARKER", Path(__file__)):  # an existing file
                self.assertFalse(desktop_first_run.offer_approvals())
        with mock.patch.object(desktop_setup, "available", return_value=False):
            self.assertFalse(desktop_first_run.offer_approvals())
