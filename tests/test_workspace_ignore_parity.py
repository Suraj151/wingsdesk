"""Folders without Git: one empty repository per process and one Git question per group of folders must hide exactly
what one temporary repository per question and one question per folder hid before, and leave no temporary folder."""
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

from wingsdesk.server import workspace_files as wf
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_files import Tree


def old_outside_repository(root, paths):
    """The code before: a new temporary empty repository for every question."""
    top = next((p for p in reversed([root, *root.parents]) if (p / ".gitignore").exists()), root)
    with tempfile.TemporaryDirectory(prefix="wingsdesk-git-") as empty:
        for name in ("objects", "refs"):
            os.mkdir(os.path.join(empty, name))
        Path(empty, "HEAD").write_text("ref: refs/heads/none\n")
        return wf._check_ignore(root, paths, f"--git-dir={empty}", f"--work-tree={top}")


def old_walk(tree, deadline):
    """The code before: one folder after the other, each with its own question."""
    queue = [""]
    while queue and time.monotonic() < deadline:
        folder = queue.pop(0)
        try:
            rows = tree.rows(tree.scan(folder))
        except (ChangesError, OSError, subprocess.SubprocessError):
            continue
        for row in rows:
            if row.get("folder"):
                queue.append(row["path"])
            else:
                yield row["path"]


def old(fn, *args, **kw):
    with patch.object(wf, "_outside_repository", old_outside_repository):
        return fn(*args, **kw)


def every_path(root):
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        rel = os.path.relpath(base, root)
        for n in dirs + files:
            path = n if rel == "." else f"{rel}/{n}"
            try:
                wf.parts(path)
            except ChangesError:
                continue
            out.append(path)
    return sorted(out)


NAMES = ["a", "b", "build", "src", "x y", "ünï", "-dash", "--weird", "#hash", "!bang", "log", "tmp", "Deep", "a.b", "c.log",
         "keep.txt", "n o t e.md", "日本", "z"]
PATTERNS = ["*.log", "!keep.log", "build/", "/tmp", "**/z", "a/**", "!a/b", "Deep/**/x y", "*.txt", "!keep.txt", "src/*",
            "!src/b", "ü*", "-dash", "\\#hash", "\\!bang", "**/build/**", "*/", "!*/", "c.*", "x\\ y", "[ab]", "?",
            "!n o t e.md", "日本/", "**", "!**/", "a/b/", "# a comment", "", "  ", "log/", "!log/c.log"]


def random_tree(root, rng, depth=0):
    for _ in range(rng.randint(1, 5)):
        name = rng.choice(NAMES)
        path = root / name
        if path.exists():
            continue
        if depth < 3 and rng.random() < 0.45:
            path.mkdir()
            random_tree(path, rng, depth + 1)
        else:
            path.write_text(name)
    if rng.random() < 0.6:
        (root / ".gitignore").write_text("\n".join(rng.choice(PATTERNS) for _ in range(rng.randint(1, 6))) + "\n")


