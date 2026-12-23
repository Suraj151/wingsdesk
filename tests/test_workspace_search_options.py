"""Search in all files of a workspace with the options of VS Code: match case, whole word, regex, files to include and exclude."""
import os
from pathlib import Path
import tempfile
import time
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

    def test_unicode_and_offsets_as_the_page_counts(self):
        write(self.root / "src/u.txt", "\U0001F600 naïve value\n")
        got = self.gate.search(self.link, "ben", r"\w+ve", regex=True)
        line = next(f for f in got["files"] if f["path"] == "src/u.txt")["lines"][0]
        units = line["text"].encode("utf-16-le")
        self.assertEqual(units[2 * line["at"]:2 * (line["at"] + line["size"])].decode("utf-16-le"), "naïve", "UTF-16, as JavaScript slices")

    def test_every_match_of_a_line_is_marked(self):
        write(self.root / "src/many.txt", "value, value and \U0001F600 value\n")
        got = self.gate.search(self.link, "ben", "value")
        line = next(f for f in got["files"] if f["path"] == "src/many.txt")["lines"][0]
        units = line["text"].encode("utf-16-le")
        self.assertEqual([units[2 * a:2 * b].decode("utf-16-le") for a, b in line["ranges"]], ["value"] * 3, "three marks, UTF-16 after the emoji")
        self.assertEqual((line["at"], line["size"]), (0, 5), "at/size stay the first match for older readers")
        got = self.gate.search(self.link, "ben", "value", word=True, regex=True)
        line = next(f for f in got["files"] if f["path"] == "src/many.txt")["lines"][0]
        self.assertEqual(len(line["ranges"]), 3, "whole word: the comma between two matches belongs to both edges")

    def test_across_lines_as_vs_code(self):
        write(self.root / "src/two.txt", "first value\nsecond line\nthird\n")
        lines = lambda words, **o: [(f["path"], l["line"], l["text"][l["at"]:l["at"] + l["size"]])
                                    for f in self.gate.search(self.link, "ben", words, regex=True, **o)["files"] for l in f["lines"]]
        self.assertEqual(lines(r"value\nsecond"), [("src/two.txt", 1, "value")], "shown on its first line, marked to the line end")
        self.assertEqual(lines(r"line\n^third$"), [("src/two.txt", 2, "line")], "^ and $ at each line, as ripgrep's multiline mode")
        self.assertEqual(lines(r"\nthird"), [("src/two.txt", 3, "third")], "a match that starts with a line break is marked from the next line")
        self.assertEqual(lines(r"line\Wthird"), [("src/two.txt", 2, "line")], "\\W starts the multiline search too, as in VS Code")
        self.assertEqual(lines(r"value\s+second"), [], "\\s alone keeps the search line by line, as in VS Code")
        self.assertEqual(lines(r"value.second"), [], ". never takes a line break")
        self.assertEqual(lines(r"value\\n"), [], "an escaped backslash before n is no line break")
        self.assertEqual(lines(r"VALUE\nsecond", case=True), [])


