"""The tables of a new installation are made in one step."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from wingsdesk.sharing.safe_db import make_tables


class MakeTables(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "x.sqlite3"

    def names(self, db):
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master")}

    def test_one_step(self):
        with closing(sqlite3.connect(self.path)) as db:
            seen = []
            db.set_trace_callback(seen.append)
            make_tables(db, "CREATE TABLE IF NOT EXISTS a(x); CREATE TABLE IF NOT EXISTS b(x); CREATE INDEX IF NOT EXISTS c ON a(x)")
            self.assertEqual(self.names(db), {"a", "b", "c"})
            self.assertEqual(sum("COMMIT" in s for s in seen), 1)
            self.assertFalse(db.in_transaction)

    def test_an_error_leaves_nothing_half_made(self):
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(sqlite3.Error):
                make_tables(db, "CREATE TABLE IF NOT EXISTS a(x); CREATE TABEL b(x)")
            self.assertEqual(self.names(db), set())
            self.assertFalse(db.in_transaction)

    def test_an_existing_installation_is_not_written_to_and_keeps_its_rows(self):
        script = "CREATE TABLE IF NOT EXISTS a(x); CREATE TABLE IF NOT EXISTS b(x)"
        with closing(sqlite3.connect(self.path)) as db, db:
            make_tables(db, script)
            db.execute("INSERT INTO a VALUES(1)")
        before = self.path.read_bytes()
        with closing(sqlite3.connect(self.path)) as db:
            make_tables(db, script)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
