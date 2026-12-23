"""MC28: a member taking a workspace out of a hosted channel writes its 'removed' letter to every member in ONE
transaction. One commit per member (~120 per channel) cost 3-4 s per hosted tag on a loaded disk, on the event loop."""
import sqlite3
import unittest

from fastapi import HTTPException

from wingsdesk.sharing import letters as L


class Batch(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE members(room TEXT, id TEXT)")
        self.db.executemany("INSERT INTO members VALUES('r',?)", [(f"m{i}",) for i in range(120)])
        self.db.commit()
        self.box = L.Letters(self.db)

    def test_one_commit_for_all_members(self):
        commits = []
        self.db.set_trace_callback(lambda sql: commits.append(sql) if sql.strip().upper().startswith("COMMIT") else None)
        targets = sorted(self.box.members("r") - {"m0"})
        reached = self.box.send_many("r", "m0", targets, "removed", {"workspace": "a" * 32})
        self.db.set_trace_callback(None)
        self.assertEqual(len(commits), 1)
        self.assertEqual(sorted(reached), targets)
        self.assertEqual(self.db.execute("SELECT count(*), count(DISTINCT id) FROM letters").fetchone(), (120, 120))
        self.assertEqual(self.box.newest("r", "owner") > 0, True)

    def test_full_box_skipped_others_reached(self):
        for _ in range(L.WAITING // 2):
            self.box.send("r", "m0", {"to": "m1", "kind": "note", "body": {}})
        with self.assertRaises(HTTPException):
            self.box.send("r", "m0", {"to": "m1", "kind": "note", "body": {}})
        reached = self.box.send_many("r", "m0", ["m1", "m2", "nobody", "m0"], "removed", {"workspace": "b" * 32})
        self.assertEqual(reached, ["m2"])

    def test_send_unchanged(self):
        self.assertIn("id", self.box.send("r", "m0", {"to": "owner", "kind": "removed", "body": {"w": 1}}))
        with self.assertRaises(HTTPException):
            self.box.send("r", "m0", {"to": "ghost", "kind": "removed", "body": {}})


if __name__ == "__main__":
    unittest.main()
