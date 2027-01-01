"""One changed message does not write the whole chat anew, and the saved log stays exactly what is in memory."""
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server import store as module
from wingsdesk.server.store import MessageStore


class Edits(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "log.jsonl"
        self.store = MessageStore(str(self.path))

    def same(self):
        self.assertEqual(MessageStore(str(self.path))._messages, self.store._messages)

    def test_many_changes_in_any_order(self):
        rnd = random.Random(7)
        for i in range(120):
            self.store.add("maya", rnd.choice(["hi", "ż \u2028 line", '{"id": 3, "x"}', "a\nb"]), channel=rnd.choice(["one", "two"]))
        for i in range(150):
            ids = [m["id"] for m in self.store._messages]
            one = rnd.choice(ids)
            rnd.choice([lambda: self.store.react(one, rnd.choice("ab"), "👍"),
                        lambda: self.store.update_message(one, {"text": "new\n" + str(i)}),
                        lambda: self.store.update_metadata({one: {"n": i}, ids[0]: {"n": 0}}),
                        lambda: self.store.delete(rnd.sample(ids, min(2, len(ids)))) if i % 3 == 0 else None,
                        lambda: self.store.add("maya", "more")])()
            self.same()

    def test_only_the_changed_message_is_written_anew(self):
        for i in range(50):
            self.store.add("maya", str(i))
        real, seen = json.dumps, []
        with patch.object(module.json, "dumps", side_effect=lambda *a, **k: seen.append(1) or real(*a, **k)):
            self.store.react(20, "maya", "👍")
        self.assertLess(len(seen), 5)
        self.same()

    def test_a_log_of_another_form_is_written_as_a_whole(self):
        self.path.write_text('{"sender":"a","text":"old, without a number"}\n{"id":1,"sender":"a","text":"two"}\n\n{broken\n')
        self.store = MessageStore(str(self.path))
        self.store.react(1, "maya", "👍")
        self.store.update_message(0, {"type": "chat", "text": "changed"})
        self.same()
        self.assertEqual(self.store.get_by_id(0)["text"], "changed")

    def test_a_full_disk_changes_nothing(self):
        for i in range(5):
            self.store.add("maya", str(i))
        before = self.path.read_bytes()
        with patch.object(MessageStore, "_snapshot", side_effect=OSError(28, "full")):
            for change in (lambda: self.store.react(1, "a", "👍"), lambda: self.store.delete([2]), lambda: self.store.update_message(3, {"text": "x"})):
                with self.assertRaises(OSError):
                    change()
        self.assertEqual(self.path.read_bytes(), before)
        self.same()

    def test_the_file_is_what_writing_all_of_it_gives(self):
        """So an older version of the app reads it like its own."""
        for i in range(30):
            self.store.add("maya", f"ż {i}\u2028", channel="one")
        self.store.react(3, "a", "👍")
        self.store.delete([5, 29])
        self.store.update_metadata({7: {"x": 1}, 8: {}})
        self.assertEqual(self.path.read_bytes(), b"".join(
            (json.dumps(m, ensure_ascii=False) + "\n").encode() for m in self.store._messages))

    def test_a_cut_last_line_is_kept_aside_and_the_rest_edited(self):
        for i in range(5):
            self.store.add("maya", str(i))
        for tail in (b'{"id": 5, "sender": "may', b'{"id": 5, "sender": "maya", "text": "x"}', b"\0" * 300, b"\xff\xfe"):
            with open(self.path, "ab") as f:
                f.write(tail)
            self.store = MessageStore(str(self.path))
            have = [m["id"] for m in self.store._messages]
            self.store.react(1, "maya", random.choice(["👍", "🎉"]))
            self.same()
            self.assertEqual([m["id"] for m in MessageStore(str(self.path))._messages], have)

    def test_killed_at_every_step_loses_and_doubles_nothing(self):
        for i in range(40):
            self.store.add("maya", str(i))
        before = self.path.read_bytes()
        outcomes = set()
        for change in ('s.react(3, "b", "🎉")', "s.delete([4, 39])", 's.update_message(6, {"text": "new"})'):
            for step in range(1, 30):
                self.path.write_bytes(before)
                done = subprocess.run([sys.executable, "-B", "-c", KILLED, str(self.path), str(step), change],
                                      cwd=Path(__file__).resolve().parents[1], capture_output=True)
                self.assertIn(done.returncode, (0, 9), done.stderr[-500:])
                rows = MessageStore(str(self.path))._messages
                ids = [m["id"] for m in rows]
                self.assertEqual(len(ids), len(set(ids)))
                old = self.path.read_bytes() == before
                self.assertTrue(old or len(ids) == (38 if "delete" in change else 40), (change, step))
                outcomes.add((done.returncode, old))
                if done.returncode == 0:
                    break
            else:
                self.fail("never reached the end")
        self.assertEqual(outcomes, {(9, True), (9, False), (0, False)})
        self.assertNotIn(b"broken", self.path.read_bytes())


KILLED = """
import builtins, os, sys, tempfile
from wingsdesk.server.store import MessageStore
s = MessageStore(sys.argv[1])
left = int(sys.argv[2])
def guard(real):
    def step(*a, **k):
        global left
        left -= 1
        if left <= 0:
            os._exit(9)
        found = real(*a, **k)
        left -= 1
        if left <= 0:
            os._exit(9)
        return found
    return step
os.fsync, os.replace = guard(os.fsync), guard(os.replace)
tempfile.NamedTemporaryFile = guard(tempfile.NamedTemporaryFile)
eval(sys.argv[3])
"""


if __name__ == "__main__":
    unittest.main()
