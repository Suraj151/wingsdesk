"""Sessions as a person controls them: options, rounds, other channels, a channel of their own, pause, skip, writing in between."""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
import json
import tempfile
import unittest

from tests.test_session_choices import setup_session, ask
from wingsdesk.server import session_setup, state
from wingsdesk.server.session_store import SessionStore, validate_session_template

TYPES = Path(__file__).resolve().parents[1] / "session_templates"


class Types(unittest.TestCase):
    def test_every_type_is_complete(self):
        types = [json.loads(f.read_text("utf-8")) for f in TYPES.glob("*.json")]
        self.assertEqual(len(types), 8)
        self.assertEqual(sorted(t["order"] for t in types), list(range(1, 9)))
        for t in types:
            self.assertEqual(validate_session_template(t), [], t["id"])
            self.assertTrue(t["gives"] and t["goal"])
            self.assertTrue(t["phases"][-1].get("is_output"), t["id"])
            self.assertEqual({r for p in t["phases"] for r in p["participants"]}, set(t["roles"]), t["id"])
            self.assertTrue(any(o["key"] == "rounds" for o in t["options"]), t["id"])

    def test_rounds_repeat_only_their_steps(self):
        t = {"id": "own", "name": "Own", "roles": ["a"], "rounds": [1, 2],
             "phases": [{"name": n, "participants": ["a"], "prompt": ""} for n in ("Present", "Critique", "Respond", "Synthesis")]}
        names = [p["name"] for p in session_setup.plan(t, 2)["phases"]]
        self.assertEqual(names, ["Present", "Critique · round 1", "Respond · round 1", "Critique · round 2", "Respond · round 2", "Synthesis"])
        self.assertEqual([p["name"] for p in session_setup.plan(t, 1)["phases"]], ["Present", "Critique", "Respond", "Synthesis"])
        self.assertEqual(len(t["phases"]), 4, "the type itself is not changed")

    def test_a_name_for_its_own_channel(self):
        from wingsdesk.server.settings import _CHANNEL_NAME_RE
        taken = []
        for goal in ("Should we use SQLite?", "Should we use SQLite?", "", "日本語", "shared-x", "-" * 40, "a" * 400, "<img src=x>"):
            name = session_setup.own_name({"name": "Debate"}, goal, taken)
            self.assertRegex(name, _CHANNEL_NAME_RE)
            self.assertNotIn(name, taken)
            taken.append(name)


