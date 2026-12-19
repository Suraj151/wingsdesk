import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wingsdesk.approvals import codex_live_permissions as codex
from wingsdesk.desktop import compact as actions

MENU = """Update Model Permissions
  1. Ask for approval     Workspace
  2. Approve for me       Ask as needed
  3. Full Access          Use with caution
› 4. Read Only (current)  Read workspace
  enter select · esc back"""
WARNING = "Enable full access?\n1. Yes, continue anyway  Apply full access for this session\nenter select · esc back"


class LiveTests(unittest.TestCase):
    def test_mapping_and_changed_menu(self):
        for mode, number in zip(codex.MODES, "1234"):
            self.assertEqual(codex.selection(MENU, mode), number)
        self.assertEqual(codex.selection(MENU.replace("3.", "7."), "full"), "7")
        for other in (WARNING, MENU.replace("Read Only", "Other"), MENU.replace("3.", "2."),
                      MENU + "\n› draft", MENU.replace("Full Access", "Full Access denied")):
            self.assertIsNone(codex.selection(other, "full"))
        self.assertTrue(codex.menu_open(MENU))
        self.assertTrue(codex.menu_open(WARNING))
        self.assertFalse(codex.menu_open("› ready"))

    def test_full_warning_never_accepted(self):
        with patch("wingsdesk.desktop.compact.send_slash", return_value="sent"), \
                patch("wingsdesk.agents.wrapper_unix._owned_pane", return_value="%7"), \
                patch("wingsdesk.approvals.codex_live_permissions.time.sleep"), \
                patch("wingsdesk.approvals.codex_live_permissions.subprocess.check_output", side_effect=[
                    b"codex 0 0", MENU.encode(), b"codex 0 0", MENU.encode(), b"codex 0 0", WARNING.encode()]), \
                patch("wingsdesk.approvals.codex_live_permissions.subprocess.run") as run:
            self.assertEqual(codex.apply_mode(b"owner", "full"), "confirm")
            run.assert_called_once_with(["tmux", "send-keys", "-t", "%7", "-l", "3"], check=True, timeout=.75)

    def test_permissions_do_not_trigger_compaction(self):
        with tempfile.TemporaryDirectory() as d:
            ticket = Path(d) / "test.sessions"
            ticket.write_text("a"*32)
            callback = Mock(return_value="confirm")
            request = ticket.with_suffix(".permissions")
            for payload in ("b"*32 + ":" + "c"*32 + ":full", "a"*32 + ":" + "c"*32 + ":x;cmd"):
                request.write_text(payload)
                actions.consume(ticket, callback, permissions=True)
                callback.assert_not_called()
            request.write_text("a"*32 + ":" + "c"*32 + ":full")
            actions.consume(ticket, callback)
            callback.assert_not_called()
            actions.consume(ticket, callback, permissions=True)
            callback.assert_called_once_with("full")
            self.assertEqual(ticket.with_suffix("."+"c"*32).read_text(), "confirm")

    def test_unknown_action(self):
        self.assertEqual(codex.apply_mode(b"", "send-keys"), "unavailable")
        self.assertEqual(actions.send_slash(b"", "codex", "/exit"), "unavailable")


FULL_WARNING = """  Enable full access?
  When Codex runs with full access, it can edit any file on your
  computer and run commands with network, without your approval.
  Exercise caution when enabling full access. This significantly
  increases the risk of data loss, leaks, or unexpected behavior.

› 1. Yes, continue anyway  Apply full access for this session
  2. Cancel                Go back without enabling full access
  enter select · esc back

› Ask Codex to do anything"""


class DesktopConfirmationTests(unittest.TestCase):
    def test_warning_must_match(self):
        self.assertTrue(codex._full_warning(FULL_WARNING))
        for screen in (MENU, WARNING, FULL_WARNING.replace("1.", "2."),
                       FULL_WARNING.replace("› 1.", "1.").replace("2.", "› 2."),
                       FULL_WARNING.replace("this session", "all sessions"),
                       FULL_WARNING.replace("enter select", "enter accept")):
            self.assertFalse(codex._full_warning(screen))

    def test_changed_session_or_screen_never_receives_keys(self):
        for valid, second in [(False, FULL_WARNING), (True, MENU)]:
            with patch("wingsdesk.agents.wrapper_unix._owned_pane", return_value="%7"), \
                    patch.object(codex.time, "sleep"), \
                    patch.object(codex.subprocess, "check_output", side_effect=[
                        b"codex 0 0", FULL_WARNING.encode(), b"codex 0 0", second.encode()]), \
                    patch.object(codex.subprocess, "run") as send:
                current = Mock(side_effect=[True, valid])
                self.assertEqual(codex.confirm_full(b"owner", current), "unconfirmed")
                send.assert_not_called()

    def test_confirm_once_on_verified_warning(self):
        with patch("wingsdesk.agents.wrapper_unix._owned_pane", return_value="%7"), \
                patch.object(codex.time, "sleep"), \
                patch.object(codex.subprocess, "check_output", side_effect=[
                    b"codex 0 0", FULL_WARNING.encode(), b"codex 0 0", FULL_WARNING.encode(),
                    b"codex 0 0", b"Permission selection requested: Full Access"]), \
                patch.object(codex.subprocess, "run") as send:
            self.assertEqual(codex.confirm_full(b"owner", lambda: True), "sent")
            send.assert_called_once_with(["tmux", "send-keys", "-t", "%7", "-l", "1"], check=True, timeout=.75)

    @unittest.skipUnless(__import__("os").environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_risk_acknowledgement_is_required_and_resets(self):
        from qtpy import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        observations = []
        def click():
            dialog = app.activeModalWidget()
            try:
                radios = dialog.findChildren(QtWidgets.QRadioButton)
                full = next(r for r in radios if r.text() == "Full Access")
                full.click()
                check = dialog.findChild(QtWidgets.QCheckBox)
                apply = next(b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text() == "Enable Full Access")
                observations.append(check.isVisible() and not apply.isEnabled() and not apply.isDefault())
                check.click()
                observations.append(apply.isEnabled())
                radios[0].click()
                full.click()
                observations.append(not check.isChecked() and not apply.isEnabled())
                check.click()
                apply.click()
            finally:
                if dialog.isVisible():
                    dialog.reject()
        QtCore.QTimer.singleShot(50, click)
        self.assertEqual(codex.choose(None, "test"), "full")
        self.assertEqual(observations, [True, True, True])
