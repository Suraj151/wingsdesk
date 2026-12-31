"""A hundred members at once, a host that stops and starts, connections that drop, and one noisy member.

The default run takes well under a minute. WINGSDESK_SOAK=600 keeps the crowd busy for ten minutes instead.
Random choices use a printed seed: WINGSDESK_SEED=number repeats them (the timing still differs).
"""
import asyncio
import gc
import os
import random
import re
import statistics
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock
from urllib.error import URLError

import httpx

from tests.sharing_room import SEED, Room, agent
from tests.sharing_server import Client, CutOff, Door, Server
from wingsdesk.server import state
from wingsdesk.server.routes import sharing
from wingsdesk.sharing.guest import Guest, SharedError
from wingsdesk.sharing.member_agents import MemberAgents

SOAK = float(os.environ.get("WINGSDESK_SOAK") or 0)
BUSY = SOAK or 5
MEMBERS = 100


def setUpModule():
    print(f"\nWINGSDESK_SEED={SEED}", flush=True)


def form(data):
    return b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\n\r\n' + data + b"\r\n--b--\r\n"


class Person:
    """One member: a long poll on its own connection, and a second connection for everything else."""

    def __init__(self, crowd, number):
        self.crowd, self.name = crowd, f"p{number}"
        self.rng = random.Random(f"{SEED}/{number}")
        self.seen, self.revision, self.gone, self.number = [], None, False, number
        self.sent = {}  # text -> whether the host confirmed it
        self.agents = {}

    async def join(self, invite):
        self.io = Client(self.crowd.port)
        status, answer = await self.timed("POST", "/join", dict(invite=invite, name=self.name))
        if status == 200:
            self.id, self.token = answer["member_id"], answer["token"]
            self.io.token = self.token
        return status

    async def timed(self, *request):
        began = time.monotonic()
        result = await self.io.call(*request)
        self.crowd.times.append(time.monotonic() - began)
        return result

    async def ask(self, *request):
        """Repeats the same request until the host answers it, as the app does. None: no longer a member."""
        while True:
            try:
                if self.rng.random() < .05:  # The answer is lost: sent, never read.
                    await self.io.send(*request)
                    self.io.close()
                    self.crowd.lost += 1
                    continue
                status, answer = await self.timed(*request)
            except (OSError, TimeoutError) as error:
                if isinstance(error, CutOff) and not hasattr(self.crowd, "stops"):
                    raise  # Nobody restarts this host
                await asyncio.sleep(.1 + self.rng.random() / 5)
                continue
            # The host rejects requests before dispatch while its routes close.
            if status == 503 and answer == {"detail": "Closing"} and getattr(self.crowd, "restarting", False):
                await asyncio.sleep(.1)
                continue
            if status == 403:
                self.why = (request[:2], answer)
                self.gone = True
                return None
            if status == 429:
                await asyncio.sleep(1)
                continue
            assert status == 200, (request[:2], status, answer)
            return answer

    async def poll(self, until):
        """Reads along until `until()` and nothing new."""
        line = Client(self.crowd.port, self.token)
        while True:
            query = f"/sync?since={self.seen[-1][0] if self.seen else 0}&wait={0 if until() else 10}"
            try:
                status, answer = await line.call("GET", query + (f"&revision={self.revision}" if self.revision else ""))
            except (OSError, TimeoutError) as error:
                if isinstance(error, CutOff) and not hasattr(self.crowd, "stops"):
                    raise  # Nobody restarts this host
                await asyncio.sleep(.1 + self.rng.random() / 5)
                continue
            # The host rejects requests before dispatch while its routes close.
            if status == 503 and answer == {"detail": "Closing"} and getattr(self.crowd, "restarting", False):
                await asyncio.sleep(.1)
                continue
            if status == 403:
                self.why = ("sync", answer)
                self.gone = True
                break
            assert status == 200, (status, answer)
            self.crowd.polls += 1
            self.revision = answer["revision"]
            self.seen += [(m["id"], m["sender"], m["text"]) for m in answer["messages"]]
            if until() and not answer["messages"]:
                break
        line.close()

    async def work(self, end):
        while time.monotonic() < end and not self.gone:
            await asyncio.sleep(.3 + self.rng.random() * 3)
            kind = self.rng.choice(["post"] * 5 + ["file", "agent", "agent post"] + ["typing"] * 3)
            if kind == "typing":
                await self.ask("POST", "/live", dict(typing=self.rng.random() < .5, agents=[]))
            elif kind == "agent":
                if len(self.agents) > 1 or self.agents and self.rng.random() < .5:
                    self.agents.popitem()  # Removed, or below started again under a new key.
                else:
                    self.agents[f"bot{self.rng.randrange(3)}"] = self.rng.randbytes(16).hex()
                await self.ask("POST", "/offers", {"agents": [dict(name=n, label=n, key=k) for n, k in self.agents.items()]})
            else:
                text, more = f"{self.name}:{len(self.sent)} @all", {}
                if kind == "file":
                    file = await self.ask("POST", "/upload", form(self.rng.randbytes(3000)), "multipart/form-data; boundary=b")
                    if file is None:
                        return
                    more = {"file_ids": [file["file"]["file_id"]]}
                elif kind == "agent post" and self.agents:
                    offers = await self.ask("POST", "/offers", {"agents": [dict(name=n, label=n, key=k) for n, k in self.agents.items()]})
                    if offers is None:
                        return
                    more = {"agent_id": offers["agents"][0]["id"]}
                self.sent[text] = False
                if await self.ask("POST", "/messages", dict(text=text, client_id=self.rng.randbytes(8).hex(), **more)):
                    self.sent[text] = True
                    self.crowd.posts += 1


