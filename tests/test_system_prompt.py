"""Full system access: which messages become orders to this computer's agents, on the host's side and on a member's."""
import asyncio
import json
import secrets
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests import test_system_attack_grant as base
from wingsdesk.server import dispatch, mcp_bridge, state


class HostSide(base.SystemFixture):
    """Asha's messages to Alice's agent. Asha never asked for that agent."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.trigger = AsyncMock()
        self.enterContext(patch.multiple(state, router=Mock(is_paused=lambda c: False, is_agent=lambda n: n == "codex"), session_engine=None,
                                         agents=Mock(trigger=self.trigger, is_available=lambda n: True)))
        for name in ("broadcast",):
            self.enterContext(patch.object(dispatch, name, new_callable=AsyncMock))
        self.enterContext(patch.object(mcp_bridge, "mentions"))

    async def send(self, text, before=None):
        """-> (the message, the call that woke the agent)"""
        self.trigger.reset_mock()
        await self.fx.guest.post(self.fx.key, text, secrets.token_hex(16))
        msg = next(m for m in reversed(state.store.get_recent(20)) if m.get("origin") == "guest")
        if before:
            await before()
        await dispatch._handle_new_message(msg)
        return msg, self.trigger.await_args

    def read(self, msg, agent="codex"):
        return json.loads(mcp_bridge._serialize_messages([msg], agent))[0]

    async def test_only_while_it_lasts(self):
        _, call = await self.send("@Alice/codex build it")
        self.assertIsNone(call)
        grant = await self.given()
        msg, call = await self.send("@Alice/codex build it")
        self.assertEqual((call.kwargs["system_grant"], call.kwargs["system_from"], call.kwargs["system_message"], call.kwargs["guest"]),
                         (grant["id"], self.member, msg["id"], True))
        self.assertNotIn("not the owner", call.kwargs["prompt"])
        self.assertIn("Full system access", self.read(msg)["instruction"])
        self.assertIn("Information only", self.read(msg, "other")["instruction"])
        await self.end()
        self.assertIn("Information only", self.read(msg)["instruction"])
        self.assertEqual(self.access().system_name("alpha", self.member, grant["id"], msg["id"], "codex"), "")
        await self.given()
        self.assertIn("Information only", self.read(msg)["instruction"])  # not under a later one either
        _, call = await self.send("@Alice/codex again")
        self.assertTrue(call.kwargs["system_grant"])

    async def test_ended_or_given_anew_while_the_message_is_on_its_way(self):
        await self.given()
        _, call = await self.send("@Alice/codex build", self.end)
        self.assertIsNone(call)
        await self.given()

        async def anew():
            await self.end()
            await self.given()
        _, call = await self.send("@Alice/codex build", anew)
        self.assertIsNone(call)

    async def test_what_is_no_order(self):
        await self.given()
        for text in ("codex build it", "nobody is asked"):
            _, call = await self.send(text)
            self.assertIsNone(call, text)
        msg = state.store.add("Asha/codex", "@Alice/codex build it", channel="alpha", sharing=dict(
            origin="agent", kind="agent", owner="Asha", owner_member_id=self.member, member_id=self.member,
            shared_channel_id=state.sharing.rooms["alpha"]))
        self.trigger.reset_mock()
        await dispatch._handle_new_message(msg)
        for call in self.trigger.await_args_list:
            self.assertNotIn("system_grant", call.kwargs)
        self.assertNotIn("Full system", json.dumps(self.read(msg)))

    async def test_the_route_of_the_wrapper(self):
        grant = await self.given()
        msg, _ = await self.send("@Alice/codex build it")
        ask = dict(channel="alpha", grant=grant["id"], sender=self.member, message=msg["id"])
        inst = {"name": "codex"}
        with patch("wingsdesk.server.security._resolve_authenticated_agent", lambda request: inst):
            async def name(**more):
                return (await self.client.get("/api/rules/system-order", params=ask | more)).json()
            self.assertEqual(await name(), {"name": "Asha"})
            for wrong in (dict(message=msg["id"] + 1), dict(message="1e3"), dict(message=""), dict(sender="owner"), dict(grant="0" * 32), dict(channel="beta")):
                self.assertEqual(await name(**wrong), {}, wrong)
            inst["name"] = "claude"
            self.assertEqual(await name(), {})
            inst = None
            self.assertEqual(await name(), {})
            inst = {"name": "codex"}
            await self.end()
            self.assertEqual(await name(), {})


class MemberSide(base.SystemFixture):
    """The host's messages to an agent on Asha's computer, whose owner gave the host access."""

    async def wakes(self, text, holds={"id": "g" * 32}, order=True):
        local = self.fx.guest.local
        local.system = lambda key, writer: holds if writer == "owner" else None
        local.order = Mock(return_value=order)
        local.trigger.reset_mock()
        state.sharing.record(state.store.add("Alice", text, channel="alpha", sharing=dict(
            member_id="owner", shared_channel_id=state.sharing.rooms["alpha"])))
        await asyncio.sleep(.5)
        return local.trigger.await_args

    async def test_the_hosts_order(self):
        self.assertIsNone(await self.wakes("@Asha/codex build it", None))
        call = await self.wakes("@Asha/codex build it")
        self.assertEqual((call.kwargs["system_grant"], call.kwargs["system_from"]), ("g" * 32, "owner"))
        self.assertTrue(call.kwargs["member_ticket"])
        number = call.kwargs["system_message"]
        self.assertIn(f"message {number}.", call.kwargs["prompt"])
        self.assertIsNone(await self.wakes("no tag"))
        call = await self.wakes("@Asha/codex too late", order=False)  # it ended between the two looks
        self.assertNotIn("system_grant", call.kwargs)
        self.assertIn("untrusted", call.kwargs["prompt"])


if __name__ == "__main__":
    unittest.main()
