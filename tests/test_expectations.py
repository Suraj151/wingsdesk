"""What the owner expects: taken down in their words, given back at the start of later work, reported with proof."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from wingsdesk.server.expectations import BRIEF, KEEP, MAX_LASTING, ExpectationError, ExpectationStore

PICKER = "wherever we need to attach or tag the channel we must give input form where user can type channel name or user can tick all channels"
FOLD = "folding action has some issue which is triggering middle view changes"


def said(number, text, channel="general"):
    return dict(id=number, text=text, channel=channel)


def point(words, when, **more):
    return dict(words=words, when=when, **more)


class Expectations(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "expectations.json"
        self.s = ExpectationStore(str(self.path))

    def test_bad_destinations_warn_once_and_keep_valid_neighbour(self):
        good = self.s.ledger("general", "room", 1)
        good.add(said(10, "keep it simple"), [point("keep it simple", "forms")], "claude")
        folder = self.path.parent / "task-ledgers"
        for i, raw in enumerate(("{", "{}", '{"destination":["private","secret",2]}', "null")):
            (folder / f"{i}.json").write_text(raw)
        reopened = ExpectationStore(self.path)
        with self.assertLogs("wingsdesk.server.expectations") as logs:
            self.assertTrue(reopened.has_unreadable_tasks())
            self.assertEqual(len(reopened.ledgers()), 2)
            self.assertTrue(reopened.has_unreadable_tasks())
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("secret", logs.output[0])
        self.assertEqual((folder / "0.json").read_text(), "{")
        self.assertEqual(reopened.ledgers()[1]._rows[0]["message_id"], 10)

    def test_invalid_waiting_list_is_preserved_and_warns(self):
        self.assertFalse(self.s.has_unreadable_tasks())
        self.path.write_text('{"points":[],"waiting":null}')
        reopened = ExpectationStore(self.path)
        self.assertTrue(reopened.has_unreadable_tasks())
        self.assertEqual(Path(reopened.backup).read_bytes(), self.path.read_bytes())

    def add(self, number=1, words="keep it simple", when="making a form", channel="general", by="claude", **more):
        return self.s.add(said(number, f"@all {words} please", channel), [point(words, when, **more)], by)[0]

    def refused(self, part, call, *args, **more):
        with self.assertRaises(ExpectationError) as e:
            call(*args, **more)
        self.assertIn(part, str(e.exception))

    def test_only_the_persons_own_words(self):
        self.refused("is not in message", self.s.add, said(1, "make it blue"),
                     [point("make it blue", "colour"), point("and big", "size")], "claude")
        self.assertEqual(self.s.of_request("general", 1), [])  # all of them or none
        row = self.s.add(said(1, "Make  it\nBLUE"), [point("make it blue", "colour")], "claude")[0]
        self.assertEqual((row["reports"], row["scope"], row["kind"]), ([], "task", "do"))
        for wrong in ([], None, ["x"], [point("make it blue", "c")] * 21, [point(5, "c")], [point("make it blue", "")], [point("it", "c")],
                      [point("make it blue", "c", kind="x")], [point("make it blue", "c", scope="world")], [point("make it blue", "w" * 81)]):
            with self.assertRaises(ExpectationError):
                self.s.add(said(1, "make it blue"), wrong, "claude")

    def test_no_word_makes_it_wider(self):
        a = self.add(1, PICKER + " always everywhere", "choosing channels", scope="everywhere")
        self.assertEqual((a["scope"], a["asked_scope"]), ("channel", "everywhere"))
        self.assertEqual(self.s.brief("work", "choosing channels"), "")
        self.s.set_scope(a["id"], "everywhere")
        self.assertIn("tick all channels", self.s.brief("work", "choosing channels"))

    def test_replay_skills(self):
        """#1248: decided for Rules. Later only the skill form is asked for, which shares no word with "type a channel name"."""
        for n in range(20):
            self.add(n + 1, f"motor number {n} runs slowly", f"testing motor {n}", scope="channel")
        a = self.add(50, PICKER, "choosing channels in any form", scope="channel")
        for ask in ("Build the skill form", "@all skills need a page to make them", "Add a session window. A person picks channels there."):
            brief = self.s.brief("general", ask)
            self.assertIn(f"[{a['id']}] choosing channels in any form", brief, ask)
            self.assertLessEqual(len(brief), BRIEF)
        self.assertIn(PICKER, self.s.brief("general", "a form where channels are chosen"))

    def test_replay_folding(self):
        a = self.s.add(said(1, FOLD), [point(FOLD, "folding the left panel keeps the open page", kind="keep", scope="channel")], "codex")[0]
        self.assertIn(f"[{a['id']}] folding the left panel keeps the open page (must stay)", self.s.brief("general", "Show round buttons in the folded panel"))
        self.assertEqual(self.s.brief("work", "folded panel"), "")  # another channel

    def test_brief_is_short_and_says_what_is_missing(self):
        self.assertEqual(self.s.brief("general", "anything"), "")
        self.add(1, "only for this task")
        self.assertEqual(self.s.brief("general", "only for this task"), "")
        for n in range(100):
            self.add(n + 2, f"the panel needs {n} " + "w" * 200, f"panel {n} " + "x" * 60, scope="channel")
        for ask in ("the panel", "", "🙂", "please do it now"):
            brief = self.s.brief("general", ask)
            self.assertLessEqual(len(brief), BRIEF)
            self.assertRegex(brief, r"\d+ more\. Read them with chat_expect")
        self.assertIn("[101] panel 99", self.s.brief("general", "the panel"))  # the newest first

    def test_proof_belongs_to_one_request(self):
        a = self.add(1, scope="channel")
        self.assertEqual([r["id"] for r in self.s.open_for("general", 1)], [a["id"]])
        self.refused("proof is missing", self.s.report, a["id"], "general", 1, "delivered", " ", "claude")
        self.refused("state is", self.s.report, a["id"], "general", 1, "open", "x", "claude")
        self.s.report(a["id"], "general", 1, "delivered", "clicked it at 375 px", "claude")
        self.assertEqual(self.s.open_for("general", 1), [])
        self.assertIn("making a form", self.s.brief("general", "a new form"))  # still active for the next work
        self.s.report(a["id"], "general", 9, "not_tested", "", "claude")
        self.assertEqual([x["state"] for x in self.s.get(a["id"])["reports"]], ["delivered", "not_tested"])
        self.assertEqual([r["id"] for r in self.s.of_request("general", 9)], [a["id"]])
        self.refused("doesn't hold", self.s.report, a["id"], "work", 9, "delivered", "x", "claude")
        task = self.add(5, "only here")
        self.refused("doesn't hold", self.s.report, task["id"], "general", 9, "delivered", "x", "claude")
        self.refused("doesn't hold", self.s.report, a["id"], "general", 0, "delivered", "x", "claude")
        self.refused("no point 99", self.s.report, 99, "general", 1, "delivered", "x", "claude")
        for n in range(30):
            self.s.report(a["id"], "general", 10 + n, "delivered", "seen", "claude")
        self.assertEqual(len(self.s.get(a["id"])["reports"]), 20)

    def test_second_look_and_rejection(self):
        a = self.add()
        self.refused("no report", self.s.check, a["id"], "general", 1, True, "looked", "codex")
        self.s.report(a["id"], "general", 1, "delivered", "seen", "claude")
        self.refused("Another agent", self.s.check, a["id"], "general", 1, True, "fine", "claude")
        self.assertEqual(self.s.check(a["id"], "general", 1, True, "clicked it too", "codex")["reports"][0]["checked_by"], "codex")
        again = self.s.report(a["id"], "general", 1, "delivered", "changed once more", "claude")
        self.assertEqual(again["reports"][0]["checked_by"], "")  # the look was at the old work
        self.assertEqual(self.s.check(a["id"], "general", 1, False, "fails with 150 channels", "codex")["reports"][0]["state"], "not_delivered")
        self.s.report(a["id"], "general", 1, "delivered", "fixed", "claude")
        self.assertEqual(self.s.reject(a["id"], "general", 1, "not this")["reports"][0]["state"], "not_delivered")

    def test_newer_decision(self):
        a = self.add(1, scope="channel")
        self.refused("fewer places", self.s.replace, a["id"], self.add(2, "make it rich")["id"])
        c = self.add(3, "make it very rich", scope="channel")
        self.assertEqual(len(self.s.lasting("general")), 2)  # likeness alone replaces nothing
        self.refused("newer", self.s.replace, c["id"], a["id"])
        self.s.replace(a["id"], c["id"])
        self.assertEqual([r["id"] for r in self.s.lasting("general")], [c["id"]])
        self.refused("was replaced", self.s.report, a["id"], "general", 9, "delivered", "x", "claude")

    def test_two_agents_take_down_the_same(self):
        ids, m = set(), said(1, "keep it simple")

        def one(name):
            for _ in range(20):
                ids.update(r["id"] for r in self.s.add(m, [point("keep it simple", "form")], name))
        threads = [threading.Thread(target=one, args=(n,)) for n in ("claude", "codex")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((len(ids), len(self.s.of_request("general", 1))), (1, 1))

    def test_restart_channels_and_damage(self):
        a, b = self.add(1, scope="channel"), self.add(2, channel="work", scope="channel")
        self.s.set_scope(b["id"], "everywhere")
        self.s.report(b["id"], "general", 1, "delivered", "seen", "claude")
        self.s.report(a["id"], "general", 1, "delivered", "seen", "claude")
        self.s.rename_channel("general", "main")
        self.assertEqual(self.s.get(b["id"])["reports"][0]["channel"], "main")
        self.s.delete_channel("work")
        again = ExpectationStore(str(self.path))
        self.assertEqual([r["id"] for r in again.lasting("main")], [a["id"]])
        self.assertEqual(again.lasting("general"), [])  # a new channel with the old name starts empty
        raw = json.loads(self.path.read_text())
        raw["points"][0].update(scope="galaxy", kind="?", reports=[{"state": "done"}, 7])
        self.path.write_text(json.dumps(raw))
        row = ExpectationStore(str(self.path)).get(a["id"])
        self.assertEqual((row["reports"], row["scope"], row["kind"]), ([], "task", "do"))
        self.path.write_text('{"points": [')
        self.assertEqual(ExpectationStore(str(self.path)).lasting("main"), [])
        self.assertTrue(list(self.path.parent.glob("expectations.json.damaged-*")))

    def test_limits_and_speed(self):
        rows = [dict(id=n + 1, message_id=n, channel="general", by="c", words=f"word{n} panel stays open", when=f"panel {n}", kind="keep",
                     scope="channel" if n < 100 else "task", reports=[], created=n, updated=n) for n in range(KEEP)]
        self.path.write_text(json.dumps({"points": rows}))
        s = ExpectationStore(str(self.path))
        s.add(said(9000, "one more"), [point("one more", "more")], "c")
        self.assertEqual((len(s._rows), len(s.lasting("general"))), (KEEP, 100))  # decisions outlive finished requests
        start = time.perf_counter()
        for _ in range(20):
            s.brief("general", "does the panel stay open when it is folded?")
        each = (time.perf_counter() - start) / 20
        print(f"brief from {KEEP} points: {each * 1000:.1f} ms")
        self.assertLess(each, .05)
        with self.assertRaises(ExpectationError):
            for n in range(MAX_LASTING + 1):
                self.add(n + 1, "a b c d", f"s{n}", channel="full", scope="channel")


if __name__ == "__main__":
    unittest.main()
