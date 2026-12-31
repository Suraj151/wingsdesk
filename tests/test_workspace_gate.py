from contextlib import closing
import json
from pathlib import Path
import os
import time
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_files import SECRET, Tree
from wingsdesk.server.workspace_gate import Gate, Transaction, version


def change(path="app.py", old="before\n", new="after\n"):
    return dict(path=path, version=version(old), text=new or "",
                op="create" if old is None else "delete" if new is None else "modify")


class GateTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.base / "data"
        self.root = self.base / "shop"
        self.root.mkdir()
        self.file = self.root / "app.py"
        self.file.write_text("before\n")
        self.g = Gate(self.data)
        row = workspaces.local({"server":{"data_dir":str(self.data)}}, "alpha", "shop")[0]
        self.link = row["link_id"]
        workspaces.link(self.data, self.link, self.root)
        self.a = self.link, "ben"

    def grant(self, **kw):
        return self.g.grant(*self.a, dict(read=True, modify=True, review="end") | kw)

    def test_folder_batch_rechecks_individually_when_git_rejects_batch(self):
        from wingsdesk.server import workspace_files
        self.grant()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        asked = [dict(folder=f"folder{i}") for i in range(20)]
        for request in asked:
            (self.root / request["folder"]).mkdir()
        (self.root / ".gitignore").write_text("folder7/\n")
        original = workspace_files._check_ignore
        with patch.object(workspace_files, "_check_ignore", wraps=original) as git:
            expected = self.g.folders(*self.a, asked)
            self.assertEqual(git.call_count, 2)  # all at once, and the refused one again for its reason
        self.assertEqual(expected[7]["status"], 403)
        def reject_batch(root, paths, *args):
            return None if len(paths) > 1 else original(root, paths, *args)
        with patch.object(workspace_files, "_check_ignore", side_effect=reject_batch):
            actual = self.g.folders(*self.a, asked)
        self.assertEqual([r.get("status", 200) for r in actual],
                         [403 if i == 7 else 200 for i in range(20)])

    def test_folder_batch_checks_git_again_on_every_request(self):
        self.grant()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        for name in ("one", "two", "private"):
            (self.root / name).mkdir()
            (self.root / name / "example.txt").write_text("ok")
        rules = self.root / ".gitignore"
        rules.write_text("private/\n")
        asked = [dict(folder=name) for name in ("one", "two", "private", "../escape", "one")]
        result = self.g.folders(*self.a, asked)
        self.assertEqual([r.get("status", 200) for r in result], [200, 200, 403, 403, 200])
        rules.write_text("two/\n")
        result = self.g.folders(*self.a, asked)
        self.assertEqual([r.get("status", 200) for r in result], [200, 403, 200, 403, 200])

    def test_a_renamed_file_keeps_its_discussion_and_versions(self):
        self.g.grant(*self.a, dict(read=True, review="full"), ack_full=True)
        said = lambda path: [i["text"] for i in self.g.feedback(self.link, path)]
        self.g.feedback(self.link, "app.py", lambda items: {"x": dict(id="x", at=1, text="Why?")})
        self.g.submit(*self.a, [change("app.py", "before\n", "middle\n")], people=["ben"])
        old = self.g.read(*self.a, "app.py")["version"]
        rename = lambda a, b: self.g.submit(*self.a, [dict(path=a, op="delete", version=old, text=""), dict(path=b, op="create", version="", text="middle\n")], people=["ben"])
        done = rename("app.py", "main.py")
        self.assertEqual((said("main.py"), said("app.py")), (["Why?"], []))
        self.assertEqual([v["who"] for v in self.g.versions(self.link, "main.py")][-1], [])  # the text before the first change, kept under the new name
        self.assertEqual(self.g.versions(self.link, "app.py"), [])
        self.g.undo(self.link, done["id"])  # taken back: under the old name again
        self.assertEqual((said("app.py"), said("main.py")), (["Why?"], []))
        # Two files with the same text: nothing to know which one it is, nothing moves.
        (self.root / "twin.py").write_text("middle\n")
        self.g.submit(*self.a, [dict(path=p, op="delete", version=old, text="") for p in ("app.py", "twin.py")] + [change("new.py", None, "middle\n")])
        self.assertEqual((said("app.py"), said("new.py")), (["Why?"], []))

    def test_read_and_revoke(self):
        with self.assertRaises(ChangesError):
            self.g.files(*self.a)
        self.grant(modify=False, review="before")
        with self.assertRaisesRegex(ChangesError, "only read"):  # read only: not even a suggestion
            self.g.submit(*self.a,[change()])
        self.assertEqual(self.g.files(*self.a), [dict(path="app.py", size=7)])
        self.assertEqual(self.g.read(*self.a,"app.py")["version"], version("before\n"))
        with self.assertRaises(ChangesError):
            self.g.read(self.link,"other","app.py")
        self.grant(review="before")
        pending = self.g.submit(*self.a,[change()])
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(self.file.read_text(),"before\n")
        self.g.revoke(*self.a)
        with self.assertRaises(ChangesError):
            self.g.read(*self.a,"app.py")
        with self.assertRaises(ChangesError):
            self.g.decide(self.link,pending["id"],["app.py"])

    def test_a_list_that_is_used_again_is_never_an_old_one(self):
        self.grant()
        git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(self.root), *a], check=True, capture_output=True)
        later = self.root / "src/later.py"
        steps = [lambda: None, lambda: git("init", "-q"), lambda: git("add", "."), lambda: git("commit", "-qm", "x"),
                 lambda: self.file.write_text("BEFORE\n"), lambda: git("commit", "-qam", "y"), lambda: git("reset", "-q", "--soft", "HEAD~1"),
                 lambda: (later.parent.mkdir(), later.write_text("1")), lambda: (self.root / ".gitignore").write_text("src/\n"),
                 lambda: (self.root / ".gitignore").unlink(), lambda: (self.root / ".git/info/exclude").write_text("later.py\n"),
                 lambda: (self.base / ".gitignore").write_text("x"), lambda: git("config", "core.excludesFile", "/nowhere"),
                 lambda: self.file.unlink(), lambda: git("checkout", "-q", "HEAD", "app.py")]
        both = lambda: [[{k: v for k, v in f.items() if k != "tag"} for f in g.folders(*self.a, [{}, {"folder": "src"}])] for g in (self.g, Gate(self.data))]
        with patch("wingsdesk.server.workspace_status.WAIT", 30):  # here Git always answers before the list goes
            for n, step in enumerate(steps):
                step()
                with self.subTest(step=n):
                    self.assertEqual(*both())
            with patch("wingsdesk.server.workspace_status.read", side_effect=AssertionError("Git again")):
                self.assertEqual(self.g.folders(*self.a, [{}]), self.g.folders(*self.a, [{}]), "nothing changed: Git is not asked")
            with patch("wingsdesk.server.workspace_status.FRESH", 0), patch("wingsdesk.server.workspace_status.read", side_effect=ChangesError(503, "busy")):
                self.assertNotIn("status", self.g.files(*self.a)[0])
            self.assertEqual(*both(), "a list without Git's answer is not kept")
        self.g.revoke(*self.a)
        with self.assertRaises(ChangesError):
            self.g.files(*self.a)

    def test_suggestion_in_transit_cannot_become_a_direct_write(self):
        self.grant(review="before")
        suggestion = dict(change(), expected_review="before")
        self.grant(review="end")
        with self.assertRaisesRegex(ChangesError, "Permissions changed"):
            self.g.submit(*self.a, [suggestion])
        self.assertEqual(self.file.read_text(), "before\n")
        self.assertEqual(self.g.submit(*self.a, [dict(change(), expected_review="end")])["status"], "applied")

    def test_warning(self):
        for ack in (False, "true", 1):
            with self.assertRaises(ChangesError):
                self.g.grant(*self.a,dict(review="full"),ack)
        with self.assertRaises(ChangesError):
            self.grant(create=True,delete=True)
        self.g.grant(*self.a,dict(review="full"),True)
        result = self.g.submit(*self.a,[change(new=None),change("new",None,"created")],agent="claude")
        self.assertFalse(self.file.exists())
        self.assertEqual(self.g.view(self.link)["history"][0]["agent"],"claude")
        self.g.undo(self.link,result["id"])
        self.assertEqual(self.file.read_text(),"before\n")
        self.assertFalse((self.root/"new").exists())

    def test_a_new_file_brings_its_new_folder(self):
        new = change("asha/notes/testfile.txt", None, "this is new\n")
        self.grant(create=True, review="before")
        sent = self.g.submit(*self.a, [new])
        self.assertEqual(sent["status"], "pending")
        self.assertFalse((self.root / "asha").exists(), "asking makes nothing")
        self.assertEqual(self.g.view(self.link)["requests"][0]["files"][0]["status"], "added")
        self.g.decide(self.link, sent["id"], [new["path"]])
        self.assertEqual((self.root / new["path"]).read_text(), "this is new\n")
        self.assertIn("asha", [f["path"] for f in self.g.files(*self.a) if f.get("folder")])
        self.assertIn(new["path"], [f["path"] for f in self.g.files(*self.a, "asha/notes")])
        # Undone: the folders made for it go too, but never one with something in it.
        self.g.undo(self.link, sent["id"])
        self.assertFalse((self.root / "asha").exists())
        self.grant(create=True)
        done = self.g.submit(*self.a, [new, change("asha/second.txt", None, "2\n")])
        self.assertEqual(done["status"], "applied")
        (self.root / "asha/mine.txt").write_text("the owner's\n")
        items = self.g.review(*self.a)
        self.g.close_review(*self.a, [], [f["path"] for f in items["files"]], items["revision"])
        self.assertEqual([str(p.relative_to(self.root)) for p in (self.root / "asha").rglob("*")], ["asha/mine.txt"])

    def test_declined_or_failed_leaves_no_folder(self):
        self.grant(create=True, review="before")
        sent = self.g.submit(*self.a, [change("new/a.txt", None, "a\n")])
        self.g.decide(self.link, sent["id"], [])
        self.assertFalse((self.root / "new").exists())
        self.grant(create=True)
        real = Tree.replace
        def fails(tree, path, *rest):
            if path == "other/b.txt" and rest[1] is not None:
                with tree.parent(path, make=True):
                    raise OSError("disk full")
            return real(tree, path, *rest)
        gone = os.unlink
        def later(*args, **kwargs):     # the clock of the disk is coarse: without this the fault shows once in 25 runs
            time.sleep(.02)
            return gone(*args, **kwargs)
        with patch.object(Tree, "replace", fails), patch("os.unlink", later), self.assertRaises(ChangesError):
            self.g.submit(*self.a, [change("new/a.txt", None, "a\n"), change("other/b.txt", None, "b\n")])
        self.assertEqual([p.name for p in self.root.iterdir()], ["app.py"])

    def test_only_folders_made_for_the_file_are_taken_back(self):
        self.grant(create=True)
        real = os.mkdir
        def only_the_first(name, *a, **kw):
            if name == "deep":
                raise OSError("disk full")
            return real(name, *a, **kw)
        with patch("wingsdesk.server.workspace_files.os.mkdir", only_the_first), self.assertRaises(ChangesError):
            self.g.submit(*self.a, [change("asha/deep/a.txt", None, "a\n")])
        self.assertFalse((self.root / "asha").exists(), "the second folder failed: the first one goes too")
        # The owner makes the folder in the same moment: it is theirs and stays after Undo.
        plan = Transaction.plan
        def owner_first(tx, files):
            plan(tx, files)
            (self.root / "asha").mkdir()
        with patch.object(Transaction, "plan", owner_first):
            done = self.g.submit(*self.a, [change("asha/deep/a.txt", None, "a\n")])
        self.g.undo(self.link, done["id"])
        self.assertEqual([p.name for p in (self.root / "asha").iterdir()], [])
        # Taken away and made again by the owner after it was written: another folder, so it stays too.
        done = self.g.submit(*self.a, [change("new/a.txt", None, "a\n")])
        (self.root / "new").rename(self.root / "was")
        (self.root / "new").mkdir()
        (self.root / "was/a.txt").rename(self.root / "new/a.txt")
        try:
            self.g.undo(self.link, done["id"])
        except ChangesError:
            pass  # moving changed the file's own identity: then nothing is undone at all
        self.assertTrue((self.root / "new").is_dir())

    def test_killed_between_folder_and_file(self):
        self.grant(create=True)
        class Killed(BaseException):
            pass
        for at in ("os.link", "os.unlink", "os.fsync"):
            with self.subTest(at), patch.object(Transaction, "rollback"), patch.object(Path, "unlink"), \
                    patch("wingsdesk.server.workspace_files." + at, side_effect=Killed), self.assertRaises(Killed):
                self.g.submit(*self.a, [change("new/deep/a.txt", None, "a\n")])
            self.g = Gate(self.data)
            self.assertEqual([p.name for p in self.root.iterdir()], ["app.py"], at)

    def test_new_folders_stay_inside(self):
        self.grant(create=True)
        outside = self.base / "outside"
        outside.mkdir()
        (self.root / "link").symlink_to(outside)
        (self.root / "src").mkdir()
        (self.root / ".gitignore").write_text("build/\n")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        for path, words in (("link/new/a.txt", "could not check|not a folder"), ("app.py/a.txt", "not a folder"), ("../x/a.txt", "can’t be used"),
                            (".git/hooks/a", "can’t be used"), ("/a.txt", "can’t be used"), ("a/", "can’t be used"), ("a\\b.txt", "separated with /"),
                            (".ssh/a.txt", "not shared"), ("build/a.txt", "not shared"), ("src", "is a folder"), ("app.py", "exists already")):
            with self.subTest(path), self.assertRaisesRegex(ChangesError, words):
                self.g.submit(*self.a, [change(path, None, "x\n")])
        with self.assertRaises(ChangesError):     # three new names together would be a Git folder
            self.g.submit(*self.a, [change(p, None, "x\n") for p in ("x/HEAD", "x/objects/a", "x/refs/a")])
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".git", ".gitignore", "app.py", "link", "src"])

    def test_the_page_and_the_app_hide_the_same_names(self):
        page = (Path(__file__).parents[1] / "static/workspace-use.js").read_text()
        self.assertIn("const HIDDEN = /" + SECRET.pattern + "/i;", page)

    def test_pending_selection(self):
        with self.assertRaises(ChangesError):  # nothing was allowed yet
            self.g.submit(*self.a,[change()])
        self.grant(create=True, review="before")
        r = self.g.submit(*self.a,[change(),change("new",None,"hello")])
        self.assertIn("+after",self.g.view(self.link)["requests"][0]["files"][0]["diff"])
        self.g.decide(self.link,r["id"],["app.py"],"only first")
        self.assertEqual(self.file.read_text(),"after\n")
        self.assertFalse((self.root/"new").exists())
        with self.assertRaises(ChangesError):
            self.g.decide(self.link,r["id"],["new"])

    def test_review(self):
        self.grant(create=True)
        self.g.submit(*self.a,[change(),change("new",None,"hello")])
        first = self.g.review(*self.a)
        self.g.submit(*self.a,[change(old="after\n",new="third\n")])
        with self.assertRaises(ChangesError):
            self.g.close_review(*self.a,[],["app.py"],first["revision"])
        r = self.g.review(*self.a)
        self.assertIn("-before",r["files"][0]["diff"])
        self.assertIn("+third",r["files"][0]["diff"])
        self.g.close_review(*self.a,["new"],["app.py"],r["revision"])
        self.assertEqual(self.file.read_text(),"before\n")
        self.assertEqual((self.root/"new").read_text(),"hello")
        self.assertFalse(self.g.review(*self.a)["files"])

    def test_stale(self):
        self.grant()
        r = self.g.submit(*self.a,[change()])
        self.file.write_text("mine")
        self.assertTrue(self.g.review(*self.a)["files"][0]["conflict"])
        with self.assertRaises(ChangesError):
            self.g.undo(self.link,r["id"])
        self.assertEqual(self.file.read_text(),"mine")

    def test_relink(self):
        self.grant(review="before")
        r = self.g.submit(*self.a,[change()])
        workspaces.link(self.data,self.link,None)
        workspaces.link(self.data,self.link,self.root)
        self.assertFalse(self.g.view(self.link)["grants"])
        with self.assertRaises(ChangesError):
            self.g.decide(self.link,r["id"],["app.py"])

    def test_owner_and_member_batch_visibility(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / ".gitignore").write_text("*.tmp\n")
        self.grant()
        asked = [dict(folder=f) for f in (".github", "src")]
        for request in asked:
            folder = self.root / request["folder"]
            folder.mkdir()
            for name in ("a.tmp", ".editorconfig", ".pgpass", "deploy.key"):
                (folder / name).write_text("example")
        for member in (None, "ben", None):
            for request, result in zip(asked, self.g.folders(self.link, member, asked), strict=True):
                if member is not None and request["folder"] == ".github":
                    self.assertIn("error", result)
                    continue
                rows = {Path(r["path"]).name: r.get("ignored", False) for r in result["rows"]}
                self.assertEqual(rows, {".editorconfig": False, "a.tmp": True} if member is None else {})
                path = request["folder"] + "/a.tmp"
                if member is None:
                    self.assertEqual(self.g.read(self.link, member, path)["text"], "example")
                else:
                    with self.assertRaises(ChangesError):
                        self.g.read(self.link, member, path)

    def test_full_name_list_marks_ignored_only_for_owner(self):
        from tests.submodule_fixture import git
        git(self.root, "init", "-q")
        (self.root / ".gitignore").write_text("local.tmp\n")
        (self.root / "local.tmp").write_text("local")
        self.g.grant(*self.a, dict(read=True), True)
        owner = {f["path"]: f for f in self.g.names(self.link, None)["files"]}
        self.assertTrue(owner["local.tmp"].get("ignored"))
        self.assertNotIn("local.tmp", {f["path"] for f in self.g.names(*self.a)["files"]})

    def test_teammate_dot_names_follow_the_index_at_every_access_level(self):
        from tests.submodule_fixture import git
        git(self.root, "init", "-q")
        visible = {".editorconfig", ".github/workflows/build.yml", "src/.settings"}
        private = {".env", ".ssh/config", ".npmrc", ".netrc", ".github/password.txt", ".github/ignore.tmp"}
        local = {".github/workflows/local.yml", ".cache/local", ".localfile", "src/.draft"}
        (self.root / ".gitignore").write_text("*.tmp\n")
        for path in visible | private | local:
            file = self.root / path
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text("dotfixture")
        git(self.root, "add", "-f", *sorted(visible | private))
        for rights in (dict(read=True), dict(read=True, modify=True), dict(review="full")):
            self.g.grant(*self.a, rights, True)
            names = lambda folder: {r["path"] for r in self.g.files(*self.a, folder)}
            self.assertEqual(names(""), {"app.py", ".editorconfig", ".github", "src"})
            self.assertEqual(names(".github/workflows"), {".github/workflows/build.yml"})
            self.assertEqual(names("src"), {"src/.settings"})
            for path in private | local:
                with self.assertRaises(ChangesError, msg=path):
                    self.g.read(*self.a, path)
            for path in visible:
                self.assertEqual(self.g.read(*self.a, path)["text"], "dotfixture")
            self.assertEqual({r["path"] for r in self.g.search(*self.a, "dotfixture")["files"]}, visible)
        self.assertIn(".cache", {r["path"] for r in self.g.files(self.link, None)})
        git(self.root, "rm", "--cached", "-q", ".editorconfig")
        self.assertNotIn(".editorconfig", names(""))
        with self.assertRaises(ChangesError):
            self.g.read(*self.a, ".editorconfig")

    def test_tracked_dot_paths_through_a_linked_workspace_root(self):
        from tests.submodule_fixture import git
        alias = self.base / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        workspaces.link(self.data, self.link, alias)
        self.grant(modify=False)
        git(self.root, "init", "-q")
        (self.root / "src").mkdir()
        for path in (".editorconfig", "src/.settings", "src/.localfile"):
            (self.root / path).write_text("example")
        git(self.root, "add", ".editorconfig", "src/.settings")
        self.assertIn(".editorconfig", {r["path"] for r in self.g.files(*self.a)})
        self.assertEqual([r["path"] for r in self.g.files(*self.a, "src")], ["src/.settings"])
        self.assertEqual(self.g.read(*self.a, "src/.settings")["text"], "example")

    def test_private(self):
        subprocess.run(["git","init","-q"],cwd=self.root,check=True)
        (self.root/".gitignore").write_text("local.txt\n")
        for name in (".env","project.key","local.txt"):
            (self.root/name).write_text("private")
        self.g.grant(*self.a,dict(review="full"),True)
        self.assertEqual([f["path"] for f in self.g.files(*self.a)],["app.py"])
        for path in (".git/config",".gitignore",".env","project.key","local.txt"):
            with self.assertRaises(ChangesError):
                self.g.read(*self.a,path)
        self.grant(exceptions=["local.txt"])
        self.assertEqual(self.g.read(*self.a,"local.txt")["text"],"private")

    def test_changes_since_the_last_commit(self):
        git = lambda *a: subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", *a], cwd=self.root, check=True, capture_output=True)
        self.grant(modify=False, review="before")
        with self.assertRaisesRegex(ChangesError, "with Git"):
            self.g.compare(*self.a, "app.py")
        self.assertEqual(self.g.files(*self.a), [dict(path="app.py", size=7)], "no Git: only the files")
        (self.root / "gone.txt").write_text("old words\n")
        (self.root / "same.txt").write_text("same\n")
        (self.root / "note.txt").write_text("-----BEGIN PRIVATE " + "KEY-----\nabc\n")
        (self.root / ".env").write_text("A=never\n")
        git("init", "-q"); git("add", "-Af"); git("commit", "-qm", "one")
        self.file.write_text("after\n")
        (self.root / "gone.txt").unlink()
        (self.root / "note.txt").write_text("clean\n")
        (self.root / ".env").write_text("A=never2\n")
        (self.root / "new folder").mkdir()
        (self.root / "new folder/आशा.txt").write_text("hello\n")
        with patch("wingsdesk.server.workspace_status.WAIT", 30):
            rows = {f["path"]: f.get("status") or f.get("changed") for f in self.g.files(*self.a)}
            self.assertEqual(rows, {"app.py": "modified", "gone.txt": "deleted", "same.txt": None, "note.txt": "modified", "new folder": True})
            self.assertEqual([(f["path"], f["status"]) for f in self.g.files(*self.a, "new folder")], [("new folder/आशा.txt", "added")])
            changed = self.g.changed(*self.a)["files"]
            self.assertEqual({f["path"]: f["status"] for f in changed}, {"app.py": "modified", "gone.txt": "deleted", "note.txt": "modified", "new folder/आशा.txt": "added"})
            self.assertFalse(any(f.get("folder") for f in changed))
            # A member gets only what they may see, never Git's totals; the owner gets Git's own numbers, the hidden .env counted.
            self.assertNotIn("totals", self.g.changed(*self.a))
            self.assertEqual(self.g.changed(self.link, None)["totals"], {"staged": 0, "unstaged": 5, "changed": 5})
            git("add", "app.py", "gone.txt"); git("add", "-f", ".env")
            self.file.write_text("after twice\n")
            self.assertEqual(self.g.changed(self.link, None)["totals"], {"staged": 3, "unstaged": 3, "changed": 5})
            git("reset", "-q")
            self.file.write_text("after\n")
        diff = self.g.compare(*self.a, "app.py")["diff"]
        self.assertIn("-before\n+after\n", diff)
        self.assertIn("+hello", self.g.compare(*self.a, "new folder/आशा.txt")["diff"])
        self.assertIn("-old words", self.g.compare(*self.a, "gone.txt")["diff"])
        for path, words in (("same.txt", "Nothing is changed"), (".env", "not shared"), ("note.txt", "not shared"), ("../x", "can’t be used"), ("none.txt", "Nothing is changed")):
            with self.subTest(path), self.assertRaisesRegex(ChangesError, words):
                self.g.compare(*self.a, path)
        self.g.revoke(*self.a)
        with self.assertRaisesRegex(ChangesError, "Read access"):
            self.g.compare(*self.a, "app.py")

    def test_thousands_of_changes_stay_small_on_the_card(self):
        self.grant(create=True)
        with closing(workspaces.database(self.data)) as db, db:      # as if an agent had written all day
            root = str(self.root), [self.root.stat().st_dev, self.root.stat().st_ino]
            db.executemany("INSERT INTO gate_records VALUES(?,?,'history','ben',?,?)", [(self.link, json.dumps(root), f"old{n}", json.dumps(dict(
                id=f"old{n}", member="ben", agent="", at=n, revision="", files=[dict(path=f"f{n}.txt", old=None, new="x" * 500, before=None, after=None)]))) for n in range(5000)])
        view = self.g.view(self.link)
        self.assertEqual((view["grants"][0]["open"], len(view["history"]), view["history"][0]["id"]), (5000, 10, "old4999"))
        self.assertLess(len(json.dumps(view)), 10_000)
        look = self.g.review(*self.a)
        self.assertEqual(len(look["files"]), 5000)
        self.g.close_review(*self.a, [f["path"] for f in look["files"]][:4999], [], look["revision"])
        view = self.g.view(self.link)
        self.assertEqual(view["grants"][0]["open"], 1)
        with closing(workspaces.database(self.data)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*),SUM(LENGTH(data)) < 100000 FROM gate_records WHERE kind='closed'").fetchone()[:], (200, 1))

    def test_changes_decided_in_an_older_version(self):
        self.grant()
        done = self.g.submit(*self.a, [change()])
        with closing(workspaces.database(self.data)) as db, db:
            data = json.loads(db.execute("SELECT data FROM gate_records WHERE id=?", (done["id"],)).fetchone()[0])
            data["files"][0]["closed"] = "keep"
            db.execute("UPDATE gate_records SET data=? WHERE id=?", (json.dumps(data), done["id"]))
        self.assertEqual(self.g.view(self.link)["grants"][0]["open"], 1)
        self.g = Gate(self.data)
        view = self.g.view(self.link)
        self.assertEqual((view["grants"][0]["open"], view["history"][0]["open"]), (0, []))

    def test_paths(self):
        self.grant()
        outside = self.base / "elsewhere"
        outside.write_text("before\n")
        (self.root/"shortcut").symlink_to(outside)
        (self.root/"other").symlink_to(self.base)
        os.link(outside,self.root/"alias")
        for path in ("shortcut","other/elsewhere","alias","../elsewhere",str(outside),"a/../app.py"):
            with self.assertRaises(ChangesError):
                self.g.submit(*self.a,[change(path)])
        self.assertEqual(outside.read_text(),"before\n")
