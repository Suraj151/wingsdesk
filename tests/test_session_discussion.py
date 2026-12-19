"""A session has to be a real discussion: every idea is answered, a person's words are never the result, a person ends it."""
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wingsdesk.server import state
from wingsdesk.server import session_setup
from wingsdesk.server.session_engine import SessionEngine, settled
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.store import MessageStore


class Discussion(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.sessions = SessionStore(str(self.tmp / "runs.json"), str(ROOT / "session_templates"))
        self.messages = MessageStore(str(self.tmp / "log.jsonl"))
        registry = Mock()
        registry.is_registered.side_effect = lambda n: n in ("claude", "codex")
        self.trigger = Mock()
        self.engine = SessionEngine(self.sessions, self.messages, self.trigger, registry)

        class Now:  # the pause before the next turn, without waiting
            def __init__(self, delay, call, args): self.start = lambda: call(*args)
        stack.enter_context(patch("wingsdesk.server.session_engine.threading.Timer", Now))
        stack.enter_context(patch.object(state, "store", self.messages))
        stack.enter_context(patch.object(state, "session_store", self.sessions))
        stack.enter_context(patch.object(state, "room_settings", {"username": "maya", "channels": ["general", "ideas"]}))

    def start(self, kind="brainstorm", rounds=3, **cast):
        tmpl = self.sessions.get_template(kind)
        agents = ["codex", "claude"]
        who = {r: agents[i % 2] for i, r in enumerate(tmpl["roles"])} | cast
        return self.engine.start_session(kind, "ideas", who, "maya", "Better start page", {"origin": "general"}, session_setup.plan(tmpl, rounds))

    now = property(lambda self: self.sessions.get(1))
    prompt = property(lambda self: self.trigger.trigger_sync.call_args.kwargs["prompt"])
    asked = property(lambda self: self.trigger.trigger_sync.call_args.args[0])

    def say(self, text="words", who=None):
        return self.messages.add(who or self.asked, text, channel="ideas")

    def ideas(self):
        self.say("1. A tour"); self.say("1. A sample project")

    def test_every_agent_answers_before_the_result(self):
        self.start()
        self.ideas()
        self.assertEqual((self.now["current_phase"], self.asked), (1, "claude"))
        self.assertIn("HOW TO DISCUSS", self.prompt)
        self.assertIn("#0 codex, #1 claude", self.prompt)
        self.say("I agree with all.\nStill open: none")
        self.assertEqual(self.asked, "codex")
        self.say("Fine.\nStill open: none")
        self.assertEqual((self.now["current_phase"], self.now["round"]), (1, 2), "the first round never ends a discussion")
        self.say("codex 1 is settled.\n**Still open: none**"); self.say("Same here.\nStill open: None.")
        self.assertEqual(self.now["current_phase"], 2)
        self.assertNotIn("HOW TO DISCUSS", self.prompt)

    def test_an_open_point_goes_back_until_the_limit(self):
        self.start(rounds=3)
        self.ideas()
        for n in range(1, 4):
            self.assertEqual((self.now["current_phase"], self.now["round"]), (1, n))
            if n > 1:
                self.assertIn("Points are still open for claude", self.prompt)
            self.say("No.\nStill open: codex 1 is too slow"); self.say("Yes.\nStill open: none")
        self.assertEqual(self.now["current_phase"], 2)

    def test_words_of_a_person_never_become_the_result(self):
        """The case of #2810: the person asked both agents to think again, and that was published as the result."""
        self.start()
        self.ideas()
        for _ in range(4): self.say("Reason.\nStill open: none")
        draft = self.say("| idea | for | against |")
        self.assertEqual((self.now["state"], self.now["draft_message_id"]), ("review", draft["id"]))
        self.assertIsNone(self.now["output_message_id"])
        again = self.say("@all agents show it disabled instead, rethink this both of you", "maya")
        self.assertTrue(self.engine.takes("ideas", again["id"]))
        self.assertEqual((self.now["state"], self.now["current_phase"]), ("waiting", 1))
        told = []
        while self.now["current_phase"] == 1:
            told.append((self.asked, f"message #{again['id']}" in self.prompt))
            self.say("Better disabled, because it can be found.\nStill open: none")
        self.assertEqual(told, [("claude", True), ("codex", True)], "both answer it before a new result")
        better = self.say("New table")
        self.assertIsNone(self.now["output_message_id"])
        self.engine.control(1, "accept")
        self.assertEqual((self.now["state"], self.now["output_message_id"], self.now["result"]), ("complete", better["id"], "New table"))

    def test_a_person_in_the_last_round_is_still_answered_by_all(self):
        self.start(rounds=2)
        self.ideas()
        for _ in range(3): self.say("x\nStill open: none")
        self.say("What about phones?", "maya")  # codex was asked before this and has not seen it
        self.say("x\nStill open: none")
        self.assertEqual((self.now["current_phase"], self.now["round"]), (1, 3))
        for who in ("claude", "codex"):
            self.assertEqual(self.asked, who)
            self.assertIn("A PERSON WROTE", self.prompt)
            self.say("Phones: yes.\nStill open: none")
        self.assertEqual(self.now["current_phase"], 2)
        self.assertNotIn("A PERSON WROTE", self.prompt)

    def test_a_persons_own_turn_ends_with_a_click(self):
        self.start(first="maya")
        self.say("Wait, what is the goal again?", "maya")
        self.assertEqual(self.now["current_turn"], 0)
        self.engine.control(1, "done")
        self.assertEqual((self.now["current_turn"], self.asked), (1, "claude"))

    def test_discuss_more_without_words_and_wrong_moments(self):
        self.start()
        self.engine.control(1, "accept")
        self.engine.control(1, "done")
        self.assertEqual((self.now["state"], self.now["current_phase"], self.now["current_turn"]), ("waiting", 0, 0))
        self.ideas()
        for _ in range(4): self.say("x\nStill open: none")
        self.say("Result")
        self.assertIsNone(self.start(), "the channel is still busy while the result waits")
        self.engine.control(1, "discuss")
        self.assertEqual((self.now["state"], self.now["current_phase"]), ("waiting", 1))
        self.assertIn("WANTS MORE DISCUSSION", self.prompt)

    def test_result_survives_a_restart_while_it_waits(self):
        self.start()
        self.ideas()
        for _ in range(4): self.say("x\nStill open: none")
        self.say("Result")
        later = SessionStore(str(self.tmp / "runs.json"), str(ROOT / "session_templates"))
        self.assertEqual(later.get_active("ideas")["state"], "review")

    def test_a_deleted_channel_marks_the_card_for_good(self):
        self.start()
        self.ideas()
        for _ in range(4): self.say("x\nStill open: none")
        self.say("Result")
        self.engine.control(1, "accept")
        session_setup.give_back(self.now)
        card = self.messages.get_recent(1, channel="general")[0]
        self.assertEqual(session_setup.mark_deleted(), [])
        state.room_settings["channels"].remove("ideas")
        self.messages.delete_channel("ideas")
        self.assertEqual([c["id"] for c in session_setup.mark_deleted()], [card["id"]])
        state.room_settings["channels"].append("ideas")
        self.assertTrue(self.messages.get_by_id(card["id"])["metadata"]["deleted"])
        self.assertEqual(self.now["result"], "Result")

    def test_all_types_have_a_discussion_before_the_result(self):
        from wingsdesk.server.session_store import validate_session_template
        for tmpl in self.sessions.get_templates():
            with self.subTest(tmpl["name"]):
                talk = [i for i, p in enumerate(tmpl["phases"]) if p.get("talk")]
                out = [i for i, p in enumerate(tmpl["phases"]) if p.get("is_output")]
                self.assertEqual((len(talk), out), (1, [len(tmpl["phases"]) - 1]))
                self.assertEqual({r for p in tmpl["phases"] for r in p["participants"]}, set(tmpl["roles"]))
                self.assertGreater(len(set(tmpl["phases"][talk[0]]["participants"])), 1)

    def test_settled(self):
        for text in ("Still open: none", "x\n**Still open:** None.", "still open: nothing", "Still open: cost\nStill open: none"):
            self.assertTrue(settled(text), text)
        for text in ("", "I agree", "Still open: no proof yet", "Still open: none of my points was answered", "Still open: none\nStill open: speed", None):
            self.assertFalse(settled(text), text)


if __name__ == "__main__":
    unittest.main()
