"""A workspace of any size: one folder at a time, Git submodules, huge folders, Go to file and search with limits.

Every folder is made in a temporary directory. Nothing outside it is read or written.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from wingsdesk.server import workspace_status, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_files import Tree
from wingsdesk.server.workspace_gate import Gate, version

FULL = dict(read=True, create=True, modify=True, delete=True, review="full")


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
                    "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always", *args], check=True, capture_output=True)


def write(path, text="x\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@unittest.skipUnless(os.name == "posix", "folders can be opened on Linux and macOS only")
class Large(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data, self.root = self.base / "data", self.base / "shop"
        self.root.mkdir()
        self.gate = Gate(self.data)
        row = workspaces.local({"server": {"data_dir": str(self.data)}}, "launch", "shop")[0]
        self.link = row["link_id"]
        workspaces.link(self.data, self.link, self.root)
        self.enterContext(patch("wingsdesk.server.workspace_status.WAIT", 30))  # Git's marks are always there in these tests

    def grant(self, member="ben", **rights):
        return self.gate.grant(self.link, member, dict(FULL, **rights) if rights.get("review", "full") == "full" else rights, True)

    def folder(self, folder="", member="ben", **more):
        got = self.gate.folders(self.link, member, [dict(folder=folder, **more)])[0]
        if "error" in got:
            raise ChangesError(got["status"], got["error"])
        return got

    def every(self, folder="", member="ben"):
        """All pages of one folder, as the page asks for them."""
        rows, after, pages = [], "", 0
        while True:
            got = self.folder(folder, member, after=after)
            rows += got["rows"]
            pages += 1
            if not got["more"]:
                return rows, pages
            after = got["more"]

    def paths(self, folder="", member="ben"):
        return [r["path"] for r in self.folder(folder, member)["rows"]]

    def monorepo(self):
        """A main repository with a submodule (a .git file), a cloned repository (a .git folder), node_modules and secrets."""
        lib = self.base / "library"
        git(self.base, "init", "-q", str(lib))
        write(lib / "src/main.c", "int answer = 42;\n")
        write(lib / ".gitignore", "private-build/\n")
        git(lib, "add", ".")
        git(lib, "commit", "-qm", "library")
        git(self.root, "init", "-q")
        write(self.root / ".gitignore", "node_modules/\n")
        write(self.root / "apps/board/src/deep/thermometer.py", "value = 37\n")
        write(self.root / "README.md", "Shop\n")
        git(self.root, "submodule", "add", "-q", str(lib), "apps/firmware")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "shop")
        git(self.base, "init", "-q", str(self.root / "tools/cloned"))
        write(self.root / "tools/cloned/notes.txt", "cloned\n")
        write(self.root / "apps/firmware/private-build/hidden.c", "ignored\n")
        write(self.root / "node_modules/pkg/index.js", "ignored\n")
        write(self.root / ".env", "PASSWORD=never\n")
        write(self.root / "config/secrets/api.txt", "never\n")
        (self.root / "empty").mkdir()
        return lib

    # --- Every kind of workspace folder ---
    def test_inner_git_state_failure_does_not_hide_siblings_or_reuse_old_rules(self):
        self.grant()
        for name in ("slow", "healthy"):
            git(self.root, "init", "-q", name)
            write(self.root / name / "src/a.txt", "one")
            write(self.root / name / "src/b.txt", "two")
        rule = self.root / "slow/.git/info/exclude"
        ask = [{"folder": name + "/src"} for name in ("slow", "healthy")]
        from wingsdesk.server.workspace_files import git_state
        for error in (subprocess.TimeoutExpired("git", 5), FileNotFoundError("git")):
            def notes(path):
                if path.name == "slow":
                    raise error
                return git_state(path)
            with patch("wingsdesk.server.workspace_files.git_state", side_effect=notes):
                for hidden, visible in (("a", "b"), ("b", "a")):
                    write(rule, hidden + ".txt\n")
                    slow, healthy = self.gate.folders(self.link, "ben", ask)
                    self.assertEqual([r["path"] for r in slow["rows"]], ["slow/src/" + visible + ".txt"])
                    self.assertEqual(len(healthy["rows"]), 2)
            write(rule, "")
            self.assertEqual(len(self.paths("slow/src")), 2)

    def test_nested_excludes_change_without_a_directory_edit(self):
        self.grant()
        folder = "project/src"
        write(self.root / folder / "mine.txt", "one")
        write(self.root / folder / "other.txt", "two")
        self.assertEqual(len(self.paths(folder)), 2)
        git(self.root / "project", "init", "-q")
        rule = self.root / "project/.git/info/exclude"
        write(rule, "mine.txt\n")
        self.assertEqual(self.paths(folder), ["project/src/other.txt"])
        write(rule, "other.txt\n")
        self.assertEqual(self.paths(folder), ["project/src/mine.txt"])
        write(rule, "")
        self.assertEqual(len(self.paths(folder)), 2)

    def test_one_git_state_per_request_and_failure(self):
        self.grant()
        write(self.root / "a.txt", "text")
        with patch("wingsdesk.server.workspace_gate.git_state", side_effect=OSError):
            self.assertEqual(self.paths(), ["a.txt"])
        with patch("wingsdesk.server.workspace_gate.git_state", return_value=[""]) as state:
            self.assertEqual(self.paths(), ["a.txt"])
            state.assert_called_once_with(self.root)


    def test_a_project_where_git_hangs_says_so_and_the_others_still_open(self):
        self.project(self.root / "slow")
        self.project(self.root / "healthy")
        self.grant()
        real = subprocess.run

        def run(command, *args, **more):
            if command[0] == "git" and Path(more.get("cwd") or ".").name == "slow":
                raise subprocess.TimeoutExpired(command, 5)
            return real(command, *args, **more)
        with patch("wingsdesk.server.workspace_files.subprocess.run", side_effect=run):
            slow, healthy = self.gate.folders(self.link, "ben", [dict(folder="slow"), dict(folder="healthy")])
            self.assertIn("Git could not check", slow["error"])
            self.assertEqual([r["path"] for r in healthy["rows"]], ["healthy/src", "healthy/public.tmp"])
        self.shows("slow")

    def test_folders_asked_together_keep_the_reason_of_a_project_git_cannot_read(self):
        self.project(self.root / "slow")
        self.project(self.root / "healthy")
        self.grant()
        real = subprocess.run

        def run(command, *args, **more):
            if command[0] == "git" and Path(more.get("cwd") or ".").name == "slow":
                raise subprocess.TimeoutExpired(command, 5)
            return real(command, *args, **more)
        with patch("wingsdesk.server.workspace_files.subprocess.run", side_effect=run):
            slow, healthy = self.gate.folders(self.link, "ben", [dict(folder="slow/src"), dict(folder="healthy/src")])
        self.assertIn("Git could not check", slow["error"])
        self.assertNotIn("error", healthy)

    def project(self, folder, repository=True):
        if repository:
            git(self.base, "init", "-q", str(folder))
            write(folder / ".git/info/exclude", "mine.txt\n")
        write(folder / ".gitignore", "build/\n*.tmp\n!public.tmp\n")
        for name in ("src/main.c", "build/out.c", "private.tmp", "public.tmp", ".env", "mine.txt"):
            write(folder / name, "marker\n")
        (folder / "alias").symlink_to(folder / "src")

    def shows(self, folder, *more):
        """Listing, reading, Go to file and Search agree about a project in this folder of the workspace."""
        at = folder + "/" if folder else ""
        self.assertEqual(self.paths(folder), sorted([at + "src"]) + sorted(at + n for n in ("public.tmp", *more)))
        self.assertEqual(self.paths(at + "src"), [at + "src/main.c"])
        self.assertEqual(self.gate.read(self.link, "ben", at + "src/main.c")["text"], "marker\n")
        for name in ("build/out.c", "private.tmp", ".env", "alias/main.c", ".git/config", *({"mine.txt"} - set(more))):
            with self.subTest(name=at + name), self.assertRaises(ChangesError):
                self.gate.read(self.link, "ben", at + name)
        return {at + n for n in ("src/main.c", "public.tmp", *more)}

    def found(self):
        got = self.gate.search(self.link, "ben", "marker")["files"]
        return {f["path"] for f in got}

    def test_plain_folder_with_projects_of_every_kind(self):
        self.project(self.root / "board")
        self.project(self.root / "deep/er/tools")
        self.project(self.root / "unpacked", repository=False)
        write(self.root / "unpacked/src/.gitignore", "own.c\n")
        write(self.root / "unpacked/src/own.c", "marker\n")
        git(self.root / "board", "commit", "-q", "--allow-empty", "-m", "first")
        git(self.root / "board", "worktree", "add", "-q", str(self.root / "copies/second"), "-b", "second")
        self.project(self.root / "copies/second", repository=False)
        write(self.root / "notes/a.txt", "marker\n")
        self.grant()
        self.assertEqual(self.paths(), ["board", "copies", "deep", "notes", "unpacked"])
        expected = {"notes/a.txt"} | self.shows("board") | self.shows("deep/er/tools") | self.shows("unpacked", "mine.txt") | self.shows("copies/second")
        self.assertEqual(self.found(), expected)

    def test_project_in_a_project(self):
        self.project(self.root)
        self.project(self.root / "tools/inner")
        write(self.root / "tools/inner/.git/info/exclude", "mine.txt\nonly-inner.txt\n")
        write(self.root / "tools/inner/only-inner.txt", "marker\n")
        self.grant()
        self.assertEqual(self.paths(), ["src", "tools", "public.tmp"])
        self.assertEqual(self.found(), {"src/main.c", "public.tmp"} | self.shows("tools/inner"))

    def test_project_in_a_project_in_a_plain_folder(self):
        self.project(self.root / "outer")
        self.project(self.root / "outer/inner")
        write(self.root / "outer/inner/.git/info/exclude", "mine.txt\nonly-inner.txt\n")
        write(self.root / "outer/inner/only-inner.txt", "marker\n")
        self.grant()
        self.assertEqual(self.found(), {"outer/src/main.c", "outer/public.tmp"} | self.shows("outer/inner"))

    def test_unpacked_project_without_git_and_a_folder_inside_it(self):
        self.project(self.root, repository=False)
        self.grant()
        self.assertEqual(self.found(), self.shows("", "mine.txt"))
        write(self.base / ".gitignore", "shop/src/\n")  # the workspace is a part of an unpacked project
        self.assertEqual(self.paths(), ["mine.txt", "public.tmp"])

    def test_broken_repository_says_so_and_leaves_the_others_usable(self):
        self.project(self.root / "good")
        write(self.root / "broken/.git/config", "[not a config\n")
        write(self.root / "broken/a.txt", "marker\n")
        write(self.root / "left-over/.git", "gitdir: /nowhere\n")  # its repository was removed: a plain folder now
        write(self.root / "left-over/a.txt", "marker\n")
        self.grant()
        with self.assertRaisesRegex(ChangesError, "Git could not check"):
            self.folder("broken")
        self.assertEqual(self.paths("left-over"), ["left-over/a.txt"])
        self.assertEqual(self.found(), self.shows("good") | {"left-over/a.txt"})

    # --- One folder at a time ---

    def test_one_folder_lists_its_own_entries_only_folders_first(self):
        write(self.root / "b.txt")
        write(self.root / "a/inner/deep.txt")
        write(self.root / "a/top.txt")
        (self.root / "empty").mkdir()
        self.grant()
        self.assertEqual(self.folder()["rows"], [dict(path="a", folder=True), dict(path="empty", folder=True), dict(path="b.txt", size=2)])
        self.assertEqual(self.paths("a"), ["a/inner", "a/top.txt"])
        self.assertEqual(self.paths("a/inner"), ["a/inner/deep.txt"])
        self.assertEqual(self.paths("empty"), [], "a folder is shown as one that can be opened; opened, it is empty")
        self.assertEqual(self.gate.files(self.link, "ben", "a"), self.folder("a")["rows"], "files() is the first page of one folder")
        for bad in ("a/", "/a", "../x", "a//inner", ".git"):
            with self.subTest(bad), self.assertRaises(ChangesError):
                self.folder(bad)
        with self.assertRaisesRegex(ChangesError, "not there"):
            self.folder("gone")
        with self.assertRaisesRegex(ChangesError, "not a folder"):
            self.folder("b.txt")

    def test_hidden_ignored_and_git_rules(self):
        self.monorepo()
        self.grant()
        top = self.folder()
        self.assertEqual([r["path"] for r in top["rows"]], ["apps", "config", "empty", "tools", ".gitignore", ".gitmodules", "README.md"])
        self.assertEqual((top["repo_path"], top["repo_kind"]), ("", "main"))
        for folder in ("node_modules", "node_modules/pkg", "config/secrets", ".git", "apps/firmware/private-build"):
            with self.subTest(folder), self.assertRaises(ChangesError) as caught:
                self.folder(folder)
            self.assertIn(caught.exception.status, (403, 422))
        self.assertEqual(self.paths("config"), [], "a folder that looks like a secret is left out")
        # Opened by name for this member: the hidden file and its folder are there for them only.
        self.grant(exceptions=["config/secrets/api.txt"])
        self.assertEqual(self.paths("config"), ["config/secrets"])
        self.assertEqual(self.paths("config/secrets"), ["config/secrets/api.txt"])
        self.grant(member="carol")
        self.assertEqual(self.paths("config", "carol"), [])

    def test_the_insides_of_a_repository_are_never_listed(self):
        write(self.root / "a.txt")
        git(self.base, "init", "-q", "--bare", str(self.root / "store.git"))
        os.mkdir(self.root / "fake")
        for name in ("objects", "refs"):
            os.mkdir(self.root / "fake" / name)
        write(self.root / "fake/HEAD", "ref: refs/heads/main\n")
        self.grant()
        self.assertEqual(self.paths(), ["a.txt"])
        for folder in ("store.git", "fake", "store.git/objects"):
            with self.subTest(folder), self.assertRaises(ChangesError):
                self.folder(folder)

    def test_submodules_and_repositories_inside_are_marked_and_asked_by_themselves(self):
        self.monorepo()
        self.grant()
        apps = {r["path"]: r for r in self.folder("apps")["rows"]}
        self.assertEqual(apps["apps/firmware"].get("repo"), "submodule")
        self.assertNotIn("repo", apps["apps/board"])
        self.assertEqual(self.folder("tools")["rows"], [dict(path="tools/cloned", folder=True, repo="repo", changed=True)])
        firmware = self.folder("apps/firmware")
        self.assertEqual([r["path"] for r in firmware["rows"]], ["apps/firmware/src", "apps/firmware/.gitignore"],
                         "the submodule tracks .gitignore, while its .git file stays hidden")
        self.assertEqual((firmware["repo_path"], firmware["repo_kind"]), ("apps/firmware", "submodule"))
        src = self.folder("apps/firmware/src")
        self.assertEqual((src["repo_path"], src["repo_kind"]), ("apps/firmware", "submodule"))
        self.assertEqual((self.folder("tools/cloned")["repo_path"], self.folder("tools/cloned")["repo_kind"]), ("tools/cloned", "repo"))
        self.assertEqual(self.gate.read(self.link, "ben", "apps/firmware/src/main.c")["text"], "int answer = 42;\n")
        # A change inside the submodule: Git is asked in the submodule, and the folders above show a dot.
        write(self.root / "apps/firmware/src/main.c", "int answer = 43;\n")
        write(self.root / "apps/firmware/src/new.c", "new\n")
        rows = {r["path"]: r.get("status") for r in self.folder("apps/firmware/src")["rows"]}
        self.assertEqual(rows, {"apps/firmware/src/main.c": "modified", "apps/firmware/src/new.c": "added"})
        self.assertTrue(next(r for r in self.folder("apps/firmware")["rows"] if r["path"] == "apps/firmware/src").get("changed"))
        self.assertTrue(next(r for r in self.folder("apps")["rows"] if r["path"] == "apps/firmware").get("changed"))
        self.assertIn("+int answer = 43;", self.gate.compare(self.link, "ben", "apps/firmware/src/main.c")["diff"])
        # A submodule that is in .gitmodules but not checked out yet is marked too.
        (self.root / "apps/planned").mkdir()
        self.assertNotIn("repo", next(r for r in self.folder("apps")["rows"] if r["path"] == "apps/planned"))
        with open(self.root / ".gitmodules", "a") as stream:
            stream.write('[submodule "planned"]\n\tpath = apps/planned\n\turl = ../planned\n')
        self.assertEqual(next(r for r in self.folder("apps")["rows"] if r["path"] == "apps/planned").get("repo"), "submodule")

    def test_links_are_not_followed_and_loops_do_nothing(self):
        write(self.root / "real/a.txt")
        (self.base / "outside").mkdir()
        write(self.base / "outside/secret.txt", "outside\n")
        os.symlink(self.root, self.root / "real/loop")
        os.symlink(self.base / "outside", self.root / "out")
        os.symlink(self.root / "real/a.txt", self.root / "file-link.txt")
        os.symlink("missing", self.root / "broken")
        self.grant()
        self.assertEqual(self.paths(), ["real"])
        self.assertEqual(self.paths("real"), ["real/a.txt"])
        for folder in ("real/loop", "out", "real/loop/real"):
            with self.subTest(folder), self.assertRaises(ChangesError):
                self.folder(folder)
        found = self.gate.find(self.link, "ben", "a.txt")
        self.assertEqual([f["path"] for f in found["files"]], ["real/a.txt"])
        self.assertEqual(self.gate.search(self.link, "ben", "outside")["files"], [])

    # --- Very many entries ---

    def test_a_folder_with_60000_entries_comes_in_pages(self):
        flat = self.root / "flat"
        flat.mkdir()
        for n in range(60000):
            os.close(os.open(flat / f"f{n:05}.txt", os.O_CREAT | os.O_WRONLY, 0o644))
        for n in range(30):
            (flat / f"dir{n:02}").mkdir()
        self.grant()
        start, cpu = time.perf_counter(), time.process_time()
        first = self.folder("flat")
        took, spent = time.perf_counter() - start, time.process_time() - cpu
        self.assertLess(spent, 5, "one page of a huge folder")  # CPU time: load slows the clock, not the work
        self.assertLess(took, 60, "nothing waited for")
        self.assertEqual(len(first["rows"]), Gate.PAGE)
        self.assertTrue(first["more"])
        self.assertTrue(all(r.get("folder") for r in first["rows"][:30]), "folders first")
        rows, pages = self.every("flat")
        self.assertEqual(len(rows), 60030)
        self.assertEqual(len({r["path"] for r in rows}), 60030, "no entry twice, none missing")
        self.assertEqual(pages, 13)
        self.assertEqual(self.folder("flat", known=first["tag"]), dict(folder="flat", tag=first["tag"], repo_path="", repo_kind="main", same=True))
        # Long names: one answer still fits into one message.
        long = self.root / "long"
        long.mkdir()
        for n in range(3000):
            os.close(os.open(long / (f"{n:04}" + "n" * 240), os.O_CREAT | os.O_WRONLY, 0o644))
        with patch.object(Gate, "PAGE_BYTES", 200_000):
            got = self.folder("long")
            self.assertLess(sum(len(r["path"]) + 40 for r in got["rows"]), Gate.PAGE_BYTES)
            self.assertLess(len(got["rows"]), 3000)
            self.assertEqual(len(self.every("long")[0]), 3000)
        self.assertNotIn("Choose a smaller folder", str(got))

    def test_300000_files_open_in_well_under_a_second(self):
        git(self.root, "init", "-q")
        write(self.root / "README.md", "big\n")
        write(self.root / "packages/pkg0000/keep.js", "kept\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "x")
        for d in range(300):
            folder = self.root / "packages" / f"pkg{d:04}"
            folder.mkdir(exist_ok=True)
            for n in range(1000):
                os.close(os.open(folder / f"source{d * 1000 + n:06}.js", os.O_CREAT | os.O_WRONLY, 0o644))
        self.grant()
        # The work this process does, in CPU time: a busy laptop makes the wall clock slower, not the work bigger.
        # The wall clock only guards against waiting (for Git, a lock): generous, so load does not fail it.
        start, cpu = time.perf_counter(), time.process_time()
        top = self.gate.folders(self.link, "ben", [dict(folder="")])[0]
        took, spent = time.perf_counter() - start, time.process_time() - cpu
        print(f"\n300,000 files: the top in {took * 1000:.0f} ms ({spent * 1000:.0f} ms CPU)", flush=True)
        self.assertLess(spent, 1)
        self.assertLess(took, 10, "nothing waited for")
        self.assertEqual([r["path"] for r in top["rows"]], ["packages", "README.md"])
        self.assertTrue(top["rows"][0].get("changed"), "new files in it: a dot")
        start, cpu = time.perf_counter(), time.process_time()
        self.assertEqual(len(self.folder("packages")["rows"]), 300)
        self.assertEqual(len(self.folder("packages/pkg0299")["rows"]), 1000)
        self.assertLess(time.process_time() - cpu, 3)
        self.assertLess(time.perf_counter() - start, 30, "nothing waited for")
        start = time.perf_counter()
        found = self.gate.find(self.link, "ben", "source299999")
        print(f"Go to file over 300,000 files: {time.perf_counter() - start:.2f} s", flush=True)
        self.assertEqual([f["path"] for f in found["files"]], ["packages/pkg0299/source299999.js"])
        with patch("wingsdesk.server.workspace_status.LIMIT", 1000):
            changed = self.gate.changed(self.link, "ben")
        self.assertEqual((len(changed["files"]), changed["cut"]), (1000, True), "1,299 new entries: the first 1,000")
        self.assertIn(dict(path="packages/pkg0000/source000000.js", status="added", unstaged="added"), changed["files"])

    # --- Who may see a folder ---

    def test_rights_count_for_every_folder(self):
        write(self.root / "src/a.py")
        with self.assertRaisesRegex(ChangesError, "Read access"):
            self.folder("src")
        self.gate.grant(self.link, "ben", dict(read=True, review="before"))
        self.assertEqual(self.paths("src"), ["src/a.py"])
        self.assertEqual(self.gate.find(self.link, "ben", "a.py")["files"][0]["path"], "src/a.py")
        self.gate.revoke(self.link, "ben")
        for call in (lambda: self.folder("src"), lambda: self.gate.find(self.link, "ben", "a.py"),
                     lambda: self.gate.changed(self.link, "ben"), lambda: self.gate.names(self.link, "ben"),
                     lambda: self.gate.search(self.link, "ben", "xx")):
            with self.assertRaisesRegex(ChangesError, "Read access"):
                call()
        self.assertEqual(self.gate.shared(self.link, "ben", ["src/a.py"]), set())
        self.assertEqual(self.folder("src", None)["rows"], [dict(path="src/a.py", size=2)], "the owner always")

    def test_a_change_shows_in_its_folder(self):
        write(self.root / "src/app/a.py", "a\n")
        write(self.root / "src/b.py", "b\n")
        self.grant()
        app, src = self.folder("src/app"), self.folder("src")
        self.assertTrue(self.folder("src/app", known=app["tag"])["same"])
        # Renamed (one goes, one comes with the same text) and a new file in a new folder.
        self.gate.submit(self.link, "ben", [dict(path="src/app/a.py", op="delete", version=version("a\n"), text=""),
                                           dict(path="src/app/renamed.py", op="create", version="", text="a\n"),
                                           dict(path="src/new/c.py", op="create", version="", text="c\n")])
        got = self.folder("src/app", known=app["tag"])
        self.assertNotIn("same", got)
        self.assertEqual([r["path"] for r in got["rows"]], ["src/app/renamed.py"])
        self.assertEqual([r["path"] for r in self.folder("src", known=src["tag"])["rows"]], ["src/app", "src/new", "src/b.py"])
        self.gate.submit(self.link, "ben", [dict(path="src/b.py", op="delete", version=version("b\n"), text="")])
        self.assertEqual([r["path"] for r in self.folder("src")["rows"]], ["src/app", "src/new"])
        # Somebody else writes into the folder: the tag changes as well.
        tag = self.folder("src/new")["tag"]
        write(self.root / "src/new/d.py")
        self.assertNotEqual(self.folder("src/new")["tag"], tag)

    # --- Go to file and search ---

    def test_go_to_file_and_search_have_limits_and_rules(self):
        self.monorepo()
        for n in range(500):
            write(self.root / f"many/item{n:03}.txt", "needle here\n")
        self.grant()
        found = self.gate.find(self.link, "ben", "thermo")
        self.assertEqual(found, dict(files=[dict(path="apps/board/src/deep/thermometer.py", repo_path="", repo_kind="main")], cut=False))
        self.assertEqual(self.gate.find(self.link, "ben", "main.c")["files"], [dict(path="apps/firmware/src/main.c", repo_path="apps/firmware", repo_kind="submodule")])
        self.assertEqual(self.gate.find(self.link, "ben", "notes")["files"][0]["path"], "tools/cloned/notes.txt")
        for hidden in ("index.js", "hidden.c", ".env", "api.txt", "HEAD"):
            with self.subTest(hidden):
                self.assertEqual(self.gate.find(self.link, "ben", hidden)["files"], [])
        many = self.gate.find(self.link, "ben", "item")
        self.assertEqual((len(many["files"]), many["cut"]), (Gate.FOUND, True))
        with patch.object(Gate, "FIND", 0):
            self.assertTrue(self.gate.find(self.link, "ben", "item")["cut"])
        hits = self.gate.search(self.link, "ben", "needle")
        self.assertTrue(hits["cut"])
        self.assertLessEqual(sum(len(f["lines"]) for f in hits["files"]), Gate.HITS)
        self.assertEqual(self.gate.search(self.link, "ben", "answer")["files"][0]["repo_kind"], "submodule")
        self.assertEqual(self.gate.search(self.link, "ben", "ignored")["files"], [], "nothing Git ignores is searched")
        self.assertEqual(self.gate.search(self.link, "ben", "never")["files"], [], "nothing hidden is searched")
        names = self.gate.names(self.link, "ben")
        self.assertIn("apps/firmware/src/main.c", [f["path"] for f in names["files"]])
        self.assertNotIn(".env", [f["path"] for f in names["files"]])
        with patch.object(Gate, "NAMES", 10):
            self.assertEqual((len(self.gate.names(self.link, "ben")["files"]), self.gate.names(self.link, "ben")["cut"]), (10, True))

    def test_without_git_folders_are_read_one_by_one(self):
        for n in range(50):
            write(self.root / f"d{n}/e/f{n}.txt", f"word{n}\n")
        write(self.root / ".hidden/x.txt", "word\n")
        self.grant()
        self.assertEqual(len(self.paths()), 50)
        self.assertEqual([f["path"] for f in self.gate.find(self.link, "ben", "f49")["files"]], ["d49/e/f49.txt"])
        self.assertEqual([f["path"] for f in self.gate.search(self.link, "ben", "word7")["files"]], ["d7/e/f7.txt"])
        self.assertEqual(self.gate.changed(self.link, "ben")["files"], [])

    def test_a_submodule_lists_its_own_changes_staged_and_not_staged(self):
        self.monorepo()
        self.grant()
        module = self.root / "apps/firmware"
        for name in ("both.c", "gone.c", "staged.c", "old name.c"):
            write(module / "src" / name, f"{name}\n")
        git(module, "add", ".")
        git(module, "commit", "-qm", "more")
        write(module / "src/both.c", "one\n")
        write(module / "src/staged.c", "one\n")
        write(module / "src/short.c", "added, then deleted again\n")
        git(module, "mv", "src/old name.c", "src/new name.c")
        git(module, "add", ".")
        write(module / "src/both.c", "two\n")
        (module / "src/gone.c").unlink()
        (module / "src/short.c").unlink()
        write(module / "src/fresh.c")
        write(module / ".env", "PASSWORD=never\n")
        write(self.root / "README.md", "Shop 2\n")

        def rows(repo):
            got = self.gate.changed(self.link, "ben", repo=repo)
            return got, {f["path"]: (f.get("staged"), f.get("unstaged")) for f in got["files"]}
        got, inside = rows("apps/firmware/src")
        self.assertEqual((got["repo_path"], got["repo_kind"]), ("apps/firmware", "submodule"))
        src = "apps/firmware/src/"
        self.assertEqual(inside, {src + "both.c": ("modified", "modified"), src + "gone.c": (None, "deleted"), src + "staged.c": ("modified", None),
                                  src + "short.c": ("added", "deleted"), src + "old name.c": ("deleted", None), src + "new name.c": ("added", None),
                                  src + "fresh.c": (None, "added")})
        self.assertEqual(rows("apps/firmware")[0], got, "the submodule's own folder is the submodule")
        whole, top = rows("")
        self.assertEqual((whole["repo_path"], whole["repo_kind"]), ("", "main"))
        self.assertEqual(top["README.md"], (None, "modified"))
        self.assertEqual({f["path"]: f.get("repo") for f in whole["files"] if f.get("folder")}["apps/firmware"], "submodule")
        self.assertNotEqual(whole["tag"], got["tag"])
        for other in ("apps/board", "apps/gone", "../library", "/etc", ".git", "node_modules/pkg", "apps/firmware/../.."):
            with self.subTest(other):
                self.assertEqual(rows(other)[0], whole, "never outside, and never an error that hides the list")
        # What is staged somewhere else (a terminal) is seen with the next question.
        git(module, "add", ".")
        self.assertEqual(rows("apps/firmware")[1][src + "both.c"], ("modified", None))
        # A link to a repository is not followed.
        (self.root / "linked").symlink_to(self.base / "library")
        self.assertEqual(rows("linked")[0]["repo_path"], "")
        # A submodule in a submodule, and a repository cloned into the workspace.
        git(module, "submodule", "add", "-q", str(self.base / "library"), "deep/inner")
        write(module / "deep/inner/src/main.c", "int answer = 43;\n")
        self.assertEqual(rows("apps/firmware/deep/inner/src")[1], {"apps/firmware/deep/inner/src/main.c": (None, "modified")})
        self.assertEqual(rows("tools/cloned")[0]["repo_kind"], "repo")
        self.assertEqual(rows("tools/cloned")[1], {"tools/cloned/notes.txt": (None, "added")})
        with self.assertRaises(ChangesError):
            self.gate.changed(self.link, "nobody", repo="apps/firmware")

    def test_changed_files_and_marks_never_hold_up_the_list(self):
        self.monorepo()
        self.grant()
        write(self.root / "apps/board/src/deep/thermometer.py", "value = 38\n")
        (self.root / "README.md").unlink()
        write(self.root / "fresh/new.txt")
        changed = {f["path"]: (f["status"], f.get("folder", False)) for f in self.gate.changed(self.link, "ben")["files"]}
        self.assertEqual(changed["apps/board/src/deep/thermometer.py"], ("modified", False))
        self.assertEqual(changed["README.md"], ("deleted", False))
        self.assertNotIn("fresh", changed)
        self.assertEqual(changed["fresh/new.txt"], ("added", False))
        self.assertNotIn(".env", changed)
        top = {r["path"]: r for r in self.folder()["rows"]}
        self.assertEqual(top["README.md"]["status"], "deleted")
        self.assertTrue(top["apps"].get("changed") and top["fresh"].get("changed"))
        self.assertEqual(self.folder("fresh")["rows"], [dict(path="fresh/new.txt", size=2, status="added")])
        tag = self.gate.changed(self.link, "ben")["tag"]
        self.assertEqual(self.gate.changed(self.link, "ben", tag), dict(tag=tag, same=True))
        # Git is slow: the list comes at once, without marks, and says so. They come with a later answer.
        slow = lambda *a: time.sleep(1.5) or {}
        with patch("wingsdesk.server.workspace_status.read", side_effect=slow), patch("wingsdesk.server.workspace_status.WAIT", .1):
            write(self.root / "fresh/more.txt")
            start = time.perf_counter()
            got = self.gate.folders(self.link, "ben", [dict(folder="fresh")])[0]
            self.assertLess(time.perf_counter() - start, 1)
            self.assertTrue(got["pending"])
            self.assertEqual(len(got["rows"]), 2)
            time.sleep(1.6)
            self.assertNotIn("pending", self.gate.folders(self.link, "ben", [dict(folder="fresh")])[0])
        # Git fails: the list comes all the same.
        with patch("wingsdesk.server.workspace_status._git", side_effect=ChangesError(503, "busy")):
            write(self.root / "fresh/third.txt")
            self.assertEqual(len(self.folder("fresh")["rows"]), 3)

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_folder_that_may_not_be_read_does_not_stop_the_others(self):
        write(self.root / "open/a.txt")
        write(self.root / "closed/b.txt")
        os.chmod(self.root / "closed", 0)
        self.addCleanup(os.chmod, self.root / "closed", 0o755)
        self.grant()
        top, closed, opened = self.gate.folders(self.link, "ben", [{}, {"folder": "closed"}, {"folder": "open"}])
        self.assertEqual([r["path"] for r in top["rows"]], ["closed", "open"])
        self.assertEqual(closed["status"], 409)
        self.assertEqual(opened["rows"], [dict(path="open/a.txt", size=2)])
        self.assertEqual([f["path"] for f in self.gate.find(self.link, "ben", ".txt")["files"]], ["open/a.txt"])

    def test_the_tree_class_alone(self):
        write(self.root / "a/b.txt")
        tree = Tree(self.root, [])
        files, folders, mark = tree.scan("")
        self.assertEqual((files, folders), ({}, {"a": ""}))
        self.assertEqual(tree.rows(tree.scan("a")), [dict(path="a/b.txt", size=2)])
        self.assertEqual(list(tree.everything(time.monotonic() + 5)), ["a/b.txt"])
        self.assertEqual(list(tree.everything(time.monotonic() - 1)), [], "a deadline that passed reads nothing")


if __name__ == "__main__":
    unittest.main()
