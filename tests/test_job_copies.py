"""A job's own copy of a project, with real Git projects: what is made, what comes over, and what is never touched."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from wingsdesk.server import changes, job_copies, mcp_bridge, state, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.routes import job_copy

SHOP = "def total(prices):\n    return sum(prices)\n\n\n# a\n# b\n# c\n# d\n\n\ndef name():\n    return 'shop'\n"


def run(folder, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.com", *args], cwd=folder, env=env,
                          check=check, capture_output=True).stdout


def files(top):
    """Everything but .git, byte for byte."""
    result = {}
    for base, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in names:
            path = Path(base) / name
            result[path.relative_to(top).as_posix()] = os.readlink(path) if path.is_symlink() else (path.read_bytes(), path.stat().st_mode)
    return result


def own(top):
    """The person's branch, index, stash, settings and hooks, as files."""
    git = top / ".git"
    return {name: hashlib.sha256((git / name).read_bytes()).hexdigest() for name in ("HEAD", "index", "config", "refs/stash", "logs/HEAD", "logs/refs/stash", "ORIG_HEAD")
            if (git / name).exists()} | {"heads": run(top, "for-each-ref", "refs/heads/main", "refs/tags", "refs/stash")}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data = self.base / "data"
        self.config = {"server": {"data_dir": str(self.data)}}
        self.data.mkdir()
        self.jobs = JobStore(str(self.data / "jobs.json"))
        self.settings = {"channels": ["general", "other"]}
        for where, key, value in ((state, "config", self.config), (state, "room_settings", self.settings), (state, "sharing", None),
                                  (state, "jobs", self.jobs), (mcp_bridge, "jobs", self.jobs), (mcp_bridge, "config", self.config)):
            change = patch.object(where, key, value, create=True)
            change.start()
            self.addCleanup(change.stop)
        self.addCleanup(job_copies.bases.clear)
        self.shop = self.project("shop")

    def project(self, name, commit=True):
        top = self.base / name
        (top / "src").mkdir(parents=True)
        run(top, "init", "-q", "-b", "main")
        (top / "src/shop.py").write_text(SHOP)
        (top / "README").write_text("read\n")
        (top / "old.txt").write_text("old\n")
        (top / ".gitignore").write_text("*.log\n")
        if commit:
            run(top, "add", ".")
            run(top, "commit", "-qm", "first")
        return top

    def space(self, folder, name=None, channel="general"):
        row = workspaces.local(self.config, channel, name or folder.name)[0]
        workspaces.link(self.data, row["link_id"], folder)
        return row

    def job(self, title="Fix the cart", channel="general"):
        return self.jobs.create(title, "job", channel, "asha")

    def make(self, job=None, folder=None):
        job = job or self.job()
        row = next((r for r in workspaces.local(self.config, "general") if r["name"] == (folder or self.shop).name), None) or self.space(folder or self.shop)
        return job, job_copies.create(self.config, job, row)

    def folder(self, row):
        return self.data / "job-copies" / row["name"]

    def bring(self, job):
        return job_copies.bring(self.config, job, job_copies.preview(self.config, job)["seen"])

    def status(self, job):
        return job_copies.status(self.config, job_copies.find(self.config, job))

    def refused(self, act, words, status=409):
        with self.assertRaises(ChangesError) as caught:
            act()
        self.assertIn(words, str(caught.exception))
        self.assertEqual(caught.exception.status, status)
        return caught.exception


