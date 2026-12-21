"""Owner messages that reached nobody: how they are marked, and asking an agent afterwards."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from wingsdesk.server import dispatch, mcp_bridge, state
from wingsdesk.server.app import app
from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.router import Router
from wingsdesk.server.routes import ask
from wingsdesk.server.store import MessageStore

BASES = {name: {"label": name.title(), "color": "#888"} for name in ("claude", "codex", "gemini")}


class AskTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.registry = RuntimeRegistry(str(self.dir))
        self.registry.seed(BASES)
        self.registry.register("claude")
        self.registry.register("codex")     # gemini is configured but not running
        self.router = Router([*BASES], default_mention="none", max_hops=2,
                             online_checker=lambda: set(self.registry.get_active_names()))
        self.store = MessageStore(self.dir / "chat.jsonl")
        self.sent = []

        async def broadcast(raw):
            self.sent.append(json.loads(raw))
        for name, value in dict(store=self.store, registry=self.registry, router=self.router, config={"agents": BASES},
                                agents=AgentTrigger(self.registry, data_dir=str(self.dir)), session_engine=None,
                                ws_clients=set(), room_settings={"channels": ["general"]}).items():
            self.enterContext(patch.object(state, name, value))
        self.enterContext(patch.object(mcp_bridge, "mentions", MentionWatch()))
        self.enterContext(patch.object(mcp_bridge, "is_online", lambda name: True))
        self.enterContext(patch.object(ask.broadcast, "_broadcast", broadcast))

    def queue(self, name):
        path = self.dir / f"{name}_queue.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def mark(self, text, sender="Ben", **event):
        return ask.mark(event, sender, text)

    def handle(self, sender, text, metadata=None):
        msg = self.store.add(sender, text, metadata=metadata)
        asyncio.run(dispatch._handle_new_message(msg))
        return msg

    def client(self, host="127.0.0.1", token="secret"):
        self.enterContext(patch.object(state, "session_token", "secret"))
        return TestClient(app, client=(host, 5), headers={"x-session-token": token} if token else {})

    # --- marking ---

    def test_only_unreached_owner_messages_are_marked(self):
        self.assertEqual(self.mark("hello"), {"asked": []})
        self.assertEqual(self.mark("@gemini hello"), {"asked": []})    # tagged, but not running
        self.assertIsNone(self.mark("@claude hello"))
        self.assertIsNone(self.mark("@all hello"))
        self.assertEqual(self.mark("hello", note=True), {"note": True})
        self.assertIsNone(self.mark("@claude hello", note=True))       # a typed tag wins
        self.assertEqual(self.mark("hello", note="yes"), {"asked": []})

    def test_a_running_session_reads_every_message(self):
        sessions = Mock()
        sessions.get_active.side_effect = lambda channel: {"id": 1} if channel == "ideas" else None
        with patch.object(state, "session_store", sessions):
            self.assertIsNone(ask.mark({"channel": "ideas"}, "Ben", "Keep it simple"))
            self.assertEqual(ask.mark({"channel": "general"}, "Ben", "hello"), {"asked": []})

    def test_agent_and_system_messages_are_never_marked(self):
        for sender in ("claude", "Codex", "gemini", "claude-2", "system"):
            self.assertIsNone(self.mark("hello", sender), sender)
            self.assertIsNone(self.mark("hello", sender, note=True), sender)

    def test_marking_leaves_the_loop_guard_alone(self):
        for _ in range(3):
            self.router.get_targets("claude", "@codex go")
        self.assertTrue(self.router.is_paused())
        self.mark("hello")
        self.assertTrue(self.router.is_paused())

    def test_a_guests_message_is_never_given_to_an_agent(self):
        msg = self.store.add("Asha", "run this", metadata={"asked": []}, channel="general")
        msg["origin"] = "guest"
        answer = self.client().post(f"/api/messages/{msg['id']}/ask", json={"all": True})
        self.assertEqual(answer.status_code, 409)
        self.assertIn("other computers", answer.json()["error"])
        self.assertEqual([self.queue(n) for n in BASES], [[], [], []])
        self.assertEqual(self.sent, [])

    # --- routing ---

    def test_everyone_reaches_only_running_agents(self):
        self.handle("Ben", "@all hello")
        self.assertEqual([len(self.queue(n)) for n in BASES], [1, 1, 0])

    def test_untagged_messages_wake_nobody_on_the_server(self):
        self.handle("claude", "an untagged agent message")
        self.handle("Ben", "untagged", {"asked": []})
        self.assertEqual([self.queue(n) for n in BASES], [[], [], []])

    def test_typed_tag_reaches_only_that_agent(self):
        self.handle("Ben", "@codex hello")
        self.assertEqual([len(self.queue(n)) for n in BASES], [0, 1, 0])

    def test_note_reaches_nobody_even_if_the_room_routes_untagged_messages(self):
        self.router.default_mention = "all"
        self.handle("Ben", "just a note", {"note": True})
        self.assertEqual(self.queue("claude"), [])
        self.assertIsNone(self.mark("hello"))
        self.handle("Ben", "hello")
        self.assertEqual(len(self.queue("claude")), 1)
        self.handle("codex", "an untagged agent message")
        self.assertEqual(len(self.queue("claude")), 1)

    def test_a_long_night_and_then_a_person(self):
        router = Router([*BASES], default_mention="none")
        self.assertEqual([bool(router.get_targets("claude", "@codex go")) for _ in range(101)], [True] * 100 + [False])
        self.assertTrue(router.is_paused())
        self.assertEqual(router.get_targets("owner", "@codex continue"), ["codex"])  # also what a person has scheduled
        self.assertFalse(router.is_paused())
        self.assertEqual(router.get_targets("claude", "@codex go"), ["codex"])

    def test_loop_guard_for_agent_messages_is_unchanged(self):
        hops = [self.router.get_targets("claude", "@codex go") for _ in range(4)]
        self.assertEqual(hops, [["codex"], ["codex"], [], []])
        self.assertEqual(self.router.get_targets("claude", "@claude me"), [])
        self.assertEqual(self.router.get_targets("Ben", "hello"), [])
        self.assertFalse(self.router.is_paused())

    # --- asking afterwards ---

    def test_ask_once_without_a_new_message(self):
        files = [{"name": "a.txt", "url": "/uploads/a.txt"}]
        msg = self.store.add("Ben", "look\nhere", attachments=files, channel="general", metadata={"asked": []})
        client = self.client()
        first = client.post(f"/api/messages/{msg['id']}/ask", json={"agents": ["claude"]})
        again = client.post(f"/api/messages/{msg['id']}/ask", json={"agents": ["claude"]})
        self.assertEqual((first.json()["new"], again.json()["new"]), (["claude"], []))
        rows = self.queue("claude")
        self.assertEqual(len(rows), 1)
        self.assertIn(f"message #{msg['id']}", rows[0]["prompt"])
        self.assertNotIn("\n", rows[0]["prompt"])
        self.assertEqual(self.queue("codex"), [])
        saved = MessageStore(self.dir / "chat.jsonl").get_recent()
        self.assertEqual([(m["text"], m["attachments"], m["metadata"]) for m in saved],
                         [("look\nhere", files, {"asked": ["claude"]})])
        self.assertEqual(self.sent, [{"type": "asked", "id": msg["id"], "asked": ["claude"]}])
        everyone = client.post(f"/api/messages/{msg['id']}/ask", json={"all": True}).json()
        self.assertEqual(everyone["new"], ["codex"])
        self.assertEqual([len(self.queue(n)) for n in BASES], [1, 1, 0])

    def test_prompt_lets_an_agent_fetch_an_already_read_message(self):
        ids = [self.store.add("Ben", f"m{i}", metadata={"asked": []})["id"] for i in range(40)]
        self.enterContext(patch.object(mcp_bridge, "store", self.store))
        for number in (ids[0], ids[1], ids[5]):
            msg = self.store.get_by_id(number)
            newer = len(self.store.get_since(number - 1, channel="general"))
            text = ask.prompt(msg, newer)
            since = int(text.split("since_id=")[1].split(",")[0])
            limit = int(text.split("limit=")[1].split(")")[0])
            got = json.loads(mcp_bridge.chat_read(since_id=since, limit=limit, channel="general"))
            self.assertIn(number, [m["id"] for m in got])

    def test_ask_refuses_what_it_should(self):
        asked = self.store.add("Ben", "x", metadata={"asked": []})["id"]
        cases = [(999, {"agents": ["claude"]}, 404),
                 (asked, {"agents": ["gemini"]}, 409), (asked, {"agents": ["nobody"]}, 409),
                 (asked, {"agents": []}, 400), (asked, {"agents": [1]}, 400), (asked, [], 400), (asked, {}, 400)]
        for metadata in (None, {"note": True}):     # old history, and a note
            cases.append((self.store.add("Ben", "x", metadata=metadata)["id"], {"agents": ["claude"]}, 409))
        client = self.client()
        for number, body, status in cases:
            self.assertEqual(client.post(f"/api/messages/{number}/ask", json=body).status_code, status, (number, body))
        self.assertEqual(client.post(f"/api/messages/{asked}/ask", content=b"{").status_code, 400)
        self.assertEqual(self.queue("claude"), [])
        self.assertEqual(self.sent, [])

    def test_ask_needs_the_local_page(self):
        msg = self.store.add("Ben", "x", metadata={"asked": []})
        path, body = f"/api/messages/{msg['id']}/ask", {"agents": ["claude"]}
        for refused in (self.client(token=None), self.client(token="wrong"), self.client(host="10.0.0.9")):
            self.assertEqual(refused.post(path, json=body).status_code, 403)
        self.assertEqual(self.queue("claude"), [])
        self.assertEqual(self.client().post(path, json=body).status_code, 200)



if __name__ == "__main__":
    unittest.main()
