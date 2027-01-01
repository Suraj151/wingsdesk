import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from pydantic import ValidationError

from wingsdesk.sharing.live import Live, Signal, clean, clock, member_states


class Presence(unittest.TestCase):
    def test_status_is_closed_and_identity_is_not_a_client_field(self):
        for extra in ({"presence": "other"}, {"member_id": "owner"}, {"presence": {"name":"Ben"}}):
            with self.assertRaises(ValidationError):
                Signal(typing=False, agents=[], **extra)
        self.assertIsNone(Signal(typing=False, agents=[]).presence)

    def test_window_activity_and_disconnect(self):
        live = Live.__new__(Live)
        live.windows, live.shown = {}, {}
        self.assertEqual(live.status(), "offline")
        live.presence(1, "away")
        live.presence(2, "active")
        self.assertEqual(live.status(), "active")
        live.presence(1, "busy")
        live.presence(2, "invalid")
        self.assertEqual(live.status(), "busy")
        del live.windows[1]
        self.assertEqual(live.status(), "active")

    def test_room_scope_and_stale_members(self):
        from wingsdesk.sharing.relay import Relay
        relay = Relay.__new__(Relay)
        now = time.monotonic()
        relay.seen = {"ben": now, "sam": now-41}
        relay.signals = {"a": {"owner": (now, {"presence":"away"}),
                               "ben": (now, {"presence":"busy", "typing":False}),
                               "sam": (now, {"presence":"active"})},
                         "b": {"other": (now, {"presence":"active"})}}
        self.assertEqual(member_states(relay, "a"), {"owner":"away", "ben":"busy"})
        self.assertEqual(member_states(relay, "unknown"), {})


SECRET = dict(tool="Bash rm /home/me/secret.txt", approval="Run secret.sh?", asks="secret", error="secret", lines="secret",
              model="secret-model", label="secret", account="me@secret", permissions="secret")