class Making(Case):
    def test_a_copy_lies_outside_and_the_project_stays_as_it_is(self):
        (self.shop / "README").write_text("stashed\n")
        run(self.shop, "stash")
        (self.shop / "README").write_text("staged\n")
        run(self.shop, "add", "README")
        (self.shop / "README").write_text("not staged\n")
        (self.shop / "notes.txt").write_text("mine\n")
        before = files(self.shop), own(self.shop)
        job, row = self.make()
        self.assertEqual((files(self.shop), own(self.shop)), before)
        self.assertEqual(row["branch"], "wingsdesk/job-1-fix-the-cart")
        copy = self.folder(row)
        self.assertNotIn(self.shop, copy.parents)
        self.assertEqual((copy / "README").read_text(), "read\n", "uncommitted changes are not in it")
        self.assertFalse((copy / "notes.txt").exists())
        self.assertEqual(run(copy, "status", "--porcelain"), b"")
        (copy / "src/shop.py").write_text(SHOP.replace("sum(prices)", "sum(prices) * 2"))
        (copy / "new dir").mkdir()
        (copy / "new dir/ü.txt").write_text("new\n")
        self.bring(job)
        now = files(self.shop)
        self.assertEqual(own(self.shop), before[1], "branch, index and stash are the person's")
        for name in ("README", "notes.txt", "old.txt", ".gitignore"):
            self.assertEqual(now[name], before[0][name])
        self.assertIn("* 2", now["src/shop.py"][0].decode())
        self.assertEqual(now["new dir/ü.txt"][0], b"new\n")
        self.assertEqual(self.status(job)["changes"], 0)
        self.assertEqual(job_copies.remove(self.config, job, 0), {"kept": None})
        self.assertEqual((own(self.shop), files(self.shop)), (before[1], now))
        self.assertEqual(run(self.shop, "branch", "--list", "wingsdesk*"), b"")
        self.assertEqual(run(self.shop, "worktree", "list").count(b"\n"), 1)
        self.assertEqual(list((self.data / "job-copies").iterdir()), [])

    def test_the_same_job_twice_and_two_clicks_at_once(self):
        job, row = self.make()
        self.assertEqual(self.make(job)[1]["name"], row["name"])
        other, made = self.job("Second"), []
        space = workspaces.local(self.config, "general")[0]
        threads = [threading.Thread(target=lambda: made.append(job_copies.create(self.config, other, space)["name"])) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(made), len(set(made))), (4, 1))
        self.assertEqual(len(list((self.data / "job-copies").iterdir())), 2)

    def test_odd_titles(self):
        for title, end in (("--force; rm -rf ~ $(x)", "force-rm-rf-x"), ("日本語", None), ("../../.git/HEAD.lock", "git-head-lock"), ("Éclair\n\0 @{-1}", "eclair-1"), ("x" * 300, "x" * 40)):
            job, row = self.make(self.job(title))
            self.assertEqual(row["branch"], f"wingsdesk/job-{job['id']}" + (f"-{end}" if end else ""))
            run(self.shop, "check-ref-format", "--branch", row["branch"])

    def test_branch_names_that_are_taken(self):
        run(self.shop, "branch", "wingsdesk/job-1-fix-the-cart")
        self.assertEqual(self.make()[1]["branch"], "wingsdesk/job-1-fix-the-cart-2")
        two = self.project("two")
        run(two, "branch", "wingsdesk")
        self.assertEqual(self.make(self.job("B"), two)[1]["branch"], "wingsdesk-job-2-b")

    def test_projects_that_cannot_be_copied(self):
        self.refused(lambda: self.make(folder=self.project("empty", commit=False)), "no commit yet")
        outer = self.project("outer")
        run(outer, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.shop), "inner")
        run(outer, "commit", "-qm", "with submodule")
        self.refused(lambda: self.make(folder=outer), "submodules")
        plain = self.base / "plain"
        plain.mkdir()
        self.refused(lambda: self.make(folder=plain), "no change tracking")
        with patch.object(job_copies.shutil, "disk_usage", return_value=SimpleNamespace(free=1000)):
            self.refused(lambda: self.make(), "Not enough free disk space. The copy needs about 1 MB, and 524 MB must stay free.")
        whole = self.base
        run(whole, "init", "-q")
        run(whole, "add", "plain", check=False)
        run(whole, "commit", "-qm", "x", "--allow-empty")
        self.refused(lambda: self.make(folder=whole), "keeps its own files inside")
        self.assertEqual(list(job_copies.home(self.config).glob("*")), [])
        self.assertEqual(run(self.shop, "branch", "--list", "wingsdesk*"), b"")

    def test_a_folder_inside_a_project(self):
        job, row = self.make(folder=self.shop / "src")
        copy = self.folder(row)
        self.assertEqual(self.status(job)["folder"], str(copy / "src"))
        self.assertEqual(job_copies.told(self.config, job)["folder"], str(copy / "src"))
        (copy / "src/shop.py").unlink()
        (copy / "README").write_text("also\n")
        self.bring(job)
        self.assertTrue((self.shop / "src").is_dir(), "the chosen folder stays, also when it is empty")
        self.assertEqual((self.shop / "README").read_text(), "also\n")
        (self.shop / "src/empty").mkdir()
        self.refused(lambda: self.make(self.job(), self.shop / "src/empty"), "no files of this folder")

    def test_a_failure_half_way_leaves_nothing(self):
        before = own(self.shop), run(self.shop, "for-each-ref")
        real = job_copies.git
        for stop in ("reset", "worktree"):
            def git(root, *args, **more):
                if args[0] == stop and args[1] != "remove":
                    if stop == "worktree":
                        real(root, *args, **more)
                    raise ChangesError(503, "stopped")
                return real(root, *args, **more)
            with patch.object(job_copies, "git", git):
                self.refused(lambda: self.make(), "nothing of it was left behind", 503)
            self.assertEqual((own(self.shop), run(self.shop, "for-each-ref")), before)
            self.assertEqual(list((self.data / "job-copies").iterdir()), [])
            self.assertEqual(run(self.shop, "worktree", "list").count(b"\n"), 1)

    def test_the_app_stopped_while_the_copy_was_made(self):
        job, row = self.make()
        job_copies._save(self.config, {**row, "state": "making"})
        job_copies.recover(self.config)
        self.assertIsNone(job_copies.find(self.config, job))
        self.assertEqual(run(self.shop, "branch", "--list", "wingsdesk*"), b"")
        self.assertFalse(self.folder(row).exists())

    def test_nothing_of_the_project_runs(self):
        ran = self.base / "ran"
        program = f"sh -c 'echo x >> {ran}; cat'"
        (self.shop / ".gitattributes").write_text("*.py filter=evil diff=evil merge=evil\n")
        run(self.shop, "add", ".")
        run(self.shop, "commit", "-qm", "attributes")
        hooks = self.shop / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("post-checkout", "reference-transaction", "post-index-change", "pre-commit"):
            (hooks / name).write_text(f"#!/bin/sh\necho {name} >> {ran}\n")
            (hooks / name).chmod(0o755)
        for key, value in (("filter.evil.clean", program), ("filter.evil.smudge", program), ("filter.evil.required", "true"), ("diff.evil.textconv", program),
                           ("diff.evil.command", program), ("diff.external", program), ("merge.evil.driver", program), ("core.fsmonitor", program), ("core.pager", program)):
            run(self.shop, "config", key, value)
        job, row = self.make()
        self.assertEqual((self.folder(row) / "src/shop.py").read_text(), SHOP)
        (self.folder(row) / "src/shop.py").write_text(SHOP + "# end\n")
        for path in (None, "src/shop.py"):
            changes.collect(self.config, {}, "job-1", path, link_token="copy:" + job["uid"])
        self.bring(job)
        self.status(job)
        job_copies.remove(self.config, job, 0)
        self.assertFalse(ran.exists(), ran.exists() and ran.read_text())


