"""A number is given once. Cards, # tags, replies and answers lead to it: after a deletion and a restart it must not mean something else."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.skills import SkillStore
from wingsdesk.server.store import MessageStore

ASK = iter(range(10 ** 6))


def expect(store):
    message = dict(id=next(ASK), text="make it blue", sender="Maya", channel="one")
    return store.add(message, [dict(words="make it blue", when="the button is made", kind="do")], "claude")[0]["id"]


# {what: (open it, add one -> its number, delete some, the numbers there are)}
STORES = {
    "messages": (MessageStore, lambda s: s.add("Maya", "x", channel="one")["id"], lambda s, ids: s.delete(ids), lambda s: [m["id"] for m in s.get_recent(99)]),
    "jobs": (JobStore, lambda s: s.create("x", "job", "one", "Maya")["id"], lambda s, ids: [s.delete(i) for i in ids], lambda s: [j["id"] for j in s.list_all()]),
    "rules": (RuleStore, lambda s: s.propose("x", "Maya")["id"], lambda s, ids: [s.delete(i) for i in ids], lambda s: [r["id"] for r in s.list_all()]),
    "skills": (SkillStore, lambda s: s.create(f"s-{next(ASK)}", "d", "b", "Maya")["id"], lambda s, ids: [s.delete(i) for i in ids], lambda s: [r["id"] for r in s.list_all()]),
    "expectations": (ExpectationStore, expect, lambda s, ids: [s.delete(i) for i in ids], lambda s: [r["id"] for r in s._rows]),
}
# {what is deleted of five: places in the list}
GONE = {"the last": [4], "the last two": [3, 4], "the last two, newest first": [4, 3], "all": [0, 1, 2, 3, 4], "the first": [0], "one in the middle": [2], "nothing": []}


class Once(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def each(self, check):
        for what, (make, add, delete, there) in STORES.items():
            for gone, places in GONE.items():
                path = self.dir / f"{what}-{gone.replace(' ', '-')}" / ("log.jsonl" if what == "messages" else "rows.json")
                with self.subTest(what, deleted=gone):
                    check(path, lambda: make(str(path)), add, delete, there, places)

    def test_deleted_and_started_again(self):
        def check(path, make, add, delete, there, places):
            store = make()
            given = [add(store) for _ in range(5)]
            for _ in range(3):  # again and again: the remembered number must follow
                delete(store, [given[p] for p in places] if len(given) == 5 else given[-1:])
                store = make()
                new = add(store)
                self.assertNotIn(new, given)
                self.assertGreater(new, max(given))
                given.append(new)
                self.assertIn(new, there(make()))
        self.each(check)

    def test_the_remembered_number_is_missing_or_damaged(self):
        """An older version, or a damaged file: the app starts, and no number is there twice."""
        def check(path, make, add, delete, there, places):
            store = make()
            given = [add(store) for _ in range(5)]
            delete(store, [given[p] for p in places])
            for text in (None, "", "{", "[]", '{"next": "9"}', '{"next": -5}', '{"next": true}', "null"):
                file = path.with_name(path.stem + "-numbers.json")
                file.unlink(missing_ok=True)
                if text is not None:
                    file.write_text(text)
                store = make()
                add(store)
                self.assertEqual(len(set(there(store))), len(there(store)))
        self.each(check)

    def test_nothing_is_written_down_without_need(self):
        def check(path, make, add, delete, there, places):
            store = make()
            given = [add(store) for _ in range(5)]
            delete(store, [given[p] for p in places])
            self.assertEqual(path.with_name(path.stem + "-numbers.json").exists(), 4 in places)
        self.each(check)

    def test_a_deletion_that_could_not_be_saved(self):
        def check(path, make, add, delete, there, places):
            if 4 not in places:
                return
            store = make()
            given = [add(store) for _ in range(5)]
            with mock.patch("wingsdesk.server.work_store.write_json", side_effect=OSError(28, "full")), self.assertRaises(OSError):
                delete(store, given[-1:])
            self.assertEqual(there(store), given, "the deletion was refused, so it is still there")
            self.assertNotIn(add(store), given)
        self.each(check)

    def test_a_cleared_or_deleted_channel(self):
        for way in ("clear", "delete_channel"):
            with self.subTest(way):
                path = self.dir / way / "log.jsonl"
                store = MessageStore(str(path))
                store.add("Maya", "stays", channel="general")
                last = [store.add("Maya", "x", channel="one")["id"] for _ in range(4)][-1]
                getattr(store, way)("one")
                store = MessageStore(str(path))
                self.assertEqual(store.next_id(), last + 1)
                self.assertGreater(store.add("Maya", "new", channel="one")["id"], last)
                store.clear()
                self.assertGreater(MessageStore(str(path)).next_id(), last + 1)


if __name__ == "__main__":
    unittest.main()
