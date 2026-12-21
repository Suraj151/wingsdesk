"""Exercise persisted workflows with an isolated clock and no live agent triggers."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from wingsdesk.server import background
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore, compute_next_run


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "data.json")

    @patch("wingsdesk.server.schedules.time.time", return_value=1000)
    def test_due_boundary_and_exactly_one_delivery(self, clock):
        schedules = ScheduleStore(self.path)
        schedules.create("review", ["a", "b"], "design", one_shot=True, send_at=1060)
        chat = Mock()
        clock.return_value = 1059
        background._dispatch_due(schedules, chat)
        chat.add.assert_not_called()
        clock.return_value = 1060
        background._dispatch_due(schedules, chat)
        background._dispatch_due(ScheduleStore(self.path), chat)
        chat.add.assert_called_once_with("user", "@a @b review", channel="design")
        self.assertEqual(ScheduleStore(self.path).list_all(), [])

    @patch("wingsdesk.server.schedules.time.time", return_value=1000)
    def test_pause_reload_resume_missed_intervals(self, clock):
        schedules = ScheduleStore(self.path)
        key = schedules.create("check", ["a"], interval_seconds=300)["id"]
        schedules.toggle(key)
        clock.return_value = 5000
        schedules = ScheduleStore(self.path)
        self.assertEqual(schedules.run_due(), [])
        schedules.toggle(key)
        chat = Mock()
        background._dispatch_due(schedules, chat)
        background._dispatch_due(schedules, chat)
        chat.add.assert_called_once()
        self.assertEqual(ScheduleStore(self.path).get(key)["next_run"], 5300)

    @patch("wingsdesk.server.schedules.time.time", return_value=1000)
    def test_failed_send_remains_due(self, clock):
        schedules = ScheduleStore(self.path)
        schedules.create("check", ["a"], one_shot=True, send_at=1100)
        clock.return_value = 1100
        chat = Mock()
        chat.add.side_effect = OSError
        with self.assertRaises(OSError):
            background._dispatch_due(schedules, chat)
        self.assertEqual(len(ScheduleStore(self.path).run_due()), 1)

    def test_daily_year_rollover(self):
        last = datetime(2026, 12, 31, 23, 59).timestamp()
        self.assertEqual(datetime.fromtimestamp(compute_next_run(0, last, "00:01")),
                         datetime(2027, 1, 1, 0, 1))

    def job(self, jobs, status="open"):
        return jobs.create("test", "task", "design", "user", status=status)["id"]

    def test_job_thread_delete_preserves_other_ids(self):
        jobs = JobStore(self.path)
        key = self.job(jobs)
        first = jobs.add_message(key, "a", "remove", attachments=["file"])
        second = jobs.add_message(key, "b", "keep")
        for _ in range(2):
            jobs.delete_message(key, first["id"])
        removed, kept = JobStore(self.path).get_messages(key)
        self.assertEqual((removed["text"], removed["attachments"]), ("", []))
        self.assertEqual(dict(kept, job_id=key), second)

    def test_job_reorder_ignores_duplicate_unknown_and_foreign_ids(self):
        jobs = JobStore(self.path)
        a, b, c = [self.job(jobs) for _ in range(3)]
        other = self.job(jobs, "done")
        jobs.reorder("open", [a, a, other, 999, c])
        rows = JobStore(self.path).list_all(status="open")
        self.assertEqual([r["id"] for r in sorted(rows, key=lambda r: -r["sort_order"])], [a, c, b])
        self.assertEqual(jobs.get(other)["status"], "done")

    def test_job_transitions_keep_history(self):
        jobs = JobStore(self.path)
        key = self.job(jobs)
        jobs.add_message(key, "a", "history")
        for status in ("done", "archived", "open"):
            jobs.update_status(key, status)
            jobs = JobStore(self.path)
            self.assertEqual(jobs.get(key)["status"], status)
            self.assertEqual(jobs.get_messages(key)[0]["text"], "history")

    def test_draft_edits_do_not_invalidate_active_rules(self):
        rules = RuleStore(self.path)
        key = rules.propose("draft", "a")["id"]
        rules.make_draft(key)
        before = rules.active_list()
        rules.edit(key, "updated")
        self.assertEqual(RuleStore(self.path).active_list(), before)

    def test_active_edits_invalidate_agents_individually(self):
        rules = RuleStore(self.path)
        key = rules.propose("first", "a")["id"]
        rules.activate(key)
        for agent in ("a", "b"):
            rules.report_agent_sync(agent, rules.epoch)
        rules.edit(key, "second")
        rules.report_agent_sync("b", rules.epoch)
        agents = rules.agent_freshness()["agents"]
        self.assertEqual((agents["a"]["status"], agents["b"]["status"]), ("stale", "fresh"))
        self.assertEqual(RuleStore(self.path).active_list()["rules"], ["second"])

    def test_active_removal_survives_reload(self):
        rules = RuleStore(self.path)
        for action in (rules.deactivate, rules.make_draft, rules.delete):
            key = rules.propose("test", "a")["id"]
            rules.activate(key)
            epoch = rules.epoch
            action(key)
            self.assertGreater(rules.epoch, epoch)
            self.assertEqual(RuleStore(self.path).active_list()["rules"], [])
