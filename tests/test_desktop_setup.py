import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from wingsdesk.approvals.setup import FILES, enroll, restore
from wingsdesk.server.config import load_config


class InstallerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.room = Path(tmp.name) / "room"
        self.path = self.room / FILES["claude"]
        self.path.parent.mkdir(parents=True)

    def test_restore_and_preserve(self):
        original = b'{"statusLine":{"command":"mine"}}\n'
        self.path.write_bytes(original)
        state = enroll(self.room)
        self.assertEqual(json.loads(self.path.read_text())["statusLine"]["command"], "mine")
        restore(self.room, state)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.room / FILES["codex"]).exists())

    def test_conflict_rolls_back(self):
        self.path.write_text('{"hooks":{"PermissionRequest":[]}}')
        with self.assertRaises(ValueError):
            enroll(self.room)
        self.assertFalse((self.room / FILES["codex"]).exists())

    def test_new_room_and_later_edits(self):
        state = enroll(self.room)
        self.assertIn("statusline", json.loads(self.path.read_text())["statusLine"]["command"])
        self.path.write_text("{}")
        with self.assertRaises(ValueError):
            restore(self.room, state)
        self.assertEqual(self.path.read_text(), "{}")

    def test_cwd_is_opt_in(self):
        (self.room / "config.toml").write_text('[agents.codex]\ncommand="codex"\ncwd=".."')
        self.assertEqual(load_config(self.room)["agents"]["codex"]["cwd"], "..")
        (self.room / "data").mkdir()
        (self.room / "data/desktop-pairing.json").write_text("{}")
        self.assertEqual(load_config(self.room)["agents"]["codex"]["cwd"], str(self.room / "data/desktop-room"))


