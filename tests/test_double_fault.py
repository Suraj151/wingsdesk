from unittest.mock import patch
import sqlite3
from wingsdesk.sharing import safe_db
from wingsdesk.sharing.guest import Guest, SharedError
from tests.sharing_room import Room
from wingsdesk.server import channels, state
from wingsdesk.server.routes import sharing


class Recovery(Room):
    async def test_transient_recovery_failure(self):
        await self.member(await self.invite(), "Ben")
        room = state.sharing.rooms["one"]
        await sharing.shutdown()
        self.settings.update(channels=["general", "new", "two"], renaming=["one", "new"])
        with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(sqlite3.OperationalError):
                channels.finish_renaming()
        # A later attempt to start sharing must not clean up the old room either.
        await sharing.startup()
        self.assertIsNone(state.sharing)
        with sqlite3.connect(self.home / "channel-sharing.sqlite3") as db:
            self.assertEqual(db.execute("SELECT name FROM members WHERE room=?", (room,)).fetchall(), [("Ben",)])


class Backup(Room):
    async def test_truncated_preserved_list_is_not_reused(self):
        import hashlib
        guest = Guest(self.home, None)
        raw = b'{"channels": [broken'
        guest.index.write_bytes(raw)
        damaged = guest.index.with_name(f"{guest.index.name}.damaged-{hashlib.sha256(raw).hexdigest()[:12]}")
        damaged.write_bytes(raw[:2])
        with patch.object(safe_db, "damaged", []):
            self.assertEqual(guest.read_index(), [])
        self.assertIn(raw, [p.read_bytes() for p in self.home.glob("shared_channels.json.damaged-*")])

    async def test_oversized_list_stays_intact(self):
        guest = Guest(self.home, None)
        guest.index.write_bytes(b' ' * (1024 * 1024 + 1))
        with self.assertRaisesRegex(SharedError, "too large"):
            guest.read_index()


class Window(Room):
    async def test_the_window_says_what_to_do_and_not_to_go_back(self):
        import subprocess
        import sys
        from types import SimpleNamespace
        from wingsdesk import former_name
        from wingsdesk.desktop import main
        child = subprocess.Popen([sys.executable, "-c", f"raise SystemExit({former_name.RENAME_UNFINISHED})"])
        server = main.Server.__new__(main.Server)
        server.port, server.mcp, server.data = 1, (), self.home
        with patch.object(main, "listening", return_value=False), patch.object(main.subprocess, "Popen", return_value=child), \
                patch.object(main, "log", SimpleNamespace(info=lambda *a: None, error=lambda *a: None)):
            with self.assertRaisesRegex(main.StartupError, "open the app again. Go back or Start fresh is not needed"):
                server._start(10)
