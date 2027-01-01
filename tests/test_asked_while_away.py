"""The writer was told "asked": the member's agent gets the request, also when its computer was away for a moment."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import FastAPI
import httpx

from tests.test_channel_delete_ways import Vault
from tests.sharing_room import Room, agent
from wingsdesk.agents import wrapper
from wingsdesk.server import state
from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.routes import rules
from wingsdesk.server.usage_pause import UsagePause
from wingsdesk.sharing.guest import Guest, Offline
from wingsdesk.sharing.member_agents import MemberAgents


class Away(Room):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.running = {"bot": agent("bot")}
        self.running["bot"]["home"] = "/work"
        self.asked = []
        self.data = self.home / "asha"
        self.enterContext(patch.dict(Vault.kept, clear=True))
        self.guest = await self.app()
        code = await self.invite()
        self.ben = await self.member(code, "Ben")
        self.key = (await self.guest.join(f"{self.url}/#{code}", "Asha", ["bot"]))["channel"]["key"]
        await self.live()
        offer = self.guest.local.rows(self.key)[0]["offer"]
        (await self.ben.post(f"agents/{offer}/request")).raise_for_status()
        m = self.guest.get(self.key)
        request = (await self.until(lambda: m.public()["requests"]))[0]["id"]
        await self.guest.local.change(m, "decide", id=request, allow=True)

    async def app(self):
        async def send(event):
            pass
        async def trigger(name, **entry):
            self.asked.append((name, entry))
        guest = Guest(self.data, send, vault=Vault)
        self.addAsyncCleanup(guest.close)
        guest.local = MemberAgents(guest, lambda: self.running, trigger)
        await guest.open()
        return guest

    async def live(self):
        m = self.guest.get(self.key)
        await self.until(lambda: self.guest.local.rows(self.key)[0]["offer"] and m.status == "live")

    async def ask(self, text="@asha/bot go", who=None):
        answer = await self.say(who or self.ben, text)
        answer.raise_for_status()
        return answer.json()

    def told(self):
        return self.store.get_recent(1, "one")[0].get("metadata", {}).get("asked")

    async def quiet(self):
        """Messages sent now have been read and no agent was asked by them."""
        m = self.guest.get(self.key)
        await self.ask("nobody is meant")
        last = m.last
        await self.until(lambda: m.status == "live" and m.last > last or "nobody is meant" in
                         [x["text"] for x in list(m.messages.values())[-1:]])
        await asyncio.sleep(.1)

    def gap(self):
        """The connection is gone until the returned function is called."""
        m = self.guest.get(self.key)
        async def lost(*a, **kw):
            raise Offline
        hold = patch.object(m.link, "call", lost)
        hold.start()
        m.link.cut = True
        def back():
            hold.stop()
            m.wake.set()
        return back

    async def away(self):
        back = self.gap()
        await self.ask("wakes the long poll")
        await self.until(lambda: self.guest.get(self.key).status == "offline", 30)
        return back

    async def test_asked_while_the_connection_was_gone(self):
        back = await self.away()
        await self.ask()
        self.assertEqual(self.told(), ["Asha/bot"])  # this is what Ben's page shows
        back()
        await self.until(lambda: self.asked)
        await self.quiet()
        self.assertEqual([n for n, _ in self.asked], ["bot"])
        again = await self.away()  # the same message is not handed over twice
        again()
        await self.quiet()
        self.assertEqual(len(self.asked), 1)

    async def test_asked_while_the_app_was_closed(self):
        await self.guest.close()
        await self.ask()
        self.assertEqual(self.told(), ["Asha/bot"])
        self.guest = await self.app()
        await self.live()
        await self.until(lambda: self.asked)
        await self.guest.close()
        self.guest = await self.app()
        await self.live()
        await self.quiet()
        self.assertEqual(len(self.asked), 1)

    async def test_asked_in_the_moment_the_agent_was_restarted(self):
        bot = self.running.pop("bot")
        await self.ask()
        self.assertEqual(self.told(), ["Asha/bot"])
        await self.quiet()
        self.assertEqual(self.asked, [])
        self.running["bot"] = dict(bot, epoch=2)
        await self.until(lambda: self.asked, 30)
        self.assertEqual(len(self.asked), 1)

    async def test_a_permission_that_ended_meanwhile_counts(self):
        back = await self.away()
        await self.ask()
        m = self.guest.get(self.key)
        with self.guest.local.db:
            self.guest.local.db.execute("DELETE FROM approved")
        back()
        await self.until(lambda: m.status == "live")
        await self.quiet()
        self.assertEqual(self.asked, [])

    async def test_a_deleted_request_is_not_handed_over(self):
        self.running.pop("bot")
        await self.ask()
        await self.quiet()
        found = self.store.get_recent(2, "one")[0]
        self.store.delete([found["id"]])
        m = self.guest.get(self.key)
        await self.until(lambda: m.gone)
        self.running["bot"] = agent("bot") | {"home": "/work"}
        await self.quiet()
        await self.quiet()
        self.assertEqual(self.asked, [])

    async def test_other_words_of_the_time_away_wake_nobody(self):
        back = await self.away()
        await self.ask("the bot was good")
        await self.ask("bot, asha/bot and @asha are names")
        back()
        await self.until(lambda: self.guest.get(self.key).status == "live")
        await self.quiet()
        self.assertEqual(self.asked, [])


class Paused(Away):
    """A request of a member that waited longer than its ticket is valid: for the end of the usage limit, here."""

    async def waited(self):
        await self.ask()
        await self.until(lambda: self.asked)
        name, entry = self.asked.pop()
        clock = SimpleNamespace(now=time.time())
        def make():
            registry = Mock(is_registered=lambda n: True, get_instance=lambda n: {})
            agents = AgentTrigger(registry, str(self.data))
            agents.pause = UsagePause(self.data, clock=lambda: clock.now)
            return agents
        agents = make()
        agents.pause.limit("bot", clock.now + 5 * 3600)
        channel = entry.pop("channel")
        self.assertTrue(agents.trigger_sync(name, channel=channel, **entry))
        await self.guest.close()
        self.guest = await self.app()
        await self.live()
        agents = make()
        clock.now += 5 * 3600 + 1
        agents.release_due()
        self.path = self.data / "bot_queue.jsonl"
        self.row = json.loads(self.path.read_text())
        self.assertEqual(self.row["member_ticket"], entry["member_ticket"])

    async def hand_over(self):
        """What the agent's own program does with the line, with the app behind its route."""
        loop = asyncio.get_running_loop()
        def late(port, token, entry):
            work = self.guest.local.late("bot", entry["member_ticket"], entry.get("job_id"), entry["prompt"])
            asyncio.run_coroutine_threadsafe(work, loop).result(10)
        with patch.object(wrapper, "_late", late):
            selected = wrapper.checked(1, lambda: "")
            return [await asyncio.to_thread(selected, self.path, self.row) for _ in range(2)]

    async def test_it_is_checked_anew_and_gets_a_new_ticket(self):
        await self.waited()
        self.assertEqual(await self.hand_over(), [False, False])  # the old ticket is never valid again
        (name, entry), = self.asked
        self.assertNotEqual(entry["member_ticket"], self.row["member_ticket"])
        self.assertTrue(wrapper._selected_entry(self.path, entry))
        self.assertIn("were kept", entry["prompt"])
        self.assertFalse(await self.guest.local.late("bot", self.row["member_ticket"], None, ""))  # once
        self.assertFalse(await self.guest.local.late("other", entry["member_ticket"], None, ""))  # for this agent only
        self.assertEqual(len(self.asked), 1)

    async def test_without_the_permission_both_sides_are_told(self):
        await self.waited()
        with self.guest.local.db:
            self.guest.local.db.execute("DELETE FROM approved")
        await self.hand_over()
        self.assertEqual(self.asked, [])
        line = "Asha/bot did not get a request of Ben: the permission it was sent with no longer counts."
        self.assertEqual([m["text"] for m in self.store.get_recent(1, "one")], [line])
        await self.until(lambda: line in [m["text"] for m in self.guest.get(self.key).messages.values()])

    for _name in [n for n in vars(Away) if n.startswith("test_")]:
        locals()[_name] = None
    del _name


