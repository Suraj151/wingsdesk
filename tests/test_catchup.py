"""Catch up after time away (owner #646, #648, #5198): Slack's "catch up" on unread, for agents.

An agent that was away from a place (usage limit, stopped, crashed, restarted, offline, taken out and added back,
or just quiet while others talked) gets a few words with its next wake-up there: read the gap with one call, post
a summary of at most 5 plain lines first, then answer. Nothing when nothing worth a summary happened."""
import json
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wingsdesk.agents import wrapper
from wingsdesk.server import catchup, mcp_bridge, state
from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.routes import rules as rules_route
from wingsdesk.server.store import MessageStore
from wingsdesk.server.usage_pause import UsagePause

HOUR = 3600


class Registry:
    def is_registered(self, name):
        return True

    def get_instance(self, name):
        return {}


class Selection:
    def __init__(self):
        self.out = set()

    def includes(self, room, name):
        return name not in self.out


class CatchUpTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = MessageStore(str(self.dir / "messages.jsonl"))
        self.jobs = JobStore(str(self.dir / "jobs.json"))
        self.now = time.time()
        self.store.add("suraj", "older history", channel="elsewhere", timestamp=self.now - 9 * HOUR)  # ids from 1
        catchup_marks = catchup.Marks(self.dir / "catchup_marks.json")
        self.enterContext(mock.patch.object(catchup, "marks", catchup_marks))
        self.enterContext(mock.patch.multiple(
            mcp_bridge, store=self.store, jobs=self.jobs, registry=None, router=None, _cursors={}, _job_seen={},
            _job_read_at={}, _last_read_channel={}, _last_read_job_id={}, _work_context={}, _roles={},
            _CURSORS_FILE=self.dir / "mcp_cursors.json", on_read=None))
        self.enterContext(mock.patch.object(mcp_bridge, "_save_roles", lambda: None))
        self.agents = AgentTrigger(Registry(), data_dir=str(self.dir))
        self.agents.pause = UsagePause(self.dir)
        self.sharing = SimpleNamespace(rooms={"team": "room-1"}, selection=Selection(), owner="suraj")
        self.enterContext(mock.patch.multiple(state, store=self.store, jobs=self.jobs, agents=self.agents,
                                              room_settings={}, sharing=None))

    # --- helpers -------------------------------------------------------------------------------------------------

    def say(self, sender, text, channel="general", ago=0):
        return self.store.add(sender, text, channel=channel, timestamp=self.now - ago)

    def read(self, agent="claude", channel="general", **kw):
        return mcp_bridge.chat_read(sender=agent, channel=channel, **kw)

    def post(self, agent, text, channel="general"):
        msg = self.store.add(agent, text, channel=channel)
        return mcp_bridge._sent(agent, msg, channel, f"Sent (id={msg['id']})")

    def note(self, agent="claude", channel="general", job=0, waiting=None):
        with mock.patch.object(catchup.time, "time", lambda: self.now):
            return rules_route._catch_up(agent, channel, job, waiting)

    def away(self, n=6, channel="general", start=2 * HOUR, sender="suraj"):
        """Others talk while the agent is away: n messages over the last `start` seconds."""
        rows = [self.say(sender if i % 2 else "codex", f"point {i} in {channel}", channel, ago=start - i * (start // n))
                for i in range(n)]
        return rows

    # --- the mark ------------------------------------------------------------------------------------------------

    def test_reading_sets_the_mark_and_nothing_new_means_no_catch_up(self):
        self.say("suraj", "hello")
        self.read()
        mark = catchup.marks.get("claude", "general")
        self.assertEqual(mark, self.store.last_id)
        self.assertEqual(self.note(), "")

    def test_never_here_means_no_catch_up(self):
        self.away()
        self.assertEqual(self.note(), "")  # its first read brings the recent messages anyway

    def test_gap_gives_exact_range_and_short_words(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        rows = self.away(6)
        self.say("suraj", "@claude what now?")
        text = self.note()
        self.assertIn(f"chat_read(channel='general', since_id={mark})", text)
        self.assertIn("#general", text)
        self.assertIn("7 new", text)
        self.assertIn("max 5 lines", text)
        self.assertIn("Then the latest mention", text)
        self.assertLessEqual(len(text.split()), 40, text)
        # The call in the words reads exactly the gap: nothing before the mark, nothing missing.
        got = json.loads(self.read(since_id=mark))
        self.assertEqual([m["id"] for m in got], [m["id"] for m in rows] + [self.store.last_id])

    def test_large_gap_names_the_limit_so_one_read_brings_it_all(self):
        self.read()
        self.say("suraj", "start")
        self.read()
        mark = self.store.last_id
        for i in range(45):
            self.say("suraj" if i % 2 else "codex", f"m{i}", ago=60)
        text = self.note()
        self.assertIn(f"since_id={mark}, limit=45)", text)
        self.assertEqual(len(json.loads(self.read(since_id=mark, limit=45))), 45)

    def test_first_post_clears_the_mark(self):
        self.say("suraj", "before")
        self.read()
        self.away()
        self.assertTrue(self.note())
        self.post("claude", "Catch-up: we chose B; open: tests; next: I run them.")
        self.assertEqual(self.note(), "")

    def test_reading_the_gap_clears_it_too(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        self.away()
        self.read(since_id=mark)
        self.assertEqual(self.note(), "")

    # --- thresholds: not noisy ---------------------------------------------------------------------------------

    def test_one_message_is_just_the_wake_up(self):
        self.say("suraj", "before", ago=3 * HOUR)
        self.read()
        self.say("suraj", "@claude please look", ago=2 * HOUR)
        self.assertEqual(self.note(), "")

    def test_a_few_quick_messages_in_an_active_channel_are_no_catch_up(self):
        self.read()
        self.say("suraj", "before")
        self.read()
        for i in range(5):
            self.say("suraj", f"quick {i}", ago=60 - i)
        self.assertEqual(self.note(), "")

    def test_many_quick_messages_are_a_catch_up(self):
        self.say("suraj", "before")
        self.read()
        for i in range(catchup.MANY):
            self.say("codex", f"quick {i}", ago=120 - i)
        self.assertIn(f"{catchup.MANY} new", self.note())

    def test_own_and_system_messages_do_not_count(self):
        self.say("suraj", "before", ago=3 * HOUR)
        self.read()
        self.say("system", "codex joined", ago=2 * HOUR)
        self.store.add("claude", "my own note", timestamp=self.now - HOUR)  # e.g. written by its other path
        self.say("suraj", "@claude hi")
        self.assertEqual(self.note(), "")

    # --- usage limit --------------------------------------------------------------------------------------------

    def test_usage_limit_pause_two_quick_messages_are_enough(self):
        self.say("suraj", "before")
        self.read()
        self.assertTrue(self.agents.pause.limit("claude", self.now + 600))
        self.say("codex", "we picked option B", ago=120)
        self.say("suraj", "@claude please continue", ago=60)
        self.agents.release("claude")
        self.assertIn("2 new", self.note())

    def test_usage_limit_with_nothing_new_has_no_summary(self):
        self.say("suraj", "before")
        self.read()
        self.agents.pause.limit("claude", self.now + 600)
        self.agents.release("claude")
        self.assertEqual(self.note(), "")

    def test_pausing_twice_keeps_the_oldest_mark(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        self.agents.pause.limit("claude", self.now + 600)
        self.away(3)
        self.agents.release("claude")
        self.agents.pause.agents["claude"]["released"] -= 10 * 60  # past the grace time
        self.agents.pause.limit("claude", self.now + 900)  # paused again before it caught up
        self.away(3)
        self.agents.release("claude")
        self.assertIn(f"since_id={mark})", self.note())
        self.assertIn("6 new", self.note())

    def test_kept_requests_ask_for_a_catch_up_in_each_place(self):
        self.agents.pause.limit("claude", self.now + 600)
        self.agents.trigger_sync("claude", "suraj: @claude fix A", channel="general")
        self.agents.trigger_sync("claude", "suraj: @claude fix B", channel="design")
        self.agents.release("claude")
        entry = json.loads((self.dir / "claude_queue.jsonl").read_text().splitlines()[0])
        self.assertIn("first post a plain catch-up there, max 5 lines", entry["prompt"])
        self.assertIn("Your usage limit has ended", entry["prompt"])

    # --- every way of being away ------------------------------------------------------------------------------

    def test_stopped_crashed_or_resumed_session_keeps_the_mark(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        mcp_bridge.purge_identity("claude")  # crash timeout or deregister: read positions are dropped
        self.away()
        self.assertIn(f"since_id={mark})", self.note())

    def test_app_restart_keeps_the_mark(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        self.away()
        with mock.patch.object(catchup, "marks", catchup.Marks(self.dir / "catchup_marks.json")):
            self.assertIn(f"since_id={mark})", self.note())

    def test_damaged_marks_file_starts_empty(self):
        (self.dir / "bad.json").write_text("{not json")
        self.assertEqual(catchup.Marks(self.dir / "bad.json").rows, {})

    def test_message_numbers_that_began_again_give_no_catch_up(self):
        catchup.marks.saw("claude", {"general": 10_000})
        self.away()
        self.assertEqual(self.note(), "")

    def test_quiet_while_others_talked_without_mentioning_it(self):
        self.say("suraj", "before")
        self.read()
        self.away(4, start=3 * HOUR)
        self.assertIn("4 new", self.note())

    def test_taken_out_and_added_back(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        state.room_settings["channel_agents"] = {"general": ["codex"]}
        self.away()
        self.assertEqual(self.note(), "")  # not in the channel: never woken there
        state.room_settings["channel_agents"] = {"general": ["codex", "claude"]}
        self.assertIn(f"since_id={mark})", self.note())

    def test_renamed_agent_and_channel_keep_their_marks(self):
        self.say("suraj", "before")
        self.read()
        mark = self.store.last_id
        self.enterContext(mock.patch.object(mcp_bridge, "mentions", mock.Mock()))
        with mock.patch("wingsdesk.server.channel_agents.rename_agent", return_value=False):
            mcp_bridge.migrate_identity("claude", "claude-1")
        self.assertEqual(catchup.marks.get("claude-1", "general"), mark)
        mcp_bridge.migrate_cursors_rename("general", "main")
        self.assertEqual(catchup.marks.get("claude-1", "main"), mark)
        mcp_bridge.migrate_cursors_delete("main")
        self.assertIsNone(catchup.marks.get("claude-1", "main"))

    # --- places --------------------------------------------------------------------------------------------------

    def test_two_channels_are_independent(self):
        self.say("suraj", "a")
        self.say("suraj", "b", channel="design")
        self.read(channel="general")
        self.read(channel="design")
        gm, dm = catchup.marks.get("claude", "general"), catchup.marks.get("claude", "design")
        self.away(5, channel="design")
        self.assertEqual(self.note(channel="general"), "")
        self.assertIn(f"chat_read(channel='design', since_id={dm})", self.note(channel="design"))
        self.away(3, channel="general")
        self.post("claude", "caught up in design", channel="design")
        self.assertEqual(self.note(channel="design"), "")
        self.assertIn(f"since_id={gm})", self.note(channel="general"))

    def test_reading_all_channels_at_once_marks_each(self):
        self.say("suraj", "a")
        self.say("suraj", "b", channel="design")
        self.read(channel="")
        self.assertEqual(catchup.marks.get("claude", "design"), self.store.last_id)
        self.assertEqual(catchup.marks.get("claude", "general"), self.store.last_id - 1)

    def test_hosted_team_channel_behaves_like_a_private_one(self):
        state.sharing = self.sharing
        for channel in ("general", "team"):
            self.say("suraj", "before", channel=channel)
            self.read(channel=channel)
        marks = {c: catchup.marks.get("claude", c) for c in ("general", "team")}
        for channel in ("general", "team"):
            self.away(4, channel=channel)
        for channel in ("general", "team"):
            text = self.note(channel=channel)
            self.assertIn(f"chat_read(channel='{channel}', since_id={marks[channel]})", text)
            self.assertNotIn("point", text)  # no message text: nothing private can reach a team prompt
        self.sharing.selection.out.add("claude")
        self.assertEqual(self.note(channel="team"), "")  # taken out of the team channel

    def test_joined_team_channel_has_no_local_history(self):
        catchup.marks.saw("claude", {"shared-0123456789abcdef": 1})
        self.assertEqual(self.note(channel="shared-0123456789abcdef"), "")

    def test_job_thread(self):
        job = self.jobs.create("Fix the cart", "task", "general", "maya", body="prices")["id"]
        self.jobs.add_message(job, "maya", "@claude start")
        mcp_bridge.chat_read(sender="claude", job_id=job)
        mark = catchup.marks.get("claude", f"job:{job}")
        self.assertEqual(mark, 0)
        mcp_bridge._job_seen.clear()  # a restart forgets the job read positions; the mark stays
        for i in range(3):
            self.jobs.add_message(job, "maya", f"more {i}", timestamp=self.now - HOUR + i)
        text = self.note(job=job)
        self.assertIn(f"job {job}", text)
        self.assertIn(f"chat_read(job_id={job}, since_id=-1)", text)
        self.assertEqual(self.note(job=0), "")  # the channel is a different place
        # Reading the gap, then the agent's first post there, end it.
        head, *rows = json.loads(mcp_bridge.chat_read(sender="claude", job_id=job, since_id=-1))
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.note(job=job), "")
        for i in range(3):
            self.jobs.add_message(job, "maya", f"again {i}", timestamp=self.now - HOUR + i)
        mark = catchup.marks.get("claude", f"job:{job}")
        self.assertIn(f"since_id={mark})", self.note(job=job))
        catchup.saw_job("claude", job, self.jobs.add_message(job, "claude", "summary")["id"])
        self.assertEqual(self.note(job=job), "")

    def test_job_read_reads_exactly_the_gap(self):
        job = self.jobs.create("T", "task", "general", "maya")["id"]
        for i in range(3):
            self.jobs.add_message(job, "maya", f"old {i}")
        mcp_bridge.chat_read(sender="claude", job_id=job)
        mark = catchup.marks.get("claude", f"job:{job}")
        for i in range(3):
            self.jobs.add_message(job, "maya", f"new {i}", timestamp=self.now - HOUR)
        since = int(re.search(r"since_id=(-?\d+)", self.note(job=job)).group(1))
        self.assertEqual(since, mark)
        head, *rows = json.loads(mcp_bridge.chat_read(sender="codex", job_id=job, since_id=since))
        self.assertEqual([m["text"] for m in rows], ["new 0", "new 1", "new 2"])

    def test_messages_already_in_the_wake_up_need_no_read_call(self):
        self.say("suraj", "before")
        self.read()
        self.away(3)
        text = self.note(waiting={"messages": "[...]", "last": self.store.last_id})
        self.assertIn("They are below.", text)
        self.assertNotIn("chat_read", text)

    def test_every_agent_kind_alike(self):
        self.say("suraj", "hi all", ago=3 * HOUR)
        for agent in ("claude", "codex", "gemini", "qwen", "kilo", "claude-2"):
            self.read(agent)
        self.away(4, sender="maya")
        for agent in ("claude", "codex", "gemini", "qwen", "kilo", "claude-2"):
            self.assertIn("Catch up first", self.note(agent), agent)

    def woken(self, channel="general", job=0):
        """The wake-up data the agent's own program fetches: /api/rules/active."""
        import asyncio
        from urllib.parse import urlencode
        from starlette.requests import Request
        request = Request({"type": "http", "method": "GET", "path": "/api/rules/active", "headers": [],
                           "query_string": urlencode(dict(channel=channel, job_id=job)).encode()})
        rules = mock.Mock()
        rules.active_list.return_value = {"epoch": 1, "rules": []}
        with mock.patch.object(state, "rules", rules), mock.patch(
                "wingsdesk.server.security._resolve_authenticated_agent", return_value={"name": "claude"}), mock.patch.multiple(
                mcp_bridge, bind_work=mock.Mock(), waiting_for=mock.Mock(return_value=None),
                expected=mock.Mock(return_value=""), get_all_roles=mock.Mock(return_value={})), mock.patch(
                "wingsdesk.server.task_context.describe", return_value={}), mock.patch.object(
                catchup.time, "time", lambda: self.now):
            return json.loads(asyncio.run(rules_route.get_active_rules(request)).body)

    def test_first_here_until_the_first_read_or_post(self):
        self.say("suraj", "hello")
        self.assertIs(self.woken()["first_here"], True)
        self.read()
        self.assertIs(self.woken()["first_here"], False)
        self.assertIs(self.woken("design")["first_here"], True)
        self.post("claude", "hi", channel="design")
        self.assertIs(self.woken("design")["first_here"], False)
        job = self.jobs.create("T", "task", "general", "maya")["id"]
        self.jobs.add_message(job, "maya", "@claude go")
        self.assertIs(self.woken(job=job)["first_here"], True)
        mcp_bridge.chat_read(sender="claude", job_id=job)
        self.assertIs(self.woken(job=job)["first_here"], False)

    def test_wake_up_data_carries_the_catch_up(self):
        self.say("suraj", "before")
        self.read()
        self.away()
        data = self.woken()
        self.assertIn("Catch up first", data["catch_up"])
        self.read()
        self.assertNotIn("catch_up", self.woken())

    def test_prompt_size(self):
        self.say("suraj", "before")
        self.read()
        self.away(30)
        text = self.note()
        self.assertLessEqual(len(text.split()), 40, text)
        self.assertLessEqual(len(text), 260, text)


class GuestTeamChannel(unittest.TestCase):
    """A team channel joined as a guest: the host's messages, host numbers, read through the shared route."""
    KEY = "shared-0123456789abcdef"

    def setUp(self):
        import asyncio
        from wingsdesk.server.routes import shared
        from wingsdesk.sharing.member_agents import MemberAgents
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(catchup, "marks", catchup.Marks(self.dir / "catchup_marks.json")))
        self.now = time.time()
        self.member = SimpleNamespace(status="live", member_id="m-asha", messages={}, agent_images=False)
        self.next = 500  # the host's numbers
        self.posted = []

        async def post(key, text, uid, files=(), reply_to=None, agent_id=None):
            msg = self.host("codex", text, kind="agent", owner_member_id="m-asha", owner="Asha")
            self.posted.append(msg)
            return {"message": msg}
        guest = SimpleNamespace(current=lambda key: self.member if key == self.KEY else None, post=post)
        local = MemberAgents.__new__(MemberAgents)
        local.guest, local.barred = guest, {}
        local.rows = lambda key: [{"registration": "i1:1", "offer": "o1", "name": "codex"}]
        local.includes = lambda key, name: name == "codex"
        local.running = lambda: {"i1:1"}
        local.allowed = lambda r, writer: False
        guest.local = local
        self.enterContext(mock.patch.object(shared, "guest", guest))
        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.loop.call_soon_threadsafe(self.loop.stop), thread.join(2), self.loop.close()))
        self.enterContext(mock.patch.object(state, "_event_loop", self.loop))
        self.enterContext(mock.patch.multiple(mcp_bridge, _authenticated_instance=lambda ctx: {
            "name": "codex", "identity_id": "i1", "epoch": 1}, _last_read_channel={}, _last_read_job_id={},
            _work_context={}, _private=lambda ctx: False))
        self.enterContext(mock.patch.object(state, "sharing", None))
        self.enterContext(mock.patch.object(state, "room_settings", {}))

    def host(self, sender, text, ago=0, **kw):
        msg = dict(id=self.next, sender=sender, text=text, kind=kw.pop("kind", "person"), channel=self.KEY,
                   member_id=kw.pop("member_id", "m-host"), timestamp=self.now - ago, time="10:00", type="chat", **kw)
        self.member.messages[self.next] = msg
        self.next += 3  # host numbers have gaps: other channels share them
        return msg

    def read(self, **kw):
        return json.loads(mcp_bridge.chat_read(channel=self.KEY, **kw))

    def note(self, job=0):
        with mock.patch.object(catchup.time, "time", lambda: self.now):
            return rules_route._catch_up("codex", self.KEY, job, None)

    def test_away_then_exact_gap_through_the_shared_read(self):
        self.host("suraj", "hello team", ago=4 * HOUR)
        self.read()
        mark = catchup.last_seen("codex", self.KEY)
        self.assertEqual(mark, 500)
        gap = [self.host("suraj" if i % 2 else "maya", f"secret plan {i}", ago=2 * HOUR - i * 60) for i in range(6)]
        text = self.note()
        self.assertIn(f"chat_read(channel='{self.KEY}', since_id={mark})", text)
        self.assertIn("6 new", text)
        self.assertNotIn("secret", text)  # never any message text in the words
        self.assertLessEqual(len(text.split()), 40)
        got = self.read(since_id=mark)
        self.assertEqual([m["id"] for m in got], [m["id"] for m in gap])
        self.assertEqual(self.note(), "")  # reading the gap ends it

    def test_first_post_clears_and_own_posts_do_not_count(self):
        self.host("suraj", "hello", ago=4 * HOUR)
        self.read()
        for i in range(3):
            self.host("maya", f"m{i}", ago=HOUR)
        self.assertTrue(self.note())
        self.assertIn("Sent", mcp_bridge.chat_send("codex", "Catch-up: ...", channel=self.KEY))
        self.assertEqual(catchup.last_seen("codex", self.KEY), self.posted[-1]["id"])
        self.assertEqual(self.note(), "")
        self.host("codex", "my own other line", ago=10, kind="agent", owner_member_id="m-asha", owner="Asha")
        self.host("maya", "one more", ago=5)
        self.assertEqual(self.note(), "")  # one message from others: just the wake-up

    def test_many_messages_name_the_shared_limit(self):
        self.host("suraj", "hello", ago=4 * HOUR)
        self.read()
        for i in range(150):
            self.host("maya", f"m{i}", ago=60)
        self.assertIn("limit=100)", self.note())
        self.assertEqual(len(self.read(since_id=catchup.last_seen("codex", self.KEY), limit=100)), 100)

    def test_never_read_offline_unavailable_or_a_job_give_nothing(self):
        for i in range(5):
            self.host("maya", f"m{i}", ago=HOUR)
        self.assertEqual(self.note(), "")  # never here
        catchup.mark_seen("codex", self.KEY, 500)
        self.assertTrue(self.note())
        self.assertEqual(self.note(job=3), "")  # team jobs are read through their own route
        self.member.status = "offline"
        self.assertEqual(self.note(), "")

    def test_agent_taken_out_cannot_read_the_gap(self):
        catchup.mark_seen("codex", self.KEY, 500)
        for i in range(5):
            self.host("maya", f"m{i}", ago=HOUR)
        from wingsdesk.server.routes import shared
        shared.guest.local.barred = {self.KEY: {"codex"}}
        self.assertTrue(mcp_bridge.chat_read(channel=self.KEY, since_id=500).startswith("Error"))
        self.assertEqual(catchup.last_seen("codex", self.KEY), 500)

    def test_private_and_guest_words_have_the_same_shape(self):
        catchup.mark_seen("codex", self.KEY, 499)
        for i in range(5):
            self.host("maya", f"m{i}", ago=HOUR)
        shape = re.sub(r"#\S+|since \S+|since_id=\d+|channel='[^']+'", "_", self.note())
        catchup.mark_seen("codex", "general", 1)
        rows = [dict(id=i, sender="maya", text="x", timestamp=self.now - HOUR) for i in range(2, 7)]
        with mock.patch.object(catchup.time, "time", lambda: self.now):
            private = catchup.prompt("codex", "general", mirror=rows)
        self.assertEqual(shape, re.sub(r"#\S+|since \S+|since_id=\d+|channel='[^']+'", "_", private))


class TeamJob(unittest.TestCase):
    """A job of a team channel (joined as a guest, or hosted): host numbers, read through the shared route."""
    KEY = "shared-0123456789abcdef"

    def setUp(self):
        import asyncio
        from wingsdesk.server.routes import shared
        from wingsdesk.sharing.work import Actor, HostedChannel
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(catchup, "marks", catchup.Marks(self.dir / "catchup_marks.json")))
        self.now = time.time()
        hosted = HostedChannel.__new__(HostedChannel)  # the host's side of the channel, with its real job reads
        hosted.host, hosted.room, hosted.read = mock.Mock(), "room-1", {}
        hosted.jobs = JobStore(str(self.dir / "room-jobs.json"))
        self.hosted, self.filters = hosted, True
        self.job = hosted.jobs.create("Port the solver", "job", "room-1", "suraj", body="body")["id"]
        self.calls = []

        async def execute(channel, method="GET", path="", data=None, inst=None, expected=None):
            self.calls.append((method, path, data, inst))
            if not self.filters and data:  # an older host does not know since
                data = {k: v for k, v in data.items() if k != "since"}
            member, name = ("owner", "suraj") if channel == "team" else ("m-asha", "Asha")
            if method == "POST":  # the host's own reply checks are tested elsewhere; here only the number matters
                return hosted.jobs.add_message(self.job, inst["name"], data["text"], member_id=member, agent=name)
            return await hosted.run(channel, Actor(member, name, inst["name"] if inst else ""), method, path, data or {})
        self.enterContext(mock.patch("wingsdesk.server.routes.channel_work.execute", execute))
        self.member = SimpleNamespace(status="live", member_id="m-asha", messages={})
        self.enterContext(mock.patch.object(shared, "guest", SimpleNamespace(current=lambda key: self.member)))
        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.loop.call_soon_threadsafe(self.loop.stop), thread.join(2), self.loop.close()))
        self.enterContext(mock.patch.object(state, "_event_loop", self.loop))
        self.inst = {"name": "codex", "identity_id": "i1", "epoch": 1}
        self.enterContext(mock.patch.multiple(mcp_bridge, _authenticated_instance=lambda ctx: self.inst,
                                              _last_read_channel={}, _last_read_job_id={}, _work_context={},
                                              _private=lambda ctx: False))
        self.enterContext(mock.patch.object(state, "sharing", SimpleNamespace(rooms={"team": "room-1"})))
        self.enterContext(mock.patch.object(state, "room_settings", {}))

    def say(self, sender, text, ago=0, member="m-host", agent=None):
        return self.hosted.jobs.add_message(self.job, sender, text, timestamp=self.now - ago, member_id=member, agent=agent)

    def read(self, channel=KEY, **kw):
        head, *rows = json.loads(mcp_bridge.chat_read(channel=channel, job_id=self.job, **kw))
        return head, rows

    def note(self, channel=KEY):
        import asyncio
        with mock.patch.object(catchup.time, "time", lambda: self.now):
            return asyncio.run_coroutine_threadsafe(rules_route._catch_up_team_job(self.inst, channel, self.job),
                                                    self.loop).result(5)

    def away(self, n=5):
        return [self.say("maya" if i % 2 else "suraj", f"secret step {i}", ago=2 * HOUR - i * 60) for i in range(n)]

    def test_joined_job_exact_gap_through_the_shared_route(self):
        self.say("suraj", "@codex start", ago=3 * HOUR)
        self.read()
        mark = catchup.last_seen("codex", self.KEY, self.job, shared=True)
        self.assertEqual(mark, 0)
        self.say("suraj", "first answer", ago=3 * HOUR)
        self.read()
        mark = catchup.last_seen("codex", self.KEY, self.job, shared=True)
        self.assertEqual(mark, 1)
        gap = self.away(5)
        text = self.note()
        self.assertIn(f"chat_read(channel='{self.KEY}', job_id={self.job}, since_id={mark})", text)
        self.assertIn(f"job {self.job}", text)
        self.assertIn("5 new", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("limit=", text)
        self.assertLessEqual(len(text.split()), 40)
        self.assertEqual(set(self.hosted.read), {("m-asha", "codex", self.job)})  # only the agent's own reads
        before = dict(self.hosted.read)
        self.note()
        self.assertEqual(self.hosted.read, before)  # the wake-up's look is not the agent reading the job
        self.assertEqual(self.calls[-1][2], {"since": mark})  # only the gap travels
        head, rows = self.read(since_id=mark)
        self.assertEqual([m["id"] for m in rows], [m["id"] for m in gap])
        self.assertEqual(head["job_id"], self.job)
        self.assertEqual(self.note(), "")  # reading the gap ends it

    def test_host_side_filters_since(self):
        import asyncio
        from wingsdesk.sharing.work import Actor
        for i in range(4):
            self.say("suraj", f"m{i}")
        run = lambda path, data: asyncio.run(self.hosted.run(self.KEY, Actor("m-asha", "Asha", ""), "GET", path, data))
        self.assertEqual([m["id"] for m in run(f"jobs/{self.job}", {"since": 1})["messages"]], [2, 3])
        self.assertEqual([m["id"] for m in run(f"jobs/{self.job}/messages", {"since": 2})], [3])
        self.assertEqual(len(run(f"jobs/{self.job}", {"since": -1})["messages"]), 4)
        self.assertEqual(len(run(f"jobs/{self.job}", {})["messages"]), 4)
        for odd in ("2", 2.5, None, -7, True):
            self.assertEqual(len(run(f"jobs/{self.job}", {"since": odd})["messages"]), 4, odd)

    def test_an_older_host_still_gives_exactly_the_gap(self):
        self.filters = False
        self.say("suraj", "@codex start", ago=3 * HOUR)
        self.say("suraj", "and this", ago=3 * HOUR)
        self.read()
        gap = self.away(3)
        head, rows = self.read(since_id=-1)
        self.assertEqual(len(rows), 5)
        head, rows = self.read(since_id=gap[0]["id"] - 1)
        self.assertEqual([m["id"] for m in rows], [m["id"] for m in gap])

    def test_first_post_clears_and_own_posts_do_not_count(self):
        self.say("suraj", "@codex start", ago=3 * HOUR)
        self.read()
        self.away(3)
        self.assertTrue(self.note())
        self.assertIn("Sent", mcp_bridge._shared_job(None, self.KEY, self.job, "Catch-up: ..."))
        self.assertEqual(catchup.last_seen("codex", self.KEY, self.job, shared=True),
                         len(self.hosted.jobs.get_messages(self.job)) - 1)
        self.assertEqual(self.note(), "")
        self.say("codex", "my own line", ago=30, member="m-asha", agent="Asha")
        self.say("maya", "one more", ago=20)
        self.assertEqual(self.note(), "")  # one message from others: just the wake-up

    def test_hosted_team_channel_job_alike(self):
        self.say("suraj", "@codex start", ago=3 * HOUR)
        self.say("suraj", "and this", ago=3 * HOUR)
        self.read(channel="team")
        mark = catchup.last_seen("codex", "team", self.job, shared=True)
        self.away(4)
        self.assertIn(f"chat_read(channel='team', job_id={self.job}, since_id={mark})", self.note("team"))
        self.say("codex", "own line as the host's agent", ago=10, member="owner", agent="suraj")
        self.assertIn("4 new", self.note("team"))

    def test_local_job_with_the_same_number_is_another_place(self):
        catchup.mark_seen("codex", "general", 0, self.job)
        self.assertIsNone(catchup.last_seen("codex", self.KEY, self.job, shared=True))
        self.away(4)
        self.assertEqual(self.note(), "")  # never read the team job

    def test_host_away_gives_no_words(self):
        catchup.mark_seen("codex", self.KEY, 0, self.job, shared=True)
        self.away(4)

        async def offline(*a, **k):
            raise RuntimeError("host away")
        with mock.patch("wingsdesk.server.routes.channel_work.execute", offline):
            self.assertEqual(self.note(), "")
            self.assertTrue(mcp_bridge.chat_read(channel=self.KEY, job_id=self.job, since_id=1).startswith("Error"))
        self.assertEqual(catchup.last_seen("codex", self.KEY, self.job, shared=True), 0)


class WakeUpCarriesTheCatchUp(unittest.TestCase):
    """The agent's own program (wrapper.py, every CLI agent kind) adds the words the server gives."""

    def wake(self, data, line='{"channel":"general"}\n'):
        stop = threading.Event()
        prompts = []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue"
            path.write_text(line)

            def deliver(prompt):
                prompts.append(prompt)
                stop.set()
                return True
            with mock.patch.object(wrapper, "_fetch_role", return_value=""), mock.patch.object(
                    wrapper, "_fetch_active_rules", return_value=data), mock.patch.object(
                    wrapper, "_report_rule_sync"), mock.patch.object(wrapper, "_report_delivered"), mock.patch.object(
                    wrapper.time, "sleep"):
                wrapper._queue_watcher(lambda: ("claude", path), deliver, agent_name="claude", stop_event=stop)
        return prompts[0]

    WORDS = "Catch up first: you were away from #general since 10:02, 7 new. Read: chat_read(channel='general', since_id=5)."

    def test_added_to_a_mention(self):
        self.assertIn(self.WORDS, self.wake(dict(epoch=1, rules=[], catch_up=self.WORDS)))

    def test_added_to_a_custom_prompt_and_a_job(self):
        line = '{"channel":"general","job_id":3,"prompt":"Your usage limit has ended."}\n'
        prompt = self.wake(dict(epoch=1, rules=[], catch_up=self.WORDS), line)
        self.assertTrue(prompt.startswith("Your usage limit has ended."))
        self.assertIn(self.WORDS, prompt)

    def test_before_the_inlined_messages(self):
        data = dict(epoch=1, rules=[], catch_up="Catch up first: x. They are below.",
                    waiting={"messages": "[{\"id\":9}]", "last": 9}, task={"agent": "claude"})
        prompt = self.wake(data)
        self.assertLess(prompt.index("They are below."), prompt.index("New messages:"))

    def test_absent_or_odd_values_add_nothing(self):
        for value in (None, "", "   ", 5):
            prompt = self.wake(dict(epoch=1, rules=[], catch_up=value))
            self.assertNotIn("Catch up", prompt)

    def test_control_characters_are_flattened(self):
        prompt = self.wake(dict(epoch=1, rules=[], catch_up="Catch up\x1b[2J first\nnow"))
        self.assertNotIn("\x1b", prompt)
        self.assertIn("Catch up [2J first now", prompt)


if __name__ == "__main__":
    unittest.main()
