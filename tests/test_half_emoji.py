"""A text cut in the middle of an emoji, by a program or a limit, on every way into the app.

Before, a chat message like that cost the page its connection and was gone; a scheduled one stopped every schedule until a restart.
Each case: it is taken with the half replaced, it is listed, the next ordinary one works, and both are there after a restart.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.own_channels import TMP, App
from tests.page_socket import Agent, Page
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.summaries import SummaryStore

HALVES = {"first half": "\ud83d", "second half": "\ude00", "both, the wrong way round": "\ude00\ud83d", "between letters": "a\ud83db"}


class Everywhere(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="half-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)
        cls.agent = Agent(cls.app)
        cls.job = cls.app.ok("POST", "/api/jobs", dict(title="A job", channel="one", created_by="Maya"))["id"]

    def post(self, path, method="POST", **body):
        status, got = self.app.call(method, path, body)
        self.assertLess(status, 300, f"{path}: {status} {got}")
        return got

    def event(self, **event):
        with Page(self.app) as page:
            page.send(event)

    def tool(self, name, **arguments):
        said = self.agent.call(name, **arguments)
        self.assertNotRegex(said, r"(?i)^error|codec|surrogate")

    def test_each_way_in(self):
        """{what: (send this text, where it must be listed)}"""
        n = iter(range(1000))
        ways = {
            "chat message": (lambda t: self.event(type="message", text=t, channel="one", sender="Maya"), "/api/messages?channel=one&limit=500"),
            "an agent's message": (lambda t: self.tool("chat_send", message=t, channel="one"), "/api/messages?channel=one&limit=500"),
            "job": (lambda t: self.post("/api/jobs", title=t, channel="one"), "/api/jobs"),
            "job description": (lambda t: self.post("/api/jobs", title="x", body=t, channel="one"), "/api/jobs"),
            "name of a job": (lambda t: self.post(f"/api/jobs/{self.job}", "PATCH", title=t), "/api/jobs"),
            "message in a job": (lambda t: self.post(f"/api/jobs/{self.job}/messages", text=t, sender="Maya"), f"/api/jobs/{self.job}/messages"),
            "an agent's message in a job": (lambda t: self.tool("chat_send", message=t, job_id=self.job), f"/api/jobs/{self.job}/messages"),
            "scheduled message": (lambda t: self.post("/api/schedules", prompt=t, targets=["claude"], channel="one", spec="every 2h"), "/api/schedules"),
            "rule": (lambda t: self.event(type="rule_propose", text=t, author="Maya"), "/api/rules"),
            "rule of the book": (lambda t: self.post("/api/rules/book", text=t, channels=["one"]), "/api/rules"),
            "an agent's rule": (lambda t: self.tool("chat_rules", action="propose", rule=t), "/api/rules"),
            "skill": (lambda t: self.post("/api/skills", name=f"skill-{next(n)}", description=t, body=t, channels=["one"]), "/api/skills"),
            "summary": (lambda t: self.tool("chat_summary", action="write", text=t, channel="one"), None),
            "title of the window": (lambda t: self.event(type="update_settings", data=dict(title=t)), None),
        }
        for what, (send, listed) in ways.items():
            for how, half in HALVES.items():
                with self.subTest(what, half=how):
                    send(f"{what} {how} {half}")
                    if listed:
                        self.assertIn("\ufffd", str(self.app.ok("GET", listed)))
                    send(f"{what} after {how}")
                    if listed:
                        self.assertIn(f"{what} after {how}", str(self.app.ok("GET", listed)))
        lists = {listed: self.app.ok("GET", listed) for _, listed in ways.values() if listed}
        self.app.stop()
        self.app.start()
        for listed, before in lists.items():
            self.assertEqual(self.app.ok("GET", listed), before, listed)
        with Page(self.app) as page:
            self.assertIn("history_complete", [e["type"] for e in page.first])


class Unsaved(unittest.TestCase):
    """Whatever the reason: what could not be saved is not kept in memory, or it would stop every later save."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def check(self, make, rows, bad, good):
        store = make()
        with self.assertRaises((ValueError, TypeError)):
            bad(store)
        self.assertEqual(rows(store), 0)
        good(store)
        self.assertEqual((rows(store), rows(make())), (1, 1))

    def test_stores(self):
        self.check(lambda: ScheduleStore(self.dir / "s.json"), lambda s: len(s.list_all()),
                   lambda s: s.create("\ud83d", ["claude"], interval_seconds=60), lambda s: s.create("ok", ["claude"], interval_seconds=60))
        self.check(lambda: SummaryStore(self.dir / "u.json"), lambda s: len(s.get_all()),
                   lambda s: s.write("one", "\ud83d", "claude"), lambda s: s.write("one", "ok", "claude"))
        plan = dict(name="x", phases=[])
        self.check(lambda: SessionStore(self.dir / "r.json"), lambda s: len(s.list_all()),
                   lambda s: s.create("t", "one", {}, "\ud83d", plan=plan), lambda s: s.create("t", "one", {}, "Maya", plan=plan))

    def test_a_schedule_that_is_changed(self):
        store = ScheduleStore(self.dir / "s.json")
        key = store.create("ok", ["claude"], interval_seconds=60)["id"]
        with self.assertRaises(ValueError):
            store.update(key, "\ud83d")
        self.assertEqual(store.get(key)["prompt"], "ok")
        self.assertFalse(store.toggle(key)["active"])


if __name__ == "__main__":
    unittest.main()
