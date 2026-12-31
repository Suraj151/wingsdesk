"""What an agent sees of a member's copy: changed files with staged and unstaged parts, each side's diff, file names, text
search and kept versions. Each answer keeps to what the member may read, also when a key is only staged."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import workspaces, workspace_status
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import Gate, version
if __package__:
    from .submodule_fixture import git, nested
else:
    from submodule_fixture import git, nested

KEY = "-----BEGIN PRIVATE " + "KEY-----\nabc\n-----END PRIVATE KEY-----\n"
SIDES = ("all", "staged", "unstaged")


def lines(n, **changed):
    return "".join(changed.get(f"l{i}", f"line {i}") + "\n" for i in range(1, n + 1))


@unittest.skipUnless(os.name == "posix", "workspace folders require POSIX")
class AgentView(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root, self.data = base / "shop", base / "data"
        self.root.mkdir()
        self.data.mkdir()
        self.g = Gate(self.data)
        self.link = workspaces.local({"server": {"data_dir": str(self.data)}}, "alpha", "shop")[0]["link_id"]
        workspaces.link(self.data, self.link, self.root)
        self.a = self.link, "ben"
        self.enterContext(patch.object(workspace_status, "WAIT", 30))
        files = {"app.py": lines(30), "gone.txt": "old\n", "config.txt": "plain\n", "local.txt": "ignored\n", "logo.png": "\x89PNG\x00\x01\n",
                 ".gitignore": "local.txt\n"}
        for name, text in files.items():
            (self.root / name).write_text(text)
        git(self.root, "init", "-q")
        git(self.root, "add", "-Af")
        git(self.root, "commit", "-qm", "one")

    def grant(self, who="ben", **kw):
        return self.g.grant(self.link, who, dict(read=True, review="before") | kw)

    def rows(self, member="ben", folder="", limit=((), ())):
        return {r["path"]: r for r in self.g.changed_files(self.link, member, folder, limit)["changes"]}

    def test_staged_line_10_and_unstaged_line_20_are_told_apart(self):
        self.grant()
        app = self.root / "app.py"
        app.write_text(lines(30, l10="staged ten"))
        git(self.root, "add", "app.py")
        app.write_text(lines(30, l10="staged ten", l20="later twenty"))
        row = self.rows()["app.py"]
        self.assertEqual((row["status"], row.get("staged"), row.get("unstaged")), ("modified", "modified", "modified"))
        staged, unstaged, both = (self.g.compare(*self.a, "app.py", side)["diff"] for side in ("staged", "unstaged", "all"))
        self.assertIn("+staged ten", staged)
        self.assertNotIn("twenty", staged)
        self.assertIn("+later twenty", unstaged)
        self.assertNotIn("+staged ten", unstaged)
        self.assertIn("+staged ten", both)
        self.assertIn("+later twenty", both)
        self.assertEqual(self.g.compare(*self.a, "app.py", "staged")["side"], "staged")
        with self.assertRaisesRegex(ChangesError, "side is"):
            self.g.compare(*self.a, "app.py", "index")
        git(self.root, "reset", "-q")  # nothing staged any more
        with self.assertRaisesRegex(ChangesError, "Nothing is staged"):
            self.g.compare(*self.a, "app.py", "staged")

    def test_new_deleted_and_staged_then_deleted_files(self):
        self.grant()
        (self.root / "new.txt").write_text("brand new\n")
        (self.root / "gone.txt").unlink()
        (self.root / "brief.txt").write_text("staged then removed\n")
        git(self.root, "add", "brief.txt")
        (self.root / "brief.txt").unlink()
        rows = self.rows()
        self.assertEqual((rows["new.txt"]["status"], rows["new.txt"].get("unstaged"), rows["new.txt"].get("staged")), ("added", "added", None))
        self.assertEqual((rows["gone.txt"]["status"], rows["gone.txt"].get("unstaged")), ("deleted", "deleted"))
        self.assertEqual((rows["brief.txt"].get("staged"), rows["brief.txt"].get("unstaged")), ("added", "deleted"))
        self.assertIn("+brand new", self.g.compare(*self.a, "new.txt", "unstaged")["diff"])
        self.assertIn("+brand new", self.g.compare(*self.a, "new.txt")["diff"])
        with self.assertRaisesRegex(ChangesError, "Nothing is staged"):
            self.g.compare(*self.a, "new.txt", "staged")
        self.assertIn("-old", self.g.compare(*self.a, "gone.txt", "unstaged")["diff"])
        self.assertIn("+staged then removed", self.g.compare(*self.a, "brief.txt", "staged")["diff"])
        self.assertIn("-staged then removed", self.g.compare(*self.a, "brief.txt", "unstaged")["diff"])
        with self.assertRaisesRegex(ChangesError, "Nothing is changed"):  # the last commit and the folder agree
            self.g.compare(*self.a, "brief.txt", "all")
        self.assertEqual(self.rows(folder="gone.txt").keys(), {"gone.txt"}, "a path narrows the list")

    def test_what_may_not_be_read_is_never_listed_nor_diffed(self):
        self.grant()
        (self.root / ".env").write_text("A=1\n")
        (self.root / "token.txt").write_text("t\n")
        git(self.root, "add", "-f", ".env", "token.txt")
        (self.root / "local.txt").write_text("ignored and changed\n")
        (self.root / "config.txt").write_text("plain\n" + KEY)
        git(self.root, "add", "config.txt")
        (self.root / "config.txt").write_text("plain again\n")  # the key is only staged now
        rows = self.rows()
        for hidden in (".env", "token.txt", "local.txt"):
            self.assertNotIn(hidden, rows)
            for side in SIDES:
                with self.subTest(hidden, side=side), self.assertRaises(ChangesError):
                    self.g.compare(*self.a, hidden, side)
        self.assertIn("config.txt", rows)
        with self.assertRaisesRegex(ChangesError, "not shared"):
            self.g.compare(*self.a, "config.txt", "staged")
        with self.assertRaisesRegex(ChangesError, "not shared"):
            self.g.compare(*self.a, "config.txt", "unstaged")  # the key leaves the index: it is in these lines too
        self.assertNotIn("PRIVATE", self.g.compare(*self.a, "config.txt", "all")["diff"])
        self.assertNotIn("ignored", str(self.g.search(*self.a, "ignored")))
        self.assertFalse(self.g.find(*self.a, "token")["files"])
        # Allowed by its exact name, the owner's choice: then it is shown.
        self.grant(exceptions=[".env"])
        self.assertIn(".env", self.rows())
        self.assertIn("+A=1", self.g.compare(*self.a, ".env", "staged")["diff"])

    def test_binary_file_says_so(self):
        self.grant()
        (self.root / "logo.png").write_bytes(b"\x89PNG\x00\x02\n")
        self.assertIn("logo.png", self.rows())
        for side in ("all", "unstaged"):
            with self.subTest(side), self.assertRaisesRegex(ChangesError, "not a text file"):
                self.g.compare(*self.a, "logo.png", side)

    def test_rights_with_for_message_both_have_to_allow(self):
        (self.root / "app.py").write_text(lines(30, l1="x"))
        self.grant()
        for work in (lambda limit: self.rows(limit=limit), lambda limit: self.g.compare(*self.a, "app.py", "all", limit),
                     lambda limit: self.g.search(*self.a, "line", limit=limit), lambda limit: self.g.find(*self.a, "app", limit),
                     lambda limit: self.g.kept(*self.a, "app.py", "", limit)):
            with self.subTest(work), self.assertRaisesRegex(ChangesError, "Read access"):
                work((("carol",), ()))  # carol asked ben's agent, and carol may not read
            self.grant("carol")
            self.assertTrue(work((("carol",), ())))
            self.g.revoke(self.link, "carol")
        self.g.revoke(*self.a)
        for side in SIDES:
            with self.assertRaisesRegex(ChangesError, "Read access"):
                self.g.compare(*self.a, "app.py", side)
        with self.assertRaisesRegex(ChangesError, "Read access"):
            self.rows()

    def test_versions_are_shown_like_the_file(self):
        self.grant(modify=True, review="end")
        self.g.submit(*self.a, [dict(path="config.txt", op="modify", version=version("plain\n"), text="second\n")], people=["ben"])
        kept = self.g.kept(*self.a, "config.txt")
        self.assertEqual([v["who"] for v in kept["versions"]][0], ["ben"])
        old = kept["versions"][-1]["id"]
        self.assertEqual(self.g.kept(*self.a, "config.txt", old)["text"], "plain\n")
        # The fixture commits .gitignore. Version access follows the same rule as opening it.
        self.assertEqual(self.g.kept(*self.a, ".gitignore")["path"], ".gitignore")
        (self.root / ".cache").write_text("local only")
        for path in (".cache", ".env", "local.txt"):
            with self.assertRaises(ChangesError):
                self.g.kept(*self.a, path)

    def test_no_git(self):
        self.grant()
        git(self.root, "rev-parse")  # there is one: take it away
        import shutil
        shutil.rmtree(self.root / ".git")
        got = self.g.changed_files(*self.a)
        self.assertEqual((got["changes"], got["git"]), ([], False))
        with self.assertRaisesRegex(ChangesError, "with Git"):
            self.g.compare(*self.a, "app.py")


@unittest.skipUnless(os.name == "posix", "workspace folders require POSIX")
class SubmoduleView(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = nested(base)
        data = base / "data"
        data.mkdir()
        self.g = Gate(data)
        self.link = workspaces.local({"server": {"data_dir": str(data)}}, "launch", "shop")[0]["link_id"]
        workspaces.link(data, self.link, self.root)
        self.g.grant(self.link, "ben", dict(read=True, review="before"))
        self.enterContext(patch.object(workspace_status, "WAIT", 30))

    def test_files_inside_submodules_are_listed_with_their_sides(self):
        before = git(self.root / "apps/firmware", "diff", "--cached")
        got = self.g.changed_files(self.link, "ben")
        rows = {r["path"]: r for r in got["changes"]}
        fw = "apps/firmware/"
        self.assertEqual((rows[fw + "same.txt"].get("staged"), rows[fw + "same.txt"].get("unstaged")), ("modified", "modified"))
        self.assertEqual(rows[fw + "remove.txt"].get("staged"), "deleted")
        self.assertIn(fw + "vendor/sensor/same.txt", rows)
        self.assertIn("same.txt", rows)
        for hidden in (fw + ".env", fw + "ignored.txt"):
            self.assertNotIn(hidden, rows)
        self.assertNotIn("apps/firmware", rows, "its own files stand instead of the folder")
        self.assertIn("+stage", self.g.compare(self.link, "ben", fw + "same.txt", "staged")["diff"])
        self.assertNotIn("working copy", self.g.compare(self.link, "ben", fw + "same.txt", "staged")["diff"])
        self.assertIn("+working copy", self.g.compare(self.link, "ben", fw + "same.txt", "unstaged")["diff"])
        only = {r["path"] for r in self.g.changed_files(self.link, "ben", "apps/firmware/vendor")["changes"]}
        self.assertEqual(only, {fw + "vendor/sensor/same.txt"})
        self.assertEqual(git(self.root / "apps/firmware", "diff", "--cached"), before, "the index is never changed by looking")


if __name__ == "__main__":
    unittest.main()