class Crowd(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = Server(folder.name)
        self.addCleanup(self.server.stop)
        self.times, self.polls, self.posts, self.lost, self.stops, self.out = [], 0, 0, 0, [], set()

    def invite(self, uses=50):
        self.port = Door(self.server.api("POST", "/api/sharing/one/invites", {"uses": uses})["invite"])
        return self.port.invite

    async def owner(self, people, end):
        """Adds and drops the owner's agent, removes members, and restarts the host now and then."""
        api = lambda *a: asyncio.to_thread(self.server.api, *a)
        restart, remove = time.monotonic() + min(BUSY / 2, 20), people[:10]
        async def register():
            self.claude = (await api("POST", "/api/register", {"base": "claude"}))["name"]
        await register()
        while time.monotonic() < end or len(remove) > 8 or not self.stops:
            await asyncio.sleep(.6)
            try:
                for action in ("add", "drop"):
                    await api("POST", f"/api/sharing/one/agents/{action}", {"agent": self.claude})
                if remove:
                    person = remove.pop()
                    if len(remove) % 2:
                        await api("POST", "/api/sharing/one/revoke", {"member_id": person.id})
                        self.out.add(person.id)
                    else:
                        line = Client(self.port, person.token)
                        for wait in range(200):  # The page answers a moment before the network port opens again.
                            try:
                                await line.call("POST", "/leave", {})
                                self.out.add(person.id)
                                break
                            except OSError:
                                self.assertLess(wait, 199, "the network port did not open within 20 seconds")
                                await asyncio.sleep(.1)
                        line.close()
            except URLError as error:
                code = getattr(error, "code", 0)
                self.assertIn(code, (0, 404, 409), error)  # Left by themselves meanwhile.
                if code == 409:  # An agent without a sign of life is taken off after a while. Start it again.
                    await register()
            if time.monotonic() > restart:
                self.restarting = True
                self.stops.append(await asyncio.to_thread(self.server.stop))
                await asyncio.to_thread(self.server.start)
                self.restarting = False
                await register()
                self.fresh = self.server.used()
                restart += 30

    async def crowd(self):
        codes = [self.invite(), self.invite()]
        people = [Person(self, i) for i in range(MEMBERS + 10)]
        began = time.monotonic()
        answers = await asyncio.gather(*(p.join(codes[p.number % 2]) for p in people))
        self.joined = time.monotonic() - began
        self.assertEqual(sorted(answers), [200] * MEMBERS + [410] * 10)
        for p, status in zip(people, answers):
            if status != 200:
                p.io.close()
        people = [p for p, status in zip(people, answers) if status == 200]
        began, self.times = time.monotonic(), []
        over, end = False, began + BUSY
        polls = [asyncio.create_task(p.poll(lambda: over)) for p in people]
        async with asyncio.TaskGroup() as group:
            group.create_task(self.owner(people, end))
            for p in people:
                group.create_task(p.work(end))
        self.seconds = time.monotonic() - began
        over = True
        # One more message wakes everybody who still waits.
        late = Person(self, "late")
        self.assertEqual(await late.join(await asyncio.to_thread(self.invite)), 200)
        await asyncio.wait_for(asyncio.gather(*polls), 60)
        await late.poll(lambda: True)
        for p in (*people, late):
            p.io.close()
        await asyncio.sleep(.1)
        return people, late

    def test_a_hundred_members_with_a_restart(self):
        people, late = asyncio.run(self.crowd())
        history = late.seen
        ids, texts = [m[0] for m in history], [m[2] for m in history if not m[1] == "system"]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertEqual(len(texts), len(set(texts)), "a message arrived twice")
        known = set(texts)
        for p in people:
            confirmed = [t for t, ok in p.sent.items() if ok]
            self.assertFalse(set(confirmed) - known, f"lost from {p.name}")
            own = [t for t in texts if t.startswith(p.name + ":")]
            self.assertFalse(set(own) - set(p.sent), p.name)
            self.assertEqual(own, [t for t in p.sent if t in known], "a person's own order")
            if p.gone:  # Everything until the removal, nothing changed in between.
                self.assertEqual(p.seen, history[:len(p.seen)], p.name)
            else:
                self.assertEqual(p.seen, [m for m in history if m[0] <= p.seen[-1][0]], p.name)
                self.assertGreaterEqual(len(p.seen), len(history) - 1, p.name)  # Not the line about the late one.
        gone = sum(p.gone for p in people)
        self.assertGreater(gone, 0)
        # Nobody is refused who was not removed, and the list is exactly the others.
        self.assertEqual({p.id: getattr(p, "why", None) for p in people if p.gone and p.id not in self.out}, {})
        left = {p.id for p in (*people, late)} - self.out
        self.assertEqual({m["member_id"] for m in self.server.api("GET", "/api/sharing/one")["members"]} - {"owner"}, left)
        self.assertTrue(self.stops)
        self.assertLess(max(self.stops), 8, "the desktop app ends a server by force after 8 seconds")
        self.assertLess(max(self.times), 20)
        time.sleep(.5)
        (files, memory), now = self.fresh, self.server.used()
        self.assertLessEqual(now[0], files + 12, "open files")
        self.assertLess(now[1], memory + 60, "memory in MiB")
        bad = [line for line in self.server.log().splitlines()
               if re.match(r"[\w.]*(Error|Exception|Interrupt)\b", line) and "Cancelled" not in line]
        self.assertFalse(bad, bad[:5])
        times = sorted(self.times)
        print(f"\n{MEMBERS} members joined in {self.joined:.1f} s. In {self.seconds:.0f} s: {len(times)} requests and {self.polls} polls"
              f" ({(len(times) + self.polls) / self.seconds:.0f}/s), {self.posts} messages, {self.lost} answers lost on purpose."
              f" Answer: middle {statistics.median(times):.2f}, 95% {times[int(len(times) * .95)]:.2f}, slowest {times[-1]:.2f} s."
              f" Closing {max(self.stops):.1f} s. Files {files} -> {now[0]}, memory {memory:.0f} -> {now[1]:.0f} MiB.", flush=True)


class Noise(unittest.TestCase):
    """Twelve quiet members, and one who does everything as fast as possible."""

    LIMITS = {"/messages": 120, "/offers": 60, "/live": 120}  # A minute

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = Server(folder.name)
        self.addCleanup(self.server.stop)
        self.times, self.polls = [], 0

    async def flood(self):
        code = Crowd.invite(self)
        people = [Person(self, i) for i in range(13)]
        for p in people:
            self.assertEqual(await p.join(code), 200)
        over, answers, calm = False, {}, []
        polls = [asyncio.create_task(p.poll(lambda: over)) for p in people[1:]]
        busy = lambda: not over and time.monotonic() < end
        end = time.monotonic() + 25

        async def shout(path, body=None):
            line, got = Client(self.port, people[0].token), answers.setdefault(path, [])
            while busy():
                more = {"client_id": os.urandom(8).hex()} if path == "/messages" else {}
                got.append((await line.call("POST" if body else "GET", path, body and {**body, **more}))[0])
            line.close()

        async def talk(p):
            while busy():
                began = time.monotonic()
                status, answer = await p.io.call("POST", "/messages", dict(text="calm", client_id=os.urandom(8).hex()))
                calm.append(time.monotonic() - began)
                self.assertEqual(status, 200, answer)
                await asyncio.sleep(.6)

        requests = {"/messages": dict(text="noise"), "/offers": {"agents": []}, "/live": dict(typing=True, agents=[]), "/sync?since=0": None}
        work = [asyncio.create_task(shout(*r)) for r in requests.items() for _ in range(4)] + [asyncio.create_task(talk(p)) for p in people[1:4]]
        while busy() and not all(429 in answers.get(path, ()) for path in self.LIMITS):
            await asyncio.sleep(.05)
        over = True
        await asyncio.gather(*work)
        await people[1].io.call("POST", "/messages", dict(text="over", client_id="over"))
        await asyncio.wait_for(asyncio.gather(*polls), 20)
        for p in people:
            p.io.close()
        await asyncio.sleep(.1)
        return answers, calm

    def test_one_noisy_member_meets_the_limits_and_the_others_go_on(self):
        answers, calm = asyncio.run(self.flood())
        for path, most in self.LIMITS.items():
            self.assertIn(429, answers[path], path)
            self.assertLessEqual(answers[path].count(200), most, path)
        print("\nOne noisy member:", ", ".join(f"{p} {len(a)} tries {a.count(200)} accepted" for p, a in answers.items()),
              f"; the others waited {statistics.median(calm):.2f}, at most {max(calm):.2f} s", flush=True)
        self.assertLess(statistics.median(calm), 2)


class Delay(Room):
    quick = False

    async def test_an_answer_on_a_kept_connection_is_not_delayed(self):
        """Seen where the server runs on asyncio's own loop, such as Windows. uvloop turns the delay off by itself."""
        person, times = await self.member(await self.invite(), "Sam"), []
        for _ in range(40):
            began = time.monotonic()
            await person.get("sync?since=1")
            times.append(time.monotonic() - began)
        self.assertLess(statistics.median(times[25:]), .025)  # A new connection is confirmed at once for a while.


class Cut(httpx.AsyncHTTPTransport):
    """A real connection that breaks on request: `plan` gives the paths, and whether before or after the host's work."""

    def __init__(self):
        super().__init__()
        self.plan, self.cuts = {}, 0

    async def handle_async_request(self, request):
        mode = self.plan.get(request.url.path)
        mode = mode() if callable(mode) else mode
        if mode == "before":
            self.cuts += 1
            raise httpx.ConnectError("cut")
        answer = await super().handle_async_request(request)
        if mode == "after":
            self.cuts += 1
            await answer.aread()
            await answer.aclose()
            raise httpx.ReadError("cut")
        return answer


class Drops(Room):
    """The real guest side and the real host, with a connection that breaks at the worst moments."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.events, self.trigger = [], AsyncMock()
        self.bots = {n: agent(n) for n in ("bot", "helper")}
        self.code = await self.invite()
        self.ben = await self.member(self.code, "Ben")
        self.guest = await self.person("asha")

    async def person(self, folder):
        async def send(event):
            self.events.append(event)
        self.cut = Cut()
        guest = Guest(self.home / folder, send, transport=self.cut, vault=Mock())
        guest.local = MemberAgents(guest, lambda: self.bots, lambda *a, **kw: self.trigger(*a, **kw))
        self.addAsyncCleanup(guest.close)
        await guest.open()
        return guest

    async def joined(self, agents=()):
        key = (await self.guest.join(f"{self.url}/#{self.code}", "Asha", list(agents)))["channel"]["key"]
        m = self.guest.get(key)
        await self.until(lambda: m.status == "live" and all(r["offer"] for r in self.guest.local.rows(key)))
        return m

    def shown(self):
        return [m["text"] for e in self.events if e["type"] == "shared_messages" for m in e["messages"]]

    def lines(self, start):
        return [m["text"] for m in self.store.get_recent(1000, channel="one") if m["text"].startswith(start)]

    async def test_post_cut_before_or_after_is_there_once(self):
        m = await self.joined()
        for mode in ("before", "after"):
            self.cut.plan = {"/messages": mode}
            for _ in range(3):
                with self.assertRaises(SharedError) as caught:
                    await self.guest.post(m.key, mode, mode)
                self.assertEqual(caught.exception.status, 502)
            self.cut.plan = {}
            self.assertEqual((await self.guest.post(m.key, mode, mode))["message"]["text"], mode)
        await self.until(lambda: len(self.shown()) >= 2 and "after" in self.shown())
        self.assertEqual([self.shown().count(t) for t in ("before", "after")], [1, 1])

    async def test_join_cut_before_the_host_heard_it_works_the_next_time(self):
        self.cut.plan = {"/join": "before"}
        with self.assertRaises(SharedError):
            await self.joined()
        self.cut.plan = {}
        await self.joined()
        self.assertEqual(len(state.sharing.info("one")["members"]), 3)

    async def test_join_whose_answer_was_lost_can_be_repeated(self):
        self.code = await self.invite(uses=1)
        self.cut.plan = {"/join": "after"}
        with self.assertRaises(SharedError):
            await self.joined()
        self.cut.plan = {}
        await self.joined()

    async def test_offer_cut_before_or_after_ends_the_same_on_both_sides(self):
        m = await self.joined()
        for mode, bot in (("before", "bot"), ("after", "helper")):
            self.cut.plan = {"/offers": mode}
            with self.assertRaises(Exception):
                await self.guest.local.change(m, "add", bot)
            self.cut.plan = {}
            await self.say(self.ben, "next round")
            row = await self.until(lambda: next((r for r in self.guest.local.rows(m.key) if r["name"] == bot and r["offer"]), None))
            self.assertEqual(state.sharing.one("SELECT name FROM offers WHERE id=?", row["offer"])[0], bot)
            self.assertEqual(len(self.lines(f"Asha added Asha/{bot}")), 1)
        self.assertEqual(state.sharing.one("SELECT count(*) FROM offers")[0], 2)

    async def test_messages_reach_the_page_also_when_something_about_agents_fails(self):
        m = await self.joined(["bot"])
        self.cut.plan = {"/offers": "after"}
        self.trigger.side_effect = OSError("disk full")
        self.bots["bot"]["label"] = "New label"  # So the next round has something to publish.
        await self.guest.post(m.key, "@bot hello", "1")
        for text in ("one", "two"):
            await self.say(self.ben, text)
        await self.until(lambda: "two" in self.shown())
        self.assertEqual([t for t in self.shown() if t in ("@bot hello", "one", "two")], ["@bot hello", "one", "two"])
        self.assertGreater(self.cut.cuts, 0)
        self.cut.plan = {}
        await self.say(self.ben, "three")
        await self.until(lambda: state.sharing.one("SELECT 1 FROM offers WHERE label='New label'"))

    async def test_random_cuts_and_host_restarts_lose_nothing(self):
        m, rng = await self.joined(["bot"]), random.Random(SEED)
        # Drawn like cards from shuffled decks, not one by one: every six requests have one cut before and one after the
        # host's work, so no seed gives a run with hardly any cuts (one seed drew 1 cut in 28 requests).
        deck = []
        def flaky():
            if not deck:
                deck.extend(["before", "after", None, None, None, None])
                rng.shuffle(deck)
            return deck.pop()
        self.cut.plan = {p: flaky for p in ("/messages", "/offers", "/sync", "/live", "/answers")}
        sent = []
        async def both(i):
            for who in ("guest", "ben"):
                sent.append(text := f"{who} {i}")
                while True:
                    try:
                        await (self.guest.post(m.key, text, text) if who == "guest" else self.say(self.ben, text, client_id=text))
                        break
                    except (SharedError, httpx.HTTPError):
                        m.wake.set()
                        await asyncio.sleep(.05)
        for i in range(16):
            if i % 8 == 7:
                await asyncio.gather(both(i), self.restart())
            else:
                await both(i)
        self.cut.plan = {}
        m.wake.set()
        await self.until(lambda: m.status == "live" and set(sent) <= set(self.shown()), 15)
        got = [t for t in self.shown() if t in sent]
        self.assertEqual(sorted(got), sorted(sent))
        stored = [x["text"] for x in self.store.get_recent(1000, channel="one") if x["text"] in sent]
        self.assertEqual(got, stored)
        self.assertGreater(self.cut.cuts, 2)  # chance decides how many: enough that the test was one

    async def restart(self):
        await sharing.shutdown()
        await asyncio.sleep(.05)
        await sharing.startup()

    async def test_removed_stays_removed_after_the_host_restarts(self):
        """Removed, left, and still there: a restart of the host changes none of the three, and the guest's app follows."""
        m = await self.joined()
        eve = await self.person("eve")
        left = eve.get((await eve.join(f"{self.url}/#{self.code}", "Eve", []))["channel"]["key"])
        tokens = {"removed": m.link._token, "left": left.link._token}
        ids = {m.member_id, left.member_id}
        await eve.leave(left.key)
        state.sharing.revoke("one", m.member_id)
        for _ in range(2):
            await self.restart()
            for why, token in tokens.items():
                client = await self.client(token)
                for answer in (await client.get("sync?since=0"), await client.post("messages", json=dict(text="back", client_id=why))):
                    self.assertIn(answer.status_code, (401, 403), why)
                await client.aclose()
            self.assertFalse(ids & {x["member_id"] for x in state.sharing.info("one")["members"]})
            await self.say(self.ben, "still here")
        await self.until(lambda: m.status == "removed", 15)
        self.assertEqual(self.lines("back"), [])

    async def test_tasks_and_waiting_lists_are_back_to_normal_afterwards(self):
        await self.ben.aclose()
        await asyncio.sleep(.1)
        before = len(asyncio.all_tasks())
        for i in range(4):
            guest = await self.person(f"g{i}")
            self.guest = guest
            m = await self.joined(["bot"])
            clients = [await self.client(m.link._token) for _ in range(5)]
            polls = [asyncio.create_task(c.get("sync", params=dict(since=2**40, revision=m.revision, wait=20))) for c in clients]
            await asyncio.sleep(.05)
            for poll, client in zip(polls, clients):
                poll.cancel()
                await client.aclose()
            await asyncio.gather(*polls, return_exceptions=True)
            if i % 2:
                await guest.leave(m.key)
            else:
                state.sharing.revoke("one", m.member_id)
                await self.until(lambda: m.status == "removed")
            await guest.close()
        self.assertLessEqual(len(state.sharing.events), 1)
        async with asyncio.timeout(5):
            while len(asyncio.all_tasks()) > before + 1:
                await asyncio.sleep(.05)
        gc.collect()
        self.assertFalse(state.sharing.one("SELECT 1 FROM offers"))
        self.assertFalse(state.sharing.one("SELECT 1 FROM relay_requests"))


if __name__ == "__main__":
    unittest.main()