class States(unittest.IsolatedAsyncioTestCase):
    """Another member's agents: the words their owner sees, and nothing else."""

    def test_another_clock_hides_no_agent(self):
        """A computer whose clock is wrong by hours: its agent is seen, with the time that went by, not the one on its clock."""
        now = self.now
        for wrong in (7200, -7200, 40 * 86400):
            theirs = [dict(name="c", activity="waiting:limited", since=now + wrong - 30, until=now + wrong + 600)]
            ahead = clock(now + wrong, now)
            got = clean(theirs, True, ahead)[0]
            self.assertAlmostEqual(got["since"], now - 30, 3)
            self.assertAlmostEqual(got["until"], now + 600, 3)
            self.assertEqual(clock(now + wrong + 5, now + 5.8, ahead), ahead, "the way of a message is no other clock")
        # an older one tells no clock: a time still to come is not shown, its agent is
        self.assertEqual(clean([dict(name="c", activity="thinking", since=now + 7200)]), [dict(name="c", activity="thinking")])
        self.assertEqual(clean(clean([dict(name="c", activity="thinking", since=now + 7200)])), [dict(name="c", activity="thinking")])
        for bad in (None, "x", True, 0, -5, float("nan"), float("inf"), 1e300):
            self.assertEqual(clock(bad, now, 7), 7, bad)

    def setUp(self):
        from wingsdesk.server.channel_activity import Activity
        self.now = time.time()
        self.a = Activity(AsyncMock(), lambda: self.now)
        self.live = SimpleNamespace(progress=self.a, typing={})

    async def asyncTearDown(self):
        if self.a.timer:
            self.a.timer.cancel()

    def told(self, channel="team", **row):
        rows = [dict(name="c", **row)]
        self.a.overview(rows)
        self.a.look(rows)
        return Live.local(self.live, channel, {"c"})

    async def test_every_state_crosses_as_one_fixed_word(self):
        from wingsdesk.server.channel_activity import WAIT
        for state in sorted(WAIT):
            got = self.told(**SECRET, state=state)
            self.assertEqual(got["quiet"], [dict(name="c", activity="waiting:" + state, since=self.now)])
            self.assertFalse(got["agents"])
        self.assertEqual(self.told(**SECRET, state="approval", model_choice=True)["quiet"][0]["activity"], "waiting:model")
        for state, word in (("working", "working"), ("tool", "working"), ("active", "working"), ("unknown", "unknown"), ("waiting", "background")):
            self.assertEqual(self.told(**SECRET, state=state)["quiet"][0]["activity"], word)
        for state in ("idle", "offline"):
            self.assertEqual(self.told(**SECRET, state=state)["quiet"], [])

    async def test_a_paused_agent_says_until_when(self):
        until = self.now + 3600
        pause = dict(since=self.now - 50, until=until, held=7)
        row = dict(name="c", activity="waiting:limited", since=self.now - 50, until=until)
        self.assertEqual(self.told(state="idle", paused=pause), dict(typing=False, agents=[], quiet=[row]))
        # Asked in this channel: one row, in the line of this channel, with the time it was asked.
        self.a.queued("c", "team")
        for state in ("idle", "working", "limited"):
            self.assertEqual(self.told(state=state, paused=pause), dict(typing=False, agents=[dict(row, since=self.now)], quiet=[]))
        self.assertEqual(self.told("other", state="limited", paused=pause)["quiet"], [row])
        self.assertEqual(self.told(state="limited", limit_reset=until)["agents"][0]["until"], until)
        self.assertNotIn("until", self.told(state="limited")["agents"][0])
        self.assertNotIn("until", self.told(state="signin", limit_reset=until)["agents"][0])

    async def test_the_kind_of_work_is_told_only_where_it_was_asked(self):
        self.a.queued("c", "team")
        self.a.heartbeat("c", True, "tool:command")
        self.assertEqual(self.told(**SECRET, state="tool")["agents"][0]["activity"], "tool:other")
        self.assertEqual(self.told("other", **SECRET, state="tool")["quiet"], [dict(name="c", activity="working", since=self.now)])
        self.assertEqual(Live.local(self.live, "team", set()), dict(typing=False, agents=[], quiet=[]))

    async def test_the_time_is_that_of_the_first_reading(self):
        began = self.now
        self.told(state="signin")
        self.now += 30
        self.assertEqual(self.told(state="signin")["quiet"][0]["since"], began)
        self.assertEqual(self.told(state="billing")["quiet"][0]["since"], self.now)

    def test_what_another_computer_says_is_checked(self):
        now = time.time()
        one = lambda quiet=True, **row: clean([dict(dict(name="c", activity="waiting:limited", since=now), **row)], quiet)
        self.assertEqual(one(until=now + 60, path="/secret", text="secret"),
                         [dict(name="c", activity="waiting:limited", since=now, until=now + 60)])
        for until in (True, "13:00", -1, 0, float("nan"), float("inf"), now + 500 * 86400, 10 ** 400, [now], None):
            self.assertEqual(one(until=until), [dict(name="c", activity="waiting:limited", since=now)], until)
        self.assertNotIn("until", one(activity="waiting:signin", until=now + 60)[0])
        for value in ("<b>x</b>", "secret", "idle", "waiting:", "waiting:<img src=x>", "waiting:secret", 5, None, "x" * 10 ** 5):
            for row in one(activity=value):
                self.assertEqual(row["activity"], "waiting", value)
        self.assertEqual(one(activity="waiting:secret"), [dict(name="c", activity="waiting", since=now)])
        for value in ("working", "unknown", "background"):
            self.assertEqual(one(activity=value)[0]["activity"], value)
            self.assertEqual(one(False, activity=value), [], "an older window would not know this word in the line of the channel")
        for name in ("x" * 65, "", "a\0b", "\ud800", 5):
            self.assertEqual(one(name=name), [])
        self.assertEqual(len(clean([dict(name=f"a{i}", activity="working", since=now) for i in range(500)], True)), 64)
        for rows in (None, 5, "x", [5], {"a": 1}):
            self.assertEqual(clean(rows, True), [])

    def test_only_a_computer_that_tells_the_states_is_taken_at_its_word(self):
        from wingsdesk.sharing.live import agent_states
        from wingsdesk.sharing.relay import Relay
        relay = Relay.__new__(Relay)
        now = time.monotonic()
        row = [dict(name="c", activity="working", since=2)]
        relay.seen = {"ben": now, "old": now, "gone": now - 41}
        relay.signals = {"a": {"owner": (now, dict(quiet=[])), "ben": (now - 30, dict(quiet=row)), "old": (now, dict(quiet=None)),
                               "older": (now, {}), "gone": (now, dict(quiet=row))}}
        self.assertEqual(agent_states(relay, "a"), {"owner": [], "ben": row})
        self.assertEqual(agent_states(relay, "b"), {})
