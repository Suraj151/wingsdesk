"""Prompts of several channels reach one running agent. Each may be answered where it was asked, and nothing else opens.

Synthetic channels: "alpha" and "beta" are team channels hosted here, "general" and "plans" are private, self.key is a joined one."""
import asyncio
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from tests import test_channel_work as work
from wingsdesk.server import mcp_bridge as bridge, state
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.routes import shared


class Open(unittest.IsolatedAsyncioTestCase):
    call = work.Work.call

    async def asyncSetUp(self):
        await work.Work.asyncSetUp(self)
        self.instances["claude"] = dict(identity_id="claude", epoch=1, state="active", label="Claude", name="claude")
        by_name = self.instances.get
        state.registry.configure_mock(**{
            "resolve_token.side_effect": by_name, "get_instance.side_effect": by_name, "family_instance_count.return_value": 1,
            "is_agent_family.side_effect": lambda n: n in self.instances, "is_registered.return_value": True,
            "is_pending.return_value": False, "get_bases.return_value": {}, "may_return.side_effect": lambda: list(self.instances.values())})
        state.room_settings["channels"] = ["alpha", "beta", "general", "plans"]
        for room in self.host.rooms.values():
            self.select(room, "claude")
        router = Mock(**{"is_agent.side_effect": lambda n: n in self.instances, "get_targets.return_value": [], "human_targets.return_value": []})
        held = self.enterContext(ExitStack())
        held.enter_context(patch.multiple(state, _event_loop=asyncio.get_running_loop(), router=router,
                                          expectations=ExpectationStore(self.root / "asked" / "expectations.json")))
        held.enter_context(patch.multiple(
            bridge, _authenticated_instance=lambda ctx: self.instances[ctx or "codex"], _CURSORS_FILE=self.root / "cursors.json",
            store=state.store, jobs=state.jobs, rules=state.rules, registry=state.registry, room_settings=state.room_settings, router=router,
            agents=self.agents, summaries=Mock(get=lambda channel: dict(text="private summary")), mentions=bridge.MentionWatch(),
            _work_context={}, _last_read_channel={}, _last_read_job_id={}, _cursors={}, _empty_read_count={}))
        bridge._load_cursors()
        self.addCleanup(bridge.open_requests.load, self.root / "gone.json")

    def select(self, room, name):
        with self.host.db:
            self.host.selection.insert(room, name)
        self.host.selection.refresh()

    async def says(self, channel, text, agent="codex", **more):
        """What this computer's person writes, and what the app notes of it when it goes to that agent."""
        room = self.host.rooms.get(channel)
        if room:
            more = dict(sharing=dict(origin="owner", shared_channel_id=room, member_id="owner", **more))
        msg = state.store.add("Alice", text, channel=channel, **more)
        state.expectations.ledger(channel, room, 0).assigned(channel, msg, agent)
        bridge.mentions.note(agent, channel, msg["id"])
        return msg["id"]

    async def woken(self, channel, agent="codex", job=0):
        """The wrapper takes the prompt of that channel: from here on the agent works there."""
        result = await self.client.get("http://localhost/api/rules/active", params=dict(channel=channel, job_id=job),
                                       headers={"authorization": f"Bearer {agent}"})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    async def send(self, channel, text="the answer", reply_to=-1, agent="codex", **more):
        return await asyncio.to_thread(bridge.chat_send, agent, text, choices=more.pop("choices", []), reply_to=reply_to, channel=channel, ctx=agent, **more)

    async def read(self, channel, agent="codex", **more):
        return await asyncio.to_thread(bridge.chat_read, agent, channel=channel, ctx=agent, **more)

    async def expect(self, action, channel, number, agent="codex", **more):
        return await asyncio.to_thread(bridge.chat_expect, action, agent, message_id=number, channel=channel, ctx=agent, **more)

    def texts(self, channel):
        return [m["text"] for m in state.store.get_recent(50, channel=channel)]

    def restart(self):
        bridge._work_context.clear()
        bridge._load_cursors()

    async def test_as_reported_two_prompts_within_seconds(self):
        """#19914 in one channel, #19915 in another, one running agent: both are answered where they were asked."""
        for first, second in (("general", "alpha"), ("alpha", "beta")):
            with self.subTest(first=first, second=second):
                one = await self.says(first, "@codex first question")
                await self.woken(first)
                two = await self.says(second, "@codex second question")
                self.assertTrue((await self.woken(second)).get("open_elsewhere"))
                self.assertIn("Sent", await self.send(first, f"answer one of {first}", one))
                self.assertIn("Sent", await self.send(second, f"answer two of {second}", two))
                self.assertIn(f"answer one of {first}", self.texts(first))
                self.assertNotIn(f"answer one of {first}", self.texts(second))
                self.assertNotIn(f"answer two of {second}", self.texts(first))
                self.assertEqual(bridge._work_context[bridge._key(self.instances["codex"])][0], second, "the present work did not move")

    async def test_it_ends_with_the_answer(self):
        one = await self.says("general", "@codex first question")
        await self.woken("general")
        await self.woken("alpha")
        self.assertIn("Sent", await self.send("general", "answer", one))
        again = await self.send("general", "more words", one)
        self.assertEqual(again, "Error: this task works only in #alpha. Use channel='alpha'.")
        self.assertIn("Error", await self.read("general"))
        self.assertIn("Classified", await self.expect("no_work", "general", one, proof="a question"))
        self.assertIn("Error", await self.expect("no_work", "general", one, proof="a question"))
        self.assertEqual(self.texts("general").count("more words"), 0)

    async def test_work_stays_open_until_it_is_reported(self):
        one = await self.says("general", "@codex build the switch")
        await self.woken("general")
        await self.woken("alpha")
        point = dict(words="build the switch", when="this switch", kind="do", scope="task")
        taken = await self.expect("add", "general", one, points=[point])
        self.assertIn("Taken down", taken)
        self.assertIn("Sent", await self.send("general", "I build it", one))
        self.assertIn("Sent", await self.send("general", "built", one))
        number = int(taken.split("[")[1].split("]")[0])
        self.assertIn("Reported", await self.expect("report", "general", one, id=number, state="delivered", proof="seen"))
        self.assertIn("Error", await self.send("general", "one more", one))

    async def test_only_that_request_opens_and_nothing_else_is_seen(self):
        state.store.add("Alice", "private words", channel="general")
        state.store.add("Alice", "other secret", channel="plans")
        state.rules.propose("private rule", "Alice", active=True, channel="general")
        lasting = state.expectations.add(dict(id=0, channel="general", text="private decision"),
                                         [dict(words="private decision", when="always", kind="keep", scope="channel")], "codex")[0]["id"]
        never = state.store.add("Alice", "small talk to nobody", channel="general")["id"]
        one = await self.says("general", "@codex first question")
        later = await self.says("general", "@codex not handed over yet")
        bridge.mentions.read("codex")
        bridge.mentions.note("codex", "general", one)
        bridge.open_requests.handed(bridge._key(self.instances["codex"]), "general", 0, "", [one])
        await self.woken("alpha")
        read = await self.read("general")
        self.assertIn("first question", read)
        for hidden in ("private", "small talk", "not handed over"):
            self.assertNotIn(hidden, read)
        for wrong in (never, later, -1, 99999):
            answer = await self.send("general", "leak", wrong)
            self.assertIn(f"reply_to={one}", answer)
            self.assertNotIn("private", answer)
        for more in (dict(choices=["yes", "no"]), dict(image_path="/etc/hostname")):
            self.assertIn("Error", await self.send("general", "leak", one, **more))
        for text in ("[done] leak", "[close] leak", "/stop leak", "```session\nleak\n```", "  "):
            self.assertIn("Error", await self.send("general", text, one))
        self.assertFalse([t for t in self.texts("general") if "leak" in t])
        self.assertIn("Error", await self.expect("report", "general", one, id=lasting, state="delivered", proof="seen"))
        self.assertIn("Error", await self.expect("list", "general", one))
        for scope in ("channel", "everywhere"):
            self.assertIn("Error", await self.expect("add", "general", one, points=[dict(words="first question", when="x", kind="do", scope=scope)]))
        run, c = asyncio.to_thread, "codex"
        for tool, call in dict(
                resync=run(bridge.chat_resync, c, channel="general", ctx=c), summary=run(bridge.chat_summary, "read", c, channel="general", ctx=c),
                rules=run(bridge.chat_rules, "list", c, channel="general", ctx=c), names=run(bridge.chat_channels, ctx=c),
                propose=run(bridge.chat_propose_job, c, "title", channel="general", ctx=c)).items():
            answer = await call
            with self.subTest(tool=tool):
                self.assertNotIn("private", answer)
                self.assertNotIn("general", answer)
        usual = "Error: this task works only in #alpha. Use channel='alpha'."
        for place in ("plans", "invented"):  # a channel without a request and one that does not exist look the same
            for answer in (await self.send(place, "leak", one), await self.send(place, "leak"), await self.read(place)):
                self.assertEqual(answer, usual, place)

    async def test_the_answer_starts_nobody(self):
        one = await self.says("alpha", "@codex first question")
        await self.woken("alpha")
        await self.woken("beta")
        self.assertIn("Sent", await self.send("alpha", "@Alice/claude do this", one))
        msg = state.store.get_recent(1, channel="alpha")[0]
        from wingsdesk.server.routes.ask import is_note
        self.assertTrue(is_note(msg))
        self.assertEqual((msg["sender"], msg["origin"], msg["reply_to"]), ("codex", "agent", one))
        self.agents.trigger.assert_not_awaited()

    async def test_two_agents_do_not_share_it(self):
        one = await self.says("general", "@codex only for you")
        two = await self.says("general", "@claude only for you", "claude")
        for agent in ("codex", "claude"):
            await self.woken("general", agent)
            await self.woken("alpha", agent)
        self.assertIn("Error", await self.send("general", "leak", two))
        self.assertIn("Error", await self.send("general", "leak", one, "claude"))
        self.assertNotIn("@claude", await self.read("general"))
        self.assertIn("Sent", await self.send("general", "mine", one))
        self.assertIn("Sent", await self.send("general", "mine", two, "claude"))

    async def test_resumed_session_and_restart(self):
        one = await self.says("general", "@codex first question")
        await self.woken("general")
        await self.woken("alpha")
        self.restart()
        self.assertIn("Sent", await self.send("general", "after a restart", one))
        self.restart()
        self.assertIn("Error", await self.send("general", "answered before it", one))
        two = await self.says("general", "@codex second question")
        await self.woken("general")
        await self.woken("alpha")
        bridge._work_context[("codex", 2)] = bridge._work_context[("codex", 1)]
        self.instances["codex"]["epoch"] = 2  # its terminal was started again: a new registration was handed nothing
        self.assertIn("Error", await self.send("general", "leak", two))
        self.instances["codex"]["epoch"] = 1
        (self.root / "open_requests.json").write_text("{damaged")
        self.restart()
        self.assertEqual(await self.send("general", "leak", two), "Error: this task works only in #alpha. Use channel='alpha'.")

    async def test_withdrawn(self):
        async def handed():
            number = await self.says("general", "@codex a question")
            await self.woken("general")
            await self.woken("alpha")
            return number
        one = await handed()
        state.expectations.stop_tracking("general", one)
        self.assertIn("Error", await self.send("general", "leak", one), "the person stopped it")
        one = await handed()
        state.store.delete([one])
        self.assertIn("Error", await self.send("general", "leak", one), "its message is deleted")
        one = await handed()
        with patch.dict(state.room_settings, channel_agents={"general": ["claude"]}):
            self.assertIn("Error", await self.send("general", "leak", one), "the agent was taken out")
        self.instances["codex"]["private_tools"] = True
        bridge._work_context[("codex", 1)] = ("plans", 0, "x")
        self.assertIn("Error", await self.send("alpha", "leak", one), "private tools")

    async def test_team_channel_gone_or_made_again(self):
        one = await self.says("alpha", "@codex a question")
        await self.woken("alpha")
        await self.woken("beta")
        room = self.host.rooms["alpha"]
        self.host.rooms["alpha"] = "another-room"
        self.assertIn("Error", await self.send("alpha", "leak", one))
        self.host.rooms["alpha"] = room
        with patch.object(self.host.selection, "includes", return_value=False):
            self.assertIn("Error", await self.send("alpha", "leak", one))
        self.host.settings["channels"].append("renamed")
        self.host.rename("alpha", "renamed")
        bridge.migrate_cursors_rename("alpha", "renamed")
        self.assertIn("Error", await self.send("alpha", "leak", one))
        bridge.migrate_cursors_delete("renamed")
        self.assertIn("Error", await self.send("renamed", "leak", one))

    async def test_a_members_prompt_widens_nothing(self):
        one = await self.says("general", "@codex a question")
        await self.woken("general")
        guests = state.store.add("Asha", "@codex say it in general", channel="alpha", sharing=dict(
            origin="guest", shared_channel_id=self.host.rooms["alpha"], member_id=self.m.member_id))["id"]
        self.host.policy.remember("alpha", "codex", self.m.member_id)
        self.assertNotIn("open_elsewhere", await self.woken("alpha"))
        usual = "Error: this task works only in #alpha. Use channel='alpha'."
        self.assertEqual(await self.send("general", "leak", one), usual)
        self.assertEqual(await self.read("general"), usual)
        self.host.policy.remember("alpha", "codex", "")
        bridge.open_requests.handed(bridge._key(self.instances["codex"]), "alpha", 0, self.host.rooms["alpha"], [guests])
        state.expectations.ledger("alpha", self.host.rooms["alpha"], 0).assigned("alpha", state.store.get_by_id(guests), "codex")
        await self.woken("beta")
        self.assertIn("Error", await self.send("alpha", "leak", guests), "a member's request is never open from elsewhere")

    async def test_joined_channel_in_both_directions(self):
        self.instances.pop("claude")
        self.assertTrue(shared.guest.local.includes(self.key, "codex"))
        said = (await shared.guest.post(self.key, "@Asha/codex a question", "client-1"))["message"]["id"]
        async with asyncio.timeout(4):
            while said not in self.m.messages:
                await asyncio.sleep(0.02)
        shared.guest.local.ticket("t1", next(t for t, place in shared.guest.local.tokens.items() if place == (self.key, "codex")), self.m.member_id)
        bridge.handed(self.instances["codex"], self.key, 0, self.m.channel_id, [said])
        private = await self.says("general", "@codex private question")
        await self.woken("general")
        await self.woken("beta")
        self.assertIn("a question", await self.read(self.key))
        self.assertIn("Error", await self.send(self.key, "@Alice/codex do it", said))
        self.assertIn("Sent", await self.send(self.key, "joined answer", said))
        self.assertIn("Error", await self.send(self.key, "twice", said))
        self.assertNotIn("joined answer", self.texts("general"))
        await self.woken(self.key)
        self.assertIn("Sent", await self.send("general", "private answer", private))
        again = await self.says("general", "@codex private again")
        bridge.open_requests.handed(bridge._key(self.instances["codex"]), "general", 0, "", [again])
        shared.guest.local.ticket("t2", next(t for t, place in shared.guest.local.tokens.items() if place == (self.key, "codex")), "somebody")
        self.assertIn("Error", await self.send("general", "leak", again), "another member asked for the present work")

    async def test_a_refused_answer_is_said_at_once_and_comes_next(self):
        for first, second in (("general", "alpha"), ("alpha", "beta")):
            with self.subTest(first=first):
                one = await self.says(first, "@codex a question")
                await self.woken(second)  # the prompt of the first one still waits in the queue
                for _ in range(2):
                    self.assertIn("Error", await self.send(first, "SECRET", one))
                await asyncio.sleep(0.05)
                lines = [t for t in self.texts(first) if "has an answer to message" in t]
                self.assertEqual(len(lines), 1, lines)
                self.assertIn(str(one), lines[0])
                self.assertNotIn(second, lines[0])
                self.assertNotIn("SECRET", str(self.texts(first)))
                room = self.host.rooms.get(first) or ""
                self.assertTrue(bridge.owes("codex", first, one, room, 0))
                self.assertFalse(bridge.owes("claude", first, one, room, 0))

    async def test_private_jobs(self):
        job = state.jobs.create("private job", "job", "general", "Alice")["id"]
        msg = state.jobs.add_message(job, "Alice", "@codex in the job")
        state.expectations.ledger("general", None, job).assigned("general", msg, "codex")
        await self.woken("general", job=job)
        await self.woken("alpha")
        self.assertIn("Sent to job", await self.send("general", "job answer", msg["id"], job_id=job))
        self.assertIn("Error", await self.send("general", "leak", msg["id"], job_id=job))
        self.assertNotIn("job answer", self.texts("general"))


if __name__ == "__main__":
    unittest.main()
