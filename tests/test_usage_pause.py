"""Usage limit reached · Paused until …: skip on @all, keep named requests, one hand-over (owner #4981-#5012)."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.usage_pause import GRACE, RETRY, UsagePause


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class Registry:
    def is_registered(self, name):
        return True

    def get_instance(self, name):
        return {}


class PauseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.clock = Clock()
        self.agents = self.make()
        self.queued = []
        self.agents.on_queued = lambda name, channel: self.queued.append((name, channel))

    def test_model_switch_drains_once_and_remembers_until_reset(self):
        row = dict(name="claude", provider="claude", state="limited",
                   limit_model="fable", limit_reset=self.clock.now + 600)
        self.agents.pause.observe([row])
        self.send("@claude held", to=("claude",))
        self.agents = self.make()
        opus = dict(name="claude", provider="claude", state="idle", model="claude-opus-5-6[1m]")
        for blocked in (dict(opus, busy=True), dict(opus, weekly_left=0), dict(opus, state="working"), dict(opus, approval=True)):
            self.agents.pause.observe([blocked])
            self.assertEqual(self.agents.release_due(), [])
        self.agents.pause.observe([opus])
        self.assertEqual(self.agents.release_due(), ["claude"])
        self.assertEqual(self.agents.release_due(), [])
        self.assertEqual(len(self.queue("claude")), 1)
        self.agents = self.make()
        self.agents.pause.observe([dict(opus, model="claude-fable-5-2")])
        self.assertEqual(self.agents.pause.paused("claude")["until"], row["limit_reset"])
        self.clock.now += 601
        self.assertEqual(self.agents.release_due(), ["claude"])

    def test_private_generation(self):
        from wingsdesk.agents.account_change import latest, remember
        identity = ("in", "test@example.invalid")
        remember(self.dir, identity)
        marker = latest(self.dir)
        self.assertNotIn(identity[1], (self.dir / "login-generation.json").read_text())
        self.assertEqual(len(marker["current"]), 64)
        remember(self.dir, identity)
        self.assertEqual(latest(self.dir), marker)
        with tempfile.TemporaryDirectory() as other:
            remember(other, identity)
            self.assertNotEqual(marker["current"], latest(other)["current"])

    def test_login_change_and_return(self):
        from unittest.mock import patch
        from wingsdesk.agents.account_change import remember
        pause = self.agents.pause
        until = self.clock() + 3600
        rows = [dict(name="team", provider="claude", state="working")]
        with patch("wingsdesk.agents.account_change.time.time", self.clock):
            remember(self.dir, ("in", "first"))
            pause.limit("team", until)
            pause.limit("other", until)
            self.clock.now += 10
            remember(self.dir, ("in", "first"))
            self.assertFalse(pause.observe(rows))
            remember(self.dir, ("in", "second"))
            self.assertFalse(pause.observe([dict(rows[0], account_choice=True)]))
            self.assertTrue(pause.observe(rows))
            self.assertEqual(self.agents.release_due(), ["team"])
            self.assertFalse(self.agents.release_due())
            self.assertTrue(pause.paused("other"))
            pause = UsagePause(self.dir, self.clock)
            self.assertFalse(pause.observe(rows))
            self.clock.now += 10
            remember(self.dir, ("in", "first"))
            self.assertTrue(pause.observe(rows))
            self.assertEqual(pause.paused("team")["until"], until)

    def test_prior_login_quota_does_not_follow_session(self):
        from unittest.mock import patch
        from wingsdesk.agents import claude_overview as overview
        data = dict(updated=100, weekly_updated=50, weekly_left=0, reset=500,
                    failed_at=50, failure="limited", session_updated=100, session_left=80)
        with patch.object(overview, "_read_json", return_value=data):
            self.assertEqual(overview._telemetry("x", "idle", 100, 90), {"session_left": 80})

    def tearDown(self):
        self.tmp.cleanup()

    def make(self):
        agents = AgentTrigger(Registry(), data_dir=str(self.dir))
        agents.pause = UsagePause(self.dir, clock=self.clock)
        return agents

    def queue(self, name):
        path = self.dir / f"{name}_queue.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def limit(self, name="codex", minutes=30):
        self.assertTrue(self.agents.pause.limit(name, self.clock.now + minutes * 60 if minutes else None))

    def send(self, text, channel="general", **kw):
        for name in kw.pop("to", ("claude", "codex")):
            self.agents.trigger_sync(name, message=f"suraj: {text}", channel=channel, **kw)

    def test_all_skips_the_limited_agent_and_starts_the_others(self):
        self.limit()
        self.send("@all check the build")
        self.send("no tag goes to everyone")
        self.send("@both too")
        self.assertEqual(len(self.queue("claude")), 3)
        self.assertEqual(self.queue("codex"), [])
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 0)

    def test_named_is_kept_not_started_then_one_handover_at_reset(self):
        self.limit()
        self.send("@codex fix A", to=("codex",))
        self.send("@suraj/codex fix B", channel="design", to=("codex",))
        self.send("@all ignore me")
        self.agents.trigger_sync("codex", message="suraj: @codex take this", channel="general", job_id=7)
        self.assertEqual(self.queue("codex"), [])
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 3)
        self.clock.now += 29 * 60
        self.assertEqual(self.agents.release_due(), [])
        self.clock.now += 61
        self.assertEqual(self.agents.release_due(), ["codex"])
        self.assertEqual(self.agents.release_due(), [])  # exactly once
        q = self.queue("codex")
        self.assertEqual(len(q), 1)
        prompt = q[0]["prompt"]
        for part in ("fix A", "#design: suraj: @suraj/codex fix B", "job_id=7", "usage limit has ended"):
            self.assertIn(part, prompt)
        self.assertNotIn("ignore me", prompt)
        self.assertFalse(self.agents.pause.paused("codex"))
        self.send("@codex now normal", to=("codex",))
        self.assertEqual(len(self.queue("codex")), 2)

    def test_first_reply_clears_and_hands_over(self):
        self.limit()
        self.send("@codex one", to=("codex",))
        self.assertEqual(self.agents.release("codex"), 1)
        self.assertEqual(len(self.queue("codex")), 1)
        self.assertEqual(self.agents.release("codex"), 0)  # second reply: nothing more
        self.assertEqual(len(self.queue("codex")), 1)

    def test_old_limited_reading_does_not_pause_again_right_after_release(self):
        self.limit()
        self.agents.release("codex")
        self.assertFalse(self.agents.pause.observe([{"name": "codex", "state": "limited"}]))
        self.clock.now += GRACE + 1
        self.assertTrue(self.agents.pause.observe([{"name": "codex", "state": "limited", "limit_reset": self.clock.now + 60}]))
        self.assertEqual(self.agents.pause.view()["codex"]["until"], self.clock.now + 60)

    def test_restart_keeps_pause_and_kept_messages(self):
        self.limit()
        self.send("@codex survive", to=("codex",))
        self.agents = self.make()  # the app starts again
        self.assertTrue(self.agents.pause.paused("codex"))
        self.send("@codex second", to=("codex",))
        self.clock.now += 31 * 60
        self.assertEqual(self.agents.release_due(), ["codex"])
        prompt = self.queue("codex")[0]["prompt"]
        self.assertIn("survive", prompt)
        self.assertIn("second", prompt)

    def test_damaged_file_starts_empty(self):
        (self.dir / "usage_pause.json").write_text("{not json")
        self.assertEqual(self.make().pause.view(), {})
        kept, = self.dir.glob("usage_pause*damaged*")
        self.assertEqual(kept.read_text(), "{not json")

    def test_two_channels_one_summary(self):
        self.limit()
        self.send("@codex in general", to=("codex",))
        self.send("@codex in design", channel="design", to=("codex",))
        self.clock.now += 3600
        self.agents.release_due()
        q = self.queue("codex")
        self.assertEqual(len(q), 1)
        self.assertIn("#general", q[0]["prompt"])
        self.assertIn("#design", q[0]["prompt"])

    def test_shared_channel_kept_apart_from_private_text(self):
        self.agents.selection_version = lambda name, channel: "v1" if channel.startswith("shared-") else None
        self.limit()
        self.send("@codex private secret", to=("codex",))
        self.send("@suraj/codex team ask", channel="shared-0123456789abcdef", to=("codex",))
        self.agents.trigger_sync("codex", message="Guest asha: shared request", channel="shared-0123456789abcdef",
                                 prompt="read it", guest=True, member_ticket="t1")
        self.clock.now += 3600
        self.agents.release_due()
        q = self.queue("codex")
        self.assertEqual(len(q), 3)
        team = [e for e in q if e.get("selection_version") == "v1" and not e.get("member_ticket")]
        self.assertEqual(len(team), 1)
        self.assertNotIn("secret", team[0]["prompt"])
        self.assertIn("team ask", team[0]["prompt"])
        self.assertEqual([e["member_ticket"] for e in q if e.get("member_ticket")], ["t1"])

    def test_jobs_named_kept_and_all_skipped(self):
        self.limit()
        self.agents.trigger_sync("codex", message="suraj: @codex please start", channel="general", job_id=3)
        self.agents.trigger_sync("codex", message="suraj: @all status?", channel="general", job_id=3)
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 1)
        self.agents.trigger_sync("codex", message="", channel="general", job_id=5, prompt="accepted", named=True)
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 2)

    def test_reminders_and_session_turns(self):
        self.limit()
        self.agents.trigger_sync("codex", channel="general", prompt="unread reminder", guest=True, named=False)
        self.agents.trigger_sync("codex", channel="general", prompt="session turn")
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 1)

    def test_unknown_reset_retries_after_an_hour(self):
        self.limit(minutes=0)
        self.assertIsNone(self.agents.pause.view()["codex"]["until"])
        self.send("@codex early", to=("codex",))
        self.assertEqual(self.agents.release_due(), [])
        self.assertEqual(self.queue("codex"), [])
        self.clock.now += RETRY
        self.send("@codex later", to=("codex",))
        q = self.queue("codex")
        self.assertEqual(len(q), 2)  # the hand-over of the kept one, then the new message itself
        self.assertIn("early", q[0]["prompt"])
        self.assertIn("later", q[1]["text"])

    def test_unknown_reset_hands_over_by_itself(self):
        """Nobody has to write a second message before the kept one is handed over."""
        self.limit(minutes=0)
        self.send("@codex early", to=("codex",))
        self.clock.now += RETRY - 1
        self.assertEqual(self.agents.release_due(), [])
        self.clock.now += 1
        self.agents.release_due()
        self.assertIn("early", self.queue("codex")[0]["prompt"])
        self.agents.release_due()
        self.assertEqual(len(self.queue("codex")), 1)

    def test_unknown_reset_wakes_no_agent_for_nothing(self):
        self.limit(minutes=0)
        self.clock.now += 5 * RETRY
        self.agents.release_due()
        self.assertEqual(self.queue("codex"), [])

    def test_every_agent_the_same_and_family_tags(self):
        self.limit("claude-2")
        self.agents.trigger_sync("claude-2", message="suraj: @claude look", channel="general")
        self.agents.trigger_sync("claude-2", message="suraj: @claude-2 look", channel="general")
        self.agents.trigger_sync("claude-2", message="suraj: @claude-20 not me", channel="general")
        self.assertEqual(self.agents.pause.view()["claude-2"]["held"], 2)

    def test_async_trigger_also_gated(self):
        self.limit()
        asyncio.run(self.agents.trigger("codex", message="suraj: @codex async", channel="general"))
        self.assertEqual(self.queue("codex"), [])
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 1)

    def test_many_kept_are_capped(self):
        self.limit()
        for i in range(250):
            self.send(f"@codex n{i}", to=("codex",))
        self.assertEqual(self.agents.pause.view()["codex"]["held"], 250)
        self.clock.now += 3600
        self.agents.release_due()
        prompt = self.queue("codex")[0]["prompt"]
        self.assertIn("50 older ones", prompt)
        self.assertIn("n249", prompt)
        self.assertNotIn("n49:", prompt)

    def test_later_reset_reading_moves_the_time(self):
        self.limit(minutes=10)
        later = self.clock.now + 3600
        self.assertTrue(self.agents.pause.limit("codex", later))
        self.assertFalse(self.agents.pause.limit("codex", later))
        self.assertEqual(self.agents.pause.view()["codex"]["until"], later)



class ServerSideTest(PauseTest):
    """The pause starts without any page: the background loop reads the overview itself (window hidden, no page)."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        from wingsdesk.server import background, state
        self.background = background
        self.reads = []
        rows = [{"name": "claude", "state": "idle"}, {"name": "codex", "state": "limited", "limit_reset": self.clock.now + 600}]
        self.agents.get_status = lambda: {"claude": {"available": True}, "codex": {"available": True}}
        registry = mock.Mock(get_all=lambda: {})
        patches = [mock.patch.object(state, "agents", self.agents), mock.patch.object(state, "registry", registry),
                   mock.patch.object(state, "config", {}),
                   mock.patch("wingsdesk.agents.overview.collect", lambda *a: self.reads.append(1) or {"agents": rows})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_no_page_background_pauses_and_keeps(self):
        self.background._watch_limits()
        self.assertEqual(self.agents.pause.view()["codex"]["until"], self.clock.now + 600)
        self.send("@codex kept without a page", to=("codex",))
        self.send("@all hello")
        self.assertEqual(self.queue("codex"), [])
        self.assertEqual(len(self.queue("claude")), 1)
        self.clock.now += 601
        self.background._watch_limits()
        self.assertIn("kept without a page", self.queue("codex")[0]["prompt"])

    def test_polling_page_means_no_second_read(self):
        import time
        self.agents.pause.polled = time.monotonic()
        self.background._watch_limits()
        self.assertEqual(self.reads, [])
        self.agents.pause.polled = time.monotonic() - self.background.PAGE_FRESH
        self.background._watch_limits()
        self.assertEqual(self.reads, [1])

    def test_nobody_online_reads_nothing(self):
        self.agents.get_status = lambda: {"codex": {"available": False}}
        self.background._watch_limits()
        self.assertEqual(self.reads, [])
        self.assertFalse(self.agents.pause.paused("codex"))



class RealOverviewTest(unittest.TestCase):
    """The real overview.collect, with only the Codex session log and the terminal screen faked."""

    def test_background_reads_real_collect(self):
        from unittest import mock
        from wingsdesk.server import background, state
        with tempfile.TemporaryDirectory() as tmp:
            clock = Clock()
            agents = AgentTrigger(Registry(), data_dir=tmp)
            agents.pause = UsagePause(tmp, clock=clock)
            agents.get_status = lambda: {"codex": {"available": True, "busy": False, "label": "Codex"}}
            registry = mock.Mock(get_all=lambda: {"codex": {"base": "codex"}})
            config = {"agents": {"codex": {"command": "codex", "cwd": "."}}, "server": {"data_dir": tmp}}
            with mock.patch.object(state, "agents", agents), mock.patch.object(state, "registry", registry), \
                    mock.patch.object(state, "config", config), \
                    mock.patch("wingsdesk.agents.codex_overview.snapshot", return_value={"state": "limited", "limit_reset": clock.now + 900}), \
                    mock.patch("wingsdesk.approvals.requests.screen", return_value=""):
                background._watch_limits()
            self.assertEqual(agents.pause.view()["codex"]["until"], clock.now + 900)
            agents.trigger_sync("codex", message="suraj: @codex hidden window", channel="general")
            self.assertFalse((Path(tmp) / "codex_queue.jsonl").exists())
            self.assertEqual(agents.pause.view()["codex"]["held"], 1)


if __name__ == "__main__":
    unittest.main()