class OwnersAgent(Room):
    """The other direction: a member's request waits for an agent of this computer."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ben = await self.member(await self.invite(), "Ben")
        self.agent = await self.allow(self.ben)
        self.host = state.sharing
        self.trigger = AgentTrigger(Mock(is_registered=lambda n: True, get_instance=lambda n: {}), str(self.home))
        self.trigger.selection_version = lambda name, channel: self.host.selection.versions.get((self.host.rooms[channel], name), False)
        self.enterContext(patch.object(state, "agents", self.trigger))
        self.path = self.home / "claude_queue.jsonl"
        self.assertTrue(self.trigger.trigger_sync("claude", message="Guest Ben: shared request", channel="one", prompt="read it",
                                                  guest=True, asked_by=self.ben.id, asked_message=1))
        self.row = json.loads(self.path.read_text())
        app = FastAPI()
        app.include_router(rules.routes)
        self.app = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost"))

    async def late(self):
        with patch("wingsdesk.server.security._resolve_authenticated_agent", return_value=dict(name="claude")):
            return (await self.app.post("/api/rules/late", json=self.row)).json()

    def remove(self):
        with self.host.db:
            self.host.db.execute("DELETE FROM agent_access")

    async def test_access_taken_back_meanwhile_is_not_delivered_and_told_once(self):
        self.assertTrue(wrapper._selected_entry(self.path, self.row))
        self.remove()
        self.assertFalse(wrapper._selected_entry(self.path, self.row))
        before = self.path.read_text()
        for _ in range(3):
            self.assertFalse((await self.late())["again"])
        self.assertEqual(self.path.read_text(), before)
        told = [m["text"] for m in self.store.get_recent(50, "one") if "did not get" in m["text"]]
        self.assertEqual(told, ["Maya/claude did not get a request of Ben: the permission it was sent with no longer counts."])

    async def test_an_agent_started_anew_gets_it_once(self):
        """The list of permissions follows the agent's new registration only when the app looks at it."""
        for _ in range(3):
            await self.late()
        self.assertEqual(len(self.path.read_text().splitlines()), 2)

    async def test_no_answer_of_the_app_keeps_the_request(self):
        self.remove()
        selected = wrapper.checked(1, lambda: "")  # nobody listens on this port
        with self.assertRaises(OSError):
            selected(self.path, self.row)


if __name__ == "__main__":
    unittest.main()
