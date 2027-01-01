"""Clock, persistence and prompt boundaries of open work."""
import asyncio
import sqlite3
from threading import Thread
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wingsdesk.server import task_watch
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.agents.wrapper import _pending_prompt


class Watch(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "points.json"
        self.points = ExpectationStore(self.path)
        self.msg = dict(id=4, channel="room", text="inspect the switch")
        self.row = self.points.add(self.msg, [dict(words=self.msg["text"], when="switch", scope="task")], "a")[0]
        self.now = self.row["updated"]
        self.state = SimpleNamespace(expectations=self.points, agents=Mock(), store=Mock(), router=Mock())
        self.state.router.is_paused.return_value = False
        self.state.store.get_by_id.return_value = self.msg
        self.state.store.get_recent.return_value = []
        self.bridge = Mock()
        self.bridge.is_active.return_value = False
        self.bridge.last_job.return_value = None
        self.bridge.owes.return_value = False
        self.bridge._expectations.side_effect = lambda *_: self.state.expectations

    def tick(self, seconds):
        task_watch.check(self.state, self.bridge, self.now + seconds)

    def test_watch_thread_hands_shared_notices_to_database_owner(self):
        async def exercise():
            self.state._event_loop = asyncio.get_running_loop()
            host = self.state.sharing = Mock(rooms={"room": "host"})
            self.state.store.get_by_id.return_value = dict(self.msg, shared_channel_id="host")
            self.points.ledger("room", "host", 0).assigned("room", self.msg, "c")
            db = sqlite3.connect(self.path.with_suffix(".sqlite3"))
            self.addCleanup(db.close)
            db.execute("CREATE TABLE feed (channel TEXT, text TEXT)")
            host.notice.side_effect = lambda channel, text: db.execute("INSERT INTO feed VALUES (?,?)", (channel, text))

            def queue():
                thread = Thread(target=task_watch.schedule, args=(self.state, self.bridge))
                thread.start()
                thread.join()

            with patch.object(task_watch.time, "time", return_value=self.now + 1250):
                queue()
                host.rooms.clear()
                await asyncio.sleep(0)
                host.rooms["room"] = "host"
                queue()
                self.state.sharing = None
                await asyncio.sleep(0)
                self.assertEqual(db.execute("SELECT count(*) FROM feed").fetchone(), (0,))
                self.state.sharing = host
                queue()
                await asyncio.sleep(0)
                self.state.expectations = ExpectationStore(self.path)
                queue()
                await asyncio.sleep(0)
                self.assertEqual(db.execute("SELECT channel FROM feed").fetchall(), [])

        asyncio.run(exercise())
        task_watch.schedule(self.state, self.bridge)  # the server loop has closed

    def test_restart(self):
        self.tick(599)
        self.state.agents.trigger_sync.assert_not_called()
        self.tick(600)
        self.state.expectations = ExpectationStore(self.path)
        self.tick(1200)
        self.tick(1800)
        self.state.agents.trigger_sync.assert_called_once()
        self.state.store.add.assert_not_called()

    def test_scope_and_review(self):
        self.assertFalse(self.points.pending_tasks("elsewhere"))
        self.assertFalse(self.points.pending_tasks("room", "b"))
        self.assertIn("inspect the switch", _pending_prompt(dict(pending_tasks=self.points.pending_tasks())))
        self.points.report(1, "room", 4, "delivered", "trace", "a")
        self.assertEqual(self.points.pending_tasks()[0]["phase"], "review")
        self.tick(700)
        self.state.agents.trigger_sync.assert_not_called()
        self.points.check(1, "room", 4, True, "verified", "b")
        self.assertFalse(self.points.pending_tasks())
        self.tick(1300)
        self.state.store.add.assert_not_called()

    def test_active_pause_and_unrelated_reply(self):
        self.bridge.is_active.return_value = True
        self.tick(700)
        self.state.agents.trigger_sync.assert_not_called()
        self.bridge.is_active.return_value = False
        self.state.router.is_paused.return_value = True
        self.state.store.get_recent.return_value = [dict(sender="a", reply_to=5, timestamp=self.now + 800)]
        self.tick(801)
        self.state.agents.trigger_sync.assert_called_once()
        self.state.store.add.assert_not_called()

    def test_a_refused_answer_is_asked_for_as_soon_as_the_agent_is_idle(self):
        self.bridge.owes.return_value = True
        self.bridge.last_job.return_value = 7  # it worked in a job elsewhere
        self.bridge.is_active.return_value = True
        self.tick(20)
        self.state.agents.trigger_sync.assert_not_called()
        self.bridge.is_active.return_value = False
        self.tick(50)
        self.tick(80)
        self.assertEqual(self.state.agents.trigger_sync.call_count, 1)
        self.assertEqual(self.state.agents.trigger_sync.call_args.kwargs["channel"], "room")

    def test_current_reply_and_deleted(self):
        self.state.store.get_recent.return_value = [dict(sender="a", reply_to=4, timestamp=self.now + 800)]
        self.tick(801)
        self.state.store.get_by_id.return_value = None
        self.tick(2500)
        self.state.agents.trigger_sync.assert_not_called()
        self.state.store.add.assert_not_called()

    def test_job_restart_closed_and_open(self):
        ledger = self.points.ledger("room", "", 1)
        ledger.add(self.msg, [dict(words=self.msg["text"], when="switch", scope="task")], "a")
        self.points.withdraw(1, "room", 8, "a")
        self.state.expectations = ExpectationStore(self.path)
        self.state.jobs = Mock()
        self.state.jobs.get.return_value = dict(status="archived", channel="room", messages=[self.msg])
        self.tick(700)
        self.state.agents.trigger_sync.assert_not_called()
        self.state.jobs.get.return_value["status"] = "open"
        self.tick(800)
        self.assertEqual(self.state.agents.trigger_sync.call_args.kwargs["job_id"], 1)

    def test_qualified_tag_uses_routing_snapshot(self):
        host = Mock(owner="maya", rooms={"room": "shared"})
        host.selection.includes.side_effect = lambda room, name: name == "codex"
        msg = dict(self.msg, text="@maya/codex @maya/nobody @ben/codex verify")
        with patch("wingsdesk.server.state.sharing", host), patch("wingsdesk.server.state.registry"), patch(
            "wingsdesk.server.state.expectations", self.points
        ):
            # A registration after routing must not suppress the offline request.
            task_watch.record_away("room", "shared", msg, [])
            task_watch.record_away("room", "shared", msg, [])
            ledger = self.points.ledger("room", "shared", 0)
            self.assertEqual(len(ledger.pending_tasks("room", "codex")), 1)
            live = dict(msg, id=5)
            task_watch.record_away("room", "shared", live, ["codex"])
            self.assertEqual(len(ledger.pending_tasks("room", "codex")), 1)
            task_watch.assigned("room", live, "codex")
            self.assertEqual(len(ledger.pending_tasks("room")), 2)

    def test_selection_error_does_not_interrupt_delivery(self):
        host = Mock(owner="maya", rooms={"room": "shared"})
        host.selection.includes.side_effect = OSError("selection unavailable")
        with patch("wingsdesk.server.state.sharing", host), patch("wingsdesk.server.state.registry"), self.assertLogs(task_watch.log, "ERROR"):
            task_watch.record_away("room", "shared", dict(self.msg, text="@maya/codex check"), [])

    def test_active_job_is_not_closed(self):
        ledger = self.points.ledger("room", "", 1)
        ledger.assigned("room", self.msg, "a")
        self.state.jobs = Mock()
        self.state.jobs.get.return_value = dict(status="done", channel="room", messages=[self.msg])
        self.tick(1201)
        self.state.jobs.add_message.assert_not_called()
        self.assertEqual(self.state.agents.trigger_sync.call_args.kwargs["job_id"], 1)

    def test_room_replaced(self):
        ledger = self.points.ledger("room", "old", 0)
        ledger.add(self.msg, [dict(words=self.msg["text"], when="switch", scope="task")], "a")
        self.points.withdraw(1, "room", 8, "a")
        self.state.sharing = Mock(rooms={"room": "new"})
        self.tick(1300)
        self.state.agents.trigger_sync.assert_not_called()
        self.state.store.add.assert_not_called()

    def test_unrecorded_per_agent_survives_read_and_restart(self):
        self.points.assigned("room", self.msg, "b")
        self.points.assigned("room", self.msg, "c")
        self.points.assigned("room", self.msg, "b")
        self.points.no_work("room", 4, "b", "Question")
        restored = ExpectationStore(self.path)
        self.assertEqual([r["agent"] for r in restored.pending_tasks() if r["phase"] == "reply"], ["c"])
        restored.add(self.msg, [dict(words="inspect", when="switch", scope="task")], "c")
        self.assertEqual([r["phase"] for r in restored.pending_tasks("room", "c")], ["work"])

    def test_broken_job_does_not_block_next_room(self):
        self.points.ledger("room", "", 3).assigned("room", self.msg, "b")
        self.points.ledger("room", "host", 0).assigned("room", self.msg, "c")
        self.state.jobs = None
        self.state.sharing = Mock(rooms={"room": "host"})
        self.state.store.get_by_id.return_value = dict(self.msg, shared_channel_id="host")
        self.state.room_settings = {"channels": ["private"]}
        self.bridge.shared_destination.return_value = False
        with self.assertLogs(task_watch.log, level="ERROR"):
            self.tick(1300)
            self.tick(1400)
        self.state.sharing.notice.assert_not_called()
        self.state.store.add.assert_called_once()
        self.assertEqual(self.state.store.add.call_args.kwargs["channel"], "private")

    def test_job_alert_in_thread_only(self):
        self.points.withdraw(1, "room", 8, "a")
        self.points.ledger("room", "", 7).assigned("room", self.msg, "a")
        self.state.jobs = Mock()
        self.state.jobs.get.return_value = dict(status="open", channel="room", messages=[self.msg])
        self.tick(1201)
        self.state.jobs.add_message.assert_not_called()
        self.assertEqual(self.state.agents.trigger_sync.call_args.kwargs["job_id"], 7)
        self.state.store.add.assert_not_called()

    def test_reply_does_not_end_tracking_and_owner_stop_survives_restart(self):
        self.points.assigned("room", self.msg, "b")
        self.state.store.get_recent.return_value = [dict(sender="b", reply_to=4, timestamp=self.now + 5)]
        self.tick(700)
        self.assertEqual(self.state.agents.trigger_sync.call_count, 2)
        self.points.stop_tracking("room", 4)
        self.state.expectations = ExpectationStore(self.path)
        self.tick(1400)
        self.assertFalse(self.state.expectations.pending_tasks())
        self.state.store.add.assert_not_called()

    def test_offline_limit(self):
        self.state.agents.is_available.return_value = False
        for i in range(6):
            self.tick(1200 + i * 3600)
        self.state.store.add.assert_called_once()
        self.assertIn("unavailable", self.state.store.add.call_args.args[1])

    def test_message_numbers_never_cross_job_or_channel_on_deletion(self):
        for room, job in [("abc", 0), ("", 4), ("abc", 4)]:
            self.points.ledger("room", room, job).assigned("room", self.msg, "b")
        self.points.deleted([4])
        self.points.rename_channel("room", "renamed")
        new = ExpectationStore(self.path)
        self.assertFalse(new.ledger("renamed", "abc", 0).pending_tasks())
        self.assertTrue(new.ledger("renamed", "abc", 4).pending_tasks("renamed"))
        self.assertTrue(new.ledger("renamed", "", 4).pending_tasks("renamed"))
        new.delete_channel("renamed")
        self.assertFalse(any(x.pending_tasks() for x in ExpectationStore(self.path).ledgers()))

    def test_tool_in_other_channel_or_another_job_is_not_progress(self):
        from unittest.mock import patch
        from wingsdesk.server.broadcast import _progress
        signal = {"channel": "room", "activity": "tool:command"}
        with patch.object(_progress, "rows", {"a": signal}), patch.object(_progress, "last_detail", {"a": self.now + 690}):
            self.tick(700)
            self.state.agents.trigger_sync.assert_not_called()
            self.assertEqual(task_watch._activity("a", "room", 9, self.bridge), 0)
            signal["channel"] = "elsewhere"
            self.tick(710)
            self.state.agents.trigger_sync.assert_called_once()

    def test_reason_visible_to_owner_only(self):
        self.points.assigned("room", self.msg, "b")
        self.points.no_work("room", 4, "b", "It was a question")
        self.assertFalse(self.points.pending_tasks("room", "b"))
        rows = ExpectationStore(self.path).pending_tasks("room", "b", include_reasons=True)
        self.assertEqual(rows[0]["reason"], "It was a question")
        self.points.stop_tracking("room", 4)
        self.assertFalse(self.points.pending_tasks(include_reasons=True))

    def test_hop_pause_one_wake_per_silence_only_for_recorded_work(self):
        from wingsdesk.server.router import Router
        self.state.router = Router(["a", "b"], max_hops=0)
        self.state.router.get_targets("a", "@b discuss", "room")
        self.assertTrue(self.state.router.is_paused("room"))
        self.points.assigned("room", self.msg, "b")
        for burst in range(3):
            start = 1000 * burst
            if burst:
                self.state.store.get_recent.return_value = [dict(sender="a", reply_to=4, timestamp=self.now + start)]
            for delta in range(600, 990, 30):
                self.tick(start + delta)
            self.assertEqual(self.state.agents.trigger_sync.call_count, burst + 1)
            self.assertEqual(self.state.agents.trigger_sync.call_args.args[0], "a")
            self.assertFalse(self.state.router.get_targets("a", "@b more", "room"))
            self.assertTrue(self.state.router.is_paused("room"))

    def test_thirty_requests_one_wake_per_hour_no_history(self):
        for i in range(5, 34):
            self.points.assigned("room", dict(self.msg, id=i), "a")
        self.state.store.get_by_id.side_effect = lambda i: dict(self.msg, id=i)
        for i in range(10):
            self.tick(1250 + i * 3600)
            self.tick(1250 + i * 3600 + 3599)
            self.state.expectations = ExpectationStore(self.path)
        self.state.store.add.assert_not_called()
        self.assertEqual(self.state.agents.trigger_sync.call_count, 10)
        ids = self.state.agents.trigger_sync.call_args.kwargs["pending_ids"]
        self.assertEqual(len(set(ids)), 30)

    def test_busy_defers_hourly_retry_without_catchup_burst(self):
        self.tick(600)
        self.bridge.is_active.return_value = True
        self.tick(4200)
        self.tick(7800)
        self.state.agents.trigger_sync.assert_called_once()
        self.bridge.is_active.return_value = False
        self.tick(8000)
        self.tick(11599)
        self.assertEqual(self.state.agents.trigger_sync.call_count, 2)
        self.tick(11600)
        self.assertEqual(self.state.agents.trigger_sync.call_count, 3)

    def test_review_does_not_mask_unfinished_point(self):
        task = self.points.add(self.msg, [dict(words="switch", when="toggle", scope="task")], "a")[0]
        self.points.report(task["id"], "room", 4, "delivered", "proof", "a")
        self.tick(1250)
        self.assertEqual(self.state.agents.trigger_sync.call_args.kwargs["pending_ids"], [1])

    def test_grouped_unavailable_alert_after_two_hours(self):
        self.state.agents.is_available.return_value = False
        # Make all requests reach two hours on the same tick even under heavy load.
        with patch("wingsdesk.server.expectations.time.time", return_value=self.now):
            for i in range(5, 34):
                self.points.assigned("room", dict(self.msg, id=i), "a")
        self.state.store.get_by_id.side_effect = lambda i: dict(self.msg, id=i)
        self.tick(7199)
        self.state.store.add.assert_not_called()
        self.tick(7201)
        self.state.expectations = ExpectationStore(self.path)
        self.tick(15000)
        self.state.store.add.assert_called_once()
        self.assertIn("30 open requests", self.state.store.add.call_args.args[1])
