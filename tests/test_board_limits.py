import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from fastapi import HTTPException
from tests.sharing_room import Room
from wingsdesk.message_limits import MESSAGE_CHARS
from wingsdesk.server.jobs import MAX_BODY, JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.sharing.host import Host


class Limits(Room):
    async def test_storage_failure_and_retry(self):
        client = await self.member(await self.invite(), 'Lena')
        for path, data in (("jobs", dict(title="Fix")), ("rules", dict(action="add", text="Check"))):
            body = dict(method="POST", path=path, data=data)
            with patch("wingsdesk.server.work_store.os.fsync", side_effect=OSError(errno.ENOSPC, "full")):
                res = await client.post("work", json=body)
                self.assertEqual(res.status_code, 507)
            read = await client.post("work", json=dict(method="GET", path=path))
            self.assertEqual(read.json()["result"], [])
            saved = await client.post("work", json=body)
            self.assertEqual(saved.json()["result"]["id"], 1)

    async def test_limits(self):
        client = await self.member(await self.invite(), 'Lena')
        async def send(path, data, code=200, method="POST"):
            response = await client.post("work", json=dict(method=method, path=path, data=data))
            self.assertEqual(response.status_code, code, response.text[:80])
            return response.json().get("result")
        await send("jobs", dict(title="First"))
        for path, fields, key, cap in (
            ("jobs", {}, "title", 120),
            ("jobs", {"title": "job"}, "body", MAX_BODY),
            ("jobs", {"title": "job"}, "type", 30),
            ("jobs", {"title": "job"}, "assignee", 128),
            ("jobs/1/messages", {}, "text", MESSAGE_CHARS),
            ("rules", {"action":"add"}, "text", 1000),
            ("rules", {"action":"add", "text":"rule"}, "reason", 240),
        ):
            with self.subTest(path=path, key=key):
                exact = "é" * cap
                result = await send(path, dict(fields, **{key:exact}))
                self.assertEqual(result[key], exact)
                before = await send("", {}, method="GET")
                for bad in (exact+"x", exact*4, None, 12):
                    await send(path, dict(fields, **{key:bad}), 422)
                self.assertEqual(before, await send("", {}, method="GET"))
        await send("jobs", dict(title="Recovered"))


class Failures(unittest.TestCase):
    def test_rate_window(self):
        host = Mock(rates={})
        with patch("wingsdesk.sharing.host.time.monotonic", return_value=100) as now:
            for _ in range(240):
                Host.rate(host, dict(id=1), "work", 240)
            with self.assertRaises(HTTPException) as err:
                Host.rate(host, dict(id=1), "work", 240)
            self.assertEqual(err.exception.status_code, 429)
            Host.rate(host, dict(id=2), "work", 240)
            now.return_value += 60.01
            Host.rate(host, dict(id=1), "work", 240)

    def test_failed_save_does_not_resurface(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for cls, create in ((JobStore, lambda s,t:s.create(t,"job","one","Maya")),
                            (RuleStore, lambda s,t:s.propose(t,"Maya"))):
            for failure in ("fsync", "replace"):
                with self.subTest(store=cls.__name__, failure=failure):
                    path = root / (cls.__name__ + failure)
                    store = cls(path)
                    create(store, "First")
                    before = cls(path).list_all()
                    with patch("wingsdesk.server.work_store.os."+failure, side_effect=OSError(errno.ENOSPC, "full")):
                        with self.assertRaises(OSError):
                            create(store, "Rejected")
                    self.assertEqual(cls(path).list_all(), before)
                    self.assertEqual(store.list_all(), before)
                    saved = create(store, "Recovered")
                    self.assertEqual(saved["id"], 2)
                    self.assertEqual(cls(path).list_all(), before+[saved])

    def test_one_write_per_job_edit(self):
        from wingsdesk.sharing.work import patch_job
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'jobs'
        jobs = JobStore(path)
        jobs.create("First", "job", "one", "Maya")
        with patch.object(jobs, "_write", wraps=jobs._write) as write:
            saved = patch_job(jobs, 1, dict(status="open", title="Next", assignee="Ben"), shared=True)
            self.assertEqual(write.call_count, 1)
        self.assertEqual(JobStore(path).get(1), saved)
        self.assertEqual((saved["status"], saved["title"], saved["assignee"]), ("open", "Next", "Ben"))
