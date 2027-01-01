"""A damaged queue file or cursor: the good messages still arrive, what can't be read is kept, nothing stops the queue."""
from pathlib import Path
import tempfile
import unittest

from wingsdesk.agents import trigger_queue

GOOD = b'{"channel":"two","text":"good"}\n'


class DamagedQueue(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.folder / "bot_queue.jsonl"

    def put(self, files):
        for old in self.folder.iterdir():
            old.unlink()
        for suffix, data in files.items():
            Path(str(self.queue) + suffix).write_bytes(data)

    def read(self, deliver=True):
        got = []
        with trigger_queue.pickup(self.queue) as snapshot:
            batches = snapshot.batches(trigger_queue.still_in, lambda item: item.get("channel", "general")) if snapshot else ()
            for end, entries in batches:
                got += [e.get("text") for e in entries]
                if not deliver:
                    break  # as when the rules can't be fetched: the same lines are read again a second later
                snapshot.skip(end)
        return got

    def kept(self, mark):
        return [p for p in self.folder.iterdir() if mark in p.name]

    def test_a_damaged_line_is_kept_aside_and_the_others_arrive(self):
        for bad in (b'{"channel":5}', b'{"channel":["x"]}', b'{"job_id":[1]}', b'{"queued_at":"x"}', b'{"pending_ids":5}',
                    b'{"deadline_events":5}', b'{"pending_ids":[[1]]}', b'{"pending_id":{"a":1}}', b'{"deadline_events":{"1":5}}', b"[" * 200000, b"\xff{", b'{"channel":"gen', b"\0" * 4096):
            with self.subTest(bad=bad[:30]):
                self.put({"": bad + b"\n" + GOOD, ".left": b'{"general": 1}'})
                self.assertEqual(self.read(), ["good"])
                self.assertEqual(len(self.kept(".damaged-")), 1)

    def test_a_line_read_again_is_kept_once(self):
        self.put({"": b"junk\n" + GOOD})
        for _ in range(20):
            self.assertEqual(self.read(deliver=False), ["good"])
        self.assertEqual(len(self.kept(".damaged-")), 1)

    def test_a_damaged_cursor_keeps_everything_aside(self):
        rows = b'{"text":"a"}\n{"text":"b"}\n'
        for cursor in (b'{"done":"x"}', b'{"done":999}', b'{"done":-5}', b'{"done":1,"attempt":"a"}', b"[1]", b'{"done": 1, "att'):
            with self.subTest(cursor=cursor):
                self.put({".pending": rows, ".cursor": cursor})
                self.assertEqual(self.read(), [])
                self.assertEqual([p.read_bytes() for p in self.kept(".uncertain-")], [rows])


if __name__ == "__main__":
    unittest.main()
