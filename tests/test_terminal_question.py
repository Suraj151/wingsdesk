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
