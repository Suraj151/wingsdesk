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

    def watch(self, entries, responses, skipped=0):
        self.queue.write_text("".join(json.dumps(e) + "\n" for e in entries))
        prompts = []
        stop = threading.Event()

        answers = iter(responses)

        def fetch(port, token, channel, job):
            return dict(epoch=7, rules=["Respect privacy"], refresh_interval=0) | next(answers)

        with patch.object(wrapper, "_fetch_active_rules", side_effect=fetch) as calls, \
                patch.object(wrapper, "_fetch_role", return_value=""), \
                patch.object(wrapper, "_report_rule_sync"), \
                patch.object(wrapper, "_wait_for_message", side_effect=lambda _: stop.set()), \
                patch.object(wrapper.time, "sleep"):
            wrapper._queue_watcher(lambda: ("codex", self.queue),
                                   lambda p: prompts.append(p) or True, stop_event=stop)
        self.assertEqual([call.args[2:] for call in calls.call_args_list],
                         [(e["channel"], e.get("job_id")) for e in entries])
        self.assertEqual(len(prompts), len(entries) - skipped)
        return prompts

    def test_pending_survives_repeated_wakes_but_not_a_change_of_scope(self):
        record = dict(pending_tasks=[dict(id=1, request=3, phase="work", words="Check switch")],
                      pending_scope=["general", "", 0, "codex"])
        prompts = self.watch([dict(channel="general", prompt="update")] * 4,
                             [record, record, dict(record, room="other"), dict(record, pending_scope=["general", "", 7, "codex"])])
        self.assertEqual(["Check switch" in text for text in prompts], [True, True, False, False])

    def test_deadline_events_are_scoped_and_rechecked_at_delivery(self):
        for room, job in [("", 0), ("shared", 0), ("", 7), ("shared", 7)]:
            version = ["deadline_overdue", 2800, 2800]
            entry = dict(channel="general", pending_id=1, pending_ids=[1, 2], pending_room=room,
                         deadline_events={"1": [101, "stopped notice", version], "2": [102, "request 102 is overdue.", version]})
            if job:
                entry["job_id"] = job
            record = dict(room=room, pending_scope=["general", room, job, "codex"], pending_actionable=[2],
                          deadline_notices={"1": version, "2": version})
            self.watch([entry], [dict(record, deadline_notices={})], skipped=1)
            self.watch([entry], [dict(record, deadline_notices={"2": ["deadline_ask", 3300, 4400]})], skipped=1)
            prompt, = self.watch([entry], [record])
            self.assertIn("request 102 is overdue.", prompt)
            self.assertIn("reply_to=102", prompt)
            self.assertNotIn("stopped notice", prompt)
            self.watch([entry], [dict(record, pending_actionable=[])], skipped=1)
            self.watch([entry], [dict(record, pending_scope=["general", room, job, "claude"])], skipped=1)

    def test_grouped_reminder_rechecks_all_ids_beyond_preview(self):
        entry = dict(channel="general", pending_id=1, pending_ids=list(range(1, 31)))
        record = dict(pending_scope=["general", "", 0, "codex"], pending_actionable=list(range(2, 31)))
        prompt, = self.watch([entry], [record])
        self.assertIn("tasks [" + ", ".join(map(str, range(2, 31))) + "]", prompt)
        self.assertNotIn("tasks [1,", prompt)
        self.watch([entry], [dict(record, pending_scope=["other", "", 0, "codex"])], skipped=1)

    def test_person_words_choose_decision_under_tight_budget(self):
        guidance = ('Owner decisions: [1] editing: “Preserve indentation” '
                    '[2] testing: “Verify reconnect” ' + wrapper._TAIL)
        for word, other in [('indentation', 'reconnect'), ('reconnect', 'indentation')]:
            batch = [dict(sender="owner", text=word),
                     dict(sender="claude", text=(other + " ") * 10)]
            waiting = dict(messages=json.dumps(batch), agents=["claude"], last=2)
            with patch("wingsdesk.server.context_score.budget", return_value=(100, "small")), \
                    patch.object(wrapper, "_report_delivered"):
                prompt, = self.watch([dict(channel="general")],
                                     [dict(expectations=guidance, waiting=waiting)])
            chosen = prompt.split("Owner decisions: ")[-1]
            self.assertIn(word, chosen)
            self.assertNotIn(other, chosen)

    def test_stopped_reminder_skipped_before_paste(self):
        prompts = self.watch([dict(channel="general", pending_id=8), dict(channel="general", prompt="next")],
                             [{}, {}], skipped=1)
        self.assertIn("next", prompts[0])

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

    def test_reminders_count_each_channel_separately(self):
        private = dict(task={"agent":"codex"}, refresh_interval=5)
        shared = dict(task={"agent":"a/codex"}, room="room", shared_rules=["Read only"], refresh_interval=1)
        prompts = self.watch([dict(channel=c, prompt="question") for c in ["one","two"] * 6],
                             [private, shared] * 6)
        self.assertEqual([i+1 for i,p in enumerate(prompts[::2]) if "Respect privacy" in p], [1,5])
        self.assertIn("Reapply #one rules", prompts[2])
        self.assertTrue(all("Read only" in p for p in prompts[1::2]))

    def test_private_shared_job_and_same_room_rule_changes(self):
        task = dict(agent="maya/codex", host="maya", skills=["PRIVATE"])
        team = dict(task=task, room="team", shared_rules=["No deployment"])
        entries = [dict(channel="alpha", prompt=f"question {i}") for i in range(5)]
        entries[3]["job_id"] = 9
        first, second, changed, job, local = self.watch(entries, [
            team, team, dict(team, shared_rules=["No shell"]), team,
            dict(task={"agent":"codex", "skills":["PRIVATE"]})])
        self.assertIn("maya/codex", first)
        self.assertIn("Reply only here", first)
        self.assertIn("No deployment", first)
        self.assertIn("Rules v7 unchanged", second)
        self.assertNotIn("No deployment", second)
        self.assertIn("No shell", changed)
        self.assertIn("job_id=9", job)
        self.assertIn("No deployment", job)
        for i, prompt in enumerate((first, second, changed, job)):
            self.assertNotIn("PRIVATE", prompt)
            self.assertIn(f"question {i}", prompt)
        self.assertIn("Private.", local)
        self.assertIn("PRIVATE", local)
        self.assertIn("Discard the previous", local)

    def test_focused_decisions_preserve_quotes_without_repeated_index(self):
        for i in range(12):
            self.decide(i+1, "Keep the sidebar visible", "sidebar layout")
        self.decide(13, "Save backups", "installer copies")
        text = self.store.brief("general", "adjust sidebar", focused=True)
        self.assertEqual(text.count("Keep the sidebar visible"), 1)
        self.assertNotIn("installer", text)
        self.assertIn("chat_expect", text)
