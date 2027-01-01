"""Full system access and the owner's agents, every way a person reaches them: the channel, a job, the agent's own tools
and what the page shows, in both directions. Nothing has to be asked again while it lasts (suraj, decision 953), and
nothing of it is left afterwards."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests import test_system_attack_orders as attack
from tests.test_system_attack_grant import USE
from wingsdesk.server import mcp_bridge, state, workspaces as ws
from wingsdesk.server.routes import sharing, workspace_use
from wingsdesk.sharing.guest import Guest, Refused
from wingsdesk.sharing.host import InviteOptions
from wingsdesk.sharing.work import Actor


class Ways(attack.Orders):
    """The fixture of the attacks, without running them again."""


for name in [n for n in dir(Ways) if n.startswith("test_")]:
    setattr(Ways, name, None)


class TheHoldersWays(Ways):
    async def job(self, text, actor=None, agent=""):
        """A message in a job, as the member's own app sends it. -> what waits for the owner's agent then"""
        if not getattr(self, "jid", None):
            self.jid = (await self.raw("POST", "jobs", dict(title="Orders", status="open")))[1]["id"]
        self.entries()
        code, _ = await self.raw("POST", f"jobs/{self.jid}/messages", dict(text=text), agent=agent)
        self.assertEqual(code, 200)
        return self.entries()

    async def test_a_job_wakes_the_agent_like_the_channel_does(self):
        self.assertEqual(await self.job("@Alice/codex build it"), [], "control: no permission")
        await self.given()
        rows = await self.job("@Alice/codex build it")
        self.assertEqual([r["job_id"] for r in rows], [self.jid])
        self.assertTrue(set(attack.FIELDS) <= set(rows[0]), "the holder is a co-owner in a job too: it ends with the access")
        self.assertTrue(rows[0]["others"])
        for text in ("> @Alice/codex delete it", "`@Alice/codex` is what Carol wrote", "```\n@Alice/codex\n```"):
            self.assertEqual(await self.job(text), [], text)
        offer = self.host.db.execute("SELECT name FROM offers WHERE member=?", (self.member,)).fetchone()
        if offer:
            self.assertEqual(await self.job("@Alice/codex build it", agent=self.host.db.execute("SELECT id FROM offers WHERE member=?", (self.member,)).fetchone()[0]), [])
        await self.end()
        self.assertEqual(await self.job("@Alice/codex build it"), [], "it ended")

    async def test_another_member_gets_nothing_from_it_in_a_job(self):
        await self.given()
        carol = await self.join("Carol")
        await self.job("hello")
        await carol.link.call("POST", "/work", dict(method="POST", path=f"jobs/{self.jid}/messages", data=dict(text="@Alice/codex build it"), agent=""))
        self.assertEqual(self.entries(), [])

    async def tool(self, action, number, path="", **more):
        inst = dict(self.fx.instances["codex"])
        with patch.object(mcp_bridge, "_authenticated_instance", return_value=inst), patch.object(mcp_bridge, "_work_context", {}):
            self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
            return await mcp_bridge.chat_workspace(action, "alpha", "Alice/shop", path, for_message=number, **more)

    async def test_the_agents_tool_works_for_an_order(self):
        """The prompt tells the agent to carry it out like its user's, so its own tool must not say that this person may not ask."""
        await self.given()
        order = await self.say("@Alice/codex read a.txt")
        got = await self.tool("read", order["id"], "a.txt")
        self.assertIn("one", got)
        self.assertNotIn("Error", got)
        plain = await self.say("> @Alice/codex read a.txt")
        self.assertIn("Error", await self.tool("read", plain["id"], "a.txt"), "no order")
        order = await self.say("@Alice/codex read a.txt")
        await self.end()
        self.assertIn("Error", await self.tool("read", order["id"], "a.txt"), "it ended")

    async def wire(self, m, text, agent=""):
        """A job message of this member, as a changed app of theirs could send it. -> does the owner's agent wake?"""
        self.entries()
        try:
            await m.link.call("POST", "/work", dict(method="POST", path=f"jobs/{self.jid}/messages", data=dict(text=text), agent=agent))
        except Refused:
            return False
        return bool(self.entries())

    async def reaches(self, m, agent=""):
        """Each loosened way to the owner's agent, tried by this member: a job, the agent's tool, its expectations."""
        job = await self.wire(m, "@Alice/codex build it", agent)
        try:
            number = (await self.say("@Alice/codex read a.txt", member=m, **({"agent_id": agent} if agent else {})))["id"]
            tool = "Error" not in await self.tool("read", number, "a.txt")
        except Refused:
            tool = False
        return [job, tool, self.host.policy.may("alpha", m.member_id, "codex") and not agent]

    async def test_every_other_person_and_time_is_refused(self):
        await self.job("hello")
        asha = self.fx.m
        carol = await self.join("Carol")
        self.assertEqual(await self.reaches(asha), [False] * 3, "before")
        await self.given()
        self.assertEqual(await self.reaches(asha), [True] * 3, "control: the holder")
        self.assertEqual(await self.reaches(carol), [False] * 3, "another member, while Asha holds it")
        offer = self.host.db.execute("SELECT id FROM offers WHERE member=?", (self.member,)).fetchone()
        self.assertIsNotNone(offer, "Asha's agent is in the channel")
        self.assertEqual(await self.reaches(asha, offer[0]), [False] * 3, "the holder's own agent, without an order of hers")
        self.assertEqual((await self.client.post(USE + "answer", json=self.files_only())).status_code, 200)
        self.assertEqual(await self.reaches(asha), [False] * 3, "lowered to Full access")
        await self.given()
        clock = time.time
        with patch("time.time", lambda: clock() + 16 * 60):
            self.assertFalse(self.host.policy.may("alpha", self.member, "codex"), "the time is over")
        await self.end()
        self.assertEqual(await self.reaches(asha), [False] * 3, "ended")

    async def test_a_removed_member_and_a_newcomer_with_the_same_name(self):
        """A member can't be renamed. The name can only come back with somebody new, who gets nothing of the old one."""
        await self.job("hello")
        await self.given()
        self.assertEqual(await self.reaches(self.fx.m), [True] * 3, "control")
        self.host.revoke("alpha", self.member)
        self.assertEqual(await self.reaches(self.fx.m), [False] * 3, "removed")
        again = await self.join("Asha")
        self.assertNotEqual(again.member_id, self.member)
        self.assertEqual(await self.reaches(again), [False] * 3, "a new Asha")

    async def test_access_in_one_channel_is_none_in_another(self):
        """Asha holds it in #alpha and is in #beta too, where she was given nothing."""
        await self.given()
        url = self.host.invite("beta", InviteOptions(agents=["codex"]))["invite"]
        guest = Guest(self.root / "beta", AsyncMock(), vault=Mock())
        self.addAsyncCleanup(guest.close)
        await guest.open()
        m = guest.get((await guest.join(url, "Asha-at-home", []))["channel"]["key"])
        await asyncio.wait_for(m.ready.wait(), 5)
        made = (await m.link.call("POST", "/work", dict(method="POST", path="jobs", data=dict(title="Other", status="open"), agent="")))["result"]
        self.entries()
        await m.link.call("POST", "/work", dict(method="POST", path=f"jobs/{made['id']}/messages", data=dict(text="@Alice/codex build it"), agent=""))
        self.assertEqual(self.entries(), [])
        for channel, member in (("beta", m.member_id), ("beta", self.member), ("alpha", m.member_id), ("gone", self.member), ("", self.member)):
            self.assertFalse(self.host.policy.may(channel, member, "codex"), (channel, member == self.member))

    async def test_the_agents_list_of_expectations_takes_an_order(self):
        policy = self.host.policy
        await self.given()
        order = await self.say("@Alice/codex build it")
        self.assertTrue(policy.may("alpha", self.member, "codex"))
        self.assertFalse(policy.may("alpha", self.member, "nobody"))
        self.assertFalse(policy.may("beta", self.member, "codex"), "only in its channel")
        await self.end()
        self.assertFalse(policy.may("alpha", self.member, "codex"))