class Bringing(Case):
    def test_every_kind_of_change(self):
        (self.shop / "tool.sh").write_text("#!/bin/sh\n")
        (self.shop / "bin.dat").write_bytes(bytes(range(256)))
        (self.shop / "deep/er").mkdir(parents=True)
        (self.shop / "deep/er/one").write_text("1\n")
        (self.shop / "swap").write_text("a file\n")
        (self.shop / "link").symlink_to("README")
        run(self.shop, "add", ".")
        run(self.shop, "commit", "-qm", "more")
        job, row = self.make()
        copy = self.folder(row)
        (copy / "tool.sh").chmod(0o755)
        (copy / "bin.dat").write_bytes(b"\0\1\2")
        (copy / "deep/er/one").unlink()
        (copy / "swap").unlink()
        (copy / "swap").mkdir()
        (copy / "swap/in").write_text("now a folder\n")
        (copy / "link").unlink()
        (copy / "link").symlink_to("old.txt")
        (copy / "made.log").write_text("ignored\n")
        (copy / "name\nwith 'odd' \"x\"").write_text("odd\n")
        run(copy, "add", "-A")
        run(copy, "commit", "-qm", "the agent committed, against the rule")
        (copy / "later.txt").write_text("not committed\n")
        index = own(self.shop)
        shown = {f["path"]: f["what"] for f in job_copies.preview(self.config, job)["files"]}
        self.assertEqual(shown, {"tool.sh": "changed", "bin.dat": "changed", "deep/er/one": "deleted", "swap": "deleted", "swap/in": "new", "link": "changed",
                                 "name\nwith 'odd' \"x\"": "new", "later.txt": "new"})
        self.bring(job)
        wanted = files(copy)
        del wanted["made.log"], wanted[".git"]
        runs = lambda found: {k: v if isinstance(v, str) else (v[0], bool(v[1] & 0o100)) for k, v in found.items()}
        self.assertEqual(runs(files(self.shop)), runs(wanted))
        self.assertFalse((self.shop / "deep").exists())
        self.assertEqual(own(self.shop), index)
        self.assertEqual(self.status(job)["changes"], 0)

    def test_again_after_more_work(self):
        job, row = self.make()
        file, here = self.folder(row) / "src/shop.py", self.shop / "src/shop.py"
        for n in (2, 3):
            file.write_text(SHOP.replace("sum(prices)", f"sum(prices) * {n}"))
            self.assertEqual(self.status(job)["changes"], 1)
            self.bring(job)
            self.assertEqual(here.read_text(), file.read_text())
        file.write_text(SHOP)  # the agent took it back
        self.assertEqual(self.status(job)["changes"], 1)
        self.bring(job)
        self.assertEqual(here.read_text(), SHOP)
        self.assertEqual(job_copies.preview(self.config, job)["files"], [])

    def test_changes_in_different_places_are_put_together(self):
        job, row = self.make()
        here = self.shop / "src/shop.py"
        here.write_text(SHOP.replace("'shop'", "'my shop'"))
        (self.folder(row) / "src/shop.py").write_text(SHOP.replace("sum(prices)", "sum(prices) * 2"))
        self.assertEqual(job_copies.preview(self.config, job)["files"], [{"path": "src/shop.py", "what": "merged"}])
        self.bring(job)
        self.assertEqual(here.read_text(), SHOP.replace("'shop'", "'my shop'").replace("sum(prices)", "sum(prices) * 2"))
        (self.folder(row) / "src/shop.py").write_text(SHOP.replace("sum(prices)", "sum(prices) * 3"))
        self.bring(job)
        self.assertEqual(here.read_text(), SHOP.replace("'shop'", "'my shop'").replace("sum(prices)", "sum(prices) * 3"))

    def test_a_clash_writes_nothing_at_all(self):
        job, row = self.make()
        copy = self.folder(row)
        (copy / "README").write_text("from the copy\n")
        (copy / "old.txt").unlink()
        (copy / "fits.txt").write_text("would fit\n")
        (copy / "both.txt").write_text("copy\n")
        (copy / "out").symlink_to("/etc")
        (copy / "up").symlink_to("../../x")
        (copy / "nest").mkdir()
        run(copy / "nest", "init", "-q")
        (self.shop / "README").write_text("from the person\n")
        (self.shop / "old.txt").write_text("edited\n")
        (self.shop / "both.txt").write_text("project\n")
        before = files(self.shop), own(self.shop)
        seen = job_copies.preview(self.config, job)
        clashes = {"README", "old.txt", "both.txt", "out", "up", "nest"}
        self.assertEqual({c["path"] for c in seen["clashes"]}, clashes)
        error = self.refused(lambda: job_copies.bring(self.config, job, seen["seen"]), "Nothing was written")
        self.assertEqual({c["path"] for c in error.files}, clashes)
        self.assertEqual((files(self.shop), own(self.shop)), before)
        for name in clashes - {"README", "old.txt", "both.txt"}:
            job_copies._clear(copy / name) if name == "nest" else (copy / name).unlink()
        (self.shop / "README").write_text("from the copy\n")  # the same in both: no longer in the way
        (self.shop / "old.txt").write_text("old\n")
        (self.shop / "both.txt").unlink()
        self.bring(job)
        self.assertEqual((self.shop / "fits.txt").read_text(), "would fit\n")

    def test_links_and_files_in_the_way(self):
        outside = self.base / "outside"
        outside.mkdir()
        job, row = self.make()
        copy = self.folder(row)
        (copy / "lib").mkdir()
        (copy / "lib/x.txt").write_text("x\n")
        (self.shop / "lib").symlink_to(outside)
        self.assertEqual([c["path"] for c in job_copies.preview(self.config, job)["clashes"]], ["lib/x.txt"])
        (self.shop / "lib").unlink()
        (self.shop / "lib").write_text("a file\n")
        self.assertEqual([c["path"] for c in job_copies.preview(self.config, job)["clashes"]], ["lib/x.txt"])
        (self.shop / "lib").unlink()
        job_copies._clear(copy / "lib")
        (copy / "lib").write_text("a file here\n")
        (self.shop / "lib").mkdir()
        (self.shop / "lib/mine").write_text("mine\n")
        self.assertIn("folder", job_copies.preview(self.config, job)["clashes"][0]["why"])
        self.assertEqual(list(outside.iterdir()), [])
        # a folder in the copy became a link: what is behind the link is not read
        job_copies._clear(copy / "src")
        (copy / "src").symlink_to(outside)
        (outside / "shop.py").write_text("secret\n")
        self.assertEqual({c["path"] for c in job_copies.preview(self.config, job)["clashes"]}, {"lib", "src"})

    def test_what_was_not_shown_is_not_written(self):
        job, row = self.make()
        (self.folder(row) / "README").write_text("one\n")
        seen = job_copies.preview(self.config, job)["seen"]
        (self.folder(row) / "README").write_text("two\n")
        before = files(self.shop)
        self.refused(lambda: job_copies.bring(self.config, job, seen), "since you looked")
        self.assertEqual(files(self.shop), before)

    def many(self, row):
        copy = self.folder(row)
        (copy / "old.txt").unlink()
        (copy / "README").write_text("new\n")
        job_copies._clear(copy / "src")
        (copy / "src").write_text("a file now\n")
        (copy / "a/b").mkdir(parents=True)
        (copy / "a/b/c").write_text("c\n")
        (copy / "z").write_text("z\n")

    def test_a_failure_in_the_middle_puts_everything_back(self):
        job, row = self.make()
        self.many(row)
        before, real = (files(self.shop), own(self.shop)), job_copies._write
        for stop in range(4):
            count = [0]

            def write(top, path, kind, data, mode, mark):
                if count[0] == stop:
                    count[0] += 1
                    raise OSError("disk full")
                count[0] += 1
                return real(top, path, kind, data, mode, mark)
            with patch.object(job_copies, "_write", write):
                self.refused(lambda: self.bring(job), "put back")
            self.assertEqual((files(self.shop), own(self.shop)), before, stop)
            self.assertFalse((self.shop / "a").exists())
        self.bring(job)
        self.assertEqual((self.shop / "src").read_text(), "a file now\n")

    def interrupted_directory(self, restart=False, conflict=False):
        job, row = self.make()
        path = self.folder(row) / "old.txt"
        path.unlink()
        (path / "nested").mkdir(parents=True)
        (path / "nested/child").write_text("replacement")
        before = files(self.shop), own(self.shop)
        target = self.shop / "old.txt"
        other = target / "someone-else"
        replace = os.replace

        def full(src, dst):
            if Path(dst) == target / "nested/child":
                if conflict:
                    other.write_text("keep me")
                raise OSError("disk full")
            return replace(src, dst)

        with patch.object(os, "replace", full):
            if restart:
                with patch.object(job_copies, "_undo", return_value=[]):
                    self.refused(lambda: self.bring(job), "put back")
            else:
                self.refused(lambda: self.bring(job), "earlier versions" if conflict else "put back")
        if restart:
            job_copies.recover(self.config)
        if conflict:
            self.assertEqual(other.read_text(), "keep me")
            step = job_copies._store(self.config, row, "step")
            self.assertEqual((step / hashlib.sha256(b"old\n").hexdigest()).read_bytes(), b"old\n")
            other.unlink()
            job_copies.recover(self.config)
        self.assertEqual((files(self.shop), own(self.shop)), before)
        self.assertEqual(self.bring(job)["files"], 2)
        self.assertEqual((target / "nested/child").read_text(), "replacement")

    def test_restore_file_after_mkdir(self):
        self.interrupted_directory()

    def test_restart_after_mkdir(self):
        self.interrupted_directory(restart=True)

    def test_restore_after_mkdir_with_another_person_writing(self):
        self.interrupted_directory(conflict=True)

    def test_the_app_is_killed_in_the_middle(self):
        job, row = self.make()
        self.many(row)
        before, real = files(self.shop), job_copies._write

        class Killed(BaseException):
            pass
        for stop in range(1, 4):
            count = [0]

            def write(*args):
                if count[0] == stop:
                    raise Killed
                count[0] += 1
                return real(*args)
            with patch.object(job_copies, "_write", write), patch.object(job_copies, "_undo", lambda *a: []), self.assertRaises(Killed):
                self.bring(job)
            self.assertNotEqual(files(self.shop), before)
            job_copies.recover(self.config)
            self.assertEqual(files(self.shop), before, stop)
            self.assertEqual(self.status(job)["changes"], 6)
        # killed after it was finished, before the notes were cleared
        real_tree = job_copies.shutil.rmtree

        def keep(path, *args, **more):
            if not str(path).endswith(".step") or not (Path(path) / "steps.json").exists():
                real_tree(path, *args, **more)
        with patch.object(job_copies.shutil, "rmtree", keep):
            self.bring(job)
        after = files(self.shop)
        job_copies.recover(self.config)
        self.assertEqual(files(self.shop), after)

    def test_two_jobs_on_one_project(self):
        (a, one), (b, two) = self.make(self.job("A")), self.make(self.job("B"))
        (self.folder(one) / "src/shop.py").write_text(SHOP.replace("sum(prices)", "sum(prices) * 2"))
        (self.folder(two) / "src/shop.py").write_text(SHOP.replace("'shop'", "'b'"))
        (self.folder(two) / "README").write_text("b\n")
        self.bring(a)
        self.bring(b)
        self.assertEqual((self.shop / "src/shop.py").read_text(), SHOP.replace("sum(prices)", "sum(prices) * 2").replace("'shop'", "'b'"))
        job_copies.remove(self.config, a, 0)
        self.assertEqual(self.status(b)["changes"], 0)


