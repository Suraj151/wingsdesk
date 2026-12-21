import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wingsdesk.desktop import main as desktop  # noqa: E402
from wingsdesk.desktop.rooms import StartupError  # noqa: E402

ALL = {"tmux": "/t", "claude": "/c", "codex": "/x"}


class EnsureToolsTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("WINGSDESK_SKIP_TOOL_CHECK", None)

    def test_all_present_runs_nothing(self):
        calls = []
        desktop.ensure_tools(lambda: dict(ALL), required=tuple(ALL), run=lambda *a, **k: calls.append(a))
        self.assertEqual(calls, [])

    def test_missing_tool_runs_setup_and_succeeds_after_repair(self):
        state = {"tools": {"tmux": "/t", "claude": "/c"}}
        calls = []

        def run(cmd, **kwargs):
            calls.append(cmd)
            state["tools"] = dict(ALL)
            return SimpleNamespace(returncode=0)

        desktop.ensure_tools(lambda: dict(state["tools"]), run=run, required=tuple(ALL))
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][-1].endswith("wingsdesk.desktop.first_run"))

    def test_cancelled_setup_raises_clear_error(self):
        with self.assertRaisesRegex(StartupError, "codex"):
            desktop.ensure_tools(lambda: {"tmux": "/t", "claude": "/c"}, required=tuple(ALL),
                                 run=lambda *a, **k: SimpleNamespace(returncode=2))

    def test_setup_ok_but_tool_still_missing_raises(self):
        with self.assertRaisesRegex(StartupError, "claude"):
            desktop.ensure_tools(lambda: {"tmux": "/t", "codex": "/x"}, required=tuple(ALL),
                                 run=lambda *a, **k: SimpleNamespace(returncode=0))

    def test_default_required_matches_platform_names(self):
        from wingsdesk.desktop import deps as desktop_deps
        present = {name: "/p" for name in desktop_deps.NAMES}
        desktop.ensure_tools(lambda: dict(present), run=lambda *a, **k: self.fail("ran setup"))

    def test_skip_env(self):
        os.environ["WINGSDESK_SKIP_TOOL_CHECK"] = "1"
        desktop.ensure_tools(lambda: {}, run=lambda *a, **k: self.fail("ran setup"))


class DialogWidthTests(unittest.TestCase):
    def test_widen_dialogs_idempotent(self):
        from wingsdesk.desktop import ui as desktop_ui

        class App:
            sheet = "QWidget { color: red; }"
            def styleSheet(self): return self.sheet
            def setStyleSheet(self, s): self.sheet = s

        app = App()
        desktop_ui.widen_dialogs(app)
        desktop_ui.widen_dialogs(app)
        self.assertEqual(app.sheet.count(desktop_ui.DIALOG_STYLE), 1)
        self.assertIn("color: red", app.sheet)
        desktop_ui.widen_dialogs(None)


if __name__ == "__main__":
    unittest.main()


class EarlyEnvironmentTests(unittest.TestCase):
    def test_before_desktop_tools(self):
        with patch.dict(os.environ), patch.object(sys, "platform", "linux"):
            os.environ.pop("LIBVA_MESSAGING_LEVEL", None)
            with patch("wingsdesk.server.config.desktop_tools", side_effect=SystemExit):
                with self.assertRaises(SystemExit):
                    desktop.main()
            self.assertEqual(os.environ.get("LIBVA_MESSAGING_LEVEL"), "1")

    def test_preserve_user_setting_and_other_platforms(self):
        env = {"LIBVA_MESSAGING_LEVEL": "0"}
        desktop.prepare_video_environment(env, "linux")
        self.assertEqual(env["LIBVA_MESSAGING_LEVEL"], "0")
        for platform in ("darwin", "win32"):
            env = {}
            desktop.prepare_video_environment(env, platform)
            self.assertEqual(env, {})


class PageGcFlagTests(unittest.TestCase):
    def test_adds_expose_gc_and_keeps_existing_flags(self):
        env = {"QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"}
        desktop.enable_page_gc(env)
        desktop.enable_page_gc(env)
        self.assertEqual(env["QTWEBENGINE_CHROMIUM_FLAGS"], "--disable-gpu --js-flags=--expose-gc")

    def test_respects_user_js_flags(self):
        env = {"QTWEBENGINE_CHROMIUM_FLAGS": "--js-flags=--max-old-space-size=512"}
        desktop.enable_page_gc(env)
        self.assertEqual(env["QTWEBENGINE_CHROMIUM_FLAGS"], "--js-flags=--max-old-space-size=512")

    def test_empty_env(self):
        env = {}
        desktop.enable_page_gc(env)
        self.assertEqual(env["QTWEBENGINE_CHROMIUM_FLAGS"], "--js-flags=--expose-gc")
