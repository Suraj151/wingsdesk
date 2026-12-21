"""Search in all files of a workspace with the options of VS Code: match case, whole word, regex, files to include and exclude."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import find, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import Gate, globs
from tests.test_workspace_large import FULL, git, write


@unittest.skipUnless(os.name == "posix", "folders can be opened on Linux and macOS only")
class SearchOptions(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data, self.root = self.base / "data", self.base / "shop"
        self.root.mkdir()
        self.gate = Gate(self.data)
        row = workspaces.local({"server": {"data_dir": str(self.data)}}, "launch", "shop")[0]
        self.link = row["link_id"]
        workspaces.link(self.data, self.link, self.root)
        self.enterContext(patch("wingsdesk.server.workspace_status.WAIT", 30))
        git(self.root, "init", "-q")
        write(self.root / ".gitignore", "build/\n")
        write(self.root / "src/main.c", "int Value = 1;\nint value_two = 2;\nvalue\n")
        write(self.root / "src/deep/inner/util.c", "// value here\n")
        write(self.root / "src/deep/inner/util.h", "#define VALUE 3\n")
        write(self.root / "docs/notes.md", "the value of things\n")
        write(self.root / "build/out.c", "value\n")
        write(self.root / ".env", "PASSWORD=value\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "shop")
        self.gate.grant(self.link, "ben", dict(FULL), True)

    def lines(self, words, **options):
        got = self.gate.search(self.link, "ben", words, **options)
        return sorted((f["path"], l["line"], l["text"][l["at"]:l["at"] + l["size"]]) for f in got["files"] for l in f["lines"])

    def paths(self, words, **options):
        return sorted({p for p, _, _ in self.lines(words, **options)})

    def test_case_is_ignored_unless_asked(self):
        self.assertEqual(len(self.lines("value")), 6)
        self.assertEqual(self.lines("Value", case=True), [("src/main.c", 1, "Value")])
        self.assertEqual(self.lines("VALUE", case=True), [("src/deep/inner/util.h", 1, "VALUE")])

    def test_whole_word(self):
        got = self.lines("value", word=True)
        self.assertNotIn(("src/main.c", 2, "value"), got, "value_two is one word")
        self.assertIn(("src/main.c", 3, "value"), got)
        self.assertEqual(self.lines("valu", word=True), [])
        self.assertEqual(self.lines("value", word=True, case=True), [("docs/notes.md", 1, "value"), ("src/deep/inner/util.c", 1, "value"), ("src/main.c", 3, "value")])

    def test_regex(self):
        self.assertEqual(self.lines(r"int \w+ = [12]", regex=True), [("src/main.c", 1, "int Value = 1"), ("src/main.c", 2, "int value_two = 2")])
        self.assertEqual(self.lines(r"^value$", regex=True), [("src/main.c", 3, "value")], "^ and $ are one line")
        self.assertEqual(self.lines(r"v.lue", regex=True, case=True, word=True), [("docs/notes.md", 1, "value"), ("src/deep/inner/util.c", 1, "value"), ("src/main.c", 3, "value")])
        self.assertEqual(self.lines("v.lue"), [], "without .* a dot is a dot")
        self.assertEqual(self.lines("(a+)+b", regex=True), [], "re2: no catastrophic backtracking")

    def test_bad_regex_is_a_clear_message(self):
        for bad in ("(unclosed", "[a-", "a{2,1}", "(?<name"):
            with self.subTest(bad), self.assertRaisesRegex(ChangesError, "Invalid regex") as caught:
                self.gate.search(self.link, "ben", bad, regex=True)
            self.assertEqual(caught.exception.status, 422)
        self.assertEqual(self.lines("(unclosed"), [], "the same text without .* is plain text")

    def test_without_re2_regex_is_unavailable(self):
        with patch.object(find, "re2", None):
            with self.assertRaisesRegex(ChangesError, "Regex unavailable"):
                self.gate.search(self.link, "ben", "val.e", regex=True)
            got = self.gate.search(self.link, "ben", "value", word=True)
            self.assertFalse(got["regex"])
            self.assertEqual(len(got["files"]), 4)
        self.assertTrue(self.gate.search(self.link, "ben", "value")["regex"])

    def test_include_and_exclude(self):
        self.assertEqual(self.paths("value", include="src/**"), ["src/deep/inner/util.c", "src/deep/inner/util.h", "src/main.c"])
        self.assertEqual(self.paths("value", include="*.c"), ["src/deep/inner/util.c", "src/main.c"])
        self.assertEqual(self.paths("value", include="src/**/*.h, docs"), ["docs/notes.md", "src/deep/inner/util.h"])
        self.assertEqual(self.paths("value", include="src/*.c"), ["src/main.c"], "one * is one folder level")
        self.assertEqual(self.paths("value", include="**/inner/*.{c,h}"), ["src/deep/inner/util.c", "src/deep/inner/util.h"])
        self.assertEqual(self.paths("value", exclude="src/deep/**"), ["docs/notes.md", "src/main.c"])
        self.assertEqual(self.paths("value", include="src/**", exclude="*.h"), ["src/deep/inner/util.c", "src/main.c"])
        self.assertEqual(self.paths("value", include="src/**", exclude="src/**"), [], "exclude wins over include")
        self.assertEqual(self.paths("value", include=" , ", exclude=""), self.paths("value"), "empty patterns are no filter")
        self.assertEqual(self.paths("value", include="./docs/"), ["docs/notes.md"])

    def test_include_never_opens_hidden_or_ignored_files(self):
        for include in ("build/**", "*.c", ".env", "**"):
            with self.subTest(include):
                got = self.paths("value", include=include)
                self.assertNotIn("build/out.c", got)
                self.assertNotIn(".env", got)
        self.assertEqual(self.paths("PASSWORD", include=".env"), [])

    def test_rights_are_unchanged(self):
        self.gate.grant(self.link, "ben", dict(read=False, create=False, modify=False, delete=False, review="before"))
        with self.assertRaises(ChangesError) as caught:
            self.gate.search(self.link, "ben", "value", case=True, word=True, include="src/**")
        self.assertEqual(caught.exception.status, 403)

    def test_caps_still_hold(self):
        for n in range(30):
            write(self.root / f"many/f{n}.txt", "value\n" * 40)
        with patch.object(Gate, "HITS", 100):
            got = self.gate.search(self.link, "ben", "value", include="many/**")
        self.assertTrue(got["cut"])
        self.assertLessEqual(sum(len(f["lines"]) for f in got["files"]), 100 + 50)

    def test_bad_options(self):
        with self.assertRaises(ChangesError):
            self.gate.search(self.link, "ben", "value", include="x" * 1001)
        with self.assertRaises(ChangesError):
            self.gate.search(self.link, "ben", "value", exclude=",".join(["a"] * 51))
        with self.assertRaises(ChangesError):
            self.gate.search(self.link, "ben", "value", include=["src"])

    def test_glob_translation(self):
        cases = [("src/**", "src/a/b.c", True), ("src/**", "srcx/a", False), ("*.c", "a/b/c.c", True), ("a/**/b", "a/b", True),
                 ("a/**/b", "a/x/y/b", True), ("a/**/b", "a/x/bb", False), ("[a-c]x.txt", "bx.txt", True), ("[!a-c]x.txt", "bx.txt", False),
                 ("f?o.js", "fao.js", True), ("f?o.js", "f/o.js", False), ("src", "src/main.c", True), ("a.c", "xa.c", False),
                 ("**", "any/where.txt", True), ("(x).c", "(x).c", True)]
        for pattern, path, want in cases:
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(globs(pattern)(path), want)
        self.assertIsNone(globs(""))


if __name__ == "__main__":
    unittest.main()
