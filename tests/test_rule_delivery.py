import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.agents import wrapper


class RuleDelivery(unittest.TestCase):
    def exercise(self, interval, outcomes):
        stop = threading.Event()
        reports, prompts = [], []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'queue'
            def trigger():
                path.write_text('{"channel":"general"}\n')
            def deliver(prompt):
                prompts.append("RULES:" in prompt)
                if len(prompts) == len(outcomes):
                    stop.set()
                else:
                    trigger()
                outcome = outcomes[len(prompts)-1]
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            trigger()
            data = dict(epoch=4, rules=['Use the room rules'])
            if interval is not None:
                data['refresh_interval'] = interval
            with patch.object(wrapper, '_fetch_role', return_value=''), patch.object(
                    wrapper, '_fetch_active_rules', return_value=data), patch.object(
                    wrapper, '_report_rule_sync', side_effect=lambda *a: reports.append(len(prompts))), patch.object(
                    wrapper.time, 'sleep'):
                wrapper._queue_watcher(lambda: ('claude', path), deliver, agent_name='claude', stop_event=stop)
        return prompts, reports

    def test_revocation_preserves_unrelated_trigger(self):
        stop = threading.Event()
        prompts = []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'queue'
            path.write_text('{"channel":"keep"}\n{"channel":"drop","prompt":"obsolete"}\n')
            def delay(seconds):
                if seconds == wrapper.QUEUE_CHECK:
                    stop.set()
            with patch.object(wrapper, '_fetch_role', return_value=''), patch.object(
                    wrapper, '_fetch_active_rules', return_value=None), patch.object(
                    wrapper, '_selected_entry', side_effect=[True, True, True, False, True]), patch.object(
                    wrapper.time, 'sleep', side_effect=delay):
                wrapper._queue_watcher(lambda: ('claude', path), prompts.append, stop_event=stop)
        self.assertEqual(len(prompts), 1)
        self.assertIn('#keep', prompts[0])
        self.assertNotIn('obsolete', prompts[0])

    def test_default_every_fifth_trigger(self):
        self.assertEqual(self.exercise(None, [True] * 6), ([True, False, False, False, True, False], [1, 5]))

    def test_explicit_every_trigger(self):
        self.assertEqual(self.exercise(1, [True, True]), ([True, True], [1, 2]))

    def test_no_success_before_confirmed_delivery(self):
        self.assertEqual(self.exercise(0, [False, OSError(), True, True]), ([True, True, True, False], [3]))

    def test_periodic_failure_retries_next_trigger(self):
        self.assertEqual(self.exercise(3, [True, True, False, True]), ([True, False, True, True], [1, 4]))

    def test_another_channel_brings_its_own_rules_at_the_same_epoch(self):
        stop, prompts, own = threading.Event(), [], {"general": ["everywhere", "in general"], "shop": ["everywhere", "in shop"], "empty": ["everywhere"]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue"
            queue = iter(["shop", "general", "general", "empty"])
            path.write_text('{"channel":"general"}\n')
            def delay(seconds):
                if seconds == wrapper.QUEUE_CHECK:
                    nxt = next(queue, None)
                    if nxt is None:
                        stop.set()
                    else:
                        path.write_text('{"channel":"%s"}\n' % nxt)
            with patch.object(wrapper, "_fetch_role", return_value=""), patch.object(
                    wrapper, "_fetch_active_rules", side_effect=lambda p, t, channel, j: dict(epoch=7, rules=own[channel], refresh_interval=0)), patch.object(
                    wrapper, "_report_rule_sync"), patch.object(wrapper.time, "sleep", side_effect=delay):
                wrapper._queue_watcher(lambda: ("claude", path), lambda p: prompts.append(p) or True, stop_event=stop)
        self.assertEqual(len(prompts), 5)
        self.assertEqual([("in general" in p, "in shop" in p) for p in prompts], [(True, False), (False, True), (True, False), (False, False), (False, False)])
        self.assertEqual(["don't apply in this channel" in p for p in prompts], [False, True, True, False, True])
        self.assertNotIn("RULES", prompts[3], "nothing new, so nothing is repeated")

    def test_separate_prompts_even_at_same_epoch(self):
        stop = threading.Event()
        prompts = []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue"
            path.write_text('{"channel":"alpha","job_id":1}\n{"channel":"beta","job_id":1}\n{"channel":"general"}\n')
            def delay(seconds):
                if seconds == wrapper.QUEUE_CHECK:
                    stop.set()
            def rules(port, token, channel, job):
                data = dict(epoch=7, rules=["local"], refresh_interval=0)
                if channel != "general":
                    data.update(room=channel, shared_rules=[channel + " only"])
                return data
            with patch.object(wrapper, "_fetch_role", return_value=""), patch.object(
                    wrapper, "_fetch_active_rules", side_effect=rules), patch.object(
                    wrapper, "_report_rule_sync"), patch.object(wrapper.time, "sleep", side_effect=delay):
                wrapper._queue_watcher(lambda: ("claude", path), prompts.append, stop_event=stop)
        self.assertEqual(len(prompts), 3)
        for i, name in enumerate(("alpha", "beta")):
            self.assertIn(name + " only", prompts[i])
            self.assertNotIn(name + " only", prompts[1-i])
            self.assertNotIn(name + " only", prompts[2])
        self.assertIn("local", prompts[2])