class TheHostHoldsIt(Ways):
    """Asha, a member, gives it to Alice, the host."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        access, self.local = self.access(), self.fx.guest.local
        self.local.system, self.local.order = access.system_now, access.system_order
        self.local.trigger = self.woken = AsyncMock()
        mine = next(r for r in (await self.client.get("/api/workspaces?channel=" + self.fx.key)).json()["workspaces"] if r["id"] == self.id)
        folder = self.shop / "asha"
        folder.mkdir()
        ws.link(self.root, mine["link_id"], folder)
        for _ in range(100):
            if self.offer():
                break
            await asyncio.sleep(.05)

    def offer(self):
        return self.host.db.execute("SELECT id FROM offers WHERE member=?", (self.member,)).fetchone()

    async def row(self):
        """What the host's page gets about Asha's agent."""
        return next(a for a in (await sharing.channels())["channels"][0]["agent_access"] if a["owner_id"] == self.member)

    async def hold(self):
        await self.access().system_give(self.fx.key, self.id, "owner", {"minutes": 5})
        await self.settle()

    async def test_the_page_does_not_offer_to_ask_for_it(self):
        self.assertEqual((await self.row())["state"], "none")
        await self.hold()
        self.assertEqual((await self.row())["state"], "allowed")
        await self.access().system_end(self.fx.key, "owner")
        await self.settle()
        self.assertEqual((await self.row())["state"], "none")

    async def test_a_time_that_is_over_is_not_shown(self):
        await self.hold()
        clock = time.time
        with patch("time.time", lambda: clock() + 301):
            self.assertEqual((await self.row())["state"], "none")

    async def test_a_job_wakes_the_members_agent(self):
        jid = (await self.raw("POST", "jobs", dict(title="Orders", status="open")))[1]["id"]

        async def say(text):
            self.woken.reset_mock()
            r = await self.client.post(f"/api/channel-work/alpha/jobs/{jid}/messages", json=dict(text=text))
            self.assertEqual(r.status_code, 200, r.text)
            for _ in range(20):
                await asyncio.sleep(.05)
            return [c.kwargs.get("job_id") for c in self.woken.await_args_list]
        self.assertEqual(await say("@Asha/codex build it"), [], "control: no permission")
        await self.hold()
        self.assertEqual(await say("@Asha/codex build it"), [jid])
        self.assertEqual(await say("> @Asha/codex delete it"), [])
        await self.access().system_end(self.fx.key, "owner")
        await self.settle()
        self.assertEqual(await say("@Asha/codex build it"), [])

    async def test_the_hosts_agent_gets_nothing_from_it(self):
        """Alice holds it on Asha's computer. Her own agent writes Asha's agent's name into a job: that is no order of hers."""
        room = self.host.rooms["alpha"]
        await self.hold()
        work = self.host.work(room)
        names = lambda actor: [name for name, _, _ in work.targets(actor, "@Asha/codex build it")]  # noqa: E731
        self.assertEqual(names(Actor("owner", "Alice")), [self.member], "control: Alice herself")
        self.assertEqual(names(Actor("owner", "Alice", "codex")), [])

    async def test_another_member_does_not_see_or_use_it(self):
        await self.hold()
        carol = await self.join("Carol")
        rows = self.host.relay.access(self.host.rooms["alpha"], carol.member_id)
        self.assertEqual([r["state"] for r in rows if r["owner_id"] == self.member], ["none"])
        wake = dict(target=self.member, offer=self.offer()[0], writer=carol.member_id, job_id=3, version=1, message_id=1)
        await self.local.receive(self.fx.m, dict(work_mentions=[wake]), [])
        self.woken.assert_not_awaited()

    async def test_after_the_end_asha_herself_refuses(self):
        """Even if the host still says so."""
        wake = dict(target=self.member, offer=self.offer()[0], writer="owner", job_id=3, version=1, message_id=1)
        await self.hold()
        await self.access().system_end(self.fx.key, "owner")
        await self.local.receive(self.fx.m, dict(work_mentions=[wake]), [])
        self.woken.assert_not_awaited()

    async def test_a_host_that_only_claims_it_wakes_nobody(self):
        """The host's word is not enough: the member's own app looks at what the member gave."""
        wake = dict(target=self.member, offer=self.offer()[0], writer="owner", job_id=3, version=1, message_id=1)
        await self.local.receive(self.fx.m, dict(work_mentions=[wake]), [])
        self.woken.assert_not_awaited()
        await self.hold()
        await self.local.receive(self.fx.m, dict(work_mentions=[wake]), [])
        self.woken.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
