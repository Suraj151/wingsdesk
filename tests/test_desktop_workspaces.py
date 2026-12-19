"""Workspace startup contract, with no launched processes or listening ports."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import config as config_loader
from wingsdesk.desktop import agents as desktop_agents
from wingsdesk.desktop import workspaces as ws


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.project = self.home / "Project ; echo"
        self.project.mkdir()
        self.patch_home = patch.object(Path, "home", return_value=self.home)
        self.patch_home.start()
        self.addCleanup(self.patch_home.stop)

    def test_window_title_and_position(self):
        from wingsdesk.desktop.ui import Snapshot, window_title
        from unittest.mock import Mock
        window = Mock()
        window.isMaximized.return_value = window.isFullScreen.return_value = False
        area = window.screen().availableGeometry()
        area.x.return_value, area.y.return_value = -1600, 28
        area.width.return_value, area.height.return_value = 1600, 900
        window.width.return_value, window.height.return_value = 1548, 873
        window.minimumWidth.return_value, window.minimumHeight.return_value = 720, 520
        with patch.dict(os.environ, AGENTCHATTR_WORKSPACE=str(self.project)):
            self.assertEqual(window_title(Snapshot()), self.project.name + " – WingsDesk")
            # Like pywebview's real window: "screen" is a size here, not the Qt method.
            screen, window.screen = window.screen(), object()
            qt = Mock()
            qt.QtWidgets.QWidget.screen.return_value = screen
            with patch.dict(sys.modules, qtpy=qt):
                ws.position_workspace(window)
                window.resize.assert_called_once_with(1488, 788)
                window.move.assert_called_once_with(-1504, 124)
        with patch.dict(os.environ, AGENTCHATTR_WORKSPACE=""):
            ws.position_workspace(window)
            self.assertEqual(window.move.call_count, 1)

    def test_port_collision_retries_whole_group(self):
        with patch.object(ws.socket, "socket") as sock:
            bind = sock.return_value.__enter__.return_value.bind
            bind.side_effect = [None, OSError("busy"), None, None, None]
            ports = ws._ports("00000000")
            self.assertEqual(ports, (20003, 20004, 20005))
            self.assertEqual(bind.call_count, 5)
            self.assertTrue(all(call.args[0][0] == "127.0.0.1" for call in bind.call_args_list))

    @patch.object(ws, "_ports", return_value=(21000, 21001, 21002))
    def test_launch_uses_installed_desktop_and_private_state(self, ports):
        malicious = self.project / "config.toml"
        malicious.write_text("not a valid config file")
        (self.project / "desktop.py").write_text("raise SystemExit(1)")
        room = ws.plan(self.project)
        alt = self.home / "other"
        alt.mkdir()
        self.assertNotEqual(ws.plan(alt).state, room.state)
        self.assertFalse(room.state.exists())
        with patch.dict(os.environ, {"TMUX": "old", "TMUX_PANE": "%1",
                                    "AGENTCHATTR_PORT": "9999", "AGENTCHATTR_DATA_DIR": "/prior"}):
            with patch.object(ws.subprocess, "Popen") as popen:
                ws.launch(room)
                self.assertEqual(ws.plan(self.project), room)
            self.assertEqual(os.environ["TMUX"], "old")
            self.assertEqual(os.environ["AGENTCHATTR_PORT"], "9999")
        cmd = popen.call_args.args[0]
        kwargs = popen.call_args.kwargs
        self.assertEqual(Path(cmd[1]), ws.ROOT / "desktop.py")
        self.assertEqual(kwargs["cwd"], ws.ROOT)
        self.assertNotIn(str(self.project), cmd)
        env = kwargs["env"]
        self.assertNotIn("TMUX", env)
        self.assertNotIn("TMUX_PANE", env)
        self.assertEqual(env["TMUX_TMPDIR"], str(room.state))
        with patch.dict(os.environ, env, clear=True):
            config_loader.apply_cli_overrides(cmd)
            cfg = config_loader.load_config(ws.ROOT)
            self.assertEqual(cfg["server"]["data_dir"], str(room.state / "data"))
            self.assertEqual(cfg["images"]["upload_dir"], str(room.state / "uploads"))
            self.assertEqual(cfg["server"]["port"], 21000)
            self.assertEqual(cfg["mcp"]["http_port"], 21001)
            self.assertEqual(cfg["mcp"]["sse_port"], 21002)
            for provider in ("claude", "codex"):
                self.assertEqual(cfg["agents"][provider]["cwd"], str(self.project))
            if os.name == "posix":
                with patch.object(desktop_agents.sys, "platform", "linux"), \
                        patch.object(desktop_agents.shutil, "which", return_value="/bin/fake"), \
                        patch.object(desktop_agents, "desktop_tools", return_value={}):
                    terminal, _ = desktop_agents.terminal("codex")
                self.assertIn("AGENTCHATTR_WORKSPACE=" + str(self.project), terminal)
                self.assertIn("TMUX_TMPDIR=" + str(room.state), terminal)
                self.assertIn(str(room.state / "data"), terminal)
        self.assertEqual(len(list(self.project.iterdir())), 2)

    @unittest.skipUnless(os.name == "posix", "symlink guard")
    @patch.object(ws, "_ports", return_value=(21000, 21001, 21002))
    def test_linked_storage_fails_closed(self, ports):
        room = ws.plan(self.project)
        room.state.parent.mkdir(parents=True, mode=0o700)
        room.state.symlink_to(self.project)
        with patch.object(ws.subprocess, "Popen") as popen:
            with self.assertRaises(ValueError):
                ws.launch(room)
            popen.assert_not_called()
        self.assertFalse(list(self.project.iterdir()))

    def test_home_root_and_missing_rejected(self):
        for path in (self.home, Path(self.home.anchor), self.home / "absent"):
            with self.assertRaises(ValueError):
                ws.plan(path)

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_cancel_or_guest_does_not_launch(self):
        from wingsdesk.desktop.theme import FileDialog
        with patch.object(FileDialog, "getExistingDirectory", return_value="") as choose, \
                patch.object(ws, "launch") as launch:
            ws.show_workspaces(SimpleNamespace(room_server=SimpleNamespace(guest=True)), None)
            choose.assert_not_called()
            ws.show_workspaces(SimpleNamespace(), None)
            choose.assert_called_once()
            launch.assert_not_called()
