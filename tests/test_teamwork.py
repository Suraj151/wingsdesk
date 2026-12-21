"""The host's part of who is working on what: what it keeps, what it refuses and what it says."""
import sqlite3
import unittest

from fastapi import HTTPException

from wingsdesk.sharing.letters import Letters
from wingsdesk.sharing.teamwork import FILES, TeamWork, sentence

W, BASE = "a" * 32, "b" * 40


def card(*ranges, path="spi.py", clashes=None, **more):
    return dict(dict(task="Online shop", branch="work", base=BASE, files=[dict(path=path, ranges=list(ranges), hash="", new=False)], more=0,
                     clashes={k: [dict(path=path, lines=v)] for k, v in (clashes or {}).items()}), **more)


class Work(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""CREATE TABLE rooms(id TEXT PRIMARY KEY);
            CREATE TABLE members(id TEXT PRIMARY KEY, room TEXT REFERENCES rooms(id) ON DELETE CASCADE);
            INSERT INTO rooms VALUES('r'),('other'); INSERT INTO members VALUES('b','r'),('c','r');""")
        Letters(self.db)
        self.db.execute("INSERT INTO workspace_names VALUES(?,'r','shop')", (W,))
        self.db.commit()
        self.team = TeamWork(self.db)

    def put(self, who, work):
        said = self.team.put("r", who, dict(workspace=W, work=work))
        return said if said is None else [s[0] for s in said]

    def test_a_clash_is_said_once_and_closes_itself(self):
        self.assertEqual(self.put("owner", card([0, 5])), ["started"])
        self.assertEqual(self.put("b", card([3, 4])), ["started"])
        self.assertEqual(self.put("b", card([3, 4], clashes={"owner": [3, 4]})), ["met"])
        self.assertEqual(self.put("owner", card([0, 5], clashes={"b": [3, 4]})), [])
        self.assertIsNone(self.put("owner", card([0, 5], clashes={"b": [3, 4]})), "nothing new, nothing sent on")
        met = self.team.view("r")["met"]
        self.assertEqual([(m["members"], m["files"]) for m in met], [(["b", "owner"], [dict(path="spi.py", lines=[3, 4], quiet=False)])])
        self.assertEqual(self.put("owner", card([0, 5])), [])
        self.assertEqual(self.put("b", card([9, 9])), ["parted"])

    def test_quiet_until_another_file(self):
        self.put("owner", card([0, 5]))
        self.put("b", card([3, 4], clashes={"owner": [3, 4]}))
        self.assertEqual(self.team.quiet("r", "b", dict(workspace=W, member="owner"))[0][0], "quiet")
        self.assertTrue(self.team.view("r")["met"][0]["files"][0]["quiet"])
        with self.assertRaises(HTTPException):
            self.team.quiet("r", "b", dict(workspace=W, member="owner"))
        with self.assertRaises(HTTPException, msg="not theirs"):
            self.team.quiet("r", "c", dict(workspace=W, member="owner"))
        both = card([3, 4], clashes={"owner": [3, 4]})
        both["files"] += [dict(path="new.py", ranges=[[0, 0]])]
        both["clashes"]["owner"] += [dict(path="new.py", lines=[0, 0])]
        theirs = card([0, 5])
        theirs["files"] += [dict(path="new.py", ranges=[[0, 0]])]
        self.put("owner", theirs)
        self.assertEqual(self.put("b", both), ["met"])

    def test_pausing_and_stopping_say_no_false_peace(self):
        self.put("owner", card([0, 5]))
        self.put("b", card([3, 4], clashes={"owner": [3, 4]}))
        self.assertEqual(self.put("b", card([3, 4], paused=True)), [])
        self.assertEqual(self.team.view("r")["met"], [])
        self.assertEqual(self.put("b", None), ["stopped"])
        self.assertEqual(self.put("b", None), [])

    def test_invented_clashes(self):
        self.put("owner", card([0, 5]))
        self.assertEqual(self.put("b", card([1, 1], clashes={"owner": [1, 1], "nobody": [1, 1], "b": [1, 1]})), ["started", "met"])
        self.put("b", card([1, 1], path="other.py", clashes={"owner": [1, 1]}))
        self.assertEqual(self.team.view("r")["met"], [], "the other one doesn't change that file")

    def test_leaving_and_deleting(self):
        self.put("owner", card([0, 5]))
        self.put("b", card([3, 4], clashes={"owner": [3, 4]}))
        before = self.team.version("r")
        self.db.execute("DELETE FROM members WHERE id='b'")
        self.assertGreater(self.team.version("r"), before)
        self.assertEqual([w["member"] for w in self.team.view("r")["work"]], ["owner"])
        self.put("c", card([1, 1]))
        self.db.execute("DELETE FROM rooms WHERE id='r'")
        for table in ("team_work", "team_met", "team_commits", "team_versions"):
            self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)

    def test_refused(self):
        bad = [dict(task=""), dict(task="x" * 161), dict(task=5), dict(branch=None), dict(base="--x"), dict(files="x"), dict(files=[None]),
               dict(files=[dict(path="a", ranges=[[2, 1]])]), dict(files=[dict(path="a", ranges=[[-1, 1]])]), dict(files=[dict(path="a", ranges=[[True, 1]])]),
               dict(files=[dict(path="", ranges=[])]), dict(files=[dict(path="a\0", ranges=[])]), dict(files=[dict(path="a", ranges=[[0, 1]] * 201)]),
               dict(files=[dict(path="a", ranges=[])] * (FILES + 1)), dict(files=[dict(path="a", ranges=[], hash="xyz")]), dict(more=-1), dict(clashes=[]), dict(clashes={"b": "x"}),
               dict(files=[dict(path="x" * 1024 + str(i), ranges=[]) for i in range(1)])]
        for change in bad:
            with self.subTest(str(change)[:80]), self.assertRaises(HTTPException):
                self.put("b", dict(card([0, 1]), **change))
        for workspace in (None, "x", "c" * 32, ["a"]):
            with self.assertRaises(HTTPException):
                self.team.put("r", "b", dict(workspace=workspace, work=card([0, 1])))
        with self.assertRaises(HTTPException, msg="a workspace of another channel"):
            self.team.put("other", "b", dict(workspace=W, work=card([0, 1])))
        self.assertEqual(self.team.view("r")["work"], [])

    def test_only_known_fields_are_kept(self):
        work = card([0, 1], code="secret text", folder="/home/x")
        work["files"][0]["text"] = "secret text"
        self.put("b", work)
        self.assertNotIn("secret", str(self.team.view("r")))
        self.assertNotIn("/home/x", str(self.team.view("r")))

    def test_commits(self):
        good = dict(workspace=W, commit="c" * 40, subject="Check\nerrors", branch="work", files=2, pushed=True, note="")
        for _ in range(3):
            self.team.commit("r", "b", "ben", good)
        shown = self.team.view("r")["commits"]
        self.assertEqual([(c["subject"], c["name"], c["files"]) for c in shown], [("Check errors", "ben", 2)], "the same commit is one card")
        for i in range(70):
            self.team.commit("r", "b", "ben", dict(good, commit=f"{i:040x}"))
        self.assertEqual(len(self.team.view("r")["commits"]), 50)
        self.assertEqual(self.team.view("r")["commits"][0]["commit"], f"{69:040x}")
        for change in (dict(commit="--upload-pack"), dict(commit="abc"), dict(subject=""), dict(files="2"), dict(note="x" * 501)):
            with self.assertRaises(HTTPException):
                self.team.commit("r", "b", "ben", dict(good, **change))

    def test_sentences(self):
        name = {"b": "ben", "owner": "maya"}.get
        self.assertEqual(sentence(("met", "shop", ("b", "owner"), list("abcde")), "ben", name),
                         "ben and maya are changing the same lines in shop: a, b, c and 2 more. Talk before you push.")
        self.assertEqual(sentence(("commit", "shop", None, ["abc1234", "Fix", 1]), "ben", name), "ben shared commit abc1234 in shop: “Fix” · 1 file")


if __name__ == "__main__":
    unittest.main()
