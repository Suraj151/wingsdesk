"""A window that still shows a deleted channel, or an agent that remembers it: nothing may be put where nobody can open it."""
import asyncio
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.own_channels import TMP, App
from tests.page_socket import Agent, Page
from wingsdesk.server import channels, dispatch, events, mcp_bridge, state
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.routes import jobs as job_routes
from wingsdesk.server.store import MessageStore

GONE = ("was-there", "never-there", "Not A Name", "shared-gone")
TEMPLATE = "code-review"


class Entries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gone-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)
        with Page(cls.app) as page:
            page.send(dict(type="channel_create", name="was-there"))
            page.send(dict(type="message", text="hi", channel="was-there", sender="Maya"))
            page.send(dict(type="channel_delete", name="was-there"))

    def test_every_entry(self):
        post = lambda path, **body: lambda c: self.app.call("POST", path, dict(body, channel=c))
        event = lambda **fields: lambda c: self.page.send(dict(fields, channel=c))
        tool = lambda name, **values: lambda c: self.agent.call(name, channel=c, **values)
        templates = self.app.ok("GET", "/api/sessions/templates")
        self.assertTrue(templates)
        entries = {
            "message": event(type="message", text="lost", sender="Maya"), "slash command": event(type="message", text="/poetry haiku", sender="Maya"),
            "rule": event(type="rule_propose", text="lost", author="Maya"),
            "job": post("/api/jobs", title="lost", created_by="Maya"), "schedule": post("/api/schedules", prompt="lost", targets=["claude"], spec="every 2h"),
            "session design": post("/api/sessions/request-draft", agent="claude", description="lost", sender="Maya"),
            "session": post("/api/sessions/start", template_id=templates[0]["id"], cast={r: "claude" for r in templates[0]["roles"]}, goal="lost", started_by="Maya"),
            "agent's message": tool("chat_send", message="lost"), "agent's job": tool("chat_propose_job", title="lost", body="lost"),
            "agent's rule": tool("chat_rules", action="propose", rule="lost", reason="lost"), "agent's summary": tool("chat_summary", action="write", text="lost"),
            "agent's question": tool("chat_send", message="lost", choices=["a", "b"])}
        self.agent = Agent(self.app)
        seen = self.hidden()
        with Page(self.app) as self.page:
            for name, entry in entries.items():
                for channel in GONE:
                    with self.subTest(name, channel=channel):
                        entry(channel)
                        now = self.hidden()
                        self.assertEqual([row for row in now if row not in seen], [])
                        seen = now

    def hidden(self):
        ok, there = self.app.ok, {"general", "one", "two", "three"}
        rules = ok("GET", "/api/rules")
        rules = rules["rules"] if isinstance(rules, dict) else rules
        rows = [m for m in ok("GET", "/api/messages?limit=5000")] + ok("GET", "/api/jobs") + ok("GET", "/api/schedules") + ok("GET", "/api/sessions/active-all")
        return [(r["channel"], r.get("text") or r.get("title")) for r in rows if r["channel"] not in there] + [
            (r["channels"], r["text"]) for r in rules if set(r.get("channels") or ()) - there]


class WhileItIsSaved(unittest.TestCase):
    """The channel goes, or gets another name, in the moment in which a new job is written."""

    def test_the_job_and_its_line_follow(self):
        for way, home in (("deleted", "general"), ("renamed", "new-name"), ("stays", "shop")):
            with self.subTest(way), tempfile.TemporaryDirectory() as folder:
                jobs, store = JobStore(f"{folder}/jobs.json"), MessageStore(f"{folder}/log.jsonl")
                names, web = {"channels": ["general", "shop"]}, FastAPI()
                web.include_router(job_routes.routes)
                make = jobs.create

                def create(**fields):
                    names["channels"][1:] = {"deleted": [], "renamed": ["new-name"], "stays": ["shop"]}[way]
                    if way == "renamed":
                        channels._renamed["shop"] = "new-name"
                    return make(**fields)
                with mock.patch.multiple(state, jobs=jobs, store=store, room_settings=names), mock.patch.object(jobs, "create", create), mock.patch.dict(channels._renamed, clear=True):
                    got = TestClient(web).post("/api/jobs", json=dict(title="Fix it", channel="shop", created_by="Maya")).json()
                self.assertEqual([got["channel"], jobs.get(got["id"])["channel"], *(m["channel"] for m in store.get_recent(9))], [home] * 3)


