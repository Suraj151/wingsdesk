"""workspaces.sqlite3 uses a write-ahead log (WAL), so a look at a workspace does not wait behind a writer.

1. database() turns WAL on at the first opening; the mode stays in the file.
2. A reader gets its answer at once while another connection holds a write transaction open.
3. One idle connection stays open, so a request's close does not checkpoint and delete the log every time.
4. A log left from a removed file is deleted before the file is made again.
5. The paths that copy or move the file keep a row that is still only in the -wal file: a restore point (backup
   API), start fresh and its undo (the side files move along), and the damage check of an emptied main file.
"""
from contextlib import closing
import shutil
import random
import sqlite3
import time
from unittest.mock import patch

from wingsdesk import restore
from wingsdesk.server import workspaces
from wingsdesk.sharing import safe_db
from tests.test_workspace_own import Base


class Wal(Base):
    def setUp(self):
        super().setUp()
        self.path = self.data / "workspaces.sqlite3"
        self.place = restore.Place(None, self.data, home=self.base)
        self.addCleanup(workspaces.release)

    def names(self, path):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            return [n for n, in db.execute("SELECT name FROM workspace_names ORDER BY name")]

    def test_on_after_the_first_opening_and_kept_in_the_file(self):
        with self.db() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL: a commit is on the disk
        with closing(sqlite3.connect(self.path)) as other:  # not through database(): the mode is in the file
            self.assertEqual(other.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_a_reader_does_not_wait_behind_a_writer(self):
        self.create("a", "shop", "p")
        with self.db() as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE workspace_names SET name='other'")
            started = time.monotonic()
            with closing(sqlite3.connect(self.path, timeout=0)) as reader:  # no wait at all: a lock would fail at once
                self.assertEqual([n for n, in reader.execute("SELECT name FROM workspace_names")], ["shop"])
            self.assertLess(time.monotonic() - started, 1)
            writer.rollback()

    def test_a_restore_point_keeps_a_row_still_in_the_log(self):
        self.create("a", "shop", "p")
        with self.db() as open_meanwhile:  # the server still has it open: nothing is checkpointed yet
            self.create("a", "kitchen", "q")
            self.assertGreater((self.data / "workspaces.sqlite3-wal").stat().st_size, 0)
            plain = self.base / "plain.sqlite3"
            shutil.copy2(self.path, plain)  # what a plain copy of the main file alone would keep
            point = restore.save(self.place)
            self.assertIsNotNone(point)
            self.assertEqual(self.names(point / "data/workspaces.sqlite3"), ["kitchen", "shop"])
            open_meanwhile.execute("SELECT 1").fetchone()
        with closing(sqlite3.connect(plain)) as db:  # the main file alone: what is still in the log is missing
            self.assertNotIn(("kitchen",), db.execute("SELECT name FROM sqlite_master WHERE name='workspace_names'")
                             .fetchall() and db.execute("SELECT name FROM workspace_names").fetchall())

    def test_start_fresh_and_undo_move_the_side_files_along(self):
        self.create("a", "shop", "p")
        keep = workspaces.database(self.data)  # the log stays while a connection is open
        self.addCleanup(keep.close)
        self.create("a", "kitchen", "q")
        wal = self.data / "workspaces.sqlite3-wal"
        self.assertTrue(wal.exists())
        kept = restore.start_fresh(self.place)
        self.assertFalse(self.path.exists() or wal.exists() or (self.data / "workspaces.sqlite3-shm").exists())
        self.assertTrue((kept / "data/workspaces.sqlite3-wal").exists())
        keep.close()
        restore.undo_fresh(self.place, kept)
        self.assertEqual(self.names(self.path), ["kitchen", "shop"])

    def test_an_emptied_file_beside_a_log_is_told(self):
        """SQLite can't read a log through an empty main file (a new WAL database writes the header first), so the
        log brings nothing back: people are told. A broken log is left where it is."""
        self.data.mkdir(parents=True)
        self.path.write_bytes(b"")
        (self.data / "workspaces.sqlite3-wal").write_bytes(b"x")
        with patch.object(safe_db, "tell") as told, patch.object(safe_db, "_checked", set()):
            safe_db.sound(self.path, "workspaces")
        told.assert_called_once_with("workspaces")
        self.assertTrue((self.data / "workspaces.sqlite3-wal").exists())

    def test_an_empty_file_being_made_is_not_told(self):
        self.data.mkdir(parents=True)
        self.path.write_bytes(b"")
        (self.data / "workspaces.sqlite3-journal").write_bytes(b"")
        with patch.object(safe_db, "tell") as told, patch.object(safe_db, "_checked", set()):
            safe_db.sound(self.path, "workspaces")
        told.assert_not_called()

    def test_an_emptied_file_with_its_old_log_is_set_aside_and_told(self):
        """The main file cut to nothing while a log of later changes was left: the log can't bring the tables back."""
        self.data.mkdir(parents=True)
        with closing(sqlite3.connect(self.path)) as db, closing(sqlite3.connect(self.path)) as keep:
            db.execute("PRAGMA journal_mode=wal")
            db.execute("CREATE TABLE t(x)")
            db.commit()
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("INSERT INTO t VALUES (1)")
            db.commit()
            saved = {side: (self.data / ("workspaces.sqlite3" + side)).read_bytes() for side in ("-wal", "-shm")}
        for side, data in saved.items():
            (self.data / ("workspaces.sqlite3" + side)).write_bytes(data)
        self.path.write_bytes(b"")
        with patch.object(safe_db, "tell") as told, patch.object(safe_db, "_checked", set()):
            safe_db.sound(self.path, "workspaces")
        told.assert_called_once_with("workspaces")
        self.assertFalse(self.path.exists())
        kept = sorted(p.name.split(".damaged-")[0] + p.name[-4:] for p in self.data.glob("workspaces.sqlite3.damaged-*"))
        self.assertEqual(len(kept), 3, kept)  # the main file, its log and the shared memory, side by side

    def test_an_emptied_file_with_a_log_without_frames_is_told_not_set_aside(self):
        self.data.mkdir(parents=True)
        self.path.write_bytes(b"")
        (self.data / "workspaces.sqlite3-wal").write_bytes(b"\x37\x7f\x06\x82" + bytes(28))  # header only
        with patch.object(safe_db, "tell") as told, patch.object(safe_db, "_checked", set()):
            safe_db.sound(self.path, "workspaces")
        told.assert_called_once_with("workspaces")
        self.assertTrue(self.path.exists())

    def killed(self):
        """A database whose writer was killed: rows in its log that are not yet in the main file."""
        self.data.mkdir(parents=True)
        with closing(sqlite3.connect(self.path)) as db, closing(sqlite3.connect(self.path)) as keep:
            db.execute("PRAGMA journal_mode=wal")
            db.execute("CREATE TABLE t(x)")
            db.commit()
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.executemany("INSERT INTO t VALUES (?)", [(n,) for n in range(20)])
            db.commit()
            saved = {side: (self.data / ("workspaces.sqlite3" + side)).read_bytes() for side in ("-wal", "-shm")}
        for side, data in saved.items():
            (self.data / ("workspaces.sqlite3" + side)).write_bytes(data)

    def test_a_sound_file_takes_its_log_back_on_opening(self):
        self.killed()
        with patch.object(safe_db, "tell") as told, patch.object(safe_db, "_checked", set()):
            safe_db.sound(self.path, "workspaces")
        told.assert_not_called()
        log = self.data / "workspaces.sqlite3-wal"
        self.assertFalse(log.exists() and log.stat().st_size, "checkpointed: all in the main file")
        with closing(sqlite3.connect(f"file:{self.path}?immutable=1", uri=True)) as db:  # the main file alone
            self.assertEqual(db.execute("SELECT count(*) FROM t").fetchone()[0], 20)

    def test_an_overwritten_file_with_a_log_is_kept_and_the_log_not_replayed(self):
        self.killed()
        garbage = random.Random(3).randbytes(self.path.stat().st_size + 100)
        log = (self.data / "workspaces.sqlite3-wal").read_bytes()
        self.path.write_bytes(garbage)
        with patch.object(safe_db, "tell") as told, patch.object(safe_db, "_checked", set()):
            safe_db.sound(self.path, "workspaces")
        told.assert_called_once_with("workspaces")
        self.assertFalse(self.path.exists())
        kept = {p.name.rsplit("-", 1)[-1] if p.name.endswith(("-wal", "-shm")) else "": p.read_bytes()
                for p in self.data.glob("workspaces.sqlite3.damaged-*")}
        self.assertEqual(kept.get(""), garbage, "the file as it was")
        self.assertEqual(kept.get("wal"), log, "and its log, not replayed")

    def held(self):
        return workspaces._held[None][1]

    def test_one_idle_connection_keeps_the_log(self):
        self.create("a", "shop", "p")
        held = self.held()
        self.assertFalse(held.in_transaction)
        self.assertIsNone(held.isolation_level)  # autocommit: it never begins a transaction
        wal = self.data / "workspaces.sqlite3-wal"
        self.create("a", "kitchen", "q")  # every connection of the request is closed again
        self.assertTrue(wal.exists())
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:  # no lock in the way of a writer elsewhere
            writer.execute("BEGIN EXCLUSIVE")
            writer.rollback()
        workspaces.release()
        self.assertFalse(wal.exists())  # the last one out checkpoints: everything is in the main file
        self.assertEqual(self.names(self.path), ["kitchen", "shop"])

    def test_only_one_data_folder_is_held(self):
        workspaces.database(self.data).close()
        workspaces.database(self.base / "other").close()
        self.assertEqual(workspaces._held[None][0], self.base / "other" / "workspaces.sqlite3")
        workspaces.release(self.path)  # not the held one: nothing happens
        self.assertIn(None, workspaces._held)

    def test_a_log_left_from_a_removed_file_is_not_replayed(self):
        self.create("a", "shop", "p")
        saved = {side: (self.data / ("workspaces.sqlite3" + side)).read_bytes() for side in ("-wal", "-shm")}
        workspaces.release()
        self.path.unlink()
        for side, data in saved.items():  # what a crash between deleting the file and its log could leave
            (self.data / ("workspaces.sqlite3" + side)).write_bytes(data)
        with self.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='workspace_names'").fetchone())
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
