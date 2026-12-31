import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from wingsdesk.server import team_git as g


class TeamGit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Team Test")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=self.root).strip()

    def write(self, name, value):
        p = self.root / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_bytes(value)
        return p

    def save(self, message="change"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD").decode()

    def snapshot(self):
        return (self.git("status", "--porcelain=v2", "-z"), self.git("show-ref"),
                {p.relative_to(self.root): os.readlink(p) if p.is_symlink() else p.read_bytes()
                 for p in self.root.rglob("*") if p.is_file() or p.is_symlink()})

    def test_empty(self):
        self.assertEqual(g.commits(self.root), [])
        self.write("new", b"new")
        self.assertTrue(g.summary(self.root)["files"][0]["new"])
        self.assertEqual(g.try_merge(self.root, "--help")["state"], "missing")
        with self.assertRaises(g.ChangesError):
            g.summary(self.root, "--upload-pack=evil")

    def test_team_summary_only_includes_safe_tracked_dot_paths(self):
        self.write(".github/build.yml", b"tracked")
        self.write(".env", b"protected")
        self.write(".gitignore", b"*.tmp\n")
        self.write(".github/private.tmp", b"ignored")
        self.git("add", "-f", ".")
        self.write(".github/local.yml", b"untracked")
        self.assertEqual([f["path"] for f in g.summary(self.root)["files"]], [".github/build.yml", ".gitignore"])

    def test_summary(self):
        name = "dir/a space" + ("\nline" if os.name != "nt" else "")
        self.write(name, b"a\r\nb\r\nc\r\n")
        self.write(".gitignore", b"ignored\n")
        base = self.save()
        self.git("update-ref", "refs/remotes/origin/main", base)
        self.write(name, b"a\r\nB\r\nc\r\n")
        oid = self.save("mine")
        self.write(name, b"a\r\nB\r\nc\r\nd\r\n")
        for path in ("outside", "dir/new", "dir/secret", "dir/yarn.lock", "dir/ignored",
                     "dir/dist/a", "dir/node_modules/a", "dir/package-lock.json"):
            self.write(path, b"x")
        root = self.root / "dir"
        mine = g.summary(root, key="team")
        self.assertEqual(mine["base"], base)
        self.assertEqual(mine["team"], "origin/main")
        self.assertEqual([i["path"] for i in mine["files"]], [name, "dir/new"])
        self.assertEqual(mine["files"][0]["ranges"], [[1, 2], [3, 3]])
        self.assertEqual(g.clashes(root, mine, mine), [])
        other = g.summary(root, key="other")
        other["files"] = [dict(other["files"][0], ranges=[[2, 2]])]
        self.assertEqual(g.clashes(root, mine, other), [dict(path=name, lines=[2, 2])])
        self.assertIsNone(g.clashes(root, mine, dict(other, base="0"*40)))
        self.assertTrue(g.clashes(root, dict(mine, base=oid, files=[]), other, "team"))
        history = g.commits(root)
        self.assertEqual([x["pushed"] for x in history], [False, True])
        self.assertEqual(history[0]["files"], 1)
        self.git("checkout", "-q", "--detach")
        self.assertEqual(g.summary(root)["branch"], "")
        self.assertEqual(g.commits(root, 1)[0]["id"], oid)

    def test_conflicts_preserve_every_byte(self):
        self.write("delete", b"old")
        self.write("change", b"old")
        self.write("bin", b"a\0b")
        self.write("clean", b"1\r\n2\r\n3\r\n4\r\n")
        base = self.save()
        self.git("checkout", "-qb", "incoming")
        (self.root / "delete").unlink()
        self.write("change", b"their")
        self.write("bin", b"a\0c")
        self.write("both new", b"their")
        self.write("clean", b"x\r\n2\r\n3\r\n4\r\n")
        oid = self.save()
        self.git("checkout", "-q", "main")
        self.write("delete", b"mine")
        (self.root / "change").unlink()
        self.write("bin", b"a\0d")
        self.git("add", "bin")
        self.write("both new", b"mine")
        self.write("clean", b"1\r\n2\r\n3\r\ny\r\n")
        before = self.snapshot()
        self.assertEqual(g.try_merge(self.root, oid), dict(state="conflict", files=5,
                         conflicts=["bin", "both new", "change", "delete"]))
        self.assertEqual(g.try_merge(self.root, base)["state"], "included")
        self.assertEqual(g.try_merge(self.root, "HEAD:bin")["state"], "missing")
        g.summary(self.root)
        g.commits(self.root)
        self.assertEqual(before, self.snapshot())

    @unittest.skipIf(os.name == "nt", "requires symlink privileges")
    def test_link(self):
        link = self.root / "link"
        link.symlink_to("../outside")
        self.save()
        self.git("checkout", "-qb", "other")
        link.unlink()
        link.symlink_to("../other")
        oid = self.save()
        self.git("checkout", "-q", "main")
        link.unlink()
        link.symlink_to("../third")
        self.assertEqual(g.try_merge(self.root, oid)["conflicts"], ["link"])
        self.assertEqual(g.summary(self.root)["files"][0]["path"], "link")

    def test_fetch_and_clean(self):
        self.write("a", b"old")
        base = self.save()
        self.git("checkout", "-qb", "topic")
        self.write("a", b"new")
        oid = self.save()
        self.git("checkout", "-q", "main")
        self.git("remote", "add", "origin", str(self.root))
        self.write("dirty", b"local")
        g.fetch(self.root)
        self.assertEqual(self.git("rev-parse", "refs/remotes/origin/topic").decode(), oid)
        self.assertEqual(self.git("rev-parse", "HEAD").decode(), base)
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
        self.assertEqual(g.try_merge(self.root, oid)["state"], "clean")
        self.assertEqual((self.root / "dirty").read_bytes(), b"local")

    def test_caps(self):
        self.write("a", b"x\ny\n" * 205)
        self.save()
        self.write("a", b"z\ny\n" * 205)
        for i in range(301):
            self.write(f"b{i}", b"x")
        result = g.summary(self.root)
        self.assertEqual(len(result["files"]), 300)
        self.assertEqual(len(result["files"][0]["ranges"]), 200)
        self.assertEqual(result["more"], 7)

    def test_team_selection(self):
        self.write("a", b"hello")
        base = self.save()
        self.git("remote", "add", "origin", str(self.root))
        for name in ("main", "dev", "next"):
            self.git("update-ref", "refs/remotes/origin/" + name, base)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/dev")
        self.git("branch", "--set-upstream-to=origin/main")
        self.assertEqual(g.summary(self.root)["team"], "origin/dev")
        self.git("branch", "--set-upstream-to=origin/next")
        self.assertEqual(g.summary(self.root)["team"], "origin/next")