class LateNotes(unittest.IsolatedAsyncioTestCase):
    """The app says something about a channel that was deleted, or got another name, a moment before."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = f"{folder.name}/log.jsonl"
        self.store, self.names = MessageStore(self.path), {"channels": ["general", "shop"]}
        self.store.place = channels.place
        self.told = []
        self.store.on_message(self.told.append)
        for patch in (mock.patch.multiple(state, store=self.store, room_settings=self.names, sharing=None, registry=None, session_engine=None,
                                          _event_loop=None, config={"agents": {"claude": {}}}, agents=mock.Mock(is_available=lambda n: False)),
                      mock.patch.dict(channels._renamed, clear=True), mock.patch.object(dispatch, "broadcast", mock.AsyncMock()),
                      mock.patch.object(dispatch, "broadcast_status", mock.AsyncMock()),
                      mock.patch.object(mcp_bridge, "is_online", lambda name: False)):
            patch.start()
            self.addCleanup(patch.stop)

    def router(self, **more):
        return mock.Mock(**{"is_paused.return_value": False, "get_targets.return_value": ["claude"], "max_hops": 4, "agent_names": ["claude"], **more})

    async def say(self, text, sender="Maya", **router):
        with mock.patch.object(state, "router", self.router(**router)):
            await dispatch._handle_new_message(dict(id=900, sender=sender, text=text, type="chat", channel="shop"))

    async def ended(self, action):
        with mock.patch.object(state, "_event_loop", asyncio.new_event_loop()) as loop, mock.patch.object(events, "broadcast_session", mock.Mock()), \
                mock.patch.object(events.asyncio, "run_coroutine_threadsafe", mock.Mock()):
            events._on_session_change(action, dict(id=1, channel="shop", template_name="Review"))
            loop.close()

    def writers(self):
        draft = "```session\n%s\n```"
        return {
            "not in the channel": lambda: asyncio.to_thread(self.outside),
            "not running": lambda: self.say("@claude hi"),
            "pause ended": lambda: self.say("/continue"),
            "an agent can't end the pause": lambda: self.say("/continue", "claude"),
            "paused": lambda: self.say("@claude hi", **{"is_paused.return_value": True, "is_guard_emitted.return_value": False}),
            "roast": lambda: self.say("/roastreview"), "art": lambda: self.say("/artchallenge cats"),
            "hats": lambda: self.say("/hatmaking"), "poetry": lambda: self.say("/poetry haiku"),
            "unreadable suggestion": lambda: self.say(draft % "{", "claude"), "wrong suggestion": lambda: self.say(draft % "{}", "claude"),
            "session finished": lambda: self.ended("complete"), "session ended": lambda: self.ended("interrupt")}

    def outside(self):
        with mock.patch.object(dispatch.channel_agents, "allowed", lambda channel, name: False):
            dispatch._in_channel("shop", "@claude hi", ["claude"])

    async def test_every_note(self):
        for way, home in (("stays", "shop"), ("deleted", None), ("renamed", "new-name"), ("being renamed", "shop")):
            self.names["channels"][1:] = {"stays": ["shop"], "deleted": []}.get(way, ["new-name"])
            self.names.pop("renaming", None)
            channels._renamed.clear()
            if way == "renamed":
                channels._renamed["shop"] = "new-name"
            if way == "being renamed":
                self.names["renaming"] = ["shop", "new-name"]
            for name, write in self.writers().items():
                with self.subTest(name, way=way):
                    before, told = {m["id"] for m in self.store.get_recent(999)}, len(self.told)
                    await write()
                    new = [m for m in self.store.get_recent(999) if m["id"] not in before]
                    self.assertEqual({m["channel"] for m in new}, {home} - {None})
                    self.assertEqual(self.told[told:], new)  # no window hears of a line that is not kept
        self.assertEqual({m["channel"] for m in MessageStore(self.path).get_recent(999)}, {"shop", "new-name"})

    async def test_the_channel_goes_while_threads_write(self):
        stop = threading.Event()

        def write():
            while not stop.is_set():
                self.store.add("system", "late", msg_type="system", channel="shop")
        threads = [threading.Thread(target=write) for _ in range(4)]
        [t.start() for t in threads]
        try:
            await asyncio.sleep(.1)
            self.names["channels"].remove("shop")
            self.store.delete_channel("shop")
            await asyncio.sleep(.1)
        finally:
            stop.set()
            [t.join() for t in threads]
        self.assertEqual([m for m in self.store.get_recent(99999) if m["channel"] == "shop"], [])
        self.assertGreater(self.store.next_id(), 10)

    def test_the_app_asks(self):
        """The store of the running app knows the channels: no window needed, whoever writes."""
        code = ("import sys\nfrom wingsdesk.server import app, channels, state\n"
                "app.configure({'server': {'data_dir': sys.argv[1], 'port': 8300}}, session_token='own')\n"
                "state.store.add('system', 'late', channel='was-there'); state.store.add('system', 'here')\n"
                "print([m['text'] for m in state.store.get_recent(9)], flush=True)\nimport os; os._exit(0)")
        got = subprocess.run([sys.executable, "-c", code, str(Path(self.path).parent / "app")], capture_output=True, text=True, timeout=60,
                             cwd=Path(__file__).parent.parent)
        self.assertEqual(got.stdout.strip().splitlines()[-1:], ["['here']"], got.stderr[-900:])


if __name__ == "__main__":
    unittest.main()
