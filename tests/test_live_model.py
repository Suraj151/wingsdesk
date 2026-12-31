"""Offline session-switch regressions. No account or real terminal required."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wingsdesk.agents.live_model import matches, plan
from wingsdesk.desktop import compact
from wingsdesk.desktop.agents import control_path
from wingsdesk.desktop.ui import DesktopApi, parse_overview


class SessionModel(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        token = "a" * 32
        row = dict(name="claude", token=token, base="claude")
        (root / "registry.json").write_text(json.dumps({"instances": {"claude": row}}))
        self.ticket = control_path(root, token).with_suffix(".sessions")
        self.ticket.write_text("b"*32)
        self.ticket.with_suffix(".model-ready").write_text("b"*32)
        self.ui = SimpleNamespace(data_dir=root, _stop=Mock(is_set=lambda: False),
                                  stop_bridge=Mock(), snapshot=parse_overview([dict(name="claude", state="working")]))
        self.ui.stop_bridge.model.emit.side_effect = lambda name, model, future: future.set_result(True)
        self.api = DesktopApi(self.ui)
        self.api._trusted = lambda: True

    def test_busy_and_approval_then_verified_model(self):
        states = iter([dict(state="idle", approval="confirm"), dict(state="idle"),
                       dict(state="idle", model="claude-sonnet-5-5")])

        def tick(_):
            self.ui.snapshot = parse_overview([dict(name="claude", **next(states))])

        with patch("time.sleep", tick), patch.object(compact, "submit", return_value="sent") as send:
            self.assertEqual(self.api.request_model("claude", "sonnet"), "active")
            send.assert_called_once()
            self.assertEqual(send.call_args.kwargs["model"], "sonnet")
        self.assertFalse(self.api._model_pending)

        self.assertEqual(json.loads((self.ui.data_dir / "overview-claude.json").read_text())["model"], "sonnet")

    def test_terminal_choice_survives_restart_but_automatic_changes_do_not(self):
        from wingsdesk.agents import claude_telemetry_hook as hook, launch_settings as settings
        root = self.ui.data_dir
        settings.save(root, "claude", "plan", "sonnet")
        event = dict(session_id="abcd1234-5678-1234-5678-abcdef123456", hook_event_name="PostModelSwitch",
                     to_model="claude-opus-5-6[1m]", requested_model="opus")
        with patch.dict("os.environ", WINGSDESK_CLAUDE_MODEL_DIR=str(root), WINGSDESK_CLAUDE_TELEMETRY_DIR=str(root)):
            for source, requested, choice in (
                ("auto", "opus", "sonnet"), ("resume", "opus", "sonnet"),
                ("command", "opus", "opus"), ("picker", "opus", "opus"),
                ("picker", "claude-opus-5-5", "claude-opus-5-5"),
                ("picker", "claude-opus-5-6", "opus"), ("picker", "opus[1m]", "opus"),
                ("command", "claude-opus-5-6[1m]", "opus"),
                ("command", None, "default"), ("picker", None, "default"),
                ("command", "", "opus"), ("picker", "", "opus"),
                ("picker", "unknown", "sonnet"), ("picker", [], "sonnet"),
            ):
                settings.save(root, "claude", "plan", "sonnet")
                payload = dict(event, source=source, requested_model=requested)
                with patch.object(hook, "_read_stdin", return_value=(b"", payload)):
                    hook.main(["hook.py", "hook"])
                self.assertEqual(settings.read(root, "claude")["nextModel"], choice)
                self.assertEqual(settings.read(root, "claude")["preset"], "plan")
                if choice != "default":
                    self.assertIn(choice, settings.launch_args(root, "claude", ["--resume", "session"]))
                self.assertFalse((root / "overview-codex.json").exists())

            settings.save(root, "claude", "plan", "sonnet")
            unnamed = dict(event, source="command")
            del unnamed["requested_model"]
            for payload in (dict(event, source="picker", to_model="unknown"),
                            dict(event, source="command", agent_id="child"),
                            unnamed):
                with patch.object(hook, "_read_stdin", return_value=(b"", payload)):
                    hook.main(["hook.py", "hook"])
                self.assertEqual(settings.read(root, "claude")["nextModel"], "sonnet")

    def test_restart_cancels_pending(self):
        with patch("time.sleep", lambda _: self.ticket.write_text("c"*32)), patch.object(compact, "submit") as send:
            self.assertEqual(self.api.request_model("claude", "sonnet"), "cancelled")
            send.assert_not_called()

    def test_no_confirmation_no_success(self):
        self.ui.snapshot.agents[0].state = "idle"
        with patch("time.monotonic", side_effect=[0, 1, 2, 23]), patch("time.sleep"), patch.object(
                compact, "submit", return_value="sent") as send:
            self.assertEqual(self.api.request_model("claude", "sonnet"), "unconfirmed")
            send.assert_called_once()

    def test_current_opus_release_after_alias_switch(self):
        choices = ["opus", "claude-opus-5-5"]
        self.assertTrue(matches("opus", "claude-opus-5-6", choices))
        self.assertTrue(matches("opus", "claude-opus-5-6[1m]", choices))
        self.assertFalse(matches("opus", "claude-opus-5-6[1m]x", choices))
        self.assertFalse(matches("claude-opus-5-5", "claude-opus-5-6", choices))
        self.assertFalse(matches("opus", "claude-opus-5-6-extra", choices))

    def test_no_ambiguous_alias(self):
        self.assertFalse(matches("opus", "claude-opus-1", ["opus", "claude-opus-1", "claude-opus-2"]))

    def test_confirmed_model_limit_can_switch_at_an_empty_prompt(self):
        self.ui.snapshot = parse_overview([dict(name="claude", state="limited", limit_model="fable")])
        def tick(_):
            self.ui.snapshot = parse_overview([dict(name="claude", state="idle", model="claude-sonnet-5-5")])
        with patch("time.sleep", tick), patch.object(compact, "submit", return_value="sent") as send:
            self.assertEqual(self.api.request_model("claude", "sonnet"), "active")
            send.assert_called_once()

    def test_owner_and_choices(self):
        agent = dict(owner="owner", state="idle", models=["opus"], provider="claude")
        for name, choice in [("guest", "opus"), ("owner", "opus\n"), ("owner", "default")]:
            self.assertEqual(plan(agent, choice, name)[0], "refuse")
        for state in ["paused", "limited", "account_choice", "offline"]:
            self.assertNotEqual(plan(dict(agent, state=state), "opus", "owner")[0], "send")

    def test_desktop_status_only_returns_pending_names(self):
        self.api._model_pending.add("a" * 32)
        status = self.api.status()
        self.assertEqual(status["modelPending"], ["claude"])
        self.assertNotIn("a" * 32, str(status))

    def test_wrapper_replaces_stale_marker_and_retires_old_pane(self):
        from wingsdesk.desktop.sessions import Switch
        self.ticket.unlink()
        control = Mock(path=self.ticket.with_suffix(".ready"), requested=lambda: False)
        switch = Switch(control, "claude", self.ticket.parent)
        switch.change_model = Mock()
        switch.compact = Mock()
        switch.managed_pane = Mock(side_effect=[b"first", b"replacement"])
        self.assertFalse(switch.requested())
        nonce = self.ticket.read_text()
        self.assertEqual(self.ticket.with_suffix(".model-ready").read_text(), nonce)
        self.ticket.with_suffix(".model").write_text(nonce + ":" + "d"*32 + ":opus")
        self.assertFalse(switch.requested())
        switch.change_model.assert_not_called()
        self.assertFalse(self.ticket.with_suffix(".model").exists())

    def test_ticket_is_distinct_from_compact_and_permissions(self):
        request = self.ticket.with_suffix(".model")
        request.write_text(self.ticket.read_text() + ":" + "d"*32 + ":sonnet")
        action = Mock(return_value="sent")
        compact.consume(self.ticket, action)
        compact.consume(self.ticket, action, permissions=True)
        action.assert_not_called()
        compact.consume(self.ticket, action, model=True)
        compact.consume(self.ticket, action, model=True)
        action.assert_called_once_with("sonnet")
