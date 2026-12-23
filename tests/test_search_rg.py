"""search_rg: content search with ripgrep in a child process gives exactly the answer of the Python search alone.

Each search runs twice on the same folder: with rg, and with rg turned off (the fallback). The answers must be equal, files,
lines, columns, cut and all, for the owner and for members who see different files (files opened for them by name, the
500-line cap reached in files only one of them may read). The fixture has what the Python search leaves out: ignored files,
key-like names, a private key inside, too large, empty, binary and non-UTF-8 files, links, a second hard link, and the
letters whose case folding differs between Python and rg (İ ı ſ K)."""
import os
import random
import time
import unittest
from unittest.mock import patch

from wingsdesk.server import find, search_rg
from wingsdesk.server.changes import ChangesError
from tests.test_own_workspace_access import RIGHTS, Folder

RG = search_rg.program()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode()
    path.write_bytes(data)


class Narrow(unittest.TestCase):
    """rg's answer is never smaller than Python's: random words against random texts."""

    @unittest.skipUnless(RG, "ripgrep not found")
    def test_rg_never_misses_a_file_python_finds(self):
        import tempfile
        from pathlib import Path
        rnd = random.Random(4)
        pool = "aAbBiIkKsSzZ eE.-*(){}[]^$|?+\\#&~/\t" + "\u0130\u0131\u017f\u212a\u00e9\u00df\u00c9\U0001f600" + "\r\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = []
            for n in range(300):
                text = "".join(rnd.choice(pool) for _ in range(rnd.randint(0, 40)))
                if rnd.random() < .1:
                    text = "\ufeff" + text
                write(root / f"f{n}.txt", text)
                names.append(f"f{n}.txt")
            checked = 0
            for _ in range(250):
                term = "".join(rnd.choice(pool[:-2]) for _ in range(rnd.randint(1, 3)))
                for case in (False, True):
                    for word in (False, True):
                        locate = find.matcher(dict(text=term, case=case, word=word, regex=False))
                        said = search_rg.maybe(root, names, locate, time.monotonic() + 60)
                        if said is None:
                            continue
                        checked += 1
                        for name in names:
                            if locate((root / name).read_bytes().decode()):
                                self.assertIn(name, said, (term, case, word))
            self.assertGreater(checked, 500)

    def test_unsure_cases_read_everything(self):
        regex = find.matcher(dict(text="a.b", case=False, word=False, regex=True)) if find.re2 else None
        for locate in (regex, find.matcher(dict(text="é", case=False, word=False, regex=False)),
                       find.matcher(dict(text="a\tb", case=True, word=False, regex=False)), lambda text: None):
            if locate:
                self.assertIsNone(search_rg.maybe("/", ["x"], locate, time.monotonic() + 60))

    def test_off_and_missing(self):
        search_rg.reset()
        self.addCleanup(search_rg.reset)
        with patch.dict(os.environ, WINGSDESK_RG="off"):
            self.assertIsNone(search_rg.program())
        search_rg.reset()
        with patch.dict(os.environ, WINGSDESK_RG="/nowhere/rg", PATH="/nowhere"), patch.object(search_rg, "PLACES", ()):
            self.assertIsNone(search_rg.program())


