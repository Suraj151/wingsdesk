"""Exercise the agent tool, persisted choice, and actual request targeting."""
import asyncio
import sqlite3
import threading
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from wingsdesk.server import mcp_bridge as bridge, state
from wingsdesk.server.router import Router
from wingsdesk.server.store import MessageStore
from wingsdesk.sharing.relay import targeted


class Cards(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.store = MessageStore(Path(root) / "messages")
        self.names = ["claude", "codex", "gemini"]
        self.host = SimpleNamespace(
            owner="Maya", store=self.store, rooms={"team": "r"}, agents=lambda: self.names,
            selection=SimpleNamespace(names=lambda room: self.names, includes=lambda room, name: True),
            db=SimpleNamespace(execute=lambda sql, args: [("remote",)]))
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(loop.close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(loop.call_soon_threadsafe, loop.stop)
        self.enterContext(patch.object(state, "_event_loop", loop))
        self.assertTrue(asyncio.run_coroutine_threadsafe(asyncio.sleep(0, True), loop).result(3))
        self.enterContext(patch.multiple(state, sharing=self.host, room_settings={"channels": ["general", "team"]}))
        self.enterContext(patch.multiple(
            bridge, store=self.store, registry=None, jobs=None, router=Router(self.names),
            room_settings=dict(channels=["general", "team"]), _work_context={},
            _authenticated_instance=lambda ctx: None, _resolve_tool_identity=lambda *a, **kw: ("claude", None),
            shared_destination=lambda c: c == "team", _private=lambda ctx: False,
            _reply_record=lambda *a, **kw: None, _still_open=lambda *a: "", _sent=lambda *a: "Sent"))

    def send(self, choice, channel="team", job_id=0):
        return bridge.chat_send("claude", "Who?", [choice, "No"], channel=channel, job_id=job_id)

    def answer(self, custom=None):
        card = self.store.get_recent()[-1]
        picked = custom or card["metadata"]["choices"][0]
        _, error = self.store.resolve_decision(card["id"], "Maya", picked, custom=custom is not None)
        self.assertIsNone(error)
        return self.store.get_recent()[-1]

    def test_bare_assignment_never_posted(self):
        for name, channel in (("Codex", "team"), ("remote", "team"), ("Codex", "general")):
            self.assertIn("Tag the intended agent", self.send(f"Yes: {name} writes, Claude reviews", channel))
        self.assertFalse(self.store.get_recent())

    def test_shared_two_agents(self):
        self.assertIn("Sent", self.send("Yes: @codex writes, @Maya/gemini checks"))
        row = self.answer()
        self.assertEqual(row["text"], "@claude Yes: @Maya/codex writes, @Maya/gemini checks")
        self.assertEqual(row["member_id"], "owner")
        for name in self.names:
            self.assertTrue(targeted(row["text"], "Maya", name, True))
        self.assertFalse(targeted(row["text"], "Ben", "codex"))

    def test_private_choice_and_typed_override(self):
        self.send("@codex writes", "general")
        self.assertEqual(self.answer()["text"], "@claude @codex writes")
        self.send("@codex writes")
        self.assertEqual(self.answer("No, Codex waits")["text"], "@claude No, Codex waits")
        self.send("No changes")
        self.assertTrue(targeted(self.answer("@Ben/remote check")["text"], "Ben", "remote"))

    def test_jobs_never_silently_drop_choices(self):
        for channel in ("team", "general"):
            self.assertIn("text only", self.send("@codex writes", channel, 12))
        self.assertFalse(self.store.get_recent())

    def test_literals_and_explicit_remote(self):
        self.send("Keep `codex` for @Ben/remote")
        self.assertEqual(self.answer()["text"], "@claude Keep `codex` for @Ben/remote")

    def test_private_removed_agent_is_not_a_handoff(self):
        with patch("wingsdesk.server.channel_agents.allowed", side_effect=lambda ch, n: n != "codex"):
            self.assertIn("Sent", self.send("Codex is absent", "general"))

    def test_same_target_after_qualification(self):
        result = bridge.chat_send("claude", "Who?", ["@codex", "@Maya/codex"], channel="team")
        self.assertIn("distinct", result)
        self.assertFalse(self.store.get_recent())

    def test_decline_does_not_address_the_other_choice(self):
        self.send("@codex writes")
        card = self.store.get_recent()[-1]
        _, error = self.store.resolve_decision(card["id"], "Maya", "No")
        self.assertIsNone(error)
        self.assertEqual(self.store.get_recent()[-1]["text"], "@claude No")

    def test_worker_sends_against_server_sqlite(self):
        async def exercise():
            with patch.object(state, "_event_loop", asyncio.get_running_loop()):
                db = sqlite3.connect(":memory:")
                try:
                    db.executescript("""
                        CREATE TABLE members(id, room);
                        CREATE TABLE offers(member, name);
                        INSERT INTO members VALUES (1, 'r'), (2, 'elsewhere');
                        INSERT INTO offers VALUES (1, 'remote'), (2, 'unknown');
                    """)
                    with patch.object(self.host, "db", db):
                        self.assertIn("Sent", await asyncio.to_thread(self.send, "@codex writes"))
                        self.assertIn("Tag the intended", await asyncio.to_thread(self.send, "remote writes"))
                        self.assertIn("Sent", self.send("unknown writes"))
                        for _ in range(10):
                            self.assertIn("Sent", await asyncio.to_thread(self.send, "@Ben/remote writes"))
                finally:
                    db.close()
        asyncio.run(exercise())

    def test_unavailable_loop_blocks_only_shared_cards(self):
        stopped = asyncio.new_event_loop()
        self.addCleanup(stopped.close)
        for loop in (None, stopped):
            with patch.object(state, "_event_loop", loop):
                self.assertIn("unavailable", self.send("@codex writes"))
                self.assertIn("Sent", self.send("@codex writes", "general"))
                self.assertIn("Sent", bridge.chat_send("claude", "Plain", [], channel="team"))
        self.assertFalse(any(m.get("type") == "decision" and m["channel"] == "team"
                             for m in self.store.get_recent()))

    def test_room_replaced_before_validation(self):
        schedule = asyncio.run_coroutine_threadsafe

        def replace_room(task, loop):
            self.host.rooms["team"] = "replacement"
            return schedule(task, loop)

        with patch.object(asyncio, "run_coroutine_threadsafe", replace_room):
            self.assertIn("unavailable", self.send("@codex writes"))
        self.assertFalse(self.store.get_recent())

    def test_room_changes_after_validation(self):
        validate = bridge._card_choices

        def replace_room(*args):
            result = validate(*args)
            self.host.rooms["team"] = "replacement"
            return result

        with patch.object(bridge, "_card_choices", replace_room):
            self.assertIn("changed", self.send("@codex writes"))
        self.assertFalse(self.store.get_recent())
