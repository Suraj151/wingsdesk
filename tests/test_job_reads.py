"""A job thread is read once in full, then only what is new."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wingsdesk.server import mcp_bridge
from wingsdesk.server.jobs import JobStore


class JobReads(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.jobs = JobStore(str(Path(folder) / "jobs.json"))
        self.enterContext(mock.patch.multiple(mcp_bridge, jobs=self.jobs, registry=None, _job_seen={}, _job_read_at={},
                                              _last_read_channel={}, _last_read_job_id={}, _work_context={}))
        self.job = self.jobs.create("Fix the cart", "task", "general", "maya", body="All prices are wrong")["id"]
        self.jobs.add_message(self.job, "maya", "@claude please start")

    def read(self, who="claude", **kw):
        head, *rows = json.loads(mcp_bridge.chat_read(sender=who, job_id=self.job, **kw))
        return head, [m["text"] for m in rows]

    def test_everything_then_only_what_is_new(self):
        head, rows = self.read()
        self.assertIn("All prices are wrong", head["text"])
        self.assertEqual(rows, ["@claude please start"])
        self.jobs.add_message(self.job, "claude", "on it")
        self.jobs.add_message(self.job, "maya", "@claude also the totals")
        head, rows = self.read()
        self.assertEqual(rows, ["@claude also the totals"])
        self.assertIn("since_id=-1", head["text"])
        self.assertTrue(head["when_finished"])
        self.assertEqual(self.read()[1], [])
        self.assertEqual(self.read(since_id=-1)[1], ["@claude please start", "on it", "@claude also the totals"])

    def test_each_agent_has_its_own_place(self):
        self.read()
        head, rows = self.read("codex")
        self.assertEqual(rows, ["@claude please start"])
        self.assertIn("All prices are wrong", head["text"])

    def test_reading_everything_again_does_not_go_back(self):
        self.read()
        self.read(since_id=-1)
        self.assertEqual(self.read()[1], [])

    def test_a_new_start_reads_everything(self):
        self.enterContext(mock.patch.multiple(mcp_bridge, _roles={}, _cursors={}, _save_cursors=lambda: None))
        self.read()
        mcp_bridge.purge_identity("claude")
        self.assertEqual(self.read()[1], ["@claude please start"])


if __name__ == "__main__":
    unittest.main()