@unittest.skipUnless(RG, "ripgrep not found")
class Parity(Folder):
    def setUp(self):
        super().setUp()
        s = self.shop
        write(s / ".gitignore", "ignored/\n*.log\n")
        write(s / "ignored/x.txt", "needle ignored\n")
        write(s / "a.log", "needle log\n")
        write(s / ".env", "needle env\n")
        write(s / "id_rsa.txt", "needle key name\n")
        write(s / "keyfile.pem", "needle pem\n")
        write(s / "private.txt", "needle\n-----BEGIN RSA PRIVATE KEY-----\nabc\n")
        write(s / "big.txt", "needle\n" + "x" * (512 * 1024))
        write(s / "empty.txt", "")
        write(s / "nul.txt", b"needle\0binary\n")
        write(s / "latin.txt", b"needle caf\xe9\n")
        write(s / "crlf.txt", "first\r\nneedle crlf\r\nNEEDLE again\r\n")
        write(s / "bom.txt", "\ufeffneedle bom\n")
        write(s / "fold.txt", "\u0130nside and \u0131nside, \u212aiss, \u017fize, KISS, Size\n")
        write(s / "-dash.txt", "needle dash -dash\n")
        write(s / "sp ace.txt", "needle space a.b x(y\n")
        write(s / "\u00fcn\u00ef.txt", "needle unicode name needles\n")
        write(s / "deep/er/x.txt", "needleneedle needle_x needle.\n")
        write(s / "long.txt", "pad " * 100 + "needle " + "tail " * 100 + "\n")
        write(s / "many.txt", "".join(f"needle {n}\n" for n in range(80)))
        os.symlink("bom.txt", s / "link.txt")
        write(s / "hardsrc.txt", "needle hard\n")
        os.link(s / "hardsrc.txt", s / "hard.txt")  # two names: neither is read
        self.opened = [".env"]
        for i in range(12):  # 12 x 50 lines: the cap is reached in files only ben may read
            write(s / f".hidden/h{i:02}.txt", "".join(f"needle hidden {i} {n}\n" for n in range(55)))
            self.opened.append(f".hidden/h{i:02}.txt")
        for i in range(40):
            write(s / f"src/m{i:02}.txt", f"other\nneedle in m{i}\n" if i % 3 else "nothing here\n")
        self.gate.grant(self.a, "ben", dict(RIGHTS, exceptions=self.opened))
        self.gate.grant(self.a, "carol", dict(RIGHTS, exceptions=[]))
        self.used = 0
        real = search_rg.maybe

        def counted(*args):
            said = real(*args)
            self.used += said is not None
            return said
        patch.object(search_rg, "maybe", counted).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(search_rg.reset)

    def both(self, who, words, **options):
        answers = []
        for rg in (RG, None):
            with patch.object(search_rg, "_found", [rg]):
                self.gate.changed_folder(self.shop)  # never a shared run of the other way
                answers.append(self.gate.search(self.a, who, words, **options))
        return answers

    def test_every_answer_equals_the_python_one(self):
        queries = [("needle", {}), ("NEEDLE", {}), ("NEEDLE", dict(case=True)), ("needle", dict(word=True)),
                   ("needle", dict(case=True, word=True)), ("inside", {}), ("kiss", {}), ("size", {}),
                   ("SIZE", dict(case=True)), ("a.b", {}), ("x(y", {}), ("needle 1", {}), ("-dash", {}),
                   ("needles", {}), ("café", {}), ("needle", dict(include="src/**")), ("needle", dict(exclude="src/**, *.txt")),
                   ("needle", dict(include="deep/**, many.txt", exclude="deep/er/zz.txt")), ("nothing here", {}), ("zz", {})]
        if find.re2:
            queries.append(("need.e", dict(regex=True)))
        compared = 0
        for who in (None, "ben", "carol"):
            for words, options in queries:
                with self.subTest(who=who, words=words, **options):
                    with_rg, alone = self.both(who, words, **options)
                    self.assertEqual(with_rg, alone)
                    compared += 1
        self.assertGreater(self.used, 50)  # rg did answer
        self.assertEqual(compared, 3 * len(queries))

    def test_the_cap_and_cut_per_member(self):
        (ben, ben_alone), (carol, carol_alone) = self.both("ben", "needle"), self.both("carol", "needle")
        self.assertEqual(ben, ben_alone)
        self.assertEqual(carol, carol_alone)
        self.assertTrue(ben["cut"])
        self.assertGreaterEqual(sum(len(f["lines"]) for f in ben["files"]), 500)
        self.assertTrue(any(f["path"].startswith(".hidden/") for f in ben["files"]))
        self.assertFalse(any(f["path"].startswith(".hidden/") or f["path"] == ".env" for f in carol["files"]))
        paths = {f["path"] for f in carol["files"]}
        for left_out in ("ignored/x.txt", "a.log", "id_rsa.txt", "keyfile.pem", "private.txt", "big.txt", "nul.txt",
                         "latin.txt", "link.txt", "hard.txt", "hardsrc.txt"):
            self.assertNotIn(left_out, paths)
        for found in ("crlf.txt", "bom.txt", "-dash.txt", "sp ace.txt", "deep/er/x.txt", "src/m01.txt"):
            self.assertIn(found, paths)

    def test_the_cut_flag_after_the_cap_with_no_more_matches(self):
        """Python says cut as soon as any file comes after the cap, matching or not: rg leaving those out must not change it."""
        for i in range(12):
            (self.shop / f".hidden/h{i:02}.txt").unlink()
        for i in range(11):
            write(self.shop / f"aa{i:02}.txt", "".join(f"cap {n}\n" for n in range(50)))
        with_rg, alone = self.both("carol", "cap")
        self.assertEqual(with_rg, alone)
        self.assertTrue(alone["cut"])

    def test_a_file_rg_cannot_read_falls_back_for_its_batch(self):
        (self.shop / "src/m01.txt").chmod(0)
        self.addCleanup((self.shop / "src/m01.txt").chmod, 0o644)
        with_rg, alone = self.both("carol", "needle")
        self.assertEqual(with_rg, alone)

    def nested_repository_git_cannot_check(self, files):
        """The workspace is a repository with a cloned one inside ("inner") where `git check-ignore` fails (a timeout, a
        broken repository): Tree.allowed denies its names, or refuses (403) when a batch holds nothing else."""
        import subprocess
        from wingsdesk.server import workspace_files
        subprocess.run(["git", "init", "-q", str(self.shop)], check=True)
        subprocess.run(["git", "init", "-q", str(self.shop / "inner")], check=True)
        for name, text in files.items():
            write(self.shop / "inner" / name, text)
        real = workspace_files._check_ignore
        patch.object(workspace_files, "_check_ignore",
                     lambda root, paths, *git: None if str(root).endswith("/inner") else real(root, paths, *git)).start()

    def outcomes(self, who, words):
        answers = []
        for rg in (RG, None):
            with patch.object(search_rg, "_found", [rg]):
                self.gate.changed_folder(self.shop)
                try:
                    answers.append(self.gate.search(self.a, who, words))
                except ChangesError as err:
                    answers.append((err.status, str(err)))
        return answers

    def test_a_nested_repository_git_cannot_check_mixed_batch(self):
        """Only the inner file has the words: rg's batch then holds nothing else, which alone would refuse; Python's batch
        had other names in it and only left the inner file out. The answer must be Python's."""
        self.nested_repository_git_cannot_check({"a.txt": "inside only\n"})
        for words in ("inside only", "needle"):
            with self.subTest(words=words):
                with_rg, alone = self.outcomes("carol", words)
                self.assertEqual(with_rg, alone)
                self.assertIsInstance(alone, dict)
                self.assertNotIn("inner/a.txt", {f["path"] for f in alone["files"]})

    def test_a_nested_repository_git_cannot_check_whole_batch(self):
        """A batch with inner names only refuses the search, with rg as without, when the words are in that batch."""
        self.nested_repository_git_cannot_check({f"f{i:03}.txt": ("wordx\n" if i == 250 else "x\n") for i in range(450)})
        with_rg, alone = self.outcomes("carol", "wordx")
        self.assertEqual(alone, (403, "Git could not check this name, so it is not shared."))
        self.assertEqual(with_rg, alone)

    def test_known_difference_no_words_in_a_refusing_batch(self):
        """Documented difference: when no file of such a batch has the words, rg leaves Git nothing to check there, so the
        search answers (without any inner file) where Python alone refused it. No file is shown that Python would hide."""
        self.nested_repository_git_cannot_check({f"f{i:03}.txt": "x\n" for i in range(450)})
        with_rg, alone = self.outcomes("carol", "needle")
        self.assertEqual(alone, (403, "Git could not check this name, so it is not shared."))
        self.assertIsInstance(with_rg, dict)
        self.assertFalse(any(f["path"].startswith("inner/") for f in with_rg["files"]))
        self.assertTrue(with_rg["files"])

    def test_the_time_limit_still_cuts(self):
        with patch.object(self.gate, "SEARCH", 0):
            for answer in self.both("carol", "needle"):
                self.assertTrue(answer["cut"])
                self.assertEqual(answer["files"], [])


if __name__ == "__main__":
    unittest.main()
