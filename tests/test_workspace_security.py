"""Attacks on a folder that was opened to another member: every one has to be refused, and nothing outside is touched.

Follows the OWASP testing guide where it applies: path traversal, links, access control, replay, races, broken input,
resource limits. Runs on temporary folders only.
"""
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from wingsdesk.server import workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import Gate

ROOT = Path(__file__).resolve().parents[1]
FULL = dict(read=True, create=True, modify=True, delete=True, review="full")
LATER = dict(read=True, create=True, modify=True, delete=False, review="end")
SECRET = "outside-secret-5d1f"


@unittest.skipUnless(os.name == "posix", "folders can be opened on Linux and macOS only")
class Opened(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data, self.shop, self.out = self.base / "data", self.base / "shop", self.base / "outside"
        for folder in (self.data, self.shop / "src", self.out):
            folder.mkdir(parents=True)
        (self.out / "a.txt").write_text(SECRET)
        (self.shop / "a.txt").write_text("one\n")
        (self.shop / "src/b.py").write_text("x = 1\n")
        row = workspaces.local({"server": {"data_dir": str(self.data)}}, "launch", "shop")[0]
        self.link = row["link_id"]
        workspaces.link(self.data, self.link, self.shop)
        self.gate = Gate(self.data)
        self.gate.grant(self.link, "ben", FULL, True)

    def change(self, path, text, op="modify", version=None, member="ben"):
        if version is None:
            version = "" if op == "create" else self.gate.read(self.link, member, path)["version"]
        return self.gate.submit(self.link, member, [dict(path=path, op=op, version=version, text=text)])

    def refused(self, call, *args, **kw):
        with self.assertRaises(ChangesError, msg=repr(args)) as caught:
            call(*args, **kw)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertNotIn(str(self.base), str(caught.exception))


class Paths(Opened):
    BAD = ["../outside/a.txt", "src/../../outside/a.txt", "/etc/passwd", "//etc/passwd", "./a.txt", "src//b.py", "src/", "", ".", "..",
           "..\\outside\\a.txt", "C:/x", "file:///etc/passwd", "a.txt\0.png", "a\n.txt", "\u202etxt.a", "%2e%2e/outside/a.txt/x", "~/x/..",
           ".git/config", ".GIT/config", "src/.git/hooks/post-commit", ".hg/hgrc", ".env", ".ENV", ".bashrc", ".vscode/tasks.json",
           ".github/workflows/x.yml", "id_rsa", "server.pem", "api_key.txt", "Secrets.json", "x" * 5000, "a/" * 100 + "b", None, 7, ["a.txt"], {"a": 1}]

    def test_bad_paths_are_refused_for_every_action(self):
        before = sorted(p.name for p in self.base.rglob("*") if self.data not in p.parents)
        for path in self.BAD:
            self.refused(self.gate.read, self.link, "ben", path)
            if not str(path).startswith("%"):  # only a strange name, see below
                self.refused(self.gate.submit, self.link, "ben", [dict(path=path, op="create", version="", text="x")])
            self.refused(self.gate.submit, self.link, "ben", [dict(path=path, op="delete", version="", text="")])
            if path:
                self.refused(self.gate.files, self.link, "ben", path)
        self.assertEqual(before, sorted(p.name for p in self.base.rglob("*") if self.data not in p.parents))

    def test_a_name_that_looks_encoded_is_taken_as_it_is(self):
        """%2e%2e is never read as "..": the folder gets exactly this name, inside the workspace."""
        outside = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        self.gate.submit(self.link, "ben", [dict(path="%2e%2e/outside/a.txt/x", op="create", version="", text="x")])
        self.assertEqual((self.shop / "%2e%2e/outside/a.txt/x").read_text(), "x")
        self.assertEqual(outside, {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()})

    def test_links_pipes_and_hard_links_never_lead_outside(self):
        (self.shop / "link.txt").symlink_to(self.out / "a.txt")
        (self.shop / "dir").symlink_to(self.out)
        os.link(self.out / "a.txt", self.shop / "hard.txt")
        os.mkfifo(self.shop / "pipe.txt")
        listed = [f["path"] for f in self.gate.files(self.link, "ben")]
        self.assertEqual(listed, ["src", "a.txt"])
        self.assertEqual([f["path"] for f in self.gate.files(self.link, "ben", "src")], ["src/b.py"])
        self.assertEqual([f["path"] for f in self.gate.find(self.link, "ben", "a.txt")["files"]], ["a.txt"])
        for path in ("link.txt", "dir/a.txt", "hard.txt", "pipe.txt"):
            self.refused(self.gate.read, self.link, "ben", path)
            self.refused(self.gate.submit, self.link, "ben", [dict(path=path, op="modify", version="0" * 64, text="x")])
        self.refused(self.gate.submit, self.link, "ben", [dict(path="dir/new.txt", op="create", version="", text="x")])
        self.refused(self.gate.files, self.link, "ben", "dir")
        self.assertEqual((self.out / "a.txt").read_text(), SECRET)
        self.assertEqual(os.listdir(self.out), ["a.txt"])

    def test_swapping_a_folder_for_a_link_while_reading_and_writing(self):
        """The race a check-then-open would lose."""
        real, spare, stop = self.shop / "src", self.shop / "spare", threading.Event()
        (self.shop / "src/a.txt").write_text("inside\n")

        def swap():
            while not stop.is_set():
                try:
                    real.rename(spare)
                    real.symlink_to(self.out)
                    real.unlink()
                    spare.rename(real)
                except OSError:
                    pass
        thread = threading.Thread(target=swap)
        thread.start()
        try:
            end, got = time.monotonic() + 4, 0
            while time.monotonic() < end:
                try:
                    self.assertNotIn(SECRET, self.gate.read(self.link, "ben", "src/a.txt")["text"])
                    got += 1
                    self.change("src/a.txt", f"inside {got}\n")
                except ChangesError:
                    pass
        finally:
            stop.set()
            thread.join()
        self.assertGreater(got, 0)
        self.assertEqual((self.out / "a.txt").read_text(), SECRET)
        self.assertEqual(os.listdir(self.out), ["a.txt"])


class Rights(Opened):
    def test_each_level_does_only_what_it_says(self):
        levels = {"none": {}, "read": dict(read=True, review="before"), "suggest": dict(LATER, review="before"), "later": LATER}
        for name, rights in levels.items():
            self.gate.grant(self.link, "c", rights)
            for op, path in (("create", f"n-{name}.txt"), ("modify", "a.txt"), ("delete", "src/b.py")):
                version = "" if op == "create" else self.gate.read(self.link, "ben", path)["version"]
                try:
                    done = self.change(path, "" if op == "delete" else "new " + name, op, version, "c")["status"]
                except ChangesError:
                    done = "refused"
                self.assertEqual(done == "applied", name == "later" and op != "delete", (name, op, done))
            if not rights.get("read"):
                self.refused(self.gate.files, self.link, "c")
                self.refused(self.gate.read, self.link, "c", "a.txt")
        self.assertTrue((self.shop / "src/b.py").exists())

    def test_removed_access_stops_waiting_changes_too(self):
        self.gate.grant(self.link, "ben", dict(LATER, review="before"))
        waiting = self.change("a.txt", "later\n")["id"]
        self.gate.revoke(self.link, "ben")
        self.refused(self.gate.decide, self.link, waiting, ["a.txt"])
        self.refused(self.gate.read, self.link, "ben", "a.txt")
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")

    def test_full_access_needs_the_confirmation_itself(self):
        for said in (False, None, 1, "true", [True]):
            self.refused(self.gate.grant, self.link, "c", FULL, said)
        self.refused(self.gate.grant, self.link, "c", dict(FULL, review="end"), False)
        for rights in (dict(read="yes"), dict(read=1), dict(read=True, admin=True), dict(review="always"), [], None, "full",
                       dict(read=True, exceptions=["*"]), dict(read=True, exceptions=["../x"]), dict(read=True, exceptions="a")):
            self.refused(self.gate.grant, self.link, "c", rights, True)

    def test_the_same_change_sent_again_does_nothing(self):
        version = self.gate.read(self.link, "ben", "a.txt")["version"]
        self.change("a.txt", "two\n", version=version)
        self.refused(self.change, "a.txt", "two\n", "modify", version)
        self.refused(self.change, "a.txt", "x", "create", "")


class Trouble(Opened):
    def test_many_writers_at_once_lose_nothing(self):
        done = []

        def write(n):
            gate = Gate(self.data)
            until = time.monotonic() + 60  # a busy computer needs more tries
            while time.monotonic() < until:
                try:
                    got = gate.read(self.link, "ben", "a.txt")
                    gate.submit(self.link, "ben", [dict(path="a.txt", op="modify", version=got["version"], text=got["text"] + f"{n}\n")])
                    done.append(n)
                    return
                except ChangesError:
                    time.sleep(random.random() / 50)
        threads = [threading.Thread(target=write, args=(n,)) for n in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted((self.shop / "a.txt").read_text().split()[1:]), sorted(map(str, done)))
        self.assertEqual(len(done), 12)

    def test_an_editor_always_finds_the_file(self):
        """A build or an editor that reads at any moment sees the old or the new text, never a missing or half file."""
        stop, wrong = threading.Event(), []

        def look():
            while not stop.is_set():
                try:
                    text = (self.shop / "a.txt").read_text()
                    if text != "one\n" and (len(set(text)) != 1 or len(text) != 5000):
                        wrong.append("half")
                except FileNotFoundError:
                    wrong.append("missing")
        thread = threading.Thread(target=look)
        thread.start()
        for n in range(150):
            self.change("a.txt", "ab"[n % 2] * 5000)
        stop.set()
        thread.join()
        self.assertEqual(wrong, [])

    def test_a_full_disk_leaves_the_file_as_it_was(self):
        with mock.patch("wingsdesk.server.workspace_files.os.fsync", side_effect=OSError(28, "No space left on device")):
            self.refused(self.change, "a.txt", "two\n")
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        self.assertEqual([p.name for p in self.shop.iterdir() if p.name.startswith(".wd")], [])

    def test_killed_at_any_moment(self):
        """After kill -9 the files are all old or all new, and what is new can still be reviewed and undone."""
        code = """if 1:
            import sys, itertools
            from wingsdesk.server.workspace_gate import Gate
            g = Gate(sys.argv[1]); link = sys.argv[2]; print('go', flush=True)
            for n in itertools.count():
                g.submit(link, 'ben', [dict(path=p, op='modify', version=g.read(link, 'ben', p)['version'], text=f'{sys.argv[3]}.{n}\\n' * 3000) for p in ('a.txt', 'src/b.py')])
        """
        rng, seen = random.Random(4), set()
        for turn in range(25):
            p = subprocess.Popen([sys.executable, "-B", "-c", code, str(self.data), self.link, str(turn)], cwd=ROOT, stdout=subprocess.PIPE)
            p.stdout.readline()
            time.sleep(rng.random() * .6)  # one change takes about a tenth of a second on a busy computer
            p.send_signal(signal.SIGKILL)
            p.wait()
            p.stdout.close()
            gate = Gate(self.data)  # the app starts again
            a, b = (self.shop / "a.txt").read_text(), (self.shop / "src/b.py").read_text()
            self.assertTrue(a == b or (a, b) == ("one\n", "x = 1\n"), (turn, a[:9], b[:9]))
            seen.add(a[:9])
            review = gate.review(self.link, "ben")
            self.assertFalse([f["path"] for f in review["files"] if f["conflict"]], turn)
        self.assertGreater(len(seen), 5, "killed too early to prove anything")
        gate.close_review(self.link, "ben", [], ["a.txt", "src/b.py"], review["revision"])
        self.assertEqual(((self.shop / "a.txt").read_text(), (self.shop / "src/b.py").read_text()), ("one\n", "x = 1\n"))
        self.assertEqual([p.name for p in self.shop.rglob(".wd*")], [])

    def test_random_requests_are_refused_in_words(self):
        rng = random.Random(7)
        junk = [None, 0, -1, 2**70, 1.5, True, "", "a.txt", "ben", "x" * 70000, "\ud800", [], {}, [[]], [None], {"path": "a.txt"}, ["a.txt"] * 30, b"x"]
        calls = [("files", 2), ("read", 2), ("submit", 2), ("grant", 3), ("decide", 3), ("review", 1), ("close_review", 4), ("undo", 1), ("revoke", 1)]
        for _ in range(3000):
            name, count = rng.choice(calls)
            args = [rng.choice(junk) for _ in range(count)]
            if name == "submit" and rng.random() < .7:
                args[1] = [{k: rng.choice(junk + ["modify", "create"]) for k in ("path", "op", "version", "text") if rng.random() < .9}]
            if name == "grant" and rng.random() < .7:
                args[1] = {k: rng.choice(junk + ["end"]) for k in ("read", "modify", "review", "exceptions") if rng.random() < .6}
            try:
                getattr(self.gate, name)(rng.choice([self.link, self.link, rng.choice(junk)]), *args)
            except ChangesError:
                pass
            except Exception as error:
                self.fail(f"{name}{args!r:.300}: {type(error).__name__}: {error}")
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")

    def test_stays_quick_and_small_after_a_thousand_changes(self):
        for n in range(1000):
            self.change("a.txt", f"{n}\n" * 400)
        start = time.perf_counter()
        self.gate.view(self.link)
        self.gate.review(self.link, "ben")
        took = time.perf_counter() - start
        size = sum(f.stat().st_size for f in self.data.rglob("*") if f.is_file())
        print(f"1000 changes: view and review {took * 1000:.0f} ms, {size / 1e6:.1f} MB kept", file=sys.stderr)
        self.assertLess(took, 1)
        self.assertLess(size, 40e6)


class Limits(Opened):
    """At the limit it works, one over is refused in words, and a refusal changes nothing."""

    def state(self):
        return {str(p.relative_to(self.shop)): p.read_bytes() for p in self.shop.rglob("*") if p.is_file()}

    def over(self, files):
        before = self.state()
        self.refused(self.gate.submit, self.link, "ben", files)
        self.assertEqual(self.state(), before)

    @staticmethod
    def new(path, text="x"):
        return dict(path=path, op="create", version="", text=text)

    def test_size_of_one_file(self):
        self.gate.submit(self.link, "ben", [self.new("big.txt", "a" * 512 * 1024)])
        self.assertEqual(len(self.gate.read(self.link, "ben", "big.txt")["text"]), 512 * 1024)
        self.over([self.new("b.txt", "a" * (512 * 1024 + 1))])
        self.over([self.new("c.txt", "\u20ac" * (512 * 1024 // 3 + 1))])  # counted in bytes, not letters
        (self.shop / "huge.txt").write_text("a" * (512 * 1024 + 1))
        self.refused(self.gate.read, self.link, "ben", "huge.txt")
        self.assertNotIn("huge.txt", [f["path"] for f in self.gate.files(self.link, "ben")])

    def test_number_and_size_of_a_change(self):
        self.gate.submit(self.link, "ben", [self.new(f"f{n}.txt") for n in range(20)])
        self.over([self.new(f"g{n}.txt") for n in range(21)])
        self.over([])
        self.gate.submit(self.link, "ben", [self.new(f"h{n}.txt", "a" * 512 * 1024) for n in range(4)])
        self.over([self.new(f"i{n}.txt", "a" * 512 * 1024) for n in range(4)] + [self.new("i5.txt")])
        self.over([self.new("same.txt"), self.new("same.txt")])

    def test_one_bad_file_stops_the_whole_change(self):
        self.over([self.new("good.txt"), self.new(".env")])
        self.over([self.new("good.txt"), dict(path="a.txt", op="modify", version="0" * 64, text="x")])
        self.over([self.new("new/deep/good.txt"), self.new("a.txt/under-a-file.txt")])
        self.assertFalse((self.shop / "new").exists(), "nor does a folder stay behind")

    def test_waiting_suggestions(self):
        self.gate.grant(self.link, "ben", dict(LATER, review="before"))
        ids = [self.gate.submit(self.link, "ben", [self.new(f"w{n}.txt")])["id"] for n in range(10)]
        self.over([self.new("w10.txt")])
        self.gate.decide(self.link, ids[0], [], "no")
        self.gate.submit(self.link, "ben", [self.new("w10.txt")])

    def test_unusual_texts_and_names(self):
        for text in ("", "no end", "\r\n\r\n", "\ufeffbom\n", "\u65e5\u672c\u8a9e \U0001f600\n", "a" * 100000, "\x0c\x1b[31m\n"):
            (self.shop / "t.txt").unlink(missing_ok=True)
            self.gate.submit(self.link, "ben", [self.new("t.txt", text)])
            self.assertEqual((self.shop / "t.txt").read_bytes(), text.encode(), repr(text[:20]))
            self.assertEqual(self.gate.read(self.link, "ben", "t.txt")["text"], text)
            self.gate.view(self.link), self.gate.review(self.link, "ben")
        for path in ("with space.txt", "\u00fcml\u00e4ut.txt", "\U0001f600.txt", "-rf", "a'b\"c.txt", "$(id).txt", "x" * 251 + ".txt"):
            self.gate.submit(self.link, "ben", [self.new(path)])
            self.assertIn(path, [f["path"] for f in self.gate.files(self.link, "ben")])
        (self.shop / "latin.txt").write_bytes(b"caf\xe9\n")
        (self.shop / "zero.bin").write_bytes(b"a\0b")
        self.refused(self.gate.read, self.link, "ben", "latin.txt")
        self.refused(self.gate.read, self.link, "ben", "zero.bin")

    def test_file_mode_and_read_only_folder(self):
        (self.shop / "run.sh").write_text("a\n")
        (self.shop / "run.sh").chmod(0o755)
        self.change("run.sh", "b\n")
        self.assertEqual((self.shop / "run.sh").stat().st_mode & 0o777, 0o755)
        if os.geteuid():
            (self.shop / "src").chmod(0o555)
            try:
                self.refused(self.change, "src/b.py", "x")
            finally:
                (self.shop / "src").chmod(0o755)
            self.assertEqual((self.shop / "src/b.py").read_text(), "x = 1\n")

    def test_a_folder_that_is_moved_or_replaced(self):
        self.shop.rename(self.base / "moved")
        self.refused(self.gate.read, self.link, "ben", "a.txt")
        self.shop.mkdir()
        (self.shop / "a.txt").write_text("another project\n")
        self.refused(self.gate.read, self.link, "ben", "a.txt")  # the old permission is not for the new folder

    def test_a_large_project(self):
        """Any size opens: one folder at a time. The old limit of 20,000 entries is gone."""
        for d in range(100):
            (self.shop / f"d{d}").mkdir()
            for n in range(250):
                (self.shop / f"d{d}/{n}.txt").touch()
        start = time.perf_counter()
        found = self.gate.files(self.link, "ben")
        took = time.perf_counter() - start
        print(f"top of 25,000 files listed in {took * 1000:.0f} ms", file=sys.stderr)
        self.assertEqual(len(found), 102)
        self.assertLess(took, 1)
        self.assertEqual(len(self.gate.files(self.link, "ben", "d99")), 250)
        self.assertEqual(self.gate.find(self.link, "ben", "d99/249.txt")["files"], [dict(path="d99/249.txt", repo_path="", repo_kind="main")])

    def test_open_files_and_memory_stay_level(self):
        import gc
        import resource
        fds = lambda: len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else 0
        def work(times):
            for n in range(times):
                self.change("a.txt", f"{n} {time.time()}\n")
                self.gate.files(self.link, "ben")
                try:
                    self.gate.read(self.link, "ben", "../x")
                except ChangesError:
                    pass
            gc.collect()
        work(100)
        files, memory = fds(), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        work(500)
        self.assertLessEqual(fds(), files)
        grown = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - memory) / 1024
        print(f"500 changes: peak memory +{grown:.1f} MB", file=sys.stderr)
        self.assertLess(grown, 20)


if __name__ == "__main__":
    unittest.main()