class Leaving(Case):
    def test_same_tick_change_survives_confirmation(self):
        job, row = self.make()
        file = self.folder(row) / "README"
        file.write_text("first")
        # Simulate an unchanged directory scan on a filesystem with coarse timestamps.
        with patch.object(job_copies, "removal_key", return_value="a" * 64):
            shown = asyncio.run(job_copy.show(job["id"], removing=True))["copy"]
            file.write_text("later")
            self.refused(lambda: job_copies.remove(self.config, job, 1, shown["seen"]), "since you looked")
        self.assertEqual(file.read_text(), "later")

    def test_remove_asks_for_the_right_number(self):
        job, row = self.make()
        (self.folder(row) / "README").write_text("work\n")
        self.refused(lambda: job_copies.remove(self.config, job, 0), "since you looked")
        self.assertTrue(self.folder(row).exists())
        self.assertEqual(job_copies.remove(self.config, job, 1), {"kept": None})
        self.assertEqual(job_copies.remove(self.config, job, 0), {"kept": None}, "a second click")

    def test_commits_that_are_nowhere_else_are_kept(self):
        for beside in (False, True):
            job, row = self.make(self.job("C"))
            copy = self.folder(row)
            if beside:
                run(copy, "checkout", "-q", "--detach")
            (copy / "README").write_text("work\n")
            run(copy, "commit", "-qam", f"work {beside}")
            tip = run(copy, "rev-parse", "HEAD")
            kept = job_copies.remove(self.config, job, 1)["kept"]
            self.assertTrue(kept.startswith(row["branch"]))
            self.assertEqual(run(self.shop, "rev-parse", "refs/heads/" + kept), tip)
        job, row = self.make(self.job("D"))
        run(self.folder(row), "commit", "-qm", "x", "--allow-empty")
        run(self.shop, "tag", "keep", row["branch"])
        self.assertIsNone(job_copies.remove(self.config, job, 0)["kept"], "the commit is also in a tag")

    def test_the_folder_was_deleted_by_hand(self):
        job, row = self.make()
        job_copies._clear(self.folder(row))
        self.assertIn("gone", self.status(job)["problem"])
        self.refused(lambda: job_copies.preview(self.config, job), "gone")
        self.assertIsNone(job_copies.told(self.config, job)["folder"])
        self.assertEqual(job_copies.remove(self.config, job, None), {"kept": None})
        self.assertEqual(run(self.shop, "branch", "--list", "wingsdesk*"), b"")
        self.make(job)

    def test_the_folder_was_replaced(self):
        job, row = self.make()
        outside = self.base / "outside"
        self.folder(row).rename(outside)
        self.folder(row).symlink_to(outside)
        self.assertTrue(self.status(job)["problem"])
        job_copies.remove(self.config, job, None)
        self.assertTrue((outside / "README").exists(), "only the link is removed")
        job, row = self.make(self.job("E"))
        (self.folder(row) / ".git").write_text(f"gitdir: {self.shop / '.git'}\n")
        self.assertIn("no longer knows", self.status(job)["problem"])

    def test_the_project_was_moved_or_deleted(self):
        job, row = self.make()
        (self.folder(row) / "README").write_text("work\n")
        self.shop.rename(self.base / "moved")
        self.assertIn("moved or deleted", self.status(job)["problem"])
        self.refused(lambda: job_copies.preview(self.config, job), "moved or deleted")
        self.assertEqual((self.folder(row) / "README").read_text(), "work\n")
        (self.base / "moved").rename(self.shop)
        self.assertEqual(self.status(job)["changes"], 1)
        job_copies._clear(self.shop)
        job_copies.remove(self.config, job, None)
        self.assertFalse(self.folder(row).exists())