@unittest.skipUnless(find.re2 is not None, "google-re2 missing")
class RegexLikeRipgrep(unittest.TestCase):
    """The regex of the content search reads like ripgrep's (Rust regex), which VS Code uses: checked case by case."""
    LINES = ["foo bar", "café naïve 123 \u0663", "non\u00a0breaking\tTab", "x.y (a) [b]", "aaa bab", "colour colouur", "lazy <a><b>"]

    def first(self, pattern, case=False, word=False):
        locate = find.matcher(dict(text=pattern, case=case, word=word, regex=True))
        return [(n, line[s[0]:s[1]]) for n, line in enumerate(self.LINES, 1) for s in [locate(line)] if s]

    def test_unicode_classes(self):
        self.assertEqual(self.first(r"\w+ve"), [(2, "naïve")], "\\w takes ï, as in Rust")
        self.assertEqual(self.first(r"non\sbreaking"), [(3, "non\u00a0breaking")], "\\s takes the no-break space")
        self.assertEqual(self.first(r"\d \d"), [(2, "3 \u0663")], "\\d takes the Arabic-Indic three")
        self.assertEqual(self.first(r"caf\W"), [], "é is a word letter")
        self.assertEqual(self.first(r"\S+", case=True)[2], (3, "non"))
        self.assertEqual(self.first(r"[\w.]+ \("), [(4, "x.y (")], "\\w inside [...]")
        self.assertEqual(self.first(r"\Q\w\E"), [], "\\Q...\\E stays literal")

    def test_unicode_word_edges(self):
        self.assertEqual(self.first(r"\bna"), [(2, "na")])
        self.assertEqual(self.first(r"\bé"), [], "é after f is inside a word")
        self.assertEqual(self.first(r"é\b"), [(2, "é")], "café ends a word")
        self.assertEqual(self.first(r"\Bï"), [(2, "ï")])
        self.assertEqual(self.first(r"\b\d\b"), [(2, "\u0663")], "the Arabic-Indic three is a word alone")
        self.assertEqual(self.first(r"\bcolou+r\b"), [(6, "colour")])
        self.assertEqual(self.first(r"(?:x|\b)na"), [(2, "na")], "an edge inside an alternative")
        locate = find.matcher(dict(text=r"\bfoo\b", regex=True))
        self.assertEqual(locate.every("foo xfoo föo foo_ foo éfoo"), [(0, 3), (18, 21)])
        # A failed \b tries the other ways the pattern can match at the same place, as ripgrep (Python's re from there on)
        self.assertEqual(self.first(r"col(?:o\b|ou)"), [(6, "colou")])
        self.assertEqual(find.matcher(dict(text=r"col(?:o\b|ou)", regex=True)).every("colo colour colo"), [(0, 4), (5, 10), (12, 16)])
        self.assertEqual(find.matcher(dict(text=r"(?:a\b|ab)c", regex=True)).every("abc a c"), [(0, 3)])
        self.assertEqual(find.matcher(dict(text=r"(?:é\b|éc)", regex=True, word=True)).every("éc é éca"), [(0, 2), (3, 4)])
        self.assertEqual(find.matcher(dict(text=r"(?:X\b|xy)\p{Lu}", regex=True)).every("xyZ"), [(0, 3)], "case and \\p{Lu} in Python's form")
        self.assertEqual(find.matcher(dict(text=r"(?:a\B|ab)", regex=True, case=True)).every("ab a"), [(0, 1)], "the first way that holds wins, as in rg")
        self.assertEqual(find.matcher(dict(text=r"(?:o\b|ou)+", regex=True)).every("foo bar foo colour"), [(2, 3), (10, 11), (15, 17)],
                         "a \\b in a repeated group is checked in every round")
        self.assertEqual(find.matcher(dict(text=r"\p{Greek}|(?:o\b|ou)", regex=True)).every("foo colour"), [(2, 3), (7, 9)],
                         "no Python form (a script): re2 tries again without the failed way")
        started = time.monotonic()
        self.assertEqual(find.matcher(dict(text=r"(?:\w+\s?)+\b!", regex=True)).every("a" * 40 + "?"), [])
        self.assertLess(time.monotonic() - started, 1, "a repeat inside a repeat never goes to a backtracking search")
        self.assertIsNone(find.python_pattern(r"\p{Greek}\b"), "a script has no exact Python form: re2 alone")
        self.assertIsNone(find.python_pattern(r"a(?i)b\b"))
        self.assertEqual(find.python_pattern(r"\Qa.b\E\x{41}[[:digit:]]\z"), r"a\.bA[0-9]\Z".replace("A", "\\U00000041"))
        with self.assertRaisesRegex(find.Invalid, "Invalid regex"):  # ripgrep refuses [\b] too
            find.matcher(dict(text=r"[\b]", regex=True))

    def test_every_match(self):
        self.assertEqual(find.matcher(dict(text="a", word=True, regex=True)).every("a a,a"), [(0, 1), (2, 3), (4, 5)], "a one-letter word first in the line ends")
        self.assertEqual(find.matcher(dict(text=r"\b\w", word=True, regex=True)).every("a b"), [(0, 1), (2, 3)])
        self.assertEqual(find.matcher(dict(text="a*", regex=True)).every("bab aa"), [(1, 2), (4, 6)])
        self.assertEqual(find.matcher(dict(text="foo", word=True)).every("foo foo,foo xfoo"), [(0, 3), (4, 7), (8, 11)])
        self.assertEqual(find.matcher(dict(text="foo", word=True, regex=True)).every("foo foo,foo xfoo"), [(0, 3), (4, 7), (8, 11)])
        self.assertEqual(find.matcher(dict(text="x")).every("x\U0001F600x"), [(0, 1), (2, 3)])

    def test_empty_matches_are_skipped_not_the_line(self):
        self.assertEqual(self.first("a*"), [(1, "a"), (2, "a"), (3, "a"), (4, "a"), (5, "aaa"), (7, "a")])
        self.assertEqual(self.first("a*", word=True), [(4, "a"), (5, "aaa"), (7, "a")])

    def test_standard_syntax(self):
        self.assertEqual(self.first(r"^foo|Tab$"), [(1, "foo"), (3, "Tab")])
        self.assertEqual(self.first(r"colou{2,3}r"), [(6, "colouur")])
        self.assertEqual(self.first(r"<.+?>"), [(7, "<a>")])
        self.assertEqual(self.first(r"<.+>"), [(7, "<a><b>")])
        self.assertEqual(self.first(r"x\.y \(a\) \[b\]"), [(4, "x.y (a) [b]")])
        self.assertEqual(self.first("CAFÉ"), [(2, "café")])
        self.assertEqual(self.first("CAFÉ", case=True), [])
        for bad in ("(", "[a", "a{2,1}"):
            with self.assertRaisesRegex(find.Invalid, "Invalid regex"):
                find.matcher(dict(text=bad, regex=True))
            with self.assertRaisesRegex(find.Invalid, "Invalid regex"):
                find.matcher(dict(text=bad, regex=True, word=True))