class Choices(unittest.TestCase):
    TYPE = {"name": "T", "options": [{"key": "focus", "label": "Look most at", "choices": ["Everything", "Bugs"]},
                                      {"key": "rounds", "label": "Rounds", "choices": ["1", "2", "3"]}, {"key": "what", "label": "What"}]}

    def setUp(self):
        for name, value in dict(jobs=Mock(get=lambda i: {"id": 7, "title": "Fix\nlogin"} if i == 7 else None),
                                rules=Mock(list_all=lambda: [{"id": 1, "text": "Use tabs", "status": "active"}, {"id": 2, "text": "Old", "status": "archived"}]),
                                room_settings={"channels": ["general", "launch", "ideas"]}).items():
            p = patch.object(state, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(session_setup.refs, "workspaces", lambda channel: [{"id": "w1", "name": "shop"}])
        p.start()
        self.addCleanup(p.stop)

    def test_names_come_from_this_computer(self):
        found, rounds = session_setup.resolve(self.TYPE, dict(
            options=dict(focus="Bugs", rounds="3", what="the last\ncommit", other="x"), workspace="w1", job=7, rules=[1],
            channels=["launch", "launch", "general"], own_channel=True, name="ignored"), "general")
        self.assertEqual(rounds, 3)
        self.assertEqual(found, dict(options=[dict(label="Look most at", value="Bugs"), dict(label="What", value="the last commit")],
                                     workspace=dict(id="w1", name="shop"), job=dict(id=7, title="Fix login"), rules=["Use tabs"],
                                     channels=["launch"], origin="general"))
        told = "\n".join(session_setup.brief(found))
        for part in ("LOOK MOST AT: Bugs", "#shop", "workspace=w1", "job_id=7", "Use tabs", "#launch"):
            self.assertIn(part, told)

    def test_strange_input(self):
        for raw in (None, [], "x", {"options": []}, {"options": {"rounds": "99", "focus": ["x"], "what": 5}}):
            found, rounds = session_setup.resolve(self.TYPE, raw, "general")
            self.assertEqual((rounds, found["options"]), (1, [dict(label="Look most at", value="Everything")]))
        for raw in ({"workspace": "gone"}, {"workspace": {"id": 1}}, {"job": 8}, {"job": "7"}, {"job": True}, {"rules": [2]}, {"rules": ["1"]}, {"rules": "1"},
                    {"channels": ["gone"]}, {"channels": "general"}, {"channels": ["general"] * 6}, {"channels": [["general"]]}):
            with self.subTest(raw), self.assertRaises(ValueError):
                session_setup.resolve(self.TYPE, raw, "general")


class Control(unittest.TestCase):
    """asker (claude), then finisher (codex)."""

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store, self.messages, self.engine, self.trigger, self.pending = setup_session(self.root, stack)
        self.id = self.store.get_active("general")["id"]

    def now(self):
        s = self.store.get(self.id)
        return s["state"], s["current_turn"]

    def due(self):
        while self.pending:
            self.pending.pop(0)()

    def prompt(self):
        return self.trigger.trigger_sync.call_args.kwargs["prompt"]

    def test_writing_in_between_reaches_the_next_agent_once(self):
        note = self.messages.add("Ben", "Please keep Windows 7")
        self.assertEqual(self.now(), ("waiting", 0))
        self.messages.add("claude", "Done")
        self.due()
        self.assertIn(f"#{note['id']}", self.prompt())
        self.engine.control(self.id, "ask")
        self.assertNotIn(f"#{note['id']}", self.prompt())

    def test_pause_keeps_an_answer_until_it_goes_on(self):
        self.engine.control(self.id, "pause")
        self.messages.add("claude", "Done")
        self.due()
        self.assertEqual((self.now(), self.trigger.trigger_sync.call_count), (("paused", 0), 1))
        self.engine.control(self.id, "continue")
        self.assertEqual(self.now(), ("waiting", 1))
        self.assertEqual(self.trigger.trigger_sync.call_args.args, ("codex",))

    def test_continue_without_an_answer_does_not_ask_twice(self):
        for action in ("pause", "pause", "continue", "continue"):
            self.engine.control(self.id, action)
        self.assertEqual((self.now(), self.trigger.trigger_sync.call_count), (("waiting", 0), 1))
        self.messages.add("claude", "Done")
        self.due()
        self.assertEqual(self.now(), ("waiting", 1))

    def test_an_answer_just_before_pause(self):
        self.messages.add("claude", "Done")  # its step follows a moment later
        self.engine.control(self.id, "pause")
        self.due()
        self.assertEqual(self.now(), ("paused", 0))
        self.engine.control(self.id, "continue")
        self.assertEqual(self.now(), ("waiting", 1), "the answer must not be lost")

    def test_skip(self):
        self.engine.control(self.id, "skip")
        self.assertEqual(self.now(), ("waiting", 1))
        self.messages.add("claude", "Too late")
        self.due()
        self.assertEqual(self.now(), ("waiting", 1))
        self.engine.control(self.id, "skip")
        self.assertEqual(self.store.get(self.id)["state"], "complete")
        self.assertIsNone(self.engine.control(self.id, "skip"))

    def test_skip_while_paused_or_asking(self):
        question = ask(self.messages)
        self.engine.control(self.id, "pause")
        self.engine.control(self.id, "skip")
        self.assertEqual(self.now(), ("waiting", 1))
        self.assertIsNone(self.store.get(self.id)["choice_message_id"])
        self.assertIsNotNone(question)

    def test_two_turns_in_a_row_count_twice(self):
        self.engine.end_session(self.id)
        self.id = self.engine.start_session("test", "two", {"asker": "claude", "finisher": "claude"}, "Ben")["id"]
        self.messages.add("claude", "First", channel="two")
        self.messages.add("claude", "Second thought", channel="two")
        self.due()
        self.assertEqual(self.now(), ("waiting", 1), "two messages of one turn are one answer")

    def test_late_answers(self):
        self.engine.end_session(self.id)
        self.id = self.engine.start_session("test", "general", {"asker": "claude", "finisher": "codex"}, "Ben",
                                            announce=lambda s: self.messages.add("system", "Phase", msg_type="session_phase"))["id"]
        self.assertIn("taken back", self.prompt())
        self.messages.add("claude", "About the old one")
        self.due()
        self.assertEqual(self.now(), ("waiting", 0))
        self.messages.add("claude", "About the new one")
        self.due()
        self.assertEqual(self.now(), ("waiting", 1))

    def test_a_marked_answer_counts_at_once(self):
        self.engine.end_session(self.id)
        self.id = self.engine.start_session("test", "general", {"asker": "claude", "finisher": "codex"}, "Ben",
                                            announce=lambda s: self.messages.add("system", "Phase", msg_type="session_phase"))["id"]
        self.messages.add("claude", "New", reply_to=self.messages.get_recent(1, channel="general")[0]["id"])
        self.due()
        self.assertEqual(self.now(), ("waiting", 1))

    def test_a_running_session_keeps_its_plan(self):
        self.engine.end_session(self.id)
        plan = session_setup.plan(self.store.get_template("test"))
        self.id = self.engine.start_session("test", "kept", {"asker": "claude", "finisher": "codex"}, "Ben", plan=plan)["id"]
        self.store._templates.clear()
        again = SessionStore(str(self.store._path))
        self.assertEqual(self.engine._plan(again.get(self.id))["phases"], plan["phases"])
        self.messages.add("claude", "Done", channel="kept")
        self.due()
        self.assertEqual(self.now(), ("waiting", 1))

    def test_past_results_follow_renames(self):
        self.store.change(self.id, setup=dict(origin="start", channels=["read", "x"]))
        self.messages.add("claude", "A")
        self.due()
        self.messages.add("codex", "Result")
        self.due()
        self.engine.control(self.id, "accept")
        self.store.rename_channel("start", "begin")
        self.store.rename_channel("read", "seen")
        found = self.store.past("begin")
        self.assertEqual([s["id"] for s in found], [self.id])
        self.assertEqual(found[0]["setup"], dict(origin="begin", channels=["seen", "x"]))
        self.assertEqual(self.store.past("start"), [])


if __name__ == "__main__":
    unittest.main()
