from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from wingsdesk.server import task_watch
from wingsdesk.server.expectations import ExpectationStore


class DeadlineNotices(TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(TemporaryDirectory())) / 'tasks.json'
        self.task = dict(channel='general', id=11, timestamp=1000, text='deliver in 30 minutes')
        self.state = SimpleNamespace(expectations=ExpectationStore(self.file), store=Mock(), agents=Mock(), router=Mock())
        self.state.expectations.add(self.task, [dict(words='deliver', when='this request')], 'agent')
        self.state.store.get_by_id.return_value = self.task
        self.state.store.get_recent.return_value = []
        self.state.router.is_paused.return_value = False
        self.bridge = Mock()
        self.bridge._expectations.side_effect = lambda *_: self.state.expectations
        self.bridge.is_active.return_value = True

    def tick(self, *times):
        for t in times:
            self.state.expectations = ExpectationStore(self.file)
            task_watch.check(self.state, self.bridge, now=t)

    def test_late_halfway_check_without_restart(self):
        state = self.state
        state.expectations = ExpectationStore(self.file.with_name("long.json"))
        task = dict(self.task, text="deliver in 2 hours")
        state.store.get_by_id.return_value = task
        state.expectations.add(task, [dict(words="deliver", when="this request")], "agent")
        for t in (4599, 5200, 5499):
            task_watch.check(state, self.bridge, now=t)
        state.agents.trigger_sync.assert_called_once()
        state.store.add.assert_called_once()
        self.assertIn("needs a reply", state.store.add.call_args.args[1])
        task_watch.check(state, self.bridge, now=5500)
        self.assertIn("no confirmed delivery update", state.store.add.call_args.args[1])

    def test_delayed_checks_ask_once_per_checkpoint_across_restart(self):
        self.tick(2100, 2199)
        self.state.agents.trigger_sync.assert_called_once()
        self.assertIn("needs a reply", self.state.store.add.call_args.args[1])
        self.tick(2510, 2799)
        self.assertEqual(self.state.agents.trigger_sync.call_count, 2)
        self.assertEqual(self.state.store.add.call_count, 2)
        self.assertIn("needs a reply", self.state.store.add.call_args.args[1])

    def test_silence_boundary_after_delayed_second_checkpoint(self):
        self.tick(2260, 2559)
        self.state.agents.trigger_sync.assert_called_once()
        self.state.store.add.assert_called_once()
        self.tick(2560, 2561)
        self.assertEqual(self.state.store.add.call_count, 2)
        self.assertIn("no confirmed delivery update", self.state.store.add.call_args.args[1])

    def test_wake_after_deadline_only_reports_overdue_once(self):
        self.tick(1800, 8800, 9000)
        self.state.agents.trigger_sync.assert_not_called()
        self.state.store.add.assert_called_once()
        self.assertIn("overdue", self.state.store.add.call_args.args[1])

    def test_once_while_busy_across_restart(self):
        self.tick(1899, 1900, 1901, 2200, 2201, 2500, 2800, 2801)
        self.assertEqual(self.state.store.add.call_count, 4)
        for call in self.state.store.add.call_args_list:
            self.assertEqual(call.kwargs['channel'], 'general')

    def test_revised_deadline_survives_history_rollover(self):
        self.state.store.get_recent.return_value = [dict(sender='agent', reply_to=11, timestamp=1600,
                                                          text='Will slip, ready in an hour')]
        self.tick(1601, 1602)
        self.state.store.get_recent.return_value = []
        self.tick(2801)
        self.assertEqual(self.state.store.add.call_count, 1)
        self.assertEqual(self.state.expectations.pending_tasks()[0]['deadline'], 5200)
        self.tick(3400)
        self.assertEqual(self.state.store.add.call_count, 2)

    def test_explicit_revision_wins_over_time_in_reason(self):
        import time
        self.state.store.get_recent.return_value = [dict(sender='agent', reply_to=11, timestamp=1600,
            text='Will slip: check in 5 minutes failed. New time 23:30.')]
        self.tick(1601, 1602)
        self.state.store.add.assert_called_once()
        notice = self.state.store.add.call_args.args[1]
        self.assertIn("check in 5 minutes failed", notice)
        due = self.state.expectations.pending_tasks()[0]['deadline']
        self.assertEqual(time.strftime("%H:%M", time.localtime(due)), "23:30")

    def test_stop_survives_restart(self):
        self.state.expectations.stop_tracking('general', 11)
        self.tick(1900, 2800)
        self.state.store.add.assert_not_called()
