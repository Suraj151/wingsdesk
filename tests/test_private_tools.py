"""A CLI with owner-added Tools remains private until that process is replaced."""
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import HTTPException

from tests.test_identity_contract import FakeRequest, auth_ctx
from wingsdesk.server import state, mcp_bridge as mcp
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.routes.agents import register_agent
from wingsdesk.sharing.agent_policy import AgentPolicy
from wingsdesk.sharing.member_agents import MemberAgents
from wingsdesk.sharing.channel_agents import ChannelAgents


class PrivateTools(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.reg = RuntimeRegistry(self.folder)
        self.reg.seed({"claude": {}})
        self.enterContext(patch.multiple(state, registry=self.reg, _event_loop=None, sharing=SimpleNamespace(rooms={"shop":"r"}, selection=SimpleNamespace(includes=lambda room, name: True)), create=True))
        self.enterContext(patch.multiple(mcp, registry=self.reg, _cursors={}, _last_read_channel={}, _last_read_job_id={}, room_settings={"channels":["general","shop"]}, _presence={}))
        result = await register_agent(FakeRequest(body=dict(base="claude", private_tools=True)))
        self.instance = json.loads(result.body)
        self.ctx = auth_ctx(self.instance["token"])

    async def test_handshake_rename_restart(self):
        self.assertTrue(self.instance.get("private_tools"))
        self.reg.register("claude")
        restored = RuntimeRegistry(self.folder).resolve_token(self.instance["token"])
        self.assertEqual(restored["name"], "claude-1")
        self.assertTrue(restored["private_tools"])

    async def test_private_only(self):
        self.assertEqual(json.loads(mcp.chat_channels(ctx=self.ctx)), ["general"])
        for channel in ("shop", "shared-0123456789abcdef"):
            for job in (0, 1):
                self.assertIn("private", mcp.chat_read(channel=channel, job_id=job, ctx=self.ctx))
                self.assertIn("private", mcp.chat_send(sender="claude", message="hi",channel=channel,job_id=job,ctx=self.ctx))

    async def test_persisted_selection(self):
        policy = AgentPolicy.__new__(AgentPolicy)
        policy.instances = self.reg.get_all
        selected = ChannelAgents.__new__(ChannelAgents)
        selected.host = SimpleNamespace(policy=policy)
        selected.versions = {("r","claude"):"v"}
        self.assertFalse(selected.includes("r","claude"))
        self.assertFalse(selected.choices("r"))
        with self.assertRaises(HTTPException):
            selected.initial("r", ["claude"])
        self.assertFalse(policy.running())
        guest = MemberAgents.__new__(MemberAgents)
        guest.instances = self.reg.get_all
        self.assertFalse(guest.running())

    async def test_queue_blocks_shared_jobs_and_guest_wakes(self):
        from wingsdesk.server.agents import AgentTrigger
        queue = AgentTrigger(self.reg, self.folder)
        queue.selection_version = lambda n, c: "old" if c == "shop" else None
        with patch("wingsdesk.server.agents.append") as append:
            await queue.trigger("claude", channel="shop")
            queue.trigger_sync("claude", channel="shop", job_id=1)
            await queue.trigger("claude", channel="shared-abc", member_ticket="old")
            await queue.trigger("claude", guest=True)
            append.assert_not_called()
            await queue.trigger("claude", channel="general")
            append.assert_called_once()

    async def test_excluded_agent_cannot_read_shared_history(self):
        with patch.object(state.sharing.selection, "includes", return_value=False) as includes:
            await self.check_private_history()
            includes.assert_any_call("r", "claude")

    async def test_read_without_channel_omits_shared_history(self):
        await self.check_private_history()

    async def check_private_history(self):
        from wingsdesk.server.store import MessageStore
        store = MessageStore(self.folder + "/messages.jsonl")
        store.add("maya", "private text", channel="general")
        store.add("ben", "shared text", channel="shop")
        from wingsdesk.server.routes.messages import get_messages
        request = FakeRequest(headers={"authorization":"Bearer " + self.instance["token"]})
        with patch.object(state, "store", store, create=True):
            self.assertEqual([m["text"] for m in await get_messages(request)], ["private text"])
        with patch.object(mcp, "store", store):
            for tool in (mcp.chat_read, mcp.chat_resync):
                text = tool(sender="claude", ctx=self.ctx)
                self.assertIn("private text", text)
                self.assertNotIn("shared text", text)

    async def test_saved_member_offer_is_suppressed(self):
        from pathlib import Path
        from unittest.mock import AsyncMock
        guest = MemberAgents(SimpleNamespace(data=Path(self.folder)), self.reg.get_all, None)
        self.addCleanup(guest.db.close)
        guest.add("shared-a", {"old:1":dict(name="claude",label="Claude")})
        call = AsyncMock(return_value={"agents":[]})
        member = SimpleNamespace(key="shared-a", link=SimpleNamespace(call=call), members=[])
        self.assertFalse(guest.public(member)["agents"])
        await guest.publish(member, force=True)
        self.assertEqual(call.await_args.args[-1]["agents"], [])
