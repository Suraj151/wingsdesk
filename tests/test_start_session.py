"""An agent starts a session only with a person's words, and once per request."""
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from wingsdesk.server import mcp_bridge, state
from wingsdesk.server.router import Router
from wingsdesk.server.session_engine import SessionEngine
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.store import MessageStore

ROOT = Path(__file__).resolve().parents[1]


class StartSession(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = MessageStore(str(Path(folder) / "log.jsonl"))
        self.sessions = SessionStore(str(Path(folder) / "runs.json"), templates_dir=str(ROOT / "session_templates"))
        self.called = []
        agents = SimpleNamespace(is_available=lambda n: True, trigger_sync=lambda *a, **k: self.called.append(a[0]))
        registry = mock.Mock()
        registry.get_active_names.return_value = ["claude", "codex"]
        registry.resolve_to_instances.side_effect = lambda n: [n]
        registry.is_agent_family.side_effect = lambda n: n in ("claude", "codex")
        self.engine = SessionEngine(self.sessions, self.store, agents, registry)
        self.enterContext(mock.patch.multiple(state, session_store=self.sessions, session_engine=self.engine, store=self.store,
                                              registry=registry, sharing=None, room_settings={"channels": ["general"]}))
        self.enterContext(mock.patch.multiple(mcp_bridge, store=self.store, registry=registry,
                                              router=Router(["claude", "codex"], default_mention="all"),
                                              _resolve_tool_identity=lambda sender, *a, **k: (sender, None)))

    def start(self, message, sender="codex", kind="bug-hunt", goal="Find mistakes in the jobs list"):
        return mcp_bridge.chat_start_session(sender, message["id"], kind, goal)

    def ask(self, text="@codex start a Bug Hunt on the jobs list", sender="maya", **more):
        return self.store.add(sender, text, channel="general", **more)

    def test_a_person_asked(self):
        asked = self.ask()
        self.assertIn("started in #general", self.start(asked))
        session = self.sessions.get_active("general")
        self.assertEqual((session["template_id"], session["started_by"], session["asked_in"]), ("bug-hunt", "maya", asked["id"]))
        told = next(m for m in self.store.get_recent(20) if m["type"] == "session_start")
        self.assertIn("codex started it because maya asked", told["text"])

    def test_one_request_starts_one(self):
        asked = self.ask()
        self.start(asked)
        self.engine.end_session(self.sessions.get_active("general")["id"])
        self.assertIn("already started", self.start(asked))

    def test_one_at_a_time(self):
        self.start(self.ask())
        self.assertIn("running in #general already", self.start(self.ask()))

    def test_nobody_else_can_ask(self):
        for why, message in (("an agent", self.ask(sender="claude")),
                             ("another agent was asked", self.ask("@claude start a Bug Hunt")),
                             ("a guest", self.ask() | {"member_id": "m-1", "origin": "human"}),
                             ("two hours ago", self.ask() | {"timestamp": time.time() - 7200}),
                             ("the app", self.ask() | {"type": "system"}),
                             ("a joined channel", self.ask() | {"channel": "shared-abc"})):
            with self.subTest(why), mock.patch.object(self.store, "get_by_id", return_value=message):
                self.assertIn("Not started", self.start(message))
        self.assertIn("Not started", mcp_bridge.chat_start_session("codex", 999, "debate", "x"))
        self.assertIsNone(self.sessions.get_active("general"))

    def test_words_for_mistakes(self):
        self.assertIn("bug-hunt", self.start(self.ask(), kind="party"))
        self.assertIn("goal", self.start(self.ask(), goal="  "))


if __name__ == "__main__":
    unittest.main()
