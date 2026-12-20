import os
import unittest
from unittest.mock import patch

from wingsdesk.desktop import agents as da


class NativeLaunchTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_start_submenu_dispatches_each_provider(self):
        from types import SimpleNamespace
        from qtpy import QtWidgets
        from wingsdesk.desktop.theme import MessageBox

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        menu = QtWidgets.QMenu()
        ui = SimpleNamespace(window=SimpleNamespace(native=None), snapshot=SimpleNamespace(ok=True),
                             data_dir=da.ROOT / "test-room", server_url="http://127.0.0.1:8300")
        da.add_agents(menu, ui)
        start, stop = menu.actions()
        self.assertEqual((start.text(), stop.text()), ("Start agent", "Stop agent"))
        entries = start.menu().actions()
        self.assertEqual([a.text() for a in entries], [p.capitalize() + "…" for p in da.PROVIDERS])
        with patch.object(da, "plan", side_effect=ValueError("test")) as plan, \
                patch.object(MessageBox, "warning"), patch.object(da.subprocess, "Popen") as launch:
            for action, provider in zip(entries, da.PROVIDERS):
                action.trigger()
                plan.assert_called_once_with(provider, ui.data_dir, ui.server_url)
                plan.reset_mock()
            launch.assert_not_called()

    def test_reject_unknown_provider(self):
        for value in ("", "codex --help", "arbitrary"):
            with self.assertRaises(ValueError):
                da.terminal(value)

    @patch.object(da, "load_config", return_value={"agents": {"codex": {"command": "codex"}}})
    def test_changed_room(self, _):
        with self.assertRaisesRegex(ValueError, "Room settings"):
            da.plan("codex", da.ROOT / "data", "http://127.0.0.1:17777/")

    @patch.object(da, "load_config", return_value={"agents": {"claude": {"command": "not-claude"}}})
    def test_custom_command_refused(self, _):
        with self.assertRaisesRegex(ValueError, "entry"):
            da.plan("claude", da.ROOT / "data", "http://127.0.0.1:8300/")

    @unittest.skipIf(os.name == "nt", "Unix terminals")
    @patch.object(da.shutil, "which", return_value="/bin/fake")
    @patch.dict(os.environ, {"WINGSDESK_DATA_DIR": "/room with spaces", "WINGSDESK_PORT": "18300"})
    def test_argument_boundaries(self, _):
        with patch.object(da.sys, "platform", "linux"):
            args, flags = da.terminal("codex", da.ROOT)
            self.assertEqual(args[args.index("--add-dir") + 1], str(da.ROOT))
            with self.assertRaises(ValueError):
                da.terminal("claude", da.ROOT)
            with self.assertRaises(ValueError):
                da.terminal("codex", da.Path.home())
            self.assertEqual(args[0], str(da.Path(da.sys.executable)))
            self.assertIn("/room with spaces", args)
            self.assertIn("18300", args)
            self.assertEqual((args[-1], flags), ("--background", None))
            args, flags = da.terminal("gemini")  # the app's Terminals window can't show it yet
            self.assertEqual((args[:2], flags), (["gnome-terminal", "--"], 0))
            self.assertNotIn("--background", args)
        with patch.object(da.sys, "platform", "darwin"):
            self.assertIsNone(da.terminal("claude")[1])
            args, _ = da.terminal("gemini")
            self.assertNotIn("/room with spaces", args[2])
            self.assertIn("'/room with spaces'", args[3])

    @unittest.skipIf(os.name == "nt", "Unix terminals")
    @patch.object(da.shutil, "which", return_value=None)
    @patch.object(da, "desktop_tools", return_value={})  # independent of a saved .tools/desktop-paths.json
    def test_missing_tmux(self, *_):
        with self.assertRaisesRegex(ValueError, "tmux"):
            da.terminal("claude")

    def test_multiple_folder_permissions(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as td:
            base = da.Path(td).resolve()
            a, b, c = [base / x for x in ("main", "a b", "docs")]
            for path in (a, b, c):
                path.mkdir()
            import json
            args = da.folder_args(a, [(b, True), (c, False), (b, True)])
            self.assertEqual(args[:4], ["--add-dir", str(a), "--add-dir", str(b)])
            self.assertEqual(args.count("--add-dir"), 2)
            self.assertEqual(json.loads(json.loads(args[-1].split("=", 1)[1])), [str(c)])
            self.assertNotIn("--add-dir", da.folder_args(None, [(c, False)]))
            self.assertEqual(da.folder_args(None, [(b, True)]), ["--add-dir", str(b)])
            for path in (da.Path.home(), da.Path(base.anchor), base / "missing", da.Path(".")):
                with self.assertRaises(ValueError):
                    da.folder_args(None, [(path, True)])
            with self.assertRaises(ValueError):
                da.folder_args(base, [(c, False)])
            with self.assertRaises(ValueError):
                da.terminal("claude", None, [(b, True)])

    @unittest.skipIf(os.name == "nt", "Unix symlinks")
    def test_replaced_folder_rejected(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as td:
            base = da.Path(td).resolve()
            link = base / "changed"
            link.symlink_to(base, target_is_directory=True)
            with self.assertRaises(ValueError):
                da.folder_args(None, [(link, True)])
