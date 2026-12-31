"""Real Git index and working-tree checks in disposable local repositories."""
import asyncio
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from wingsdesk.server import workspace_git, workspace_status, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import workspace_live as route
from wingsdesk.server.workspace_gate import Gate
from wingsdesk.server.workspace_live import OPS


@unittest.skipUnless(os.name == "posix", "Workspace file access requires POSIX")
class GitWindow(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(base), "GIT_CONFIG_NOSYSTEM": "1"}))
        self.enterContext(patch.object(workspace_status, "WAIT", 20))
        self.data, self.root = base / "data", base / "project space"
        self.root.mkdir()
        self.gate = Gate(self.data)
        row = workspaces.local({"server": {"data_dir": str(self.data)}}, "general", "test")[0]
        self.link = row["link_id"]
        workspaces.link(self.data, self.link, self.root)
        self.git("init", "-q")
        self.git("config", "user.name", "Tester")
        self.git("config", "user.email", "test@example.org")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root).decode()

    def show(self, repo=""):
        return self.gate.changed(self.link, None, repo=repo, force=True)

    def act(self, action, path=None, repo="", state=None, message=""):
        data = dict(action=action, paths=[path], repo=repo, message=message,
                    state=state or self.show(repo)["tag"])
        return workspace_git.apply(self.gate, self.link, data)

    def test_owner_counts_distinct_paths_even_when_hidden_or_in_both_groups(self):
        (self.root / ".gitignore").write_text("manual/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "ignore manual")
        (self.root / "manual").mkdir()
        for i in range(8):
            (self.root / "manual" / f"{i}.md").write_text("fixture")
        (self.root / ".env").write_text("fixture")
        for i in range(214):
            (self.root / f"{i}.txt").write_text("first")
        self.git("add", "-f", ".")
        for i in range(3):
            (self.root / f"{i}.txt").write_text("second")
        (self.root / "config.toml").touch()
        view = self.gate.changed(self.link, None, verify=True)
        self.assertEqual(view["totals"], dict(changed=224, staged=223, unstaged=4))
        self.assertEqual(len(view["files"]), 223)
        self.assertEqual(sum(bool(f.get("staged")) for f in view["files"]), 222)
        self.assertEqual(sum(bool(f.get("staged") and f.get("unstaged")) for f in view["files"]), 3)
        self.assertEqual({f["path"] for f in view["files"] if f.get("ignored")}, {f"manual/{i}.md" for i in range(8)})
        self.assertFalse(any(f["path"].startswith(".env") for f in view["files"]))
        with self.assertRaisesRegex(ChangesError, "outside this list"):
            self.act("commit", message="must refuse")
        self.assertEqual(len(self.git("diff", "--cached", "--name-only").splitlines()), 223)

    def test_partial_stage_commit_and_unstage(self):
        f = self.root / "α space.txt"
        f.write_text("first")
        self.act("stage", f.name)
        self.act("unstage", f.name)
        self.assertEqual(self.git("ls-files"), "")
        self.act("stage", f.name)
        f.write_text("second")
        (self.root / "other").touch()
        with self.assertRaises(ChangesError):
            self.act("commit", message="  ")
        self.act("commit", message="first line\n\nsecond 🌙")
        self.assertEqual(self.git("show", "HEAD:" + f.name), "first")
        self.assertEqual(f.read_text(), "second")
        self.assertEqual(self.git("log", "-1", "--format=%B").strip(), "first line\n\nsecond 🌙")
        f.unlink()
        self.act("stage_all")
        self.assertEqual(set(self.git("diff", "--staged", "--name-only", "-z").split("\0")[:-1]), {f.name, "other"})
        self.act("unstage_all")
        self.assertFalse(f.exists())
        self.assertTrue((self.root / "other").exists())
        self.assertEqual(self.git("diff", "--cached"), "")

    def test_literal_names_and_invalid_paths(self):
        for name in ("a[1]", "a1", "-n", "two words"):
            (self.root / name).touch()
        for name in ("../escape", ".", "/tmp", ":(glob)*", "missing", None):
            with self.assertRaises(ChangesError):
                self.act("stage", name)
        self.act("stage", "a[1]")
        self.assertEqual(self.git("ls-files"), "a[1]\n")
        self.act("stage", "-n")
        self.assertEqual(self.git("ls-files"), "-n\na[1]\n")

    def test_stale_content_index_and_relink(self):
        f = self.root / "a"
        f.touch()
        old = self.show()["tag"]
        f.write_text("later")
        with self.assertRaises(ChangesError):
            self.act("stage", "a", state=old)
        self.act("stage", "a")
        old = self.show()["tag"]
        f.write_text("again")
        self.git("add", "a")
        with self.assertRaises(ChangesError):
            self.act("commit", state=old, message="old")
        other = self.root.parent / "another"
        other.mkdir()
        self.git("init", "-q", str(other))
        (other / "a").touch()
        workspaces.link(self.data, self.link, other)
        with self.assertRaises(ChangesError):
            self.act("stage_all", state=old)

    def test_nested_repository_and_unseen_staged_paths(self):
        sub = self.root / "inner"
        sub.mkdir()
        self.git("init", "-q", "inner")
        (sub / "local").touch()
        self.act("stage", "inner/local", repo="inner")
        self.assertEqual(self.git("-C", "inner", "ls-files"), "local\n")
        self.assertEqual(self.git("ls-files"), "")
        folder = self.root / "visible"
        folder.mkdir()
        (folder / "a").touch()
        (self.root / "outside").touch()
        self.git("add", "outside")
        workspaces.link(self.data, self.link, folder)
        self.act("stage_all")
        with self.assertRaisesRegex(ChangesError, "outside"):
            self.act("commit", message="no")
        self.act("unstage_all")
        self.assertEqual(self.git("ls-files"), "outside\n")

    def test_remote_actions_never_dispatched(self):
        self.assertNotIn("git", OPS)
        with patch.object(route.workspace_use, "whose", return_value=("channel", "owner", {})):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(route.ask("git", {"owner": "other", "channel": "general"}))
            self.assertEqual(error.exception.status_code, 403)

    def test_status_refresh_and_dirty_submodule_do_not_change_staged_content(self):
        try:
            from .submodule_fixture import nested, git
        except ImportError:
            from submodule_fixture import nested, git
        self.root = nested(self.root.parent)
        workspaces.link(self.data, self.link, self.root)
        sub = self.root / "apps/firmware"
        before = git(sub, "ls-files", "--stage")
        self.act("stage", "same.txt")
        tag = self.show()["tag"]
        git(self.root, "status", "--porcelain")
        self.act("unstage", "same.txt", state=tag)
        self.act("stage_all")
        self.assertEqual(git(sub, "ls-files", "--stage"), before)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "same.txt\n")
        self.act("stage", "apps/firmware/same.txt", "apps/firmware")
        self.assertNotEqual(git(sub, "ls-files", "--stage"), before)

    def test_unchanged_status_letters_but_different_staged_blob(self):
        f = self.root / "note"
        f.write_text("a")
        self.git("add", "note")
        first = self.git("rev-parse", ":note").strip()
        f.write_text("b")
        self.git("add", "note")
        f.write_text("work")
        tag = self.show()["tag"]
        self.git("update-index", "--cacheinfo", "100644", first, "note")
        with self.assertRaisesRegex(ChangesError, "Refresh"):
            self.act("commit", state=tag, message="incorrect")

    def test_refresh_lock_and_rejected_hook(self):
        (self.root / "note").touch()
        self.act("stage_all")
        hooks = self.root / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        hook = hooks / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'Review required' >&2\nexit 1\n")
        hook.chmod(0o700)
        with self.assertRaisesRegex(ChangesError, "Review required"):
            self.act("commit", message="attempt")
        self.assertEqual(self.git("ls-files"), "note\n")
        (self.root / ".git/index.lock").touch()
        with self.assertRaises(ChangesError):
            self.act("unstage_all")
        self.assertTrue((self.root / ".git/index.lock").exists())
        self.assertEqual(self.git("ls-files"), "note\n")

    def test_bulk_ignores_hidden_and_rejects_a_cut_list(self):
        for name in ("a", "b", ".env"):
            (self.root / name).touch()
        with patch.object(workspace_status, "LIMIT", 1):
            with self.assertRaisesRegex(ChangesError, "Too many"):
                self.act("stage_all")
        self.act("stage_all")
        self.assertEqual(self.git("ls-files"), "a\nb\n")

    def test_file_replaced_by_directory_cannot_recursively_stage_secrets(self):
        path = self.root / "item"
        path.touch()
        self.git("add", "item")
        self.git("commit", "-qm", "file")
        path.unlink()
        path.mkdir()
        (path / ".env").write_text("private")
        with self.assertRaises(ChangesError):
            self.act("stage", "item")
        self.assertEqual(self.git("ls-files"), "item\n")

    def test_unsupported_actions_and_replayed_commit(self):
        (self.root / "new").touch()
        for op in ("push", "checkout", "reset", None, ["add"]):
            with self.assertRaises(ChangesError):
                self.act(op)
        self.act("stage_all")
        tag = self.show()["tag"]
        self.act("commit", message="one", state=tag)
        with self.assertRaises(ChangesError):
            self.act("commit", message="again", state=tag)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1\n")
