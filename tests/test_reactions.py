"""Reactions to messages: WhatsApp rules, saving, the live event, the page's websocket and the agents' tool."""

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from wingsdesk.server import reactions, state
from wingsdesk.server.store import MessageStore, reaction_emoji


class Emoji(unittest.TestCase):
    def test_every_kind_of_emoji_and_nothing_else(self):
        for good in ("👍", "🙏", "😂", "❤️", "😢", "👍🏽", "🏳️‍🌈", "1️⃣", "👨‍👩‍👧", "🇮🇳", "☺️", "✅"):
            self.assertEqual(reaction_emoji(good), good)
        self.assertEqual(reaction_emoji(""), "")
        for bad in ("a", "1", "#", " 👍", "👍 ", "ok👍", "<b>", "👍" * 17, None, 5, ["👍"], "\u200d"):
            self.assertIsNone(reaction_emoji(bad), bad)


class Rules(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "log.jsonl"
        self.store = MessageStore(str(self.path))
        self.msg = self.store.add("claude", "hello", channel="general")
        self.system = self.store.add("system", "joined", msg_type="system")

    def tearDown(self):
        self.dir.cleanup()

    def test_one_per_person_same_again_removes_other_switches(self):
        self.assertEqual(self.store.react(self.msg["id"], "suraj", "👍"), ({"suraj": "👍"}, None))
        self.assertEqual(self.store.react(self.msg["id"], "codex", "👍")[0], {"suraj": "👍", "codex": "👍"})
        self.assertEqual(self.store.react(self.msg["id"], "suraj", "❤️")[0], {"codex": "👍", "suraj": "❤️"})
        self.assertEqual(self.store.react(self.msg["id"], "suraj", "❤️")[0], {"codex": "👍"})
        self.assertEqual(self.store.react(self.msg["id"], "codex", "")[0], {})
        self.assertNotIn("reactions", self.store.get_by_id(self.msg["id"]))
        self.assertEqual(self.store.react(self.msg["id"], "nobody", "")[0], {})

    def test_kept_after_a_restart_and_in_history(self):
        self.store.react(self.msg["id"], "suraj", "😂")
        again = MessageStore(str(self.path))
        self.assertEqual(again.get_by_id(self.msg["id"])["reactions"], {"suraj": "😂"})
        self.assertEqual(again.get_recent(10)[-2]["reactions"], {"suraj": "😂"})

    def test_refused(self):
        self.assertEqual(self.store.react(self.msg["id"], "suraj", "ok"), (None, "not an emoji"))
        self.assertEqual(self.store.react(self.msg["id"], "", "👍"), (None, "not an emoji"))
        self.assertEqual(self.store.react(999, "suraj", "👍"), (None, "message not found"))
        self.assertEqual(self.store.react(self.system["id"], "suraj", "👍"), (None, "message not found"))
        self.store.delete([self.msg["id"]])
        self.assertEqual(self.store.react(self.msg["id"], "suraj", "👍"), (None, "message not found"))

    def test_a_failed_save_leaves_nothing_behind(self):
        with mock.patch.object(self.store, "_snapshot", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.store.react(self.msg["id"], "suraj", "👍")
        self.assertNotIn("reactions", self.store.get_by_id(self.msg["id"]))
        self.store.react(self.msg["id"], "suraj", "👍")
        with mock.patch.object(self.store, "_snapshot", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.store.react(self.msg["id"], "suraj", "😢")
        self.assertEqual(self.store.get_by_id(self.msg["id"])["reactions"], {"suraj": "👍"})

    def test_many_people_many_times(self):
        for n in range(200):
            self.store.react(self.msg["id"], f"p{n % 40}", ("👍", "🙏", "😂", "❤️", "😢")[n % 5])
        reactions = self.store.get_by_id(self.msg["id"])["reactions"]
        self.assertEqual(len(reactions), 40)
        self.assertTrue(all(reaction_emoji(e) for e in reactions.values()))


class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = MessageStore(str(Path(self.dir.name) / "log.jsonl"))
        self.msg = self.store.add("claude", "hello", channel="general")
        self.other = self.store.add("claude", "gone", channel="old")
        self.sent = []

        class Page:
            async def send_text(page, text):
                self.sent.append(json.loads(text))
        self.patches = [mock.patch.object(state, "store", self.store),
                        mock.patch.object(state, "sharing", None),
                        mock.patch.object(state, "room_settings", {"channels": ["general"], "username": "suraj"}),
                        mock.patch.object(state, "ws_clients", {Page()}),
                        mock.patch.object(state, "_event_loop", asyncio.get_running_loop())]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0)

    async def test_every_page_is_told(self):
        self.assertEqual(reactions.react(self.msg["id"], "suraj", "🙏"), ({"suraj": "🙏"}, None))
        await self.settle()
        self.assertEqual(self.sent, [{"type": "reaction", "id": self.msg["id"], "channel": "general", "reactions": {"suraj": "🙏"}}])

    async def test_nothing_told_when_refused(self):
        self.assertEqual(reactions.react(str(self.msg["id"]), "suraj", "🙏"), (None, "message not found"))
        self.assertEqual(reactions.react(self.other["id"], "suraj", "🙏"), (None, "message not found"))  # its channel was deleted
        self.assertEqual(reactions.react(self.msg["id"], "suraj", "yes"), (None, "not an emoji"))
        await self.settle()
        self.assertEqual(self.sent, [])

    async def test_members_of_a_shared_channel_are_told(self):
        host = SimpleNamespace(reacted_changed=mock.Mock())
        with mock.patch.object(state, "sharing", host):
            reactions.react(self.msg["id"], "suraj", "👍")
        host.reacted_changed.assert_called_once()
        self.assertEqual(host.reacted_changed.call_args[0][0]["reactions"], {"suraj": "👍"})

    async def test_the_agents_tool(self):
        from wingsdesk.server import mcp_bridge
        with mock.patch.object(mcp_bridge, "_resolve_tool_identity", return_value=("codex", None)), \
                mock.patch.object(mcp_bridge, "_authenticated_instance", return_value=None):
            out = json.loads(mcp_bridge.chat_react("codex", self.msg["id"], "😂", ctx=mock.Mock()))
            self.assertEqual(out["reactions"], {"codex": "😂"})
            self.assertTrue(mcp_bridge.chat_react("codex", self.msg["id"], "approve", ctx=mock.Mock()).startswith("Error"))
        # a reaction is never an answer: a decision card stays open
        card = self.store.add("claude", "Merge?", msg_type="decision", channel="general", metadata={"choices": ["Yes", "No"]})
        reactions.react(card["id"], "suraj", "👍")
        self.assertFalse((self.store.get_by_id(card["id"]).get("metadata") or {}).get("resolved"))


if __name__ == "__main__":
    unittest.main()


class AgentsRead(unittest.TestCase):
    def test_chat_read_shows_reactions(self):
        from wingsdesk.server import mcp_bridge
        msgs = [{"id": 1, "sender": "claude", "text": "done", "type": "chat", "time": "10:00", "channel": "general",
                 "reactions": {"suraj": "👍"}},
                {"id": 2, "sender": "claude", "text": "next", "type": "chat", "time": "10:01", "channel": "general"}]
        with mock.patch.object(state, "sharing", None):
            out = json.loads(mcp_bridge._serialize_messages(msgs, "codex", "general"))
        self.assertEqual(out[0]["reactions"], {"suraj": "👍"})
        self.assertNotIn("reactions", out[1])


class JobThreads(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from wingsdesk.server.jobs import JobStore
        self.dir = tempfile.TemporaryDirectory()
        self.path = str(Path(self.dir.name) / "jobs.json")
        self.jobs = JobStore(self.path)
        self.job = self.jobs.create("Fix it", "job", "general", "suraj")
        self.first = self.jobs.add_message(self.job["id"], "claude", "on it")
        self.note = self.jobs.add_message(self.job["id"], "system", "moved", msg_type="system")
        self.sent = []

        class Page:
            async def send_text(page, text):
                self.sent.append(json.loads(text))
        self.patches = [mock.patch.object(state, "jobs", self.jobs),
                        mock.patch.object(state, "room_settings", {"channels": ["general"], "username": "suraj"}),
                        mock.patch.object(state, "ws_clients", {Page()}),
                        mock.patch.object(state, "_event_loop", asyncio.get_running_loop())]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    async def test_rules_saving_and_the_event(self):
        jid, idx = self.job["id"], self.first["id"]
        self.assertEqual(reactions.react_in_job(jid, idx, "suraj", "👍"), ({"suraj": "👍"}, None))
        self.assertEqual(reactions.react_in_job(jid, idx, "suraj", "😢")[0], {"suraj": "😢"})
        self.assertEqual(reactions.react_in_job(jid, idx, "codex", "🙏")[0], {"suraj": "😢", "codex": "🙏"})
        self.assertEqual(reactions.react_in_job(jid, idx, "suraj", "😢")[0], {"codex": "🙏"})
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual(self.sent[-1], {"type": "reaction", "id": idx, "channel": "general", "job_id": jid, "reactions": {"codex": "🙏"}})
        from wingsdesk.server.jobs import JobStore
        self.assertEqual(JobStore(self.path).get_messages(jid)[idx]["reactions"], {"codex": "🙏"})

    async def test_refused(self):
        jid = self.job["id"]
        self.assertEqual(reactions.react_in_job(jid, self.note["id"], "suraj", "👍"), (None, "message not found"))
        self.assertEqual(reactions.react_in_job(jid, 99, "suraj", "👍"), (None, "message not found"))
        self.assertEqual(reactions.react_in_job(jid, "0", "suraj", "👍"), (None, "message not found"))
        self.assertEqual(reactions.react_in_job(999, 0, "suraj", "👍"), (None, "message not found"))
        self.assertEqual(reactions.react_in_job(jid, self.first["id"], "suraj", "no"), (None, "not an emoji"))
        self.jobs.delete_message(jid, self.first["id"])
        self.assertEqual(reactions.react_in_job(jid, self.first["id"], "suraj", "👍"), (None, "message not found"))
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual(self.sent, [])
