"""Replay the terminal prompts, independently of a provider's interpretation."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.agents import wrapper
from wingsdesk.server.expectations import ExpectationStore


class ExpectationDelivery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.queue = Path(folder.name) / "queue"
        self.store = ExpectationStore(str(self.queue.with_suffix(".json")))

    def decide(self, number, words, when, kind="do"):
        message = dict(id=number, text=words, channel="general")
        point = dict(words=words, when=when, scope="channel", kind=kind)
        return self.store.add(message, [point], "codex")[0]["id"]

    def watch(self, entries, responses):
        self.queue.write_text("".join(json.dumps(e) + "\n" for e in entries))
        prompts = []
        stop = threading.Event()

        def fetch(port, token, channel, job):
            return dict(epoch=7, rules=["Respect privacy"], refresh_interval=0,
                        **responses[len(prompts)])

        with patch.object(wrapper, "_fetch_active_rules", side_effect=fetch) as calls, \
                patch.object(wrapper, "_fetch_role", return_value=""), \
                patch.object(wrapper, "_report_rule_sync"), \
                patch.object(wrapper, "_wait_for_message", side_effect=lambda _: stop.set()), \
                patch.object(wrapper.time, "sleep"):
            wrapper._queue_watcher(lambda: ("codex", self.queue),
                                   lambda p: prompts.append(p) or True, stop_event=stop)
        self.assertEqual([call.args[2:] for call in calls.call_args_list],
                         [(e["channel"], e.get("job_id")) for e in entries])
        self.assertEqual(len(prompts), len(entries))
        return prompts

    def test_decision_then_correction_and_same_followup(self):
        request = "Build the skill form"
        original = "List each channel as a checkbox"
        correction = "Type a channel name or tick All channels. Never list every channel."
        when = "choosing channels in any form"
        old = self.decide(1, original, when)
        before = self.store.brief("general", request)
        new = self.decide(2, correction, when)
        self.store.replace(old, new)
        after = self.store.brief("general", request)
        entries = [dict(channel="general", prompt=request)] * 4
        baseline, first, corrected, repeated = self.watch(entries, [
            {}, dict(expectations=before), dict(expectations=after), dict(expectations=after)])
        self.assertNotIn(when, baseline)
        self.assertIn(original, first)
        self.assertNotIn(original, corrected)
        self.assertIn(correction, corrected)
        self.assertEqual(corrected, repeated)
        self.assertNotIn("RULES:", repeated)

    def test_job_session_and_unrelated_channel(self):
        words = "Keep the middle view unchanged"
        self.decide(1, words, "folding the left panel", "keep")
        ask = "Change the folded panel icons"
        guidance = self.store.brief("general", ask)
        job, session, other = self.watch([
            dict(channel="general", job_id=42), dict(channel="general", prompt=ask),
            dict(channel="work")], [dict(expectations=guidance), dict(expectations=guidance),
                                   dict(expectations=self.store.brief("work", ask))])
        self.assertIn("job_id=42", job)
        self.assertLess(job.index("Respect privacy"), job.index(words))
        self.assertIn(ask, session)
        self.assertIn("(must stay)", session)
        self.assertIn(words, session)
        self.assertNotIn(words, other)
        self.assertIn("Discard expectations", other)

    def test_shared_context_rejects_private_text_even_if_returned(self):
        secret = "private decision"
        entries = [dict(channel=c) for c in ("general", "host", "shared-guest", "general")]
        prompts = self.watch(entries, [dict(expectations=secret, **extra)
                                      for extra in ({}, {"room": "team"}, {"room": "remote"}, {})])
        self.assertEqual([secret in p for p in prompts], [True, False, False, True])

    def test_controls_and_bad_payload(self):
        first, second = self.watch([dict(channel="general", prompt="work")] * 2,
                                   [dict(expectations="one\r\ntwo\x1b three"), dict(expectations=["bad"])])
        self.assertIn("one two three", first)
        self.assertNotIn("bad", second)
        self.assertIn("Discard expectations", second)
