import asyncio
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from wingsdesk.server import state
from wingsdesk.server.routes import overview
from wingsdesk.server import changes


class ChangesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.root = self.repo / "project"
        self.root.mkdir()
        self.git("init", "-q")
        self.config = {"agents": {"codex": {"cwd": str(self.root)}}}
        self.instances = {"a": {"base": "codex"}, "b": {"base": "codex"}}

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c",
                                        "user.email=test@example.invalid", *args], cwd=self.repo)

    def read(self, path=None):
        return changes.collect(self.config, self.instances, "a", path)

    def test_chosen_folder(self):
        with tempfile.TemporaryDirectory() as data:
            self.config["server"] = {"data_dir": data}
            view = lambda: changes.collect(self.config, self.instances, changes.CHOSEN)
            with self.assertRaises(changes.ChangesError) as none:
                view()
            self.assertEqual(none.exception.status, 404)
            other = self.repo / "other"
            other.mkdir()
            (other / "new").write_text("new")
            changes.choose(data, other)
            self.assertEqual(view()["folder"], "other")
            self.assertEqual([f["path"] for f in view()["files"]], ["new"])
            with tempfile.TemporaryDirectory() as plain:
                changes.choose(data, plain)
                with self.assertRaises(changes.ChangesError) as plain_folder:
                    view()
                self.assertEqual(plain_folder.exception.status, 409)

    def test_separate_scopes(self):
        def view(scope, path=None):
            return changes.collect(self.config, self.instances, "a", path, scope=scope)
        file = self.root / "item"
        file.write_text("original\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        file.write_text("index\n")
        self.git("add", ".")
        file.write_text("original\n")
        self.assertFalse(view("all")["files"])
        self.assertIn("+index", view("staged", "item")["diff"])
        self.assertIn("-index", view("unstaged", "item")["diff"])
        (self.root / "new").write_text("new")
        self.assertEqual(len(view("staged")["files"]), 1)
        self.assertEqual(len(view("unstaged")["files"]), 2)
        with self.assertRaises(changes.ChangesError):
            view("staged", "new")
        file.unlink()
        self.assertIn("-index", view("unstaged", "item")["diff"])
        with self.assertRaises(changes.ChangesError):
            view("--cached")

    def test_scope_route_for_missing_staged_addition(self):
        file = self.root / "added"
        file.write_text("only in index\n")
        self.git("add", ".")
        file.unlink()
        request = Mock(headers={"x-session-token": "test"})
        request.client.host = "127.0.0.1"
        with patch.object(state, "session_token", "test"), patch.object(state, "config", self.config), \
                patch.object(state, "registry", Mock(get_all=lambda: self.instances)):
            for scope, prefix in (("staged", b"+"), ("unstaged", b"-")):
                response = asyncio.run(overview.folder_changes(request, "a", "added", scope=scope))
                self.assertEqual(response.status_code, 200)
                self.assertIn(prefix + b"only in index", response.body)
            response = asyncio.run(overview.folder_changes(request, "a", scope="invalid"))
            self.assertEqual(response.status_code, 400)

    def test_nested_and_literal_paths(self):
        file = self.root / "[a]"
        file.write_text("before\n")
        (self.root / "a").write_text("private\n")
        (self.repo / "outside").write_text("outside\n")
        self.git("add", ".")
        self.assertIsNone(self.read()["head"])
        self.assertEqual(self.read()["files"][0]["status"], "added")
        self.git("commit", "-qm", "first")
        file.write_text("staged\n")
        self.git("add", ".")
        file.write_text("after\n")
        (self.root / "a").unlink()
        (self.repo / "outside").unlink()
        result = self.read()
        self.assertTrue(result["shared"])
        self.assertEqual(result["head"], self.git("rev-parse", "HEAD").decode()[:10])
        self.assertEqual([f["status"] for f in result["files"]], ["modified", "deleted"])
        self.assertEqual(result["files"][0]["additions"], 1)
        diff = self.read("[a]")["diff"]
        self.assertIn("+after", diff)
        self.assertNotIn("private", diff)
        for path in ("../outside", "*", "/etc/passwd", ".git/config"):
            with self.assertRaises(changes.ChangesError) as error:
                self.read(path)
            self.assertEqual(error.exception.status, 404)

    def test_untracked_and_binary(self):
        (self.root / "-new file").write_text("new\n")
        (self.root / "binary").write_bytes(b"a\0b")
        self.assertIn("+new", self.read("-new file")["diff"])
        self.assertTrue(self.read("binary")["binary"])
        with patch.object(changes, "DIFF_LIMIT", 12):
            result = self.read("-new file")
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["diff"]), 12)

    def test_preview_skips_folder_scan_and_ignored_files(self):
        (self.root / ".gitignore").write_text("secret\n")
        (self.root / "secret").write_text("private")
        (self.root / "dir").mkdir()
        file = self.root / "dir" / "file"
        file.write_text("before")
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        file.write_text("after")
        with patch.object(changes, "_git", wraps=changes._git) as git:
            self.assertIn("+after", self.read("dir/file")["diff"])
            commands = [call.args[1:] for call in git.call_args_list]
            self.assertFalse(any("--numstat" in cmd or "ls-files" in cmd for cmd in commands))
            self.assertEqual(commands[-1][-2:], ("--", "dir/file"))
        for path in ("secret", ".gitignore", "dir", ".", "", "dir/../secret", "dir//file"):
            with self.assertRaises(changes.ChangesError) as error:
                self.read(path)
            self.assertEqual(error.exception.status, 404)

        file.unlink()
        file.parent.rmdir()
        self.assertIn("-before", self.read("dir/file")["diff"])
        with self.assertRaises(changes.ChangesError):
            self.read("dir")

    def test_git_status_and_staged_draft_without_writes(self):
        a = self.root / "test file.txt"
        a.write_text("staged")
        self.git("add", ".")
        a.write_text("changed after staging")
        before = (self.repo / ".git/index").read_bytes()
        status = changes.collect(self.config, self.instances, "a", status=True)
        self.assertEqual((status["staged"], status["unstaged"]), (1, 1))
        self.assertEqual(status["draft"], "Add test file.txt")
        self.assertEqual((self.repo / ".git/index").read_bytes(), before)
        self.git("commit", "-qm", "base")
        self.git("branch", "tracking")
        self.git("branch", "--set-upstream-to=tracking")
        self.git("commit", "-qam", "second")
        status = changes.collect(self.config, self.instances, "a", status=True)
        self.assertEqual((status["upstream"], status["ahead"], status["behind"]), ("tracking", 1, 0))
        self.assertFalse(status["draft"])

    def test_local_only(self):
        # A slow collect (a busy machine) asks the request whether the page is still there: that call is awaited.
        request = Mock(headers={"x-session-token": "test"}, is_disconnected=AsyncMock(return_value=False))
        collect = changes.collect
        with patch.object(state, "session_token", "test"), patch.object(state, "config", self.config), \
                patch.object(state, "registry", Mock(get_all=lambda: self.instances)):
            for host, token, code in [("remote", "test", 403), ("127.0.0.1", "", 403),
                                      ("127.0.0.1", "test", 200)]:
                request.client.host = host
                request.headers["x-session-token"] = token
                response = asyncio.run(overview.folder_changes(request, "a"))
                self.assertEqual(response.status_code, code)
                self.assertEqual(response.headers["cache-control"], "no-store")
            # The same answer when collect is slower than one look at the connection, every time, not only under load.
            slow = lambda *a, **k: (time.sleep(.6), collect(*a, **k))[1]
            with patch.object(changes, "collect", slow):
                response = asyncio.run(overview.folder_changes(request, "a"))
            self.assertEqual(response.status_code, 200)
            self.assertTrue(request.is_disconnected.await_count >= 1)

    def test_pages_across_tracked_untracked_and_ignored(self):
        (self.root / ".gitignore").write_text("private/\n")
        (self.root / "private").mkdir()
        (self.root / "private/ignored").touch()
        for n in range(13):
            (self.root / f"item{n:02}").write_text("line\n")
        self.git("add", "project")
        for n in range(13, 25):
            (self.root / f"item{n:02}").touch()
        with patch.object(changes, "FILE_LIMIT", 5):
            for scope, total in (("all", 26), ("staged", 14), ("unstaged", 12)):
                offset, names = 0, []
                while offset is not None:
                    page = changes.collect(self.config, self.instances, "a", scope=scope, offset=offset)
                    self.assertLessEqual(len(page["files"]), 5)
                    names.extend(f["path"] for f in page["files"])
                    offset = page["next_offset"]
                self.assertEqual(len(names), total)
                self.assertEqual(len(set(names)), total)
                self.assertNotIn("private/ignored", names)

    def test_workspace_git_follows_registered_module_only(self):
        from tests.browser.large_project import populate, MODULE
        root = self.repo / "fixture"
        populate(root, 0)
        path = MODULE + "/src/main.c"
        (root / path).write_text("int answer = 43;\n")
        (root / "README.md").write_text("Parent\n")

        def view(selected="", **kw):
            with patch("wingsdesk.server.workspaces.root", return_value=root):
                return changes.collect(self.config, self.instances, "shop", selected=selected,
                                       link_token="local", **kw)

        parent = view("README.md")
        self.assertEqual(parent["repo_path"], "")
        self.assertEqual([f["path"] for f in parent["files"] if f.get("repo")], [MODULE])
        for selected in (MODULE, MODULE + "/src", path):
            self.assertEqual([f["path"] for f in view(selected)["files"]], [path])
            self.assertIn("43", view(selected, path=path)["diff"])
            self.assertEqual(view(selected, history=True)["commits"][0]["subject"], "temporary module")
            self.assertEqual(view(selected)["repo_path"], MODULE)
        self.assertEqual(view(history=True)["commits"][0]["subject"], "temporary project")
        self.assertEqual(view("linked")["repo_path"], "")
        with self.assertRaises(changes.ChangesError):
            view(path, path="README.md")
        with self.assertRaises(changes.ChangesError):
            view("../outside")
        (root / ".gitmodules").unlink()
        self.assertEqual(view(path)["repo_path"], "")

    def test_cancelled_listing_and_record_across_buffer(self):
        import threading
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(changes.ChangesError) as exc:
            changes.collect(self.config, self.instances, "a", cancel=cancel)
        self.assertEqual(exc.exception.status, 499)
        for n in range(1100):
            (self.root / (str(n) + "a" * 90)).touch()
        one = self.read()
        two = changes.collect(self.config, self.instances, "a", offset=one["next_offset"])
        self.assertEqual(len({f["path"] for f in one["files"] + two["files"]}), 1100)
        self.assertIsNone(two["next_offset"])
