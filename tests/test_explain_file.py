"""Whole-file explanations and edits against real temporary files."""
import unittest

from tests import test_changes
from wingsdesk.server import changes, explain, reviews
from wingsdesk.server.workspace_files import MAX


class ExplainFile(unittest.TestCase):
    def setUp(self):
        self.f = test_changes.ChangesTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.config = self.f.config
        self.config["server"] = {"data_dir": str(self.f.repo / "data")}
        self.file = self.f.root / "cart total.py"
        self.raw = b"# Cart\r\ndef total(items):\r\n    return sum(items)\r\n"
        self.file.write_bytes(self.raw)
        self.f.git("add", "project")
        self.f.git("commit", "-qm", "fixture")

    def create(self, path=None, steps=None):
        path = path or self.file.name
        steps = steps if steps is not None else [
            dict(title="Input", path=path, start=2, end=2, note="List of prices"),
            dict(title="Sum", path=path, start=3, end=3, note="Add all prices")]
        return explain.create(self.config, self.f.instances, "a", "general", "Cart", "Total", steps, [])

    def read(self, key):
        return explain.get(self.config, key, self.file.name)

    def test_unchanged(self):
        key = self.create()
        overview = reviews.get(self.config, self.f.instances, key)
        self.assertEqual(overview["kind"], "file")
        result = self.read(key)
        self.assertEqual([e["new"] for e in result["edits"]], [2, 3])
        self.assertEqual([s["state"] for s in result["steps"]], ["matched", "matched"])
        self.assertEqual(result["diff"].splitlines()[1:], [" " + s for s in self.raw.decode().splitlines()])
        self.assertEqual(self.f.git("status", "--porcelain", "--", "project"), b"")

    def test_external_edit(self):
        key = self.create()
        seen = self.read(key)["version"]
        self.file.write_bytes(b"someone else's edit\n")
        with self.assertRaises(changes.ChangesError) as caught:
            explain.save(self.config, key, self.file.name, seen, "my draft")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.file.read_bytes(), b"someone else's edit\n")
        self.assertTrue(self.read(key)["outdated"])
        self.assertFalse(self.read(key)["edits"])

    def test_windows_edits_move_and_retire_notes(self):
        key = self.create()
        draft = "# Added\n" + self.raw.decode().replace("\r\n", "\n")
        saved = explain.save(self.config, key, self.file.name, self.read(key)["version"], draft)
        self.assertEqual(self.file.read_bytes(), b"# Added\r\n" + self.raw)
        self.assertEqual([s["start"] for s in self.read(key)["steps"]], [3, 4])
        explain.save(self.config, key, self.file.name, saved["version"], draft.replace("sum(items)", "0"))
        self.assertEqual([s["state"] for s in self.read(key)["steps"]], ["matched", "outdated"])
        self.assertEqual(self.f.git("diff", "--cached"), b"")

    def test_refused_files(self):
        (self.f.root / ".gitignore").write_text("generated.py\n")
        for name, raw in [("large.py", b"x" * (MAX + 1)), ("bad.txt", b"\xff"),
                          ("binary.dat", b"a\0b"), ("signing.key", self.raw),
                          ("generated.py", self.raw), ("example.txt", b"-----BEGIN PRIVATE KEY-----\n")]:
            with self.subTest(name=name):
                (self.f.root / name).write_bytes(raw)
                with self.assertRaises(changes.ChangesError) as caught:
                    self.create(name)
                self.assertEqual(caught.exception.status, 403)
        self.assertFalse(reviews.cards(self.config, "general"))

    def test_file_limit_in_bytes(self):
        self.file.write_bytes(b"a\nb\nc\n" + b"x" * (MAX - 6))
        key = self.create()
        with self.assertRaises(changes.ChangesError) as caught:
            explain.save(self.config, key, self.file.name, self.read(key)["version"], "é" * (MAX // 2 + 1))
        self.assertEqual(caught.exception.status, 413)
        self.assertEqual(self.file.stat().st_size, MAX)

    def test_step_and_file_limits(self):
        steps = []
        for i in range(11):
            path = f"part{i}.py"
            (self.f.root / path).write_bytes(self.raw)
            steps.append(dict(title="Example", path=path, start=1, end=2, note="First two lines"))
        self.assertEqual(len(explain.get(self.config, self.create(steps=steps[:10] * 5))["steps"]), 50)
        for invalid in ([], steps, steps[:1] * 51, [dict(steps[0], end=4)]):
            with self.assertRaises(changes.ChangesError) as caught:
                self.create(steps=invalid)
            self.assertEqual(caught.exception.status, 400)
