import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server import config as config_loader
from wingsdesk.desktop import agents as desktop_agents
from wingsdesk.agents import launch_settings as settings
from wingsdesk.agents import overview


class GeminiDesktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.cfg = {"server": {"data_dir": str(self.data)},
                    "agents": {"gemini": {"command": "gemini", "cwd": str(self.data)}}}
        self.instances = {"gemini-2": {"base": "gemini"}}

    def test_optional_detection(self):
        (self.data / "config.toml").write_text("[agents.codex]\ncommand='codex'\n")
        room = self.data / "data/desktop-room"
        room.mkdir(parents=True)
        with patch("shutil.which", return_value=None):
            self.assertNotIn("gemini", config_loader.load_config(self.data)["agents"])
        with patch("shutil.which", return_value="/bin/gemini"):
            agent = config_loader.load_config(self.data)["agents"]["gemini"]
            self.assertEqual(agent["cwd"], str(room.resolve()))

    def test_menu_and_terminal(self):
        self.assertIn("gemini", desktop_agents.PROVIDERS)
        with patch.object(desktop_agents, "load_config", return_value=self.cfg), \
             patch.object(desktop_agents, "desktop_tools", return_value={}), \
             patch("shutil.which", return_value="/bin/test"):
            self.assertEqual(desktop_agents.plan("gemini", self.data, "http://127.0.0.1:8300"),
                             (self.data.resolve(), "default", "default"))
            self.assertIn("gemini", " ".join(desktop_agents.terminal("gemini")[0]))

    def test_presets(self):
        self.assertEqual(settings.launch_args(self.data,"gemini",[]), [])
        for preset, expected in [("ask","default"), ("auto_edit","auto_edit")]:
            settings.save(self.data,"gemini",preset,"flash")
            command = settings.launch_args(self.data,"gemini",["-m","old"])
            self.assertEqual(command, ["--model","flash","--approval-mode",expected])
            self.assertEqual(settings.launch_args(self.data,"gemini",command),command)
            for flag in ("-y", "--yolo", "--yolo=true"):
                with self.assertRaises(ValueError):
                    settings.launch_args(self.data, "gemini", [flag])
            self.assertEqual(settings.launch_args(self.data, "gemini", ["--approval-mode=yolo"]), command)
        with self.assertRaises(ValueError):
            settings.save(self.data,"gemini","yolo")

    def test_no_codex_access(self):
        (self.data / "desktop-pairing.json").write_text('{"chat_access":true}')
        self.assertEqual(settings.room_chat_args(self.data,self.data/"desktop-room","gemini"), [])
        with patch("wingsdesk.agents.codex_overview.snapshot") as snap, patch("wingsdesk.approvals.requests.pending", return_value=None) as pending:
            row = overview.collect(self.cfg, self.instances, {"gemini-2":{"available":True,"busy":True}})["agents"][0]
            self.assertEqual((row["provider"], row["state"]), ("gemini","active"))
            snap.assert_not_called()
            pending.assert_called_once()  # only to see a question waiting in its terminal

    def test_owner_review(self):
        req = dict(name="gemini-2",model="pro",preset="auto_edit")
        with patch.object(settings,"ask_panel",return_value=None):
            self.assertEqual(settings.propose(self.cfg,self.instances,req),"unpaired")
            self.assertEqual(settings.read(self.data,"gemini")["preset"],"default")
        with patch.object(settings,"ask_panel",return_value={"decision":"allow"}) as owner:
            self.assertEqual(settings.propose(self.cfg,self.instances,req),"saved")
            self.assertEqual(owner.call_args.kwargs["provider"],"gemini")
            self.assertIn("edit files without individual confirmation", owner.call_args.args[1])
