"""Deterministic persistence boundaries missed by random kill timing."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tests import test_workspace_gate as fixtures
from wingsdesk.server.workspace_gate import Gate
from wingsdesk.server.changes import ChangesError
from wingsdesk.sharing import safe_db


class Recovery(unittest.TestCase):
    setUp = fixtures.GateTests.setUp
    grant = fixtures.GateTests.grant

    @unittest.skipUnless(hasattr(os, "fork"), "POSIX")
    def test_killed_create(self):
        self.g.grant(*self.a, dict(review="full"), True)
        other = self.root / (".wd-" + "a" * 32)
        other.write_text("a")
        pid = os.fork()
        if not pid:
            link = os.link
            def stop(*args, **kw):
                link(*args, **kw)
                os._exit(71)
            try:
                with patch.object(os, "link", stop):
                    self.g.submit(*self.a, [fixtures.change(), fixtures.change("new", None, "added")])
            finally:
                os._exit(72)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 71)
        Gate(self.data)
        self.assertFalse((self.root/"new").exists())
        self.assertEqual(self.file.read_text(), "before\n")
        self.assertEqual(other.read_text(), "a")
        self.assertEqual(list(self.root.glob(".wd-*")), [other])
        self.assertFalse(list(self.data.glob("gate-*.json")))

    def test_failure_at_directory_sync(self):
        self.grant(review="before")
        req = self.g.submit(*self.a, [fixtures.change()])
        flush = os.fsync
        failed = False
        def once(fd):
            nonlocal failed
            if stat.S_ISDIR(os.fstat(fd).st_mode) and not failed and self.file.read_text() == "after\n":
                failed = True
                raise OSError("sync failed")
            flush(fd)
        with patch.object(os, "fsync", once), self.assertRaises(ChangesError):
            self.g.decide(self.link, req["id"], ["app.py"])
        self.assertTrue(failed)
        self.assertEqual(self.file.read_text(), "before\n")
        self.assertEqual(self.g.view(self.link)["requests"][0]["id"], req["id"])
        self.g.decide(self.link, req["id"], ["app.py"])
        self.assertEqual(self.file.read_text(), "after\n")

    def test_backup_collision(self):
        path = self.data / "example.sqlite3"
        old = self.data / "example.sqlite3.damaged-stamp"
        old.write_bytes(b"one")
        path.write_bytes(b"two")
        with patch.object(safe_db.time, "strftime", return_value="stamp"), patch.object(safe_db, "damaged", []):
            safe_db.sound(path, "example")
        self.assertEqual(old.read_bytes(), b"one")
        self.assertIn(b"two", [p.read_bytes() for p in self.data.glob("example.sqlite3.damaged-*")])

    def test_reconnect_jitter_returns_to_normal(self):
        from wingsdesk.sharing.guest import retry_wait
        with patch("wingsdesk.sharing.guest.random.random", return_value=0):
            self.assertEqual(retry_wait(32, 59), 3)
            self.assertEqual(retry_wait(32, 60), 24)
            self.assertEqual(retry_wait(32, None), 24)
        with patch("wingsdesk.sharing.guest.random.random", return_value=.99):
            self.assertTrue(3 < retry_wait(32, 59) <= 4)
            self.assertGreater(retry_wait(32, 61), 32)
