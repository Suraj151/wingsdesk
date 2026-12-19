import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch
from wingsdesk.server.channel_activity import Activity, detail, terminal_detail


class ChannelActivity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1234567890
        self.send = AsyncMock()
        self.a = Activity(self.send, lambda: self.now)

    async def asyncTearDown(self):
        if self.a.timer:
            self.a.timer.cancel()

    async def test_burst(self):
        for i in range(60):
            name = "a"+str(i)
            self.a.queued(name, "general")
            self.a.heartbeat(name, True)
        self.a.overview([dict(name="a0",state="tool",tool="Bash", args="private"),
                         dict(name="a1",state="approval",model_choice=True,approval="secret")])
        await asyncio.sleep(.07)
        self.send.assert_awaited_once()
        raw = self.send.await_args.args[0]
        self.assertNotIn("private",raw)
        self.assertNotIn("secret",raw)
        data = json.loads(raw)["data"]
        self.assertEqual(len(data),60)
        self.assertEqual(data["a0"]["activity"],"tool:command")
        self.assertEqual(data["a1"]["activity"],"waiting:model")
        self.assertEqual(data,json.loads(self.a.snapshot())["data"])
        self.a.finish("a1","general")
        self.a.overview([dict(name="a1",state="working")])
        self.assertNotIn("a1",self.a.rows)
        self.assertEqual(self.a.changed["a1"]["activity"],"idle")

    async def test_channel_scope_and_expiry(self):
        self.a.queued("c", "first")
        self.a.queued("c", "other")
        self.a.finish("c","first")
        self.a.heartbeat("c",True,"tool:private")
        self.assertEqual(self.a.rows["c"]["activity"],"thinking")
        self.assertEqual(self.a.rows["c"]["channel"],"other")
        self.now += 31
        self.a.expire({"c"})
        self.assertFalse(self.a.rows)

    async def test_hints(self):
        self.assertEqual(detail(dict(state="tool",tool="mcp__wingsdesk__chat_send")), "tool:chat")
        self.assertEqual(detail(dict(state="tool",tool="sensitive details")), "tool:other")
        self.assertEqual(terminal_detail("gemini","✦ Reading private.txt\nEsc to cancel"),"tool:read")
        self.assertIsNone(terminal_detail("codex","• Running something\nReady"))
        self.a.queued("c","test")
        self.a.heartbeat("c",True,"tool:edit")
        self.a.overview([dict(name="c",state="active")])
        self.assertEqual(self.a.rows["c"]["activity"],"tool:edit")
        self.a.overview([dict(name="c",state="limited")])
        self.a.heartbeat("c",True,"tool:command")
        self.assertEqual(self.a.rows["c"]["activity"],"waiting:limited")

    async def test_same_provider_cost(self):
        from wingsdesk.agents import overview
        rows = {f"agent{i}": {"base":"codex","registered_at":444} for i in range(60)}
        with patch("wingsdesk.agents.overview.read",return_value={}) as read, patch("wingsdesk.agents.overview.approvals.pending",return_value=None):
            out = overview.collect({"agents":{"codex":{"command":"codex"}}},rows,{})
            self.assertEqual(len(out["agents"]),60)
            self.assertEqual(out["agents"][0]["registered_at"],444)
            read.assert_called_once()
