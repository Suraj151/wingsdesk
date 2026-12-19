"""Whose words let an agent close a job."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from wingsdesk.server import mcp_bridge
from wingsdesk.server.router import Router

JOB = {"id": 7, "title": "Fix cart totals", "status": "done"}


def said(**more):
    return {"sender": "maya", "text": "@codex close #Fix-cart-totals", "type": "chat", "timestamp": time.time(), "channel": "general",
            "metadata": {"refs": [{"type": "job", "id": 7, "name": "Fix cart totals"}]}, **more}


class WhoMayAsk(unittest.TestCase):
    def asked(self, *messages, thread=(), job=JOB, agent="codex"):
        with mock.patch.multiple(mcp_bridge, registry=None, router=Router(["claude", "codex"], default_mention="all"),
                                 jobs=SimpleNamespace(get_messages=lambda _: list(thread)), store=SimpleNamespace(get_recent=lambda _: list(messages))):
            return mcp_bridge._asked_to_close(agent, job)

    def test_a_person_of_this_computer(self):
        self.assertTrue(self.asked(said()))
        self.assertTrue(self.asked(said(member_id="owner", origin="human")), "the owner in a shared channel")
        self.assertTrue(self.asked(thread=[{"sender": "maya", "text": "@codex close this job", "timestamp": time.time()}]))

    def test_nobody_else(self):
        for why, message in (("a guest", said(member_id="m-123", origin="human")),
                             ("an agent", said(sender="claude")),
                             ("another member's agent", said(sender="helper", member_id="m-123", origin="agent")),
                             ("the owner's agent in a shared channel", said(sender="helper", member_id="owner", origin="agent")),
                             ("the app", said(sender="system", type="system")),
                             ("another agent was asked", said(text="@claude close #Fix-cart-totals")),
                             ("another job", said(metadata={"refs": [{"type": "job", "id": 8, "name": "x"}]})),
                             ("a workspace with the same number", said(metadata={"refs": [{"type": "workspace", "id": 7, "name": "x"}]})),
                             ("no tag", said(metadata={})),
                             ("two days ago", said(timestamp=time.time() - 2 * 86400)),
                             ("a joined channel", said(channel="shared-abc"))):
            with self.subTest(why):
                self.assertIsNone(self.asked(message))
        self.assertIsNone(self.asked(thread=[{"sender": "guest", "text": "@codex close this", "timestamp": time.time(), "member_id": "m-123", "kind": "person"}]))

    def test_used_up_when_opened_again(self):
        self.assertIsNone(self.asked(said(timestamp=time.time() - 60), job={**JOB, "reopened_at": time.time() - 30}))


if __name__ == "__main__":
    unittest.main()
