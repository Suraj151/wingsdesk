import json
import tempfile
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
                self.assertNotIn("environment", json.dumps(result))
                self.assertNotIn("approval", result["agents"][0])
                return ui.parse_overview(result)
            notifier = ui.Notifier()
            snap = poll()
            self.assertEqual(snap.agents[0].state, "question")
            self.assertEqual(notifier.changes(snap), ["claude needs your answer. Open the terminal."])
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
