import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.server import search as desktop_search
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.store import MessageStore


class SearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.messages = MessageStore(str(Path(tmp.name) / 'messages.jsonl'))
        self.jobs = JobStore(str(Path(tmp.name) / 'jobs.json'))
        app = FastAPI()
        desktop_search.install(app, lambda req: req.headers.get("x-session-token") == "test",
                               lambda: self.messages, lambda: self.jobs)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.messages.add("Sam", "Needle", channel="work", timestamp=100, _bulk=True)
        self.messages.add("Raj", "Needle `sample`", attachments=[{"name": "abc.py"}], timestamp=200, _bulk=True)
        self.jobs.create("Needle task", "task", "work", "Sam", created_at=300)
        self.jobs.add_message(1, "Raj", "needle", timestamp=400)

    def query(self, **params):
        response = self.client.get('/api/search', params=params, headers={"x-session-token": "test"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def test_local_filters(self):
        self.assertEqual(self.client.get('/api/search').status_code, 403)
        self.assertEqual([m["timestamp"] for m in self.query(q="NEEDLE")["results"]], [400, 300, 200, 100])
        self.assertEqual(len(self.query(q="abc.py", agent="@raj", channel="#general", code=True,
                                        file=True, start=200, end=201)["results"]), 1)
        self.assertFalse(self.query(q="needle", end=100)["results"])
        self.assertEqual(self.query(scope="chat", channel="work")["results"][0]["id"], 0)
        self.assertEqual(self.query(scope="jobs", agent="raj")["results"][0]["job_id"], 1)
        self.jobs.delete_message(1, 0)
        self.assertFalse(self.query(scope="jobs", agent="raj")["results"])

    def test_out_of_order_and_equal_timestamps(self):
        self.messages.add("Sam", "Needle", timestamp=900, _bulk=True)
        for _ in range(80):
            latest = self.messages.add("Raj", "Needle", timestamp=250, _bulk=True)
        hits = self.query(q="needle")
        self.assertEqual([h["timestamp"] for h in hits["results"][:4]], [900, 400, 300, 250])
        self.assertEqual(hits["results"][3]["id"], latest["id"])
        self.assertTrue(hits["more"])

    def test_cap(self):
        for i in range(80):
            self.messages.add("Raj", "a"*500, timestamp=i, _bulk=True)
        hits = self.query(q="aaa")
        self.assertTrue(hits["more"])
        self.assertEqual(len(hits["results"]), 50)
        self.assertLess(len(hits["results"][0]["excerpt"]), 330)

    def test_cursor_over_ties_and_live_arrivals(self):
        for i in range(125):
            self.messages.add("Raj", "needle", timestamp=300, _bulk=True)
        page = self.query(q="needle")
        self.messages.add("Raj", "needle", timestamp=500, _bulk=True)
        seen = []
        while True:
            seen.extend((hit["job_id"], hit["id"]) for hit in page["results"])
            if not page["more"]:
                break
            page = self.query(q="needle", before=page["next"])
        self.assertEqual(len(seen), 129)
        self.assertEqual(len(set(seen)), 129)
        self.assertIn((1, None), seen)
        for bad in ("x", "{}", "[NaN,0,0]", "[1,true,0]"):
            self.assertEqual(self.client.get('/api/search', params={'before': bad},
                                             headers={'x-session-token': 'test'}).status_code, 400)
