import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from wingsdesk.desktop import ui
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.routes import overview


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name + "/jobs.json"
        self.jobs = JobStore(self.path)

    def ask(self):
        key = self.jobs.create("A", "job", "general", "ben")["id"]
        self.jobs.ask(key, ["codex"])
        return key

    def report(self, key):
        self.assertEqual(self.jobs.report(key, "codex", float("inf")), "ready")

    def poll(self, cursor):
        headers = {} if cursor is None else {"X-WingsDesk-Reports": cursor}
        request = SimpleNamespace(query_params={}, headers=headers)
        with patch.object(overview, "_overview_local", return_value=True), \
                patch.object(overview, "state") as state, patch.object(overview, "_progress"), \
                patch("wingsdesk.agents.overview.collect", return_value={"agents": []}):
            state.jobs = self.jobs
            return asyncio.run(overview.agent_overview(request))

    def test_protocol(self):
        self.report(self.ask())
        self.assertEqual(len(json.loads(self.poll(None).body)["ready_jobs"]), 1)
        with patch.object(self.jobs, "list_all", side_effect=AssertionError):
            self.assertEqual(json.loads(self.poll("skip").body), {"agents": []})
            notice = ui.Notifier()
            def snapshot(cursor):
                return ui.parse_overview(json.loads(self.poll(cursor).body))
            self.assertEqual(notice.changes(snapshot("baseline")), [])
            self.report(self.ask())
            self.report(self.ask())
            snap = snapshot(str(notice.report_cursor))
            self.assertIn("2 jobs", notice.changes(snap)[0])
            self.assertEqual(notice.changes(snap), [])
            self.assertEqual(notice.changes(snapshot(str(notice.report_cursor))), [])
        for bad in ("NaN", "-1", "inf", "oops"):
            self.assertEqual(self.poll(bad).status_code, 400)

    @patch("wingsdesk.server.jobs.time.time", return_value=10)
    def test_restart_and_reask(self, clock):
        key = self.ask()
        self.report(key)
        self.jobs = JobStore(self.path)
        self.assertEqual(self.jobs.ready_summary(None), (10, 0))
        self.jobs.ask(key, ["codex"])
        self.report(key)
        latest, count = self.jobs.ready_summary(10)
        self.assertGreater(latest, 10)
        self.assertEqual(count, 1)
        self.jobs.delete(key)
        self.assertEqual(self.jobs.ready_summary(10)[1], 0)

    def test_failed_save(self):
        key = self.ask()
        with patch.object(self.jobs, "_snapshot", side_effect=OSError), self.assertRaises(OSError):
            self.report(key)
        self.assertEqual(self.jobs.ready_summary(None), (0, 0))
