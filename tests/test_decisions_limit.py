"""Lasting decisions: one sentence is one point, a changed decision takes the place of the old one in one step, and the limit is told
to the person. Every entry: the agents' tool, the page's Remove, a file that holds more than fits, two agents at once, a restart."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.own_channels import TMP, App
from tests.page_socket import Agent, Page
from wingsdesk.server.expectations import MAX_LASTING, ExpectationError, ExpectationStore


def row(n, **more):
    return dict(dict(id=n, message_id=n, channel="general", by="claude", words=f"decision {n} stays", when="always", kind="do", scope="channel", reports=[],
                     created=float(n), updated=float(n)), **more)


def said(number, text, channel="general"):
    return dict(id=number, text=text, channel=channel)


class Decisions(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "expectations.json"
        self.s = ExpectationStore(str(self.path))

    def full(self, count=MAX_LASTING, **more):
        self.path.write_text(json.dumps({"points": [row(n, **more) for n in range(1, count + 1)]}))
        self.s = ExpectationStore(str(self.path))

    def take(self, message, words, by="claude", scope="channel", **more):
        return self.s.add(message, [dict(words=words, when=more.pop("when", "always"), scope=scope, **more)], by)[0]

    def test_one_sentence_is_one_point(self):
        """However each agent words "when", in whatever case and spacing, and after a restart."""
        text = "Yes, add it; and stage the fixes locally when tested"
        first = self.take(said(9, text), text)["id"]
        for when, by, restart, words in itertools.product(("always", "staging", "WingsDesk fixes"), ("claude", "codex"), (False, True), (text, text.upper(), text.replace(" ", "  "))):
            with self.subTest(when=when, by=by, restart=restart, words=words):
                if restart:
                    self.s = ExpectationStore(str(self.path))
                self.assertEqual(self.take(said(9, text), words, by, when=when)["id"], first)
        self.assertEqual(len(self.s.lasting("general")), 1)
        self.assertNotEqual(self.take(said(10, text), text)["id"], first, "said again later: a new decision")
        self.assertNotEqual(self.take(said(9, text), "stage the fixes")["id"], first, "another part of the message")
        self.assertNotEqual(self.take(said(9, text, "work"), text)["id"], first)

    def test_twice_in_one_call(self):
        rows = self.s.add(said(9, "keep it blue"), [dict(words="keep it blue", when="a"), dict(words="Keep it blue", when="b", scope="channel")], "claude")
        self.assertEqual(len({r["id"] for r in rows}), 1)
        self.assertEqual(self.s.lasting("general")[0]["scope"], "channel")

    def test_the_second_agent_says_it_lasts(self):
        """Then it lasts, unless the person already chose where it holds."""
        for person in (None, "task", "channel", "everywhere"):
            with self.subTest(person=person):
                self.setUp()
                number = self.take(said(9, "keep it blue"), "keep it blue", scope="task")["id"]
                if person:
                    self.s.set_scope(number, person)
                self.take(said(9, "keep it blue"), "keep it blue", "codex", scope="everywhere")
                got = self.s.get(number)
                self.assertEqual(got["scope"], person or "channel")
                self.assertEqual(got.get("asked_scope"), "" if person else "everywhere")
                self.doCleanups()

    def test_a_double_goes(self):
        """Older versions kept one sentence twice. An agent can retire either of them, never a different sentence of that message."""
        for old, new in ((1, 2), (2, 1)):
            with self.subTest(old=old):
                self.path.write_text(json.dumps({"points": [row(1, message_id=5, words="keep it blue"), row(2, message_id=5, words="Keep it blue", when="other"), row(3, message_id=5, words="and big")]}))
                self.s = ExpectationStore(str(self.path))
                self.s.replace(old, new)
                self.assertEqual({r["id"] for r in self.s.lasting("general")}, {new, 3})
                for a, b in ((new, 3), (3, new), (new, new), (new, old), (old, new)):
                    with self.assertRaises(ExpectationError):
                        self.s.replace(a, b)
                self.assertEqual(self.take(said(5, "keep it blue and big"), "keep it blue")["id"], new, "the one that still counts")

    def test_a_changed_decision_in_one_step(self):
        """Also when the channel is full, and when it holds more than fits."""
        for count in (3, MAX_LASTING, MAX_LASTING + 40):
            with self.subTest(count=count):
                self.full(count)
                new = self.take(said(9000, "make it red"), "make it red", replaces=2)
                self.assertEqual((len(self.s.lasting("general")), self.s.get(2)["replaced_by"]), (count, new["id"]))
                self.assertEqual(self.take(said(9000, "make it red"), "make it red", "codex", replaces=2)["id"], new["id"], "the other agent says the same")
                self.s = ExpectationStore(str(self.path))
                self.assertEqual((len(self.s.lasting("general")), self.s.get(2)["replaced_by"]), (count, new["id"]))

    def test_a_replacement_that_is_wrong_changes_nothing(self):
        self.full(5)
        self.s.set_scope(3, "everywhere")
        self.s.replace(1, 4)
        self.take(said(2, "of work", "work"), "of work")
        before = self.path.read_text()
        for old, why in ((99, "no such"), (6, "another channel"), (3, "holds in more places"), (1, "replaced already"), ("2", "text"), (-1, "negative"), (True, "bool"), ([2], "list")):
            with self.subTest(why), self.assertRaises(ExpectationError):
                self.s.add(said(9000, "make it red and wide"), [dict(words="make it red", when="a", scope="channel"), dict(words="and wide", when="a", scope="channel", replaces=old)], "claude")
            self.assertEqual(self.path.read_text(), before)
        with self.assertRaises(ExpectationError):
            self.take(said(2, "older words"), "older words", replaces=5)

    def test_the_limit(self):
        self.full()
        with self.assertRaises(ExpectationError) as refused:
            self.take(said(9000, "one more"), "one more")
        self.assertIn("replaces", str(refused.exception))
        self.assertEqual(self.take(said(9000, "one more"), "one more", scope="task")["scope"], "task", "a request is always taken down")
        with self.assertRaises(ExpectationError):
            self.take(said(9000, "one more"), "one more")  # the request would become a lasting one
        self.assertEqual(self.s.get(MAX_LASTING + 1)["scope"], "task")
        self.s.delete(7)
        self.take(said(9000, "one more"), "one more")
        self.assertEqual(self.s.room("general"), dict(count=MAX_LASTING, most=MAX_LASTING))
        self.assertEqual(self.s.room("work")["count"], 0)

    def test_a_file_with_more_than_fits(self):
        """From another version or put back from a restore point: nothing is dropped, requests go on, and removing makes room."""
        self.full(MAX_LASTING + 40)
        self.take(said(9000, "a request"), "a request", scope="task")
        with self.assertRaises(ExpectationError):
            self.take(said(9001, "one more"), "one more")
        self.s = ExpectationStore(str(self.path))
        self.assertEqual(len(self.s.lasting("general")), MAX_LASTING + 40)
        for n in range(1, 42):
            self.s.delete(n)
        self.take(said(9001, "one more"), "one more")

    def test_two_agents_at_the_last_places(self):
        self.full(MAX_LASTING - 5)

        def one(n):
            try:
                return self.take(said(9000 + n // 2, f"word {n // 2} counts"), f"word {n // 2} counts", ("claude", "codex")[n % 2])["id"]
            except ExpectationError:
                return None
        with ThreadPoolExecutor(8) as pool:
            got = [n for n in pool.map(one, range(40)) if n]
        self.assertEqual((len(set(got)), len(self.s.lasting("general"))), (5, MAX_LASTING))
        self.assertEqual(len(ExpectationStore(str(self.path)).lasting("general")), MAX_LASTING)

    def test_a_save_that_fails(self):
        self.full(5)
        with mock.patch.object(self.s, "_snapshot", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.take(said(9000, "make it red"), "make it red", replaces=2)
        self.assertEqual((len(self.s.lasting("general")), self.s.get(2).get("replaced_by")), (5, None))


class Running(unittest.TestCase):
    """The real tool and the page's own requests."""

    def test_tool_page_and_restart(self):
        tmp = Path(tempfile.mkdtemp(prefix="dec-", dir=TMP)).resolve()
        self.addCleanup(subprocess.run, ["rm", "-rf", "--", str(tmp)])
        app = App(tmp / "maya")
        self.addCleanup(app.stop)
        app.stop()
        points = [row(n, message_id=0) for n in range(1, MAX_LASTING + 1)]
        (app.root / "data" / "expectations.json").write_text(json.dumps({"points": points}))
        app.start()
        with Page(app) as page:
            for text in ("first", "make every button blue", "and every list a grid"):
                page.send(dict(type="message", text=text, channel="general", sender="Maya"))
        claude, codex = Agent(app), Agent(app, "codex")
        number = {m["text"]: m["id"] for m in app.ok("GET", "/api/messages?limit=50")}
        put = lambda agent, words, **more: agent.call("chat_expect", action="add", channel="general", message_id=number[words],
                                                       points=[dict(words=words, when="pages", scope="channel", **more)])
        self.assertIn(f"at most {MAX_LASTING} fit", put(claude, "make every button blue"))
        self.assertIn("Taken down", put(claude, "and every list a grid", replaces=1))
        listed = lambda: app.ok("GET", "/api/expectations?channel=general")
        self.assertEqual((listed()["count"], listed()["most"], len(listed()["points"])), (MAX_LASTING, MAX_LASTING, MAX_LASTING))
        app.ok("DELETE", "/api/expectations/5")
        self.assertEqual(listed()["count"], MAX_LASTING - 1)
        with ThreadPoolExecutor(2) as pool:
            answers = list(pool.map(lambda a: put(a, "make every button blue"), (claude, codex)))
        self.assertTrue(all("Taken down" in s for s in answers), answers)
        app.stop()
        app.start()
        self.assertEqual(listed()["count"], MAX_LASTING)
        self.assertEqual(sum(p["words"] == "make every button blue" for p in listed()["points"]), 1)


if __name__ == "__main__":
    unittest.main()
