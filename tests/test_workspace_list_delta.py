"""The owner's list of workspaces with many members (MC11 delta on c9): what every GET /api/workspaces did again and again.

1. directory(): the app's place is resolved once; a changed data_dir still counts.
2. database(): a file already opened opens at once (no mkdir, damage check or touch); a removed or emptied file gets the
   first-opening steps and its tables again.
3. forget(): no write when nothing is gone; deletes what is gone.
4. entries() of a team channel: decorate and forget in one connection, off the event loop, same rows as before.
5. local(): one connection for names and links.
"""
import asyncio
import sqlite3
import threading
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server import state, workspaces
from tests.test_workspace_own import Base


class Directory(Base):
    def test_resolved_once_and_data_dir_still_counts(self):
        first = workspaces.directory(self.config)
        with patch.object(Path, "resolve", side_effect=AssertionError("resolve again")):
            self.assertEqual(workspaces.directory(self.config), first)
            other = {"server": {"data_dir": str(self.base / "elsewhere")}}
            self.assertEqual(workspaces.directory(other), self.base / "elsewhere")
            self.assertEqual(workspaces.directory({}), workspaces._APP / "data")


class Database(Base):
    def test_second_opening_skips_the_first_opening_steps(self):
        workspaces.database(self.data).close()
        with patch.object(workspaces, "sound", side_effect=AssertionError("checked again")), \
                patch.object(Path, "mkdir", side_effect=AssertionError("made again")):
            for _ in range(5):
                workspaces.database(self.data).close()

    def test_a_removed_or_emptied_file_starts_again(self):
        self.create("a", "shop", "p")
        path = self.data / "workspaces.sqlite3"
        path.unlink()
        with workspaces.closing(workspaces.database(self.data)) as db:
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='links'").fetchone())
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        path.write_bytes(b"")
        with patch.object(workspaces, "sound", wraps=workspaces.sound) as checked:
            with workspaces.closing(workspaces.database(self.data)) as db:
                self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='own_links'").fetchone())
        self.assertEqual(checked.call_count, 1)
        self.assertEqual(workspaces.local(self.config, "a"), [])

    def test_a_removed_folder_is_made_again(self):
        workspaces.database(self.data).close()
        import shutil
        shutil.rmtree(self.data)
        workspaces.database(self.data).close()
        self.assertTrue((self.data / "workspaces.sqlite3").exists())


class Forget(Base):
    def rows(self, db, scope, keys):
        for key in keys:
            db.execute("INSERT INTO links VALUES(?,?,?,NULL)", ("t" + key, scope, key))
            db.execute("INSERT INTO link_names VALUES(?,?)", ("t" + key, "n" + key))

    def test_no_write_when_nothing_is_gone(self):
        with workspaces.closing(workspaces.database(self.data)) as db, db:
            self.rows(db, "host:r", ["a" * 32, "b" * 32])
        with workspaces.closing(workspaces.database(self.data)) as db:
            said = []
            db.set_trace_callback(said.append)
            workspaces.forget(self.data, "host:r", ["a" * 32, "b" * 32], db)
            self.assertFalse(db.in_transaction)
        self.assertFalse([q for q in said if q.split()[0].upper() in ("DELETE", "BEGIN", "INSERT", "UPDATE")], said)

    def test_what_is_gone_goes(self):
        with workspaces.closing(workspaces.database(self.data)) as db, db:
            self.rows(db, "host:r", ["a" * 32, "b" * 32])
            self.rows(db, "host:s", ["c" * 32])
        workspaces.forget(self.data, "host:r", ["a" * 32])
        with workspaces.closing(workspaces.database(self.data)) as db:
            self.assertEqual(sorted(k for k, in db.execute("SELECT workspace FROM links")), ["a" * 32, "c" * 32])
            self.assertEqual(sorted(n for n, in db.execute("SELECT name FROM link_names")), ["n" + "a" * 32, "n" + "c" * 32])


class TeamList(Base):
    def test_on_the_loop_and_the_same_rows(self):  # MC15 22:00: on the loop is faster under 50 readers (p95 281/302 vs 446/485 ms)
        from wingsdesk.server.routes import channel_work
        listed = [dict(id="a" * 32, name="shop", copies=[]), dict(id="b" * 32, name="lib", copies=["m1"])]
        threads = []
        real = workspaces._team_rows

        def spy(*args):
            threads.append(threading.current_thread() is threading.main_thread())
            return real(*args)

        async def execute(channel, method, what, body=None, expected=None):
            return list(listed)
        sharing = type("Host", (), {"rooms": {"team": "r1"}})()
        with patch.object(state, "sharing", sharing), patch.object(channel_work, "execute", execute), \
                patch.object(workspaces, "_team_rows", spy):
            self.settings["channels"].append("team")
            first = asyncio.run(workspaces.entries("team"))
            self.assertEqual([r["name"] for r in first], ["shop", "lib"])
            self.assertEqual(threads, [True])
            listed.pop()  # the host's list lost one: its link goes
            second = asyncio.run(workspaces.entries("team"))
        self.assertEqual([r["id"] for r in second], ["a" * 32])
        self.assertEqual(second[0]["link_id"], first[0]["link_id"])
        with workspaces.closing(workspaces.database(self.data)) as db:
            self.assertEqual([k for k, in db.execute("SELECT workspace FROM links WHERE scope='host:r1'")], ["a" * 32])

    def test_a_bad_host_list_is_refused(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            workspaces._team_rows(self.data, "host:r1", [{}] * 201, True)


class Local(Base):
    def test_one_connection(self):
        self.create("a", "shop", "p")
        before = workspaces.local(self.config, "a")
        opened = []
        real = sqlite3.connect
        with patch.object(workspaces.sqlite3, "connect", lambda *a, **k: opened.append(a[0]) or real(*a, **k)):
            self.assertEqual(workspaces.local(self.config, "a"), before)
        self.assertLessEqual(len(opened), 1)  # at most one: an idle one of this thread is used again (workspaces.POOL)


class Busy(Base):
    """mc11-delta2: every connection waits for the writer long enough, also one opened on the fast path."""
    def test_every_connection_has_the_busy_timeout(self):
        for _ in range(3):  # the first opening, then the fast path
            with workspaces.closing(workspaces.database(self.data)) as db:
                self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], workspaces.BUSY * 1000)
        self.assertGreaterEqual(workspaces.BUSY, 30)

    def test_a_writer_waits_for_a_long_write_instead_of_failing(self):
        import time
        workspaces.database(self.data).close()
        holding, done = threading.Event(), []

        def long_write():
            with workspaces.closing(workspaces.database(self.data)) as db:
                db.execute("BEGIN IMMEDIATE")
                holding.set()
                time.sleep(1.5)
                db.commit()
        # shorter than the write: it fails, as 5 s did under load (the writers' queue gives up first, see workspaces.Turns)
        with patch.object(workspaces, "BUSY", 1.0), patch.object(workspaces._turns, "wait", .2):
            t = threading.Thread(target=long_write)
            t.start()
            holding.wait()
            with workspaces.closing(workspaces.database(self.data)) as db:
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("BEGIN IMMEDIATE")
            t.join()
        t = threading.Thread(target=long_write)
        holding.clear()
        t.start()
        holding.wait()
        with workspaces.closing(workspaces.database(self.data)) as db:  # BUSY: it waits and gets its turn
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
            done.append(True)
        t.join()
        self.assertEqual(done, [True])