class Parity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

    def compare(self, root, exceptions=()):
        tree = Tree(root, exceptions)
        paths = every_path(root)
        if paths:
            self.assertEqual(old(wf.ignored, root, paths), wf.ignored(root, paths))
            self.assertEqual(old(tree.allowed, paths), tree.allowed(paths))
            for path in paths:  # one at a time too, as a file opened by name is asked
                self.assertEqual(old(wf.ignored, root, [path]), wf.ignored(root, [path]), path)
        end = time.monotonic() + 60
        before = old(lambda: list(old_walk(tree, end)))
        self.assertEqual(before, list(tree.walk_names(end)))
        self.assertEqual(before, list(tree.everything(end)))
        return before

    def test_random_trees(self):
        rng = random.Random(4236)
        for i in range(int(os.environ.get("WD_PARITY_TREES", "40"))):
            root = self.base / f"t{i}"
            root.mkdir()
            random_tree(root, rng)
            with self.subTest(tree=i):
                self.compare(root)

    def test_random_trees_in_small_groups(self):
        """Groups end in the middle of a level, and Git is asked about several groups."""
        rng = random.Random(22)
        for i in range(15):
            root = self.base / f"g{i}"
            root.mkdir()
            random_tree(root, rng)
            with self.subTest(tree=i), patch.object(Tree, "WALK_FOLDERS", rng.choice([1, 2, 3])), \
                    patch.object(Tree, "WALK_NAMES", rng.choice([1, 4, 50])):
                self.compare(root)

    def test_fixed_edge_cases(self):
        outer = self.base / "outer"
        root = outer / "work"
        (root / "ignored dir" / "inner").mkdir(parents=True)
        (outer / ".gitignore").write_text("*.secretlog\nwork/up-ignored/\n")
        (root / "up-ignored").mkdir()
        (root / "up-ignored" / "f.txt").write_text("x")
        (root / "a.secretlog").write_text("x")
        (root / ".gitignore").write_text("ignored dir/\n!ignored dir/inner/keep\n*.o\n!important.o\n/only-top\n"
                                          "logs/**\n!logs/**/\n!logs/**/*.keep\n-lead\n\\!x\n")
        (root / "ignored dir" / "inner" / "keep").write_text("x")
        (root / "important.o").write_text("x")
        (root / "other.o").write_text("x")
        (root / "only-top").write_text("x")
        (root / "sub").mkdir()
        (root / "sub" / "only-top").write_text("x")
        (root / "sub" / ".gitignore").write_text("!other.o\n*\n!*/\n!*.md\n")
        (root / "sub" / "other.o").write_text("x")
        (root / "sub" / "r.md").write_text("x")
        (root / "sub" / "s.txt").write_text("x")
        (root / "logs" / "d").mkdir(parents=True)
        (root / "logs" / "d" / "a.keep").write_text("x")
        (root / "logs" / "d" / "b.txt").write_text("x")
        (root / "-lead").write_text("x")
        (root / "--also").write_text("x")
        (root / "!x").write_text("x")
        (root / "with space.txt").write_text("x")
        (root / "ünïcödé 日本.txt").write_text("x")
        (root / "new\nline.txt").write_text("x")  # never shown: not printable
        (root / "link").symlink_to(root / "sub")
        (root / "file-link.txt").symlink_to(root / "important.o")
        (root / ".env").write_text("x")
        (root / "id_rsa").write_text("x")
        nested = root / "nested"
        nested.mkdir()
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        (nested / ".gitignore").write_text("*.tmp\n")
        (nested / "a.tmp").write_text("x")
        (nested / "b.py").write_text("x")
        (nested / "deep").mkdir()
        (nested / "deep" / "c.tmp").write_text("x")
        (nested / "deep" / "d.py").write_text("x")
        shown = self.compare(root)
        self.assertIn("important.o", shown)
        self.assertIn("sub/r.md", shown)
        self.assertIn("logs/d/a.keep", shown)
        self.assertIn("nested/b.py", shown)
        self.assertIn("nested/deep/d.py", shown)
        for gone in ("other.o", "a.secretlog", "up-ignored/f.txt", "nested/a.tmp", "nested/deep/c.tmp", "logs/d/b.txt",
                     "sub/s.txt", "sub/only-top", "only-top", ".env", "id_rsa"):
            self.assertNotIn(gone, shown)
        self.assertNotIn("link/r.md", shown)
        self.assertNotIn("file-link.txt", shown)
        self.compare(root, exceptions=(".env", "ignored dir/inner/keep"))
        for many in ([1, 1], [2, 3], [256, 4096]):
            with patch.object(Tree, "WALK_FOLDERS", many[0]), patch.object(Tree, "WALK_NAMES", many[1]):
                self.compare(root)

    def test_git_unable_falls_back_folder_by_folder(self):
        """When Git can't answer for a group, each folder is asked by itself: the same folders are left out as before."""
        rng = random.Random(7)
        root = self.base / "fail"
        root.mkdir()
        random_tree(root, rng)
        (root / "dir").mkdir()
        (root / "dir" / "f").write_text("x")
        real = wf._check_ignore
        bad = {"dir/f"}

        def flaky(where, paths, *git):
            return None if bad & set(paths) else real(where, paths, *git)
        tree = Tree(root, ())
        end = time.monotonic() + 60
        with patch.object(wf, "_check_ignore", flaky):
            before = old(lambda: list(old_walk(tree, end)))
            self.assertEqual(before, list(tree.walk_names(end)))
        self.assertNotIn("dir/f", before)

    def test_one_repository_reused_and_made_again(self):
        root = self.base / "reuse"
        root.mkdir()
        (root / "a.log").write_text("x")
        (root / ".gitignore").write_text("*.log\n")
        self.assertEqual(wf.ignored(root, ["a.log"]), {"a.log"})
        first = wf._empty_repository()
        self.assertEqual(wf.ignored(root, ["a.log"]), {"a.log"})
        self.assertEqual(first, wf._empty_repository())
        self.assertEqual(sorted(os.listdir(first)), ["HEAD", "objects", "refs"])  # Git wrote nothing into it
        self.assertEqual(os.listdir(os.path.join(first, "objects")) + os.listdir(os.path.join(first, "refs")), [])
        wf._remove_empty()
        self.assertFalse(os.path.exists(first))
        self.assertEqual(wf.ignored(root, ["a.log"]), {"a.log"})  # made again