class Routes(Case):
    def call(self, act):
        return asyncio.run(act)

    def refuse(self, act, status):
        with self.assertRaises(HTTPException) as caught:
            self.call(act)
        self.assertEqual(caught.exception.status_code, status)

    def test_removal_rechecks_content_after_confirmation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(job_copy.routes)
        job, row = self.make()
        folder = self.folder(row)
        path = f"/api/jobs/{job['id']}/copy"
        with patch.object(state, "session_token", "right"), patch.object(state, "desktop_key", "owner"), \
                patch.object(job_copy, "_changed"), TestClient(app, client=("127.0.0.1", 5000),
                    headers={"X-Session-Token": "right", "x-wingsdesk-desktop": "owner"}) as web:
            for name in ("README", "ignored.log"):
                file = folder / name
                file.write_text("first")
                shown = web.get(path + "?removing=true").json()["copy"]
                file.write_text("later")
                params = {"changes": shown["changes"], "seen": shown.get("seen", "")}
                self.assertEqual(web.delete(path, params=params).status_code, 409)
                self.assertEqual(file.read_text(), "later")
            self.assertEqual(web.delete(path + "?changes=1").status_code, 409)
            fresh = web.get(path + "?removing=true").json()["copy"]
            self.assertEqual(web.delete(path, params={"changes": 1, "seen": fresh["seen"]}).status_code, 200)
            self.assertFalse(folder.exists())

    def test_only_this_computers_page(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(job_copy.routes)
        job = self.job()
        path = f"/api/jobs/{job['id']}/copy"
        with patch.object(state, "session_token", "right"), patch.object(state, "desktop_key", "owner"):
            for client in (TestClient(app, client=("127.0.0.1", 5000)), TestClient(app, client=("192.168.0.9", 5000))):
                far = client._transport.client[0] != "127.0.0.1"
                for headers in ({}, {"X-Session-Token": "wrong"}, {"Authorization": "Bearer agent"}, {"X-Session-Token": "right"}, *([{"X-Session-Token": "right", "x-wingsdesk-desktop": "owner"}] if far else [])):
                    for method, end in (("GET", ""), ("GET", "/choices"), ("GET", "/bring"), ("POST", ""), ("POST", "/bring"), ("DELETE", ""), ("GET", "/size?workspace=x")):
                        self.assertEqual(client.request(method, path + end, headers=headers, json={} if method == "POST" else None).status_code, 403, (method, end, headers))
            self.assertEqual(TestClient(app, client=("127.0.0.1", 5000)).get(path, headers={"X-Session-Token": "right", "x-wingsdesk-desktop": "owner"}).json(), {"copy": None})

    def test_shared_channels_other_channels_and_closed_jobs(self):
        job = self.job()
        elsewhere = self.space(self.project("else"), channel="other")
        self.refuse(job_copy.make(job["id"], elsewhere["id"]), 404)
        self.refuse(job_copy.make(99, elsewhere["id"]), 404)
        with patch.object(state, "sharing", SimpleNamespace(rooms={"general": "room"})):
            for act in (job_copy.show, job_copy.choices, job_copy.preview, job_copy.remove):
                self.refuse(act(job["id"]), 403)
            self.refuse(job_copy.make(job["id"], elsewhere["id"]), 403)
            self.refuse(job_copy.bring(job["id"], "x"), 403)
            self.refuse(job_copy.size(job["id"], elsewhere["id"]), 403)
        self.refuse(job_copy.size(job["id"], elsewhere["id"]), 404)
        here = self.space(self.shop)
        self.jobs.update_status(job["id"], "archived")
        self.refuse(job_copy.make(job["id"], here["id"]), 409)

    def test_closing_keeps_and_deleting_asks(self):
        from wingsdesk.server.routes import jobs as job_routes
        job, row = self.make()
        delete = lambda: self.call(job_routes.delete_job(job["id"], SimpleNamespace(query_params={"permanent": "true"})))
        (self.folder(row) / "README").write_text("work\n")
        self.jobs.update_status(job["id"], "archived")
        self.assertEqual(self.status(job)["changes"], 1)
        answer = delete()
        self.assertEqual(answer.status_code, 409)
        self.assertIn("remove the copy first", json.loads(answer.body)["error"])
        self.assertTrue(self.jobs.get(job["id"]) and self.folder(row).exists())
        self.bring(job)
        delete()
        self.assertIsNone(self.jobs.get(job["id"]))
        self.assertFalse(self.folder(row).exists())

    def test_what_is_missing_is_said(self):
        self.space(self.shop)
        self.space(self.project("empty", commit=False))
        (self.base / "plain").mkdir()
        self.space(self.base / "plain")
        workspaces.local(self.config, "general", "nowhere")
        found = {w["name"]: w["missing"] for w in self.call(job_copy.choices(self.job()["id"]))["workspaces"]}
        self.assertEqual(found, {"shop": "", "empty": "make a first commit first", "plain": "start change tracking first", "nowhere": "choose its folder first"})

    def test_the_agent_is_told_and_can_show_its_changes(self):
        job, row = self.make()
        copy = self.folder(row)
        told = json.loads(mcp_bridge.chat_read(sender="", job_id=job["id"]))[0]["work_folder"]
        self.assertEqual((told["folder"], told["branch"]), (str(copy), row["branch"]))
        self.assertNotIn("work_folder", json.loads(mcp_bridge.chat_read(sender="", job_id=self.job()["id"]))[0])
        with patch.object(job_copies, "find", side_effect=job_copies.sqlite3.OperationalError):
            self.assertIn("Ask the person", json.loads(mcp_bridge.chat_read(sender="", job_id=job["id"]))[0]["work_folder"]["rule"])
        self.assertEqual([r["name"] for r in mcp_bridge._workspaces("general")], ["shop"])
        space = mcp_bridge._workspaces("general", "job-1")[-1]
        self.assertEqual(space["name"], "job-1")
        self.assertIsNone(job_copies.as_workspace(self.config, self.jobs, "other", "job-1"))
        from wingsdesk.server import reviews
        (copy / "README").write_text("work\n")
        run(copy, "commit", "-qam", "committed by the agent")
        (copy / "README").write_text("work and more\n")
        key = reviews.create(self.config, {}, "claude", "general", "T", "P", "F", [], [], [], workspace=space)
        self.assertEqual([f["path"] for f in reviews.get(self.config, {}, key)["files"]], ["README"])
        diff = changes.collect(self.config, {}, "job-1", "README", link_token="copy:" + job["uid"])["diff"]
        self.assertIn("-read", diff)
        self.assertIn("+work and more", diff)


if __name__ == "__main__":
    unittest.main()