class OptInApprovalTests(TestCase):
    """In-app approvals are enabled only through enable(), after explicit consent."""

    def setUp(self):
        from wingsdesk.approvals import setup as desktop_setup
        self.ds = desktop_setup
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.saved = (desktop_setup.MARKER, desktop_setup.ROOM, desktop_setup.install_action)
        self.addCleanup(self._restore)
        desktop_setup.MARKER = root / "data/desktop-pairing.json"
        desktop_setup.ROOM = root / "data/desktop-room"

    def _restore(self):
        self.ds.MARKER, self.ds.ROOM, self.ds.install_action = self.saved

    def test_enable_writes_hooks_and_marker_once(self):
        self.ds.install_action = lambda: True
        self.assertTrue(self.ds.enable())
        state = json.loads(self.ds.MARKER.read_text())
        self.assertTrue(state["created_policy"])
        self.assertFalse(state["chat_access"])  # only widened with the owner's explicit consent
        for relative in FILES.values():
            self.assertTrue((self.ds.ROOM / relative).is_file())
        self.assertFalse(self.ds.enable())  # second call is a no-op

    def test_chat_access_consent_reaches_agent_launch(self):
        from wingsdesk.agents.launch_settings import room_chat_args
        self.ds.install_action = lambda: True
        self.assertTrue(self.ds.enable(chat_access=True))
        data, room = self.ds.MARKER.parent, self.ds.ROOM
        codex = room_chat_args(data, room, "codex")
        self.assertIn('mcp_servers.wingsdesk.tools.chat_send.approval_mode="approve"', codex)
        self.assertEqual(len(codex), 12)  # six chat tools only
        self.assertEqual(len(room_chat_args(data, room, "claude")), 7)
        self.assertEqual(room_chat_args(data, data, "codex"), [])  # other folders: never

    def test_set_chat_access_for_existing_install(self):
        from wingsdesk.agents.launch_settings import room_chat_args
        self.assertFalse(self.ds.set_chat_access(True))  # not set up: nothing written
        self.assertFalse(self.ds.MARKER.exists())
        self.ds.install_action = lambda: True
        self.ds.enable()
        before = json.loads(self.ds.MARKER.read_text())
        data, room = self.ds.MARKER.parent, self.ds.ROOM
        self.assertEqual(room_chat_args(data, room, "codex"), [])
        self.assertTrue(self.ds.set_chat_access(True))
        after = json.loads(self.ds.MARKER.read_text())
        self.assertEqual({**before, "chat_access": True}, after)  # nothing else changed
        self.assertEqual(oct(self.ds.MARKER.stat().st_mode & 0o777), "0o600")
        self.assertEqual(len(room_chat_args(data, room, "codex")), 12)
        self.assertTrue(self.ds.set_chat_access(False))
        self.assertEqual(room_chat_args(data, room, "codex"), [])
        self.assertEqual(sorted(p.name for p in data.iterdir()), ["desktop-pairing.json", "desktop-room"])

    def test_existing_install_is_asked_once(self):
        self.assertFalse(self.ds.chat_access_unasked())  # not set up: no question
        self.ds.MARKER.parent.mkdir(parents=True)
        old = {"hooks": {}, "created_policy": True, "chat_access": False}  # written by an older version
        self.ds.MARKER.write_text(json.dumps(old))
        self.assertTrue(self.ds.chat_access_unasked())
        self.ds.set_chat_access(False)  # "Keep asking"
        self.assertFalse(self.ds.chat_access_unasked())
        self.ds.MARKER.write_text(json.dumps(old))
        self.ds.set_chat_access(True)
        self.assertFalse(self.ds.chat_access_unasked())
        self.ds.MARKER.write_text(json.dumps({**old, "chat_access": True}))
        self.assertFalse(self.ds.chat_access_unasked())  # already allowed: never asked
        self.ds.MARKER.write_text(json.dumps({**old, "preserve_room": True}))
        self.assertFalse(self.ds.chat_access_unasked())  # flags never apply to a preserved room

    def test_new_setups_are_never_asked_again(self):
        self.ds.install_action = lambda: True
        self.ds.enable(chat_access=False)
        self.assertFalse(self.ds.chat_access_unasked())

    def test_cancelled_password_restores_hooks_and_writes_no_marker(self):
        def cancelled():
            raise SystemExit("Not authorized")
        self.ds.install_action = cancelled
        with self.assertRaises(SystemExit):
            self.ds.enable()
        self.assertFalse(self.ds.MARKER.exists())
        for relative in FILES.values():
            self.assertFalse((self.ds.ROOM / relative).exists())

    def test_available_requires_display_and_polkit(self):
        from unittest import mock
        with mock.patch.dict("os.environ", {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.assertFalse(self.ds.available())
        with mock.patch("os.getuid", return_value=0), mock.patch.dict("os.environ", {"DISPLAY": ":0"}):
            self.assertFalse(self.ds.available())


class DedicatedRoomTests(TestCase):
    def _root(self, cwd='".."', fresh=True, marker=False):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "config.toml").write_text(
            '[server]\nport = 8300\ndata_dir = "./data"\n'
            f'[agents.claude]\ncommand = "claude"\ncwd = {cwd}\n'
            '[agents.codex]\ncommand = "codex"\ncwd = ".."\n')
        (root / "data").mkdir()
        if fresh:
            (root / "data/desktop-install.json").write_text('{"dedicated_room": true}')
        if marker:
            (root / "data/desktop-pairing.json").write_text('{"preserve_room": true}')
        return root

    def test_fresh_install_uses_dedicated_room(self):
        root = self._root()
        agents = load_config(root)["agents"]
        room = str((root / "data/desktop-room").resolve())
        self.assertEqual(agents["claude"]["cwd"], room)
        self.assertEqual(agents["codex"]["cwd"], room)

    def test_existing_install_keeps_its_paths(self):
        self.assertEqual(load_config(self._root(fresh=False))["agents"]["claude"]["cwd"], "..")

    def test_custom_cwd_is_preserved(self):
        self.assertEqual(load_config(self._root(cwd='"/srv/project"'))["agents"]["claude"]["cwd"], "/srv/project")

    def test_installer_marks_only_new_installs(self):
        from wingsdesk.desktop import installer as install_desktop
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        saved = install_desktop.ROOT
        self.addCleanup(setattr, install_desktop, "ROOT", saved)
        install_desktop.ROOT = Path(tmp.name)
        self.assertTrue(install_desktop.dedicated_room())
        self.assertTrue((Path(tmp.name) / "data/desktop-room").is_dir())
        self.assertFalse(install_desktop.dedicated_room())  # data exists now: never re-marked