SCRIPT = textwrap.dedent("""
    import os, sys, time
    from pathlib import Path
    from wingsdesk.server.workspace_files import Tree
    root = Path(sys.argv[1])
    tree = Tree(root, ())
    print(sorted(tree.walk_names(time.monotonic() + 30)), flush=True)
    if sys.argv[2] == "raise":
        raise RuntimeError("stopped early")
    if sys.argv[2] == "hang":
        print("ready", flush=True)
        time.sleep(60)
""")


class NoLeftovers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.tmp = self.base / "tmp"
        self.tmp.mkdir()
        self.root = self.base / "root"
        for i in range(5):
            (self.root / f"d{i}").mkdir(parents=True)
            (self.root / f"d{i}" / "f.txt").write_text("x")
            (self.root / f"d{i}" / "g.log").write_text("x")
        (self.root / ".gitignore").write_text("*.log\n")
        self.env = {**os.environ, "TMPDIR": str(self.tmp),
                    "PYTHONPATH": os.pathsep.join([str(Path(__file__).resolve().parents[1]), os.environ.get("PYTHONPATH", "")])}

    def run_child(self, how):
        return subprocess.run([sys.executable, "-c", SCRIPT, str(self.root), how], env=self.env, capture_output=True,
                              text=True, timeout=60)

    def left(self):
        return [n for n in os.listdir(self.tmp) if n.startswith("wingsdesk-git-")]

    def test_normal_exit(self):
        done = self.run_child("ok")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("d0/f.txt", done.stdout)
        self.assertNotIn("g.log", done.stdout)
        self.assertEqual(self.left(), [])

    def test_exception(self):
        done = self.run_child("raise")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("stopped early", done.stderr)
        self.assertEqual(self.left(), [])

    def test_killed_is_removed_by_the_next_process(self):
        proc = subprocess.Popen([sys.executable, "-c", SCRIPT, str(self.root), "hang"], env=self.env,
                                stdout=subprocess.PIPE, text=True)
        try:
            proc.stdout.readline()
            self.assertEqual(proc.stdout.readline().strip(), "ready")
            self.assertEqual(len(self.left()), 1)
        finally:
            proc.send_signal(signal.SIGKILL)
            proc.wait()
            proc.stdout.close()
        self.assertEqual(len(self.left()), 1)  # nobody could remove it
        (self.tmp / "wingsdesk-git-1-notours").mkdir()  # alive process 1, kept
        (self.tmp / f"wingsdesk-git-{proc.pid}-other").mkdir()
        (self.tmp / f"wingsdesk-git-{proc.pid}-other" / "work.txt").write_text("x")  # not what this code makes, kept
        done = self.run_child("ok")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(self.left()), sorted(["wingsdesk-git-1-notours", f"wingsdesk-git-{proc.pid}-other"]))

    def test_forked_child_keeps_parents(self):
        root = self.root
        self.assertEqual(wf.ignored(root, ["d0/g.log"]), {"d0/g.log"})
        mine = wf._empty_repository()
        pid = os.fork()
        if pid == 0:
            ok = False
            try:
                ok = wf.ignored(root, ["d0/g.log"]) == {"d0/g.log"} and wf._empty_repository() != mine
                wf._remove_empty()
            finally:
                os._exit(0 if ok else 1)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertTrue(os.path.isdir(mine))
        self.assertEqual(mine, wf._empty_repository())


if __name__ == "__main__":
    unittest.main()
