"""A newer word of the person against an earlier one: the newer counts, a request only makes an exception, one that must stay asks
the person, and everything can be undone. The app retires nothing by itself. Entries: the agents' tool, the page's requests,
two agents at once, a restart, a file of an older version. All sentences are made up, those of MUST_STAY too."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_expect_tool import ExpectTool as Tool
from wingsdesk.agents import wrapper
from wingsdesk.server import mcp_bridge as bridge
from wingsdesk.server.expectations import SHOWN, SHOWN_SIZE, ExpectationError, ExpectationStore
from wingsdesk.server.routes import expectations as pages
from wingsdesk.server.routes.sharing import guard, owner_window

# (earlier words, when, scope, newer words, when, scope, the agent's answer, what becomes of the earlier one)
PAIRS = [
    ("put the sum under the table", "the sum of a table", "channel", "put the sum above the table", "the sum of a table", "channel", "replaces", "gone"),
    ("only the short bread recipe", "the recipe page", "channel", "add one photo for each step", "the recipe page", "channel", "replaces", "gone"),
    ("i will draw the map myself", "the map in the guide", "task", "draw the map yourself", "the map in the guide", "task", "replaces", "gone"),
    ("send the recipe by three", "sending the recipe", "task", "take until four for it", "sending the recipe", "task", "replaces", "gone"),
    ("start with a new empty shelf", "the shelf", "task", "we go on with the old shelf", "the shelf", "channel", "replaces", "gone"),
    ("add a bell above the table", "the bell", "channel", "make the bell grey at night", "the bell at night", "channel", "narrows", "stays"),
    ("use blue for every title", "every title", "channel", "the title of a note may be green", "the title of a note", "channel", "narrows", "stays"),
    ("ring twice before you open the door", "every visit", "channel", "ring only once this time", "today's visit", "task", "narrows", "stays"),
    ("ring twice before you open the door", "every visit", "channel", "ring only once this time", "today's visit", "task", "replaces", "stays"),
    ("list the plants by name", "the plants in the hall", "channel", "water the plants on monday", "the plants in the hall", "channel", "both", "stays"),
    ("use little paper", "every leaflet", "channel", "print it in two colours", "every leaflet", "channel", "both", "stays"),
]
MUST_STAY = [
    ("keep the install steps as they are", "the install steps", "channel", "make the install steps shorter", "the install steps", "channel"),
    ("at most five pictures", "how many pictures", "task", "take ten pictures", "how many pictures", "task"),
    ("never delete the archive", "cleaning up", "channel", "the archive can go", "cleaning up", "channel"),
]


def said(number, text, channel="general"):
    return dict(id=number, text=text, channel=channel)


class Newer(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "expectations.json"
        self.s = ExpectationStore(str(self.path))
        self.n = 0

    def take(self, words, when="pages", scope="channel", by="claude", channel="general", number=None, **more):
        self.n = number or self.n + 1
        return self.s.add(said(self.n, words, channel), [dict(words=words, when=when, scope=scope, **more)], by)[0]

    def again(self):
        self.s = ExpectationStore(str(self.path))

    def holds(self, point):
        row = self.s.get(point["id"])
        return not row.get("replaced_by") and not row.get("withdrawn")

    def refused(self, part, call, *args, **more):
        before = self.path.read_text()
        with self.assertRaises(ExpectationError) as e:
            call(*args, **more)
        self.assertIn(part, str(e.exception))
        self.assertEqual(self.path.read_text(), before, "nothing is saved")

    def test_pairs_through_every_entry(self):
        for (old, w1, s1, new, w2, s2, answer, end), entry, restart in itertools.product(PAIRS, ("add", "settle"), (False, True)):
            if entry == "add" and answer == "both":
                continue
            with self.subTest(new=new, answer=answer, entry=entry, restart=restart):
                self.setUp()
                a = self.take(old, w1, s1)
                b = self.take(new, w2, s2, **({answer: a["id"]} if entry == "add" else {}))
                if entry == "settle":
                    self.assertTrue(self.holds(a), "nothing goes without an answer")
                    self.s.settle(b["id"], "general", {a["id"]: answer}, "claude")
                if restart:
                    self.again()
                self.assertEqual(self.holds(a), end == "stays")
                self.assertTrue(self.holds(b))
                self.doCleanups()

    def test_must_stay_is_never_retired_by_an_agent(self):
        for (old, w1, s1, new, w2, s2), entry, why in itertools.product(MUST_STAY, ("add", "settle", "replace"), ("keep", "rejected", "rejected, then delivered", "failed")):
            with self.subTest(new=new, entry=entry, why=why):
                self.setUp()
                a = self.take(old, w1, s1, kind="keep" if why == "keep" else "do")
                if why != "keep":
                    self.s.report(a["id"], "general", a["message_id"], "not_delivered" if why == "failed" else "delivered", "seen", "claude")
                if "rejected" in why:
                    self.s.reject(a["id"], "general", a["message_id"], "not this")
                if "then" in why:
                    self.s.report(a["id"], "general", a["message_id"], "delivered", "fixed", "claude")
                b = self.take(new, w2, s2, **({"replaces": a["id"]} if entry == "add" else {}))
                if entry == "settle":
                    self.assertEqual(self.s.settle(b["id"], "general", {a["id"]: "replaces"}, "claude")[0][1], "ask")
                elif entry == "replace":
                    self.refused("must stay", self.s.replace, a["id"], b["id"])
                    self.s.settle(b["id"], "general", {a["id"]: "replaces"}, "claude")
                self.again()
                self.assertTrue(self.holds(a))
                self.assertEqual(self.s.counts("general")[b["message_id"]]["ask"], 1)
                self.assertEqual([p["how"] for p in self.s.changes("general", b["message_id"])], ["ask"])
                self.s.confirm(a["id"], b["message_id"])                       # the person: Replace
                self.assertFalse(self.holds(a))
                self.refused("nothing to decide", self.s.confirm, a["id"], b["message_id"])
                self.s.restore(a["id"], b["message_id"])                       # and Undo
                self.assertTrue(self.holds(a))
                self.refused("still counts", self.s.settle, b["id"], "general", {a["id"]: "replaces"}, "codex")
                self.doCleanups()

    def test_a_change_of_mind_is_no_correction(self):
        """Delivered, changed, delivered and changed again: nobody is asked, also when the agent profiles count that as a slip."""
        from wingsdesk.server.agent_profile import Profiles
        profiles = Profiles(self.path.with_name("profiles.json"))
        profiles.seen("claude")
        self.s.on_change(lambda action, point: profiles.expectation(action, point))
        last = self.take("put it under the table")
        for words in ("put it above the table", "put it beside the table", "put it on every page"):
            self.s.report(last["id"], "general", last["message_id"], "delivered", "seen", "claude")
            new = self.take(words, replaces=last["id"])
            self.assertEqual(self.s.counts("general")[new["message_id"]], {"open": 1, "retired": 1})
            last = new
        self.assertTrue(profiles.slip_counts("claude", "decision"))
        self.assertEqual([r["id"] for r in self.s.lasting("general")], [last["id"]])

    def test_keep_both(self):
        a = self.take("keep the install steps as they are", "the install steps", kind="keep")
        b = self.take("make them shorter", "the install steps", replaces=a["id"])
        self.s.restore(a["id"], b["message_id"])
        self.again()
        self.assertEqual((self.holds(a), self.holds(b), self.s.changes("general", 2)), (True, True, []))
        self.refused("nothing to decide", self.s.confirm, a["id"], b["message_id"])

    def test_a_double_that_must_stay(self):
        """Older versions kept one sentence twice, once as must stay. Whichever goes, the other one must stay."""
        row = dict(message_id=5, channel="general", by="c", words="keep it blue", scope="channel", reports=[], created=1., updated=1.)
        for how in ("replace", "settle", "add"):
            with self.subTest(how):
                self.path.write_text(json.dumps({"points": [dict(row, id=1, when="a", kind="keep"), dict(row, id=2, when="b", kind="do")]}))
                self.again()
                if how == "replace":
                    self.s.replace(1, 2)
                elif how == "settle":
                    self.s.settle(2, "general", {1: "replaces"}, "claude")
                else:
                    self.s.add(said(5, "keep it blue"), [dict(words="keep it blue", when="c", scope="channel", replaces=1)], "claude")
                self.assertEqual([(r["id"], r["kind"]) for r in self.s.lasting("general")], [(2, "keep")])
                self.assertEqual((self.s.counts("general")[5].get("retired"), self.s.earlier("general"), self.s.changes("general", 5)), (None, [], []))

    def test_undo(self):
        a, b = self.take("put it under the table"), self.take("put it above the table")
        self.s.settle(b["id"], "general", {a["id"]: "replaces"}, "claude")
        self.assertEqual(self.s.counts("general"), {2: {"open": 1, "retired": 1}})
        self.again()
        self.s.restore(a["id"], b["message_id"])
        self.again()
        self.assertTrue(self.holds(a) and self.holds(b))
        self.assertEqual(self.s.changes("general", 2), [])
        self.assertIn("under the table", self.s.brief("general", "pages"))
        for agent, how in itertools.product(("claude", "codex"), ("replaces", "narrows")):
            self.refused("still counts", self.s.settle, b["id"], "general", {a["id"]: how}, agent)
        c = self.take("no, really only above the table")                              # a newer word may
        self.s.settle(c["id"], "general", {a["id"]: "replaces", b["id"]: "both"}, "claude")
        self.assertEqual((self.holds(a), self.holds(b)), (False, True))
        self.s.restore(a["id"], b["message_id"])                                 # that message did nothing any more
        self.assertFalse(self.holds(a))
        self.s.restore(a["id"])                                                  # Bring back, from the list
        self.assertTrue(self.holds(a))

    def test_bring_back_when_the_newer_one_is_gone(self):
        a = self.take("put it under the table")
        b = self.take("put it above the table", replaces=a["id"])
        self.s.deleted([b["message_id"]])
        self.again()
        self.assertFalse(self.holds(a))
        self.assertEqual([(p["id"], p["newer"]) for p in self.s.earlier("general")], [(a["id"], None)])
        self.s.restore(a["id"])
        self.assertTrue(self.holds(a))
        self.assertEqual(self.s.earlier("general"), [])

    def test_only_for_this_request(self):
        a = self.take("ring twice before you open the door", "visits")
        b = self.take("ring only once", "visits", replaces=a["id"])
        self.s.set_scope(b["id"], "task")
        self.again()
        self.assertTrue(self.holds(a))
        self.assertEqual(self.s.exceptions("general"), {a["id"]: [b["id"]]})
        self.assertIn(f"(except now: point {b['id']})", self.s.brief("general", "visits", focused=True))
        self.s.report(b["id"], "general", b["message_id"], "not_delivered", "", "claude")
        self.assertTrue(self.s.exceptions("general"), "it is still being worked on")
        self.s.report(b["id"], "general", b["message_id"], "delivered", "seen", "claude")
        self.assertEqual(self.s.exceptions("general"), {})
        self.assertNotIn("except now", self.s.brief("general", "visits", focused=True))

    def test_an_exception_ends(self):
        for end in ("withdrawn", "deleted", "cleared", "a day later", "undone"):
            with self.subTest(end):
                self.setUp()
                a = self.take("ring twice before you open the door", "visits")
                b = self.take("ring only once", "visits", "task", narrows=a["id"])
                self.assertTrue(self.s.exceptions("general"))
                if end == "withdrawn":
                    self.s.withdraw(b["id"], "general", 9, "claude")
                elif end in ("deleted", "cleared"):
                    getattr(self.s, end)([b["message_id"]])
                elif end == "undone":
                    self.s.restore(a["id"], b["message_id"])
                later = time.time() + (90000 if end == "a day later" else 0)
                with mock.patch("wingsdesk.server.expectations.time.time", return_value=later):
                    self.assertEqual(self.s.exceptions("general"), {})
                self.assertTrue(self.holds(a))
                self.doCleanups()

    def test_withdraw(self):
        a = self.take("start a new shelf", "the shelf", "task")
        self.refused("later message", self.s.withdraw, a["id"], "general", 1, "claude")
        self.refused("no point", self.s.withdraw, a["id"], "work", 5, "claude")
        self.refused("no point", self.s.withdraw, 99, "general", 5, "claude")
        self.s.withdraw(a["id"], "general", 5, "claude")
        self.again()
        self.assertEqual((self.s.open_for("general", 1), self.s.unreported("general", "claude", 0)), ([], []))
        self.assertEqual(self.s.counts("general"), {5: {"dropped": 1}})
        self.refused("back in message 5", self.s.report, a["id"], "general", 1, "delivered", "x", "claude")
        self.s.restore(a["id"], 5)
        self.assertEqual(len(self.s.open_for("general", 1)), 1)
        self.refused("still counts", self.s.withdraw, a["id"], "general", 5, "codex")
        self.s.withdraw(a["id"], "general", 6, "codex")
        self.refused("lasting decision", self.s.withdraw, self.take("always blue", number=7)["id"], "general", 8, "claude")
        self.refused("must stay", self.s.withdraw, self.take("leave it", scope="task", kind="keep", number=9)["id"], "general", 10, "claude")

    def test_two_agents_answer(self):
        a, b = self.take("put it under the table"), self.take("put it above the table")

        def one(n):
            try:
                return self.s.settle(b["id"], "general", {a["id"]: ("replaces", "both")[n % 2]}, ("claude", "codex")[n % 2])[0][1]
            except ExpectationError as error:
                return str(error)
        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(one, range(40)))
        first = "both" if self.holds(a) else "replaces"
        other = "replaces" if first == "both" else "both"
        self.assertEqual((got.count(first), sum(f"already answered {first}" in g for g in got), got.count(other)), (20, 20, 0))
        self.s.settle(b["id"], "general", {a["id"]: other}, "codex" if first == "both" else "claude")  # its own answer it may correct
        self.assertEqual(self.holds(a), other == "both")

    def test_all_or_none(self):
        a, b = self.take("put it under the table"), self.take("put it above the table")
        for wrong in ({a["id"]: "replaces", 99: "both"}, {a["id"]: "replaces", b["id"]: "replaces"}, {}, None, {a["id"]: "maybe"}, {True: "both"}, {"1": "both"}):
            self.refused("", self.s.settle, b["id"], "general", wrong, "claude")
        self.refused("no point", self.s.settle, b["id"], "work", {a["id"]: "both"}, "claude")
        for how in ("replaces", "narrows", "both"):
            self.refused("", self.s.settle, a["id"], "general", {b["id"]: how}, "claude")  # the wrong way round
        self.refused("no point 99", self.s.add, said(9, "red one and wide"),
                     [dict(words="red one", when="x", scope="channel", replaces=a["id"]), dict(words="and wide", when="x", scope="channel", narrows=99)], "claude")
        with mock.patch.object(self.s, "_snapshot", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.s.settle(b["id"], "general", {a["id"]: "replaces"}, "claude")
        self.assertTrue(self.holds(a))

    def test_older_file_and_damage(self):
        """A file of the version before: what was replaced then shows too and can come back. Damaged answers mean that both hold."""
        base = dict(channel="general", by="c", when="pages", kind="do", scope="channel", reports=[], created=1., updated=1.)
        self.path.write_text(json.dumps({"points": [
            dict(base, id=1, message_id=1, words="under the table", replaced_by=2),
            dict(base, id=2, message_id=2, words="above the table", links=[{"id": "x"}, 5, {"id": 1, "how": "eats", "by": "c"}]),
            dict(base, id=3, message_id=3, words="and blue", links="broken", withdrawn=7)]}))
        self.again()
        self.assertEqual([len(self.s.changes("general", 2)), len(self.s.earlier("general")), len(self.s.lasting("general"))], [1, 1, 2])
        self.s.restore(1, 2)
        self.assertEqual(len(self.s.lasting("general")), 3)

    def test_what_the_agent_is_shown(self):
        """Only earlier words that count, about the same thing: at most five, never of another channel."""
        for n in range(20):
            self.take(f"motor {n} turns slowly in the workshop", f"testing motor {n}")
        a = self.take("put the sum under the table", "the sum of a table")
        gone = self.take("put the sum in red", "the sum of a table")
        self.take("put the sum on its own page", "the sum of a table", channel="work")
        b = self.take("put the sum above the table", "the sum of a table", replaces=gone["id"])
        self.assertEqual([r["id"] for r in self.s.older_on_subject("general", [b])], [a["id"]])
        c = self.take("every motor turns slowly in the workshop now", "testing motor speed")
        self.assertEqual(len(self.s.older_on_subject("general", [c])), SHOWN)
        self.assertEqual(self.s.older_on_subject("general", []), [])
        self.assertEqual(sum(map(self.holds, self.s._rows[:20])), 20, "being shown changes nothing")

    def test_rename_and_delete_channel(self):
        a = self.take("put it under the table")
        self.take("put it above the table", replaces=a["id"])
        self.s.rename_channel("general", "main")
        self.assertEqual((len(self.s.changes("main", 2)), self.s.changes("general", 2)), (1, []))
        self.s.delete_channel("main")
        self.assertEqual(self.s.earlier("main"), [])

    def test_speed(self):
        """A full channel: the counts for the page and the older points for an agent."""
        rows = [dict(id=n + 1, message_id=n, channel="general", by="c", words=f"word{n} panel stays open", when=f"panel {n}", kind="do", reports=[],
                     scope="channel" if n < 500 else "task", created=time.time(), updated=1., **({"replaced_by": n + 2} if n % 5 == 0 else {})) for n in range(1500)]
        self.path.write_text(json.dumps({"points": rows}))
        self.again()
        new = self.take("the panel stays open always", number=9000)
        for name, call in (("counts", lambda: self.s.counts("general")), ("older", lambda: self.s.older_on_subject("general", [new]))):
            start = time.perf_counter()
            for _ in range(10):
                call()
            each = (time.perf_counter() - start) / 10
            print(f"{name} from 1500 points: {each * 1000:.1f} ms")
            self.assertLess(each, .1)


class Entries(Tool):
    """The agents' tool, the page's requests and the text an agent gets."""

    def say(self, text):
        return self.store.add("maya", text)["id"]

    def put(self, words, when="the sum of a table", sender="claude", scope="channel", **more):
        return self.call("add", sender, message_id=self.say(words), points=[dict(words=words, when=when, scope=scope, **more)])

    def test_the_tool_shows_and_takes_the_answer(self):
        self.assertNotIn("Earlier points", self.put("put the sum under the table"))
        out = self.put("put the sum above the table")
        self.assertIn("[1] channel, do, the sum of a table", out)
        self.assertIn("id=2", out)
        self.assertIsNone(self.points.get(1).get("replaced_by"))
        self.assertIn("Point 1 no longer counts", self.call("settle", id=2, older=[{"id": 1, "is": "replaces"}]))
        self.assertIn("already answered replaces", self.call("settle", "codex", id=2, older=[{"id": 1, "is": "both"}]))
        for wrong in ([], [{"id": 1}], [{"is": "both"}], ["x"], [{"id": [1], "is": "both"}], [{"id": 1, "is": "both"}, {"id": 1, "is": "narrows"}]):
            self.assertIn("Error", self.call("settle", id=2, older=wrong), wrong)

    def test_the_answer_stays_small(self):
        for n in range(30):
            self.put(f"put the sum {n} " + "wide " * 50, "the sum of a table " + "x" * 50)
        out = self.put("put the sum", "the sum of a table")
        shown = [x for x in out.split("Earlier points")[1].splitlines() if x.startswith("  [")]
        self.assertTrue(1 < len(shown) <= SHOWN)
        self.assertLessEqual(sum(len(x) + 1 for x in shown), SHOWN_SIZE)

    def test_must_stay_through_every_action(self):
        self.put("keep the install steps as they are", "the install steps", kind="keep")
        self.put("make them shorter", "the install steps")
        for call in (lambda: self.call("replace", id=1, newer=2), lambda: self.call("settle", id=2, older=[{"id": 1, "is": "replaces"}]),
                     lambda: self.put("really make them shorter", "the install steps", replaces=1)):
            self.assertIn("the person is asked", call())
            self.assertIsNone(self.points.get(1).get("replaced_by"))

    def test_withdraw_a_request_point(self):
        self.put("start a new shelf", "the shelf", scope="task")
        later = self.say("no, we go on with the old one")
        agent = self.store.add("codex", "take it back")["id"]
        self.assertIn("not a message of a person", self.call("withdraw", id=1, message_id=agent))
        self.assertIn("taken back", self.call("withdraw", id=1, message_id=later))
        self.assertEqual(self.points.counts("general"), {later: {"dropped": 1}})

    def test_a_request_replaces_a_request(self):
        """The tool knows the number of a request point too, instead of "There is no point"."""
        self.put("start a new shelf", "the shelf", scope="task")
        self.put("go on with the old shelf", "the shelf", scope="task")
        self.assertIn("no longer counts", self.call("replace", id=1, newer=2))

    def test_an_exception_reaches_the_agents(self):
        self.put("ring twice before you open the door", "every visit")
        before = bridge.expected("claude", "general")
        self.put("ring only once for this visit", "this visit", scope="task", narrows=1)
        after = bridge.expected("claude", "general")
        self.assertIn("(except now: point 2)", after)
        self.assertLessEqual(len(after), 900)
        lines = [dict(wrapper._decisions(text))[1] for text in (before, after)]  # the wrapper still reads the line
        self.assertNotEqual(*lines)

    def test_the_pages_requests(self):
        self.put("put it under the table")
        self.put("put it above the table", replaces=1)
        newer = self.points.get(2)["message_id"]
        app = FastAPI()
        app.include_router(pages.routes)
        self.assertGreaterEqual(TestClient(app).post("/api/expectations/1/restore", json={}).status_code, 400)  # not without the owner's window
        app.dependency_overrides.update({guard: lambda: None, owner_window: lambda: None})
        web = TestClient(app)
        got = web.get(f"/api/expectations/changes?channel=general&request={newer}").json()["points"]
        self.assertEqual([(p["id"], p["how"], p["newer"]["words"]) for p in got], [(1, "replaces", "put it above the table")])
        self.assertEqual(len(web.get("/api/expectations/earlier?channel=general").json()["points"]), 1)
        for path in ("changes?channel=team&request=1", "earlier?channel=team"):
            self.assertEqual(web.get("/api/expectations/" + path).json(), {"points": []})
        self.assertEqual(web.post("/api/expectations/1/confirm", json={"request": newer}).status_code, 409)
        self.assertEqual(web.post("/api/expectations/1/restore", json={"request": newer}).status_code, 200)
        self.assertEqual(web.post("/api/expectations/99/restore", json={}).status_code, 409)
        self.assertIsNone(self.points.get(1)["replaced_by"])


for name in [n for n in dir(Tool) if n.startswith("test_")]:
    setattr(Entries, name, None)  # they run in their own file
del Tool

if __name__ == "__main__":
    unittest.main()
