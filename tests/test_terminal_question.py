import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from wingsdesk.agents import overview
from wingsdesk.approvals import requests
from wingsdesk.desktop import ui


MENU = """Teach auto mode about your environment?
Auto mode works better when it knows your environment. Takes about a minute.
❯ 1. Yes
  2. Not now
  3. Don't show again

enter to confirm · esc to cancel
"""


REFUSED = """› use mcp to read #general - you're mentioned, take appropriate action and res…

■ failed to load workspace requirements: invalid configuration at /home/
ewings/.codex/config.toml:23:14
                                             ⚠ weekly limit: 14% left · /status
─────────────────────────────
› Ask Codex to do anything
─────────────────────────────
  GPT-6.3-Astra low · ~/room · use mcp to read #general
  ← for agents · ? for shortcuts      ⚠ 2 warnings · f2 to view
"""


class Errors(unittest.TestCase):
    """20 Dec 2026: Codex refused its settings for ten minutes and the app said nothing."""

    def test_the_error_is_shown_in_its_own_words(self):
        self.assertEqual(requests.terminal_error("codex", REFUSED), "failed to load workspace requirements: "
                         "invalid configuration at /home/ewings/.codex/config.toml:23:14")
        self.assertEqual(requests.terminal_error("claude", "● API Error: 529 Overloaded\n\n─────\n❯ \n─────\n"), "API Error: 529 Overloaded")

    def test_an_error_that_is_over_is_not_shown(self):
        start = REFUSED.split("─────")[0]
        for pane in (start + "› go on\n\n• Working (3s • esc to interrupt)\n" + REFUSED[len(start):],
                     start + "› go on\n\n• Done.\n\n─────\n› Ask Codex to do anything\n",
                     start + "• Done.\n\n─────\n› Ask Codex to do anything\n",
                     REFUSED.replace("failed to load", "Conversation interrupted - tell the model")
                     .replace("■ Conversation interrupted - tell the model workspace", "■ Conversation interrupted"),
                     "the word ■ error inside a line", ""):
            self.assertEqual(requests.terminal_error("codex", pane), "", pane)

    def test_keys_stay_in_the_terminal(self):
        pane = REFUSED.replace("workspace requirements", "token=abc")
        self.assertEqual(requests.terminal_error("codex", pane), "Details are in its terminal.")

    def test_overview_and_notification(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(overview.approvals, "screen", return_value=REFUSED), \
                patch("wingsdesk.agents.codex_overview.snapshot", return_value={"state": "idle"}):
            config = {"server": {"data_dir": folder}, "agents": {"codex": {"command": "codex", "cwd": folder}}}
            names = {"codex": {"base": "codex", "label": "Codex"}}
            row = overview.collect(config, names, {"codex": {"available": True, "label": "Codex"}})["agents"][0]
            self.assertEqual(row["state"], "failed")
            self.assertIn("config.toml:23:14", row["error"])
            busy = overview.collect(config, names, {"codex": {"available": True, "busy": True}})["agents"][0]
            self.assertNotIn("error", busy)
        snap = ui.parse_overview({"agents": [row]})
        self.assertEqual(ui.Notifier().changes(snap), ["Codex · Stopped with an error. Check the terminal."])

    @unittest.skipUnless(shutil.which("tmux"), "needs tmux")
    def test_a_folder_left_from_an_earlier_start_hides_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name in ("data/tmux-codex", "usual"):
                (folder / name).mkdir(parents=True)
            env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
            env["TMUX_TMPDIR"] = str(folder / "usual")
            with patch.dict(os.environ, env, clear=True):
                subprocess.run(["tmux", "new-session", "-d", "-s", "wingsdesk-codex", "printf 'Go on? [y/n] '; sleep 30"], check=True)
                try:
                    until = time.monotonic() + 5
                    while not (seen := requests.visible_request("codex", requests.screen(folder / "data", "codex", "codex", single=True))) and time.monotonic() < until:
                        time.sleep(.1)
                finally:
                    subprocess.run(["tmux", "kill-server"], check=False)
            self.assertEqual(seen, requests.QUESTION)


    def test_a_terminal_of_another_installation_is_never_read(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
                patch.object(requests.subprocess, "run", return_value=SimpleNamespace(stdout=b"Go on? [y/n] ")) as run:
            os.environ.pop("TMUX_TMPDIR", None)
            self.assertEqual(requests.screen(folder, "claude", "codex"), "")
            run.assert_not_called()
            with patch("wingsdesk.desktop.terminal.target", return_value=SimpleNamespace(identity=b"1 $0 %0 2")):
                self.assertEqual(requests.screen(folder, "codex", "codex"), "", "another program has this pane now")
                run.side_effect = [SimpleNamespace(stdout=b"1 $0 %0 2\n"), SimpleNamespace(stdout=b"Go on? [y/n] ")]
                self.assertEqual(requests.screen(folder, "codex", "codex"), "Go on? [y/n] ")


class Questions(unittest.TestCase):
    def test_codex_access_overlay_is_a_question_only(self):
        from wingsdesk.approvals.codex_live_permissions import _full_warning
        from tests.test_live_permissions import FULL_WARNING
        overlay = FULL_WARNING.replace("When Codex", "Po   When Codex").replace(
            "approval.", "approval.     and")
        self.assertFalse(_full_warning(overlay))
        for screen in (FULL_WARNING, overlay, overlay + "\nGPT-6 · default",
                       overlay.replace("› 1.", "1.").replace("2. Cancel", "› 2. Cancel")):
            self.assertEqual(requests.visible_request("codex", screen), requests.QUESTION)
            self.assertIsNone(requests.parse_prompt("codex", screen))
        for screen in (overlay + "\nWorking", overlay.replace("2. Cancel", "other"),
                       overlay.replace("› 1.", "1."), "Enable full access?"):
            self.assertIsNone(requests.visible_request("codex", screen))
        self.assertIsNone(requests.visible_request("claude", overlay))

    def test_codex_overlay_with_highlight_and_wrapped_status(self):
        from wingsdesk.approvals.codex_live_permissions import _full_warning
        screen = """co  Enable full access?
Al  When Codex runs with full access, it can edit any file on your   of
ag  computer and run commands with network, without your approval.    be
ac  Exercise caution when enabling full access. This significantly
    increases the risk of data loss, leaks, or unexpected behavior.
    1. Yes, continue anyway  Apply full access for this session
Co  2. Cancel                Go back without enabling full access    972)
in  enter select · esc back

─────────────────────────────────────────────────
› Ask Codex to do anything
─────────────────────────────────────────────────
GPT-6 · room · a long title
 · another line · Main [default]"""
        for pane in (screen, screen.replace("› ", ""), screen.replace("    1.", "  › 1.")):
            self.assertEqual(_full_warning(pane), "› 1." in pane)
            self.assertEqual(requests.visible_request("codex", pane), requests.QUESTION)
            self.assertIsNone(requests.parse_prompt("codex", pane))
        for stale in (screen + "\nWorking", screen.replace("Apply full access", "Other"),
                      screen.replace("Go back without enabling", "Something else")):
            self.assertIsNone(requests.visible_request("codex", stale))

    def test_live_controls_only(self):
        for screen in (MENU, MENU.replace(' · ', ' ·\n'), 'Proceed? [Y/n]', 'Your choice:',
                       'Which folder?\n 1. A\n❯ 2. B', 'Enter to select · Esc to cancel',
                       'Enter to select · ↑/↓ to navigate · Esc to cancel',
                       'Enter to select · Tab/Arrow keys to navigate · Esc to cancel',
                       '↑/↓ to navigate · enter to confirm'):
            self.assertEqual(requests.visible_request("claude", screen), requests.QUESTION)
            self.assertIsNone(requests.parse_prompt("claude", screen))
        for screen in (MENU + "Working", MENU + "❯ ", "Question?", "esc to interrupt", "enter to send · esc to cancel", "1. First\n2. Second",
                       "❯ summarize this question?", "user: enter to confirm · esc to cancel"):
            self.assertIsNone(requests.visible_request("claude", screen))

    def test_notification_lifecycle_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "wingsdesk.agents.claude_account.active_prompt", return_value=MENU
        ) as capture, patch("wingsdesk.agents.claude_overview.snapshot", return_value={"state":"idle"}):
            def poll():
                result = overview.collect({"agents":{"claude":{"command":"claude"}}, "server":{"data_dir":tmp}},
                                          {"claude":{"base":"claude"}}, {"claude":{"available":True}})
                # No words of our own for it: its last lines are shown, but only on this computer's own page.
                self.assertEqual("environment" in json.dumps(result), result["agents"][0]["state"] == "question")
                self.assertNotIn("approval", result["agents"][0])
                return ui.parse_overview(result)
            notifier = ui.Notifier()
            snap = poll()
            self.assertEqual(snap.agents[0].state, "question")
            self.assertEqual(notifier.changes(snap), ["claude needs your answer. Open the terminal."])
            self.assertNotIn("environment", str(snap))
            self.assertEqual(notifier.terminal_target, "claude")
            self.assertEqual(notifier.changes(poll()), [])
            capture.return_value = MENU + "Done"
            self.assertEqual(notifier.changes(poll()), [])
            capture.return_value = MENU
            self.assertEqual(len(notifier.changes(poll())), 1)

    def test_tray_click_ignores_answered_question(self):
        tray = Mock(_notice_target="claude", _terminal_target="claude", _account_notice=False)
        tray._ui.server_url = "http://localhost:8300"
        agent = ui.Agent("claude", "Claude", "question")
        tray._ui.snapshot = ui.Snapshot([agent], ok=True)
        run = tray._ui.window.native.webview.page.return_value.runJavaScript
        ui._Tray._clicked(tray)
        self.assertIn('answer("claude")', run.call_args.args[0])
        tray._notice_target = tray._terminal_target = "claude"
        agent.state = "idle"
        ui._Tray._clicked(tray)
        self.assertEqual(run.call_count, 1)
