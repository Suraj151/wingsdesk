"""One page somewhere in a channel's history: every message once, in order, whatever was deleted or hidden between them."""
import asyncio
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from wingsdesk.server.store import MessageStore
from wingsdesk.sharing.guest import SharedError


class Window(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MessageStore(Path(self.tmp.name) / "room.jsonl")
        rng = random.Random(4)
        for i in range(1500):
            self.store.add("a", f"m{i}", rng.choice(["chat"] * 9 + ["leave"]), channel=rng.choice("ab"), _bulk=True)
        self.store.flush_bulk()
        self.store.delete(rng.sample(range(1500), 200))
        self.seen = [m["id"] for m in self.store._messages if m["channel"] == "a" and m["type"] != "leave"]

    def tearDown(self):
        self.tmp.cleanup()

    def check_all(self):
        ids = lambda page: [m["id"] for m in page]
        for limit in (1, 2, 7, 100):
            at, got = -1, []
            while True:
                page, more, cursor = self.store.history_window("a", limit, after=at)
                self.assertIsNone(cursor)
                got += ids(page)
                if not more:
                    break
                self.assertEqual(len(page), limit)
                at = got[-1]
            self.assertEqual(got, self.seen)
        for number in range(-1, 1501, 7):  # also one that was deleted, hidden or belongs to another channel
            page, more, cursor = self.store.history_window("a", 40, around=number)
            if number not in self.seen:
                self.assertEqual((page, more, cursor), ([], False, None))
                continue
            i = self.seen.index(number)
            first = max(0, i - 20)
            self.assertEqual(ids(page), self.seen[first:first + (i - first) + 1 + 40 - (i - first + 1)])
            self.assertEqual(more, page[-1]["id"] != self.seen[-1])
            self.assertEqual(cursor, [page[0]["id"], None] if first else None)
        page, more, cursor = self.store.history_window("a", 100)
        self.assertEqual((ids(page), more, cursor), (self.seen[-100:], False, [self.seen[-100], None]))

    def test_pages(self):
        self.check_all()

    def test_numbers_out_of_order(self):
        """An old log can have lines out of order; pages go by number."""
        rows = self.store._messages
        rows[3], rows[900] = rows[900], rows[3]
        self.store._ordered_ids = False
        self.check_all()

    def test_history_limit(self):
        for most in (1, 30, 100, 250):
            allowed = self.seen[-most:]
            page, more, cursor = self.store.history_window("a", 100, most=most)
            self.assertEqual([m["id"] for m in page], allowed[-100:])
            self.assertEqual(cursor, [allowed[-100], most - 100] if most > 100 else None)
            page, _, cursor = self.store.history_window("a", 100, around=allowed[0], most=most)
            self.assertEqual((page[0]["id"], cursor), (allowed[0], None))
            self.assertEqual(self.store.history_window("a", 100, around=self.seen[-most - 1], most=most), ([], False, None))

    def test_empty(self):
        self.assertEqual(self.store.history_window("none", 10), ([], False, None))
        self.assertEqual(self.store.history_window("a", 10, after=5000), ([], False, None))


class Member(unittest.TestCase):
    """The same for a member, whose app keeps only the newest messages of the host."""
    def member(self, keep):
        from wingsdesk.sharing import guest
        member = object.__new__(guest.Membership)
        self.said = [n for n in range(1, 700) if n % 5]
        member.status, member.doubt, member.last, member.gone = "live", None, self.said[-1], {7: True, 402: True}
        member.messages = {n: {"id": n, "text": ""} for n in self.said[-keep:] if n not in member.gone}
        member.complete = keep >= len(self.said)
        member.older = asyncio.Lock()
        member.ready = asyncio.Event()
        member.asked = 0

        async def fetch(since, wait=0):
            member.asked += 1
            rows = [n for n in self.said if n > since]
            return {"messages": [{"id": n, "text": ""} for n in rows[:100]], "more": len(rows) > 100, "end": rows[:100][-1] if rows else since}
        member.fetch = fetch
        return member

    def test_pages(self):
        for keep in (50, 300, 1000):
            async def run():
                member = self.member(keep)
                expected = [n for n in self.said if n not in member.gone]
                at, got = 0, []
                while True:
                    page = await member.following(at, 60)
                    got += [m["id"] for m in page["messages"]]
                    if not page["more"]:
                        break
                    at = got[-1]
                self.assertEqual(got, expected)
                for number in (1, 6, 203, 401, 699):
                    page = await member.around(number, 100)
                    ids, i = [m["id"] for m in page["messages"]], expected.index(number)
                    first = max(0, i - 50)
                    self.assertEqual(ids[:i - first + 1], expected[first:i + 1])
                    self.assertEqual(ids, expected[first:first + len(ids)])
                    self.assertEqual(page["more"], ids[-1] != expected[-1])
                    self.assertEqual(page["older"], first > 0)
                for number in (5, 7, 402, 9000):  # never there, or deleted
                    self.assertEqual((await member.around(number, 100))["messages"], [])
                member.status = "removed"
                self.assertEqual((await member.following(3, 10))["messages"], [])
                asked = member.asked
                self.assertEqual((await member.around(203, 100))["messages"], [])
                self.assertEqual(member.asked, asked)  # and the host is not even asked
                member.status, member.doubt = "live", 1
                with self.assertRaises(SharedError):
                    await member.following(3, 10)
            asyncio.run(run())


ASK = """
import json, sys
from starlette.testclient import TestClient
from wingsdesk.server import state
from wingsdesk.server.app import app, configure
configure({"server": {"data_dir": sys.argv[1], "port": 8300}, "agents": {"claude": {"label": "Claude", "color": "#888"}}}, session_token="page")
state.store.add("Maya", "secret words", channel="general")
state.store.add_todo(state.store.get_recent(1)[0]["id"])
agent = {"Authorization": "Bearer " + state.registry.register("claude")["token"]}
page = {"x-session-token": "page"}
who = {"page": page, "nobody": {}, "wrong page": {"x-session-token": "other"}, "agent": agent, "unknown agent": {"Authorization": "Bearer x"},
       "other origin": {**page, "origin": "http://evil.example"}}
client = TestClient(app, client=("127.0.0.1", 5), base_url="http://127.0.0.1:8300")
found = {}
for path in ("/api/messages", "/api/messages/window?channel=general", "/api/messages/window?channel=general&around=0", "/api/messages/pinned", "/api/messages/window/", "/api/shared/shared-0123456789abcdef/messages?after=0"):
    for name, headers in who.items():
        answer = client.get(path, headers=headers)
        found[f"{name} {path}"] = [answer.status_code, "secret words" in answer.text]
found["deleted channel"] = [client.get("/api/messages/window?channel=gone", headers=page).status_code, False]
print("RESULT" + json.dumps(found))
"""


class Access(unittest.TestCase):
    """Only the app's own page reads whole pages of a channel. An agent has /api/messages, which leaves out what it may not see."""
    def test_who_is_answered(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as data:
            out = subprocess.run([sys.executable, "-B", "-c", ASK, data], cwd=root, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-3000:])
        found = json.loads(out.stdout.split("RESULT")[1])
        self.assertEqual(found.pop("deleted channel"), [404, False])
        self.assertEqual(found.pop("agent /api/messages"), [200, True])
        for path in ("/api/messages", "/api/messages/window?channel=general", "/api/messages/window?channel=general&around=0", "/api/messages/pinned"):
            self.assertEqual(found.pop("page " + path), [200, True], path)
        for case in [c for c in found if c.startswith("page ")]:
            self.assertNotEqual(found.pop(case)[0], 200, case)  # no such page; a team channel that was not joined
        self.assertEqual({case: answer for case, answer in found.items() if answer != [403, False]}, {})


if __name__ == "__main__":
    unittest.main()
