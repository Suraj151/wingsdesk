"""Desktop consent must be fresh and tied to the same running agent."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wingsdesk.desktop.ui import DesktopApi
from wingsdesk.desktop import agents, compact
from wingsdesk.approvals import codex_live_permissions as permissions


@unittest.skipIf(os.name == "nt", "tmux desktop only")
class ConsentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ticket = Path(folder.name) / "agent.sessions"
        self.ticket.write_text("original")
        self.ticket.with_suffix(".live-ready").touch()
        self.api = Mock()
        self.api._trusted.return_value = True
        self.api._ui.room_server.guest = False
        self.row = {"base": "codex", "token": "test"}
        self.mock(agents, "live_instances", {"codex": self.row})
        self.mock(agents, "control_path", self.ticket)
        self.mock(compact, "idle", True)
        self.submit = self.mock(compact, "submit", "confirm")
        self.target = self.mock(permissions, "full_target", b"original pane")
        self.confirm = self.mock(permissions, "confirm_full", "sent")

    def mock(self, module, key, value):
        obj = patch.object(module, key, return_value=value)
        self.addCleanup(obj.stop)
        return obj.start()

    def request(self, choice):
        def choose(name, token, future):
            future.set_result(choice)
        self.api._ui.stop_bridge.permissions.emit.side_effect = choose
        return DesktopApi._terminal_action(self.api, "codex", True)

    def test_one_confirmation_after_explicit_consent(self):
        self.assertEqual(self.request("full"), {"status": "sent", "mode": "full"})
        self.confirm.assert_called_once()
        pane, current = self.confirm.call_args.args
        self.assertEqual(pane, b"original pane")
        self.assertTrue(current())
        self.assertEqual(self.request(None), "cancelled")
        self.confirm.assert_called_once()
        self.submit.assert_called_once()

    def test_other_modes_and_unverified_target_never_confirm(self):
        self.request("ask")
        self.target.return_value = None
        self.request("full")
        self.confirm.assert_not_called()

    def test_consent_expires_on_change(self):
        self.request("full")
        current = self.confirm.call_args.args[1]
        for suffix in (".switch", ".stop"):
            marker = self.ticket.with_suffix(suffix)
            marker.touch()
            self.assertFalse(current())
            marker.unlink()
        self.row["token"] = "replacement"
        self.assertFalse(current())
        self.row["token"] = "test"
        self.target.return_value = b"replacement pane"
        self.assertFalse(current())
        self.target.return_value = b"original pane"
        self.ticket.write_text("new session")
        self.assertFalse(current())
