import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wingsdesk.approvals.requests import parse_prompt, screen, visible_request
from wingsdesk.agents.overview import save, launch_args, selected


class ApprovalTests(unittest.TestCase):
    def test_menu(self):
        pane = ("Would you like to run the following command?\n"
                "  Reason: May I run the integration tests?\n"
                "  $ hidden-command password=1234\n"
                "› 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)")
        self.assertEqual(parse_prompt("codex", pane), "May I run the integration tests?")
        self.assertIsNone(parse_prompt("codex", pane.split("›")[0]))
        self.assertNotIn("password", parse_prompt("codex", pane.replace("integration", "password")))
        self.assertIsNone(parse_prompt("codex", "ordinary output"))
        self.assertIsNone(parse_prompt("claude", pane))

    def test_wrapped_prompt(self):
        prompt = "Would you like to run the following command?\nReason: May I save the\n    dashboard changes?\n  $ private-command\n1. Yes, proceed\n2. No, cancel"
        self.assertEqual(parse_prompt("codex", prompt), "May I save the dashboard changes?")

    def test_claude(self):
        pane = "Do you want to proceed?\n ❯ 1. Yes\n  2. No"
        self.assertIn("Claude", parse_prompt("claude", pane))
        self.assertIsNone(parse_prompt("claude", "Do you want to proceed?"))

    def test_only_current_menu_counts(self):
        codex = ("Would you like to run the following command?\nReason: Run tests?\n"
                 "› 1. Yes, proceed\n  3. No, cancel\nPress enter to confirm or esc to cancel")
        claude = "Do you want to proceed?\n1. Yes\n2. No\nEsc to cancel"
        for provider, pane in (("codex", codex), ("claude", claude)):
            self.assertTrue(parse_prompt(provider, pane))
            self.assertIsNone(parse_prompt(provider, pane + "\nRunning tests"))
            self.assertIsNone(parse_prompt(provider, pane + "\n" + pane.splitlines()[0]))
        self.assertEqual(parse_prompt("codex", codex + "\n" + codex.replace("Run", "Repeat")),
                         "Repeat tests?")

    def test_missing_tmux(self):
        with patch("wingsdesk.approvals.requests.subprocess.run", side_effect=OSError):
            self.assertIsNone(visible_request("codex", screen(".", "codex", "codex")))

    def test_preset(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(selected(d, "codex"), "default")
            with self.assertRaises(ValueError):
                save(d, "codex", "danger-full-access")
            save(d, "codex", "read-only")
            self.assertEqual(launch_args(d, "codex", []), ["--sandbox", "read-only", "--ask-for-approval", "on-request"])
            with self.assertRaises(ValueError):
                launch_args(d, "codex", ["-s", "workspace-write"])
            save(d, "claude", "plan")
            self.assertEqual(launch_args(d, "claude", []), ["--permission-mode", "plan"])

    def test_unique_numbered_terminal(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as d, patch("wingsdesk.approvals.requests.subprocess.run") as run:
            Path(d, "tmux-codex").mkdir()
            menu = b"Would you like to run the following command?\n1. Yes, proceed\n2. No, cancel"
            for sessions, target in [(b"wingsdesk-codex-2", "codex-2"),
                                     (b"wingsdesk-codex-1\nwingsdesk-codex-2", "codex")]:
                run.side_effect = [CompletedProcess([], 0, sessions), CompletedProcess([], 0, menu)]
                self.assertTrue(visible_request("codex", screen(d, "codex", "codex", single=True)))
                self.assertEqual(run.call_args.args[0][-1], "=wingsdesk-" + target + ":")


class ModelChoiceTests(unittest.TestCase):
    menu = ("Approaching rate limits\n› 1. Switch to another model    Uses fewer credits for upcoming turns\n"
            "  2. Keep current model\n  3. Keep current model (never show again)\n"
            "     Hide future rate limit reminders about switching models\n"
            "  Press enter to confirm or esc to cancel")

    def test_visible_menu_only(self):
        from wingsdesk.approvals.requests import MODEL_CHOICE
        for menu in (self.menu, self.menu.replace("› 1", "  1").replace("  3.", "› 3."),
                     "1. Switch to smaller\n› 2. Continue with current model\nEnter to select"):
            self.assertEqual(parse_prompt("codex", "private data\n" + menu), MODEL_CHOICE)
        for pane in (self.menu + "\n› Do more work", "99% context used", "Keep current model",
                     self.menu.replace("›", " "), self.menu + "\nRunning tests"):
            self.assertIsNone(parse_prompt("codex", pane))
        self.assertIsNone(parse_prompt("claude", self.menu))

    def test_overview_and_notification(self):
        from wingsdesk.agents import overview
        from wingsdesk.desktop import ui as desktop_ui
        from wingsdesk.approvals.requests import MODEL_CHOICE
        notifier = desktop_ui.Notifier()
        with tempfile.TemporaryDirectory() as tmp, patch("wingsdesk.approvals.requests.visible_request", return_value=MODEL_CHOICE), \
                patch("wingsdesk.agents.codex_overview.snapshot", return_value={"state":"idle", "context_left":1}):
            data = overview.collect({"agents":{"codex":{"command":"codex"}}, "server":{"data_dir":tmp}},
                                    {"codex":{"base":"codex"}}, {"codex":{"available":True}})
        snap = desktop_ui.parse_overview(data)
        self.assertIn("model choice", notifier.changes(snap)[0])
        self.assertFalse(notifier.changes(snap))
        self.assertFalse(notifier.changes(desktop_ui.parse_overview([])))
        self.assertTrue(notifier.changes(snap))

    def test_mention_waits(self):
        from wingsdesk.agents import wrapper_unix
        from subprocess import CompletedProcess
        with patch.object(wrapper_unix, "_owned_pane", return_value="%8"), \
                patch.object(wrapper_unix.subprocess, "run", side_effect=[
                    CompletedProcess([], 0, self.menu.encode()), CompletedProcess([], 0, b"ready")]) as run, \
                patch.object(wrapper_unix.time, "sleep") as sleep:
            self.assertTrue(wrapper_unix._wait_for_model_choice(b"owner", None))
            sleep.assert_called_once()
            self.assertEqual([c.args[0][1] for c in run.call_args_list], ["capture-pane"] * 2)
            self.assertFalse(wrapper_unix._wait_for_model_choice(b"owner", lambda: True))

    def test_limit_and_removal(self):
        from wingsdesk.desktop import ui as desktop_ui
        from wingsdesk.agents import overview
        from wingsdesk.approvals.requests import LIMIT_NOTICE
        pane = "■ You’ve hit your usage limit. Try later.\n\n› Explain this code\n  99% context left"
        self.assertEqual(parse_prompt("codex", pane), LIMIT_NOTICE)
        self.assertIsNone(parse_prompt("codex", pane+"\n› next question\n• Working"))
        for cli in ("codex", "claude"):
            with tempfile.TemporaryDirectory() as tmp, patch("wingsdesk.approvals.requests.screen",return_value=""), \
                    patch("wingsdesk.agents."+cli+"_overview.snapshot", return_value=dict(state="idle", weekly_left=0, reset=2000000000)):
                data = overview.collect({"agents":{cli:{"command":cli}}, "server":{"data_dir":tmp}},
                                        {cli:{"base":cli}}, {cli:{"available":True}})
                self.assertEqual(data["agents"][0]["limit_reset"], 2000000000)
                snap = desktop_ui.parse_overview(data)
                self.assertFalse(snap.waiting)
                notifier = desktop_ui.Notifier()
                self.assertIn("Usage limit reached", notifier.changes(snap)[0])
                self.assertFalse(notifier.changes(snap))

    def test_room_alert_upgrade(self):
        import json
        from wingsdesk.approvals import setup as ds
        with tempfile.TemporaryDirectory() as tmp, patch.object(ds, "ROOM", Path(tmp)/"room"), \
                patch.object(ds, "MARKER", Path(tmp)/"marker"):
            self.assertFalse(ds.refresh_alerts())
            saved = ds.enroll(ds.ROOM)
            key = ds.FILES["claude"]
            path = ds.ROOM / key
            config = json.loads(path.read_text())
            config["hooks"].pop("StopFailure")
            config["hooks"]["Notification"] = [entry for entry in config["hooks"]["Notification"]
                                                 if entry["matcher"] == "permission_prompt"]
            saved[key][1] = json.dumps(config)
            path.write_text(saved[key][1])
            ds.MARKER.write_text(json.dumps(dict(hooks=saved)))
            self.assertTrue(ds.refresh_alerts())
            self.assertFalse(ds.refresh_alerts())
            self.assertIn("StopFailure", json.loads(path.read_text())["hooks"])
            upgraded = path.read_text()
            path.write_text("custom")
            with self.assertRaises(ValueError):
                ds.refresh_alerts()
            self.assertEqual(path.read_text(), "custom")
            path.write_text(upgraded)
            ds.restore(ds.ROOM, json.loads(ds.MARKER.read_text())["hooks"])
            self.assertFalse(path.exists())
