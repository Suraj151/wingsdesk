import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wingsdesk.approvals import requests as approvals
from wingsdesk.agents import claude_account as account
from wingsdesk.desktop import ui as desktop_ui
from wingsdesk.desktop.agents import control_path
from wingsdesk.desktop.sessions import Switch


def sample(index=2):
    choices = ["Exit Claude Code", "Change login", "Copy to b@example.org and continue",
               "Continue, and don't ask again for a@example.org →\n b@example.org"]
    choices[index] = "❯ " + choices[index]
    return ("Unrelated earlier output\nThis session belongs to another account\n"
            "Started as    a@example.org\nLogged in as   b@example.org\n"
            + "\n".join(choices) + "\nenter to confirm · esc to exit\n")


class AccountTests(unittest.TestCase):
    def test_notice_is_private(self):
        self.assertEqual(approvals.parse_prompt("claude", sample()), account.NOTICE)
        self.assertNotIn("@", account.NOTICE)
        self.assertIsNone(approvals.parse_prompt("claude", sample() + "new output"))
        self.assertIsNone(approvals.parse_prompt("codex", sample()))
        self.assertNotIn("@", repr(account.parse(sample())))
        snap = desktop_ui.parse_overview([dict(name="claude", state="approval", account_choice=True)])
        notifier = desktop_ui.Notifier()
        self.assertIn("account choice", notifier.changes(snap)[0])
        self.assertEqual(notifier.changes(snap), [])

    def test_unknown_prompt_is_never_confirmed(self):
        for altered in (sample().replace("❯", ""), sample().replace("Exit", "❯ Exit"),
                        sample().replace("Copy to b", "Copy to c"), sample() + "tool output",
                        sample().replace("Change login", "Unknown"), sample().replace("esc to exit", "")):
            self.assertIsNone(account.parse(altered))

    @patch("wingsdesk.agents.claude_account.time.sleep")
    def test_only_one_time_option_can_receive_enter(self, sleep):
        for index in range(4):
            target = Mock()
            selected = [index]
            def key(value):
                if value == "Enter":
                    self.assertEqual(selected[0], 2)
                else:
                    selected[0] += 1 if value == "Down" else -1
            target.key.side_effect = key
            target.read.side_effect = lambda: account.parse(sample(selected[0]))
            self.assertEqual(account.copy_once(target, target.read(), lambda: True), "sent")
            self.assertEqual(sum(call.args == ("Enter",) for call in target.key.call_args_list), 1)

    def test_changed_account_or_focus_stops_input(self):
        initial = account.parse(sample())
        target = Mock()
        target.read.side_effect = [initial, account.parse(sample().replace("b@", "c@"))]
        self.assertEqual(account.copy_once(target, initial, lambda: True), "changed")
        self.assertEqual(account.copy_once(target, initial, lambda: False), "changed")
        target.key.assert_not_called()

    def test_exact_pane_and_wrapper_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            row = dict(name="renamed", state="active", base="claude", token="a" * 32)
            Path(folder, "registry.json").write_text(json.dumps({"instances": {"renamed": row}}))
            control = Mock(path=control_path(folder, row["token"]))
            control.requested.return_value = False
            switch = Switch(control, "claude", folder)
            switch.managed_pane = lambda: b"123 $2 %3 4"
            self.assertFalse(switch.requested())
            def run(*args):
                if args[0] == "display-message":
                    self.assertIn("%3", args)
                    return "123 $2 %3 4 claude 0 0"
                return sample()
            with patch.object(account.Target, "run", side_effect=run):
                target = account.Target(folder, "renamed")
                self.assertEqual(target.read().index, 2)
                self.assertEqual(approvals.visible_request("claude", approvals.screen(folder, "renamed", "claude")), account.NOTICE)
                switch.managed_pane = lambda: b"123 $2 %3 5"
                switch.requested()
                with self.assertRaises(ValueError):
                    target.read()
                switch.close()
                self.assertFalse(target.marker.exists())

    def test_claude_named_after_its_version(self):
        target = object.__new__(account.Target)
        target.pane = "%3"
        with patch.object(account.Target, "run", return_value="123 $2 %3 4 2.1.353 0 0"), \
                patch.object(account, "is_claude_command", return_value=True) as check:
            self.assertEqual(target.identify(), "123 $2 %3 4")
            check.assert_called_once_with("2.1.353", 4)
            check.return_value = False
            with self.assertRaises(ValueError):
                target.identify()

    def test_login_change_notification(self):
        ui = Mock()
        ui._stop.wait.side_effect = [False, True]
        ui._stop.is_set.return_value = False
        with patch("wingsdesk.desktop.accounts.LoginWatch") as watch:
            watch.return_value.check.return_value = [("claude", "switched")]
            desktop_ui.DesktopUi._watch_accounts(ui)
        ui.tray.login_notice.assert_called_once()
        self.assertNotIn("@", ui.tray.login_notice.call_args.args[0])

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_native_cancel_default(self):
        from qtpy import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        def dismiss():
            box = app.activeModalWidget()
            box.defaultButton().click()
        QtCore.QTimer.singleShot(10, dismiss)
        self.assertFalse(account.confirm(None, "claude", account.parse(sample())))
