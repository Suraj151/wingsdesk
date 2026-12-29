"""Load on the owner's app when one folder is shared into many channels (suraj #4056, #4067). Opt-in: WD_SCALE=1.

One owner process (a real WingsDesk, tests/sharing_server.py). One folder in many private channels and in hosted team
channels. Members are real guests of the hosted channels: lightweight clients in this one process, each with a long poll
on /quick (what the member's app does for live editing) and a second connection for what it sends. Private channels get
simulated members: grants written through the gate, never connected.

Every phase is measured in the owner's process from /proc (CPU, RSS, threads, fds, bytes written) and on the clients
(bytes received, messages, p50/p95 of an edit reaching a watcher, p95 of GET /api/workspaces) and compared with the same
phase on one channel.

    WD_SCALE=1 python -m unittest tests.scale_load          # 120 channels, 360 members
    WD_SCALE=big python -m unittest tests.scale_load        # also 2,000 channels and 5,000 members
WD_SCALE_MANY=1: only the many-channel scenario. Sizes: WD_SCALE_CHANNELS, WD_SCALE_GUESTS, WD_SCALE_BIG_CHANNELS, WD_SCALE_BIG_MEMBERS, WD_SCALE_BIG_GUESTS. Report: WD_SCALE_OUT.
"""
import asyncio
import contextlib
import json
import os
import random
import secrets
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from tests import sharing_server
from tests.sharing_server import Client, Door, Server

SCALE = os.environ.get("WD_SCALE", "")
CHANNELS = int(os.environ.get("WD_SCALE_CHANNELS", 120))
GUESTS = int(os.environ.get("WD_SCALE_GUESTS", 360))   # real connections, spread over the team channels
TEAMS = 3                                                 # hosted team channels that share the folder
BIG_CHANNELS = int(os.environ.get("WD_SCALE_BIG_CHANNELS", 2000))
BIG_MEMBERS = int(os.environ.get("WD_SCALE_BIG_MEMBERS", 5000))
BIG_GUESTS = int(os.environ.get("WD_SCALE_BIG_GUESTS", 500))
CONNECTED = int(os.environ.get("WD_SCALE_CONNECTED", 600))  # long polls at once, all from this laptop's one private address
os.environ.setdefault("WINGSDESK_LAN_PER_ADDRESS", "4000")  # sharing/lan.py: the cap per address, raised for this test only
DELTAS = os.environ.get("WD_SCALE_DELTAS", "1") == "1"  # windows take presence changes, as today's page does (mc19)
OUT = os.environ.get("WD_SCALE_OUT", "")
LOSE = float(os.environ.get("WD_SCALE_LOSE", 0))  # share of push answers dropped on purpose (lost echo)
PHASE = float(os.environ.get("WD_SCALE_SECONDS", 8))
TICK = os.sysconf("SC_CLK_TCK")
_port = [int(os.environ.get("WD_SCALE_PORT", 19100))]


def _ports():
    _port[0] += 1
    return _port[0]


sharing_server.free_port = _ports  # the ports of this worker's range, one after the other


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


class Proc:
    """What the owner's process uses, read from /proc every half second."""

    def __init__(self, pid):
        self.pid, self.samples, self.stop = pid, [], threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def read(self):
        p = Path(f"/proc/{self.pid}")
        stat = (p / "stat").read_text().rsplit(")", 1)[1].split()
        status = (p / "status").read_text()
        io = dict(line.split(": ") for line in (p / "io").read_text().splitlines())
        field = lambda name: int(status.split(name + ":")[1].split()[0])
        return dict(t=time.monotonic(), cpu=(int(stat[11]) + int(stat[12])) / TICK, rss=field("VmRSS") / 1024,
                    threads=field("Threads"), fds=len(os.listdir(p / "fd")), wchar=int(io["wchar"]), load=os.getloadavg()[0])

    def run(self):
        while not self.stop.wait(.5):
            try:
                self.samples.append(self.read())
            except (OSError, IndexError, ValueError):
                return

    def window(self, start, end):
        rows = [s for s in self.samples if start <= s["t"] <= end]
        if len(rows) < 2:
            return {}
        a, b, span = rows[0], rows[-1], rows[-1]["t"] - rows[0]["t"]
        return dict(cpu=round(100 * (b["cpu"] - a["cpu"]) / span, 1), rss=round(max(r["rss"] for r in rows), 1),
                    threads=max(r["threads"] for r in rows), fds=max(r["fds"] for r in rows),
                    out_kbs=round((b["wchar"] - a["wchar"]) / span / 1024, 1), load=round(max(r["load"] for r in rows), 1))


class Owner(Server):
    """The owner's WingsDesk with these channels."""

    def __init__(self, folder, channels):
        self._channels = channels
        super().__init__(folder)

    def start(self):
        (self.data / "settings.json").write_text(json.dumps(dict(username="Owner", channels=["general", *self._channels])))
        profile = os.environ.get("WD_SCALE_PROFILE")  # py-spy (pip install py-spy): where the owner's process spends its time
        if not profile:
            return super().start()
        import subprocess
        real = subprocess.Popen

        def spied(command, **options):
            return real([os.environ.get("WD_SCALE_PYSPY", "py-spy"), "record", "--format", "raw", "--rate", "50", "--threads",
                         "-o", f"{profile}.{self.port}.txt", "--", *command], **options)
        sharing_server.subprocess.Popen = spied
        try:
            super().start()
        finally:
            sharing_server.subprocess.Popen = real

    def stop(self):
        if os.environ.get("WD_SCALE_PROFILE") and self.process and self.process.poll() is None:
            import signal
            child = _child(self.process.pid)
            if child != self.process.pid:
                with contextlib.suppress(OSError):
                    os.kill(child, signal.SIGTERM)  # the app ends first; py-spy then writes what it saw and ends too
                with contextlib.suppress(Exception):
                    self.process.wait(30)
        return super().stop()

    def db(self):
        from wingsdesk.server import workspaces
        db = workspaces.database(self.data)  # makes the tables the app makes on first use
        db.execute("PRAGMA busy_timeout=30000")
        return db

    def api(self, method, path, body=None, headers=None):
        from urllib.error import HTTPError
        try:
            return super().api(method, path, body, headers)
        except HTTPError as error:
            raise AssertionError(f"{method} {path}: {error.code} {error.read()[:300]!r}") from None

    def pick(self, folder):
        token = uuid.uuid4().hex
        with contextlib.closing(self.db()) as db, db:
            db.execute("INSERT INTO picks(token,folder) VALUES(?,?)", (token, str(Path(folder).resolve())))
        return token

    def timed(self, method, path, body=None):
        began = time.monotonic()
        answer = self.api(method, path, body)
        return answer, time.monotonic() - began


class Pool:
    """A few shared connections for what members send. This laptop has one private address and the host takes 256
    connections from one address (sharing/lan.py GuestProtocol): the long polls get one each, the sending shares these."""

    def __init__(self, door, size=12):
        self.free = asyncio.Queue()
        for _ in range(size):
            self.free.put_nowait(Client(door))

    async def call(self, token, *request, **options):
        client = await self.free.get()
        try:
            client.token = token
            return await client.call(*request, **options)
        finally:
            self.free.put_nowait(client)


class Guest:
    """One member of a hosted channel, as its app talks to the host for live editing: a long poll and a sender."""

    def __init__(self, crowd, number, door, channel, read=None):
        self.crowd, self.number, self.door, self.channel = crowd, number, door, channel
        self.name, self.client = f"m{number:05d}", f"c{number:05d}{secrets.token_hex(4)}"
        self.after, self.replies, self.got, self.bytes, self.messages = "", {}, [], 0, 0
        self.doc, self.version, self.text, self.events, self.behind = None, 0, None, [], False
        self.own_ids = set()  # ids of this window's updates that the owner's app has (answer, stream or pull)
        self.read = read  # bytes per second this member reads at, None: as fast as it can
        self.stop, self.task, self.closed = False, None, []

    async def join(self, invite, pool):
        self.pool = pool
        for _ in range(60):  # 240 joins a minute from one address, then the host asks to wait
            try:
                status, answer = await pool.call(None, "POST", "/join", dict(invite=invite, name=self.name))
                if status != 429:
                    break
            except (OSError, TimeoutError):
                pass
            await asyncio.sleep(2)
        assert status == 200, (status, answer)
        self.id, self.token = answer["member_id"], answer["token"]
        self.line = Client(self.door, self.token)
        return self

    def start(self):
        self.stop = False
        self.task = asyncio.create_task(self.poll())
        self.beat = asyncio.create_task(self.pulse())

    async def pulse(self):
        """As the page does (workspace-window.js pulse): a pull every 8 s keeps the window open at the owner's (QUIET)."""
        await asyncio.sleep(random.uniform(0, 8))
        while not self.stop:
            if self.doc:
                with contextlib.suppress(TimeoutError, ConnectionError, KeyError, TypeError):
                    await self.pull()
            await asyncio.sleep(8)

    async def halt(self):
        self.stop = True
        if self.task:
            self.task.cancel()
            self.beat.cancel()
            await asyncio.gather(self.task, self.beat, return_exceptions=True)
            self.task = None
        self.line.close()

    async def poll(self):
        while not self.stop:
            try:
                if self.read:
                    status, answer = await self.slow_call(f"/quick?after={self.after}&wait=20")
                else:
                    status, answer = await self.line.call("GET", f"/quick?after={self.after}&wait=20", seconds=30)
            except (OSError, TimeoutError, asyncio.IncompleteReadError) as error:
                self.crowd.polls[type(error).__name__] += 1
                await asyncio.sleep(.2)
                continue
            self.crowd.polls[status] += 1
            if status == 429:
                self.crowd.limited += 1
                await asyncio.sleep(1)
                continue
            if status != 200:
                await asyncio.sleep(.5)
                continue
            self.after = answer["next"]
            self.crowd.polls["empty"] += not answer["rows"]
            now = time.monotonic()
            for row in answer["rows"]:
                self.messages += 1
                self.came(row["body"], now)

    async def slow_call(self, path):
        """A member on a slow line: reads its answer at `read` bytes per second."""
        line = self.line
        async with asyncio.timeout(60):
            await line.send("GET", path)
            head = (await line.io[0].readuntil(b"\r\n\r\n")).decode("latin-1").lower()
            length = int(head.split("content-length: ")[1].split("\r\n")[0])
            data = b""
            while len(data) < length:
                chunk = await line.io[0].read(min(1024, length - len(data)))
                if not chunk:
                    raise ConnectionError("closed")
                data += chunk
                self.bytes += len(chunk)
                await asyncio.sleep(len(chunk) / self.read)
        return int(head.split()[1]), json.loads(data)

    def came(self, body, now):
        self.bytes += len(json.dumps(body)) if not self.read else 0
        kind = body.get("live")
        if kind == "reply":
            future = self.replies.pop(body.get("ref"), None)
            if future and not future.done():
                future.set_result(body)
        elif kind == "events" and body.get("doc") == self.doc:
            for event in body["events"]:
                if event.get("t") == "update":
                    if event.get("client") == self.client:
                        self.own_ids.add(event.get("id"))
                    sent = self.crowd.sent.get(event.get("id"))
                    if sent and event["version"] > self.version:
                        self.crowd.latency.append(now - sent)
                    if event["version"] == self.version + 1 and self.text is not None:
                        self.text = apply(self.text, event["changes"])
                        self.version = event["version"]
                    elif event["version"] > self.version + 1:
                        self.crowd.gaps += 1
                        self.behind = True  # missed some: its text is still the one of self.version, pull brings the rest
                elif event.get("t") == "closed" and event.get("client") == self.client:
                    self.closed.append((now, event.get("why")))
                elif event.get("t") in ("people", "crowd"):  # the whole list (older app) or what changed (mc19)
                    self.crowd.people_events += 1

    async def ask(self, op, data, wait=20):
        ref = secrets.token_hex(12)
        future = self.replies[ref] = asyncio.get_running_loop().create_future()
        for _ in range(5):
            try:
                status, answer = await self.pool.call(self.token, "POST", "/quick", {"to": "owner", "body": {"live": op, "ref": ref, "data": data}})
            except (OSError, TimeoutError):
                await asyncio.sleep(.3)
                continue
            if status == 429:
                self.crowd.limited += 1
                await asyncio.sleep(1)
                continue
            break
        else:
            self.replies.pop(ref, None)
            raise ConnectionError("not sent")
        try:
            return await asyncio.wait_for(future, wait)
        finally:
            self.replies.pop(ref, None)

    async def open(self, workspace, path):
        got = await self.ask("open", {"workspace": workspace, "path": path, "client": self.client, "deltas": DELTAS})
        if "data" in got:
            self.doc, self.version, self.text = got["data"]["doc"], got["data"]["version"], got["data"]["text"]
        return got

    async def pull(self):
        got = await self.ask("pull", {"doc": self.doc, "client": self.client, "since": self.version})
        data = got.get("data") or {}
        self.behind = False
        if "reset" in data:
            self.text, self.version = data["reset"]["text"], data["reset"]["version"]
        elif "updates" in data:
            for u in data["updates"]:
                if u.get("client") == self.client:
                    self.own_ids.add(u.get("id"))
                if u["version"] == self.version + 1:
                    self.text, self.version = apply(self.text, u["changes"]), u["version"]
        return got

    async def type(self, words, patience=60):
        """One insert at the start of the file, as a CodeMirror change set, sent the way code-editor.js sends it: the edit
        keeps one id until the owner's app has it (an answer "ok", or its own update seen in the stream or a pull, also
        when the answer got lost), is rebased on what came meanwhile (pull) and sent again, with no fixed number of tries.
        Each edit carries a marker <name-k> so the end can tell lost and doubled edits. WD_SCALE_LOSE drops that share
        of the answers to a push (a lost echo): the editor then pulls and sends the same id again."""
        self.edits = getattr(self, "edits", 0) + 1
        marker = f"<{self.name}-{self.edits}>"
        key = f"u{secrets.token_hex(8)}"
        self.crowd.edits[marker] = "pending"
        self.crowd.where[marker] = self.channel
        words = f"{marker}{words}"
        ends, tries = time.monotonic() + patience, 0
        while time.monotonic() < ends and self.doc:
            if key in self.own_ids:
                break
            if self.behind:
                await self.pull()
                if key in self.own_ids:
                    break
            size = len(self.text.encode("utf-16-le")) // 2
            self.crowd.sent.setdefault(key, time.monotonic())
            tries += 1
            try:
                got = await self.ask("push", {"doc": self.doc, "client": self.client, "version": self.version,
                                              "updates": [{"id": key, "changes": [[0, words], size]}]})
            except (TimeoutError, ConnectionError):
                got = {}
            if LOSE and random.random() < LOSE:
                self.crowd.lost_echo += 1
                got = {}  # the answer never came: the editor cannot tell whether it counted
            if (got.get("data") or {}).get("ok"):
                self.own_ids.add(key)
                break
            if "error" in got:
                self.crowd.edits[marker] = f"refused {got['error']}"[:80]
                return False
            self.crowd.stale += 1
            await self.pull()
            if key not in self.own_ids and marker in (self.text or ""):  # a whole new text (reset) that has it already
                self.own_ids.add(key)
            await asyncio.sleep(min(2, .05 * tries) * random.random())
        if key in self.own_ids:
            self.crowd.edits[marker] = "accepted"
            self.crowd.tries[min(tries, 9)] += 1
            return True
        self.crowd.edits[marker] = "unsent"  # still pending in the window when the test ended (not given up)
        return False


def apply(text, changes):
    """A change set on a text, UTF-16 positions as in the editor (ASCII here, so characters)."""
    raw, out, at = text.encode("utf-16-le"), [], 0
    for part in changes:
        if type(part) is int:
            out.append(raw[at:at + 2 * part])
            at += 2 * part
        else:
            at += 2 * part[0]
            out.append("\n".join(part[1:]).encode("utf-16-le"))
    return b"".join(out).decode("utf-16-le")


class Crowd:
    def __init__(self):
        self.sent, self.edits, self.where = {}, {}, {}  # marker -> pending / accepted / unsent / refused (whole scenario); marker -> channel
        self.reset()

    def reset(self):
        from collections import Counter
        self.latency, self.gaps, self.stale, self.limited, self.people_events, self.polls = [], 0, 0, 0, 0, Counter()
        self.lost_echo, self.tries = 0, Counter()


def tag_offline(owner, own_id, channels):
    """The same path the PUT takes for each private channel (workspaces.tag), in this process, while the app is stopped."""
    from wingsdesk.server import state, workspaces
    config = {"server": {"data_dir": str(owner.data)}}
    saved = getattr(state, "config", None), getattr(state, "room_settings", None)
    state.config, state.room_settings = config, {"channels": ["general", *channels]}
    try:
        async def run():
            for channel in channels:
                await workspaces.tag(own_id, channel)
        asyncio.run(run())
    finally:
        state.config, state.room_settings = saved


def project(root, files=200, lines=200):
    for i in range(files):
        folder = root / f"pkg{i % 10}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"mod{i}.py").write_text("".join(f"def f{j}(x):  # file {i} needle{j % 7}\n" for j in range(lines)))
    (root / "shared.txt").write_text("".join(f"shared line {j}\n" for j in range(400)))


@unittest.skipUnless(SCALE, "load test: WD_SCALE=1")
class Scale(unittest.TestCase):
    """Each run builds one owner with `channels` private channels and up to TEAMS hosted ones, then runs the phases."""

    def setUp(self):
        os.environ.setdefault("TMPDIR", tempfile.gettempdir())
        self.folder = tempfile.mkdtemp(prefix="mc15-scale-")
        self.report = []

    def tearDown(self):
        import shutil
        for log in Path(self.folder).glob("run*/owner/server.log"):  # kept for a failed run: only the last lines
            Path(os.environ["TMPDIR"], f"mc15-{log.parts[-3]}-server.log").write_text(log.read_text("utf-8", "replace")[-20000:])
        shutil.rmtree(self.folder, ignore_errors=True)

    # --- building ---

    def build(self, channels, guests, teams=TEAMS):
        root = Path(self.folder) / f"run{len(self.report)}"
        private = [f"c{i:04d}" for i in range(1, channels + 1)]
        hosted = [f"team{i}" for i in range(1, teams + 1)] if guests else []
        owner = Owner(root / "owner", private + hosted)
        self.addCleanup(owner.stop)
        proj = root / "owner" / "home" / "proj"
        project(proj)
        self.invites, team, made_team = {}, {}, {}
        for channel in hosted:  # a channel is hosted from its first invite on; its workspace as tag_team will make it
            self.invites[channel] = [owner.api("POST", f"/api/sharing/{channel}/invites", {"uses": 50})["invite"]
                                     for _ in range(guests // len(hosted) // 50 + 1)]  # 50 uses at most per invite
            made_team[channel] = owner.api("POST", f"/api/workspaces?channel={channel}", {"name": "proj"})
            team[channel] = made_team[channel]["id"]
        made = owner.api("POST", f"/api/workspaces?channel={private[0]}", {"name": "proj", "folder": owner.pick(proj)})
        own_id = owner.api("GET", "/api/workspaces/own")["workspaces"][0]["own_id"]
        try:  # all channels in one change (MC1 takes up to 4,096)
            answer, self.put_seconds = owner.timed("PUT", f"/api/workspaces/own/{own_id}/channels", {"channels": private})
            assert not answer["problems"], answer["problems"][:3]
            self.over_cap = "one PUT"
        except AssertionError as error:  # an app that takes 256 at most: the others the same way, with the app stopped
            self.over_cap = f"refused: {str(error)[:120]}"
            first = owner.timed("PUT", f"/api/workspaces/own/{own_id}/channels", {"channels": private[:256]})
            self.put_seconds = first[1]
            owner.stop()
            tag_offline(owner, own_id, private[256:])
            owner.start()
        with contextlib.closing(owner.db()) as db, db:
            for row in made_team.values():
                db.execute("INSERT INTO own_links(token,own) VALUES(?,?) ON CONFLICT(token) DO UPDATE SET own=excluded.own,off=0",
                           (row["link_id"], own_id))
                db.execute("UPDATE links SET folder=? WHERE token=?", (str(proj.resolve()), row["link_id"]))
        return owner, own_id, proj, private, hosted, team

    # --- members ---

    async def invite_all(self, owner, hosted, count):
        """`count` guests over the hosted channels, joined 40 at a time (a person's app joins once)."""
        doors = {c: [Door(code) for code in self.invites[c]] for c in hosted}
        self.pool = Pool(doors[hosted[0]][0])
        guests = [Guest(self.crowd, i, doors[hosted[i % len(hosted)]][i // len(hosted) // 50], hosted[i % len(hosted)]) for i in range(count)]
        for start in range(0, count, 40):
            await asyncio.gather(*(g.join(g.door.invite, self.pool) for g in guests[start:start + 40]))
        return guests

    async def grant(self, owner, team, guest, rights):
        body = {"channel": guest.channel, "workspace": team[guest.channel], "member": guest.id, "rights": rights,
                "ack_full": rights is not None and rights.get("review") == "full"}
        return await asyncio.to_thread(owner.api, "POST", "/api/workspace-use/answer", body)

    # --- measuring ---

    async def page(self, owner, seconds):
        """The owner's own window: what its WebSocket receives meanwhile."""
        import websockets
        got = dict(bytes=0, frames=0, workspaces=0)
        token = owner.desktop["x-session-token"]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{owner.port}/ws", subprotocols=["wingsdesk", "session." + token], max_size=None,
                                          additional_headers=owner.desktop) as ws:
                end = time.monotonic() + seconds
                with contextlib.suppress(TimeoutError):
                    while (left := end - time.monotonic()) > 0:
                        frame = await asyncio.wait_for(ws.recv(), left)
                        got["bytes"] += len(frame)
                        got["frames"] += 1
                        got["workspaces"] += '"type": "workspaces"' in frame[:40] or '"type":"workspaces"' in frame[:40]
        except Exception as error:
            got["error"] = type(error).__name__
        return got

    async def lists(self, owner, channel, count=20):
        times = []
        for _ in range(count):
            answer, took = await asyncio.to_thread(owner.timed, "GET", f"/api/workspaces?channel={channel}")
            times.append(took)
            self.list_bytes = len(json.dumps(answer))
        return times

    async def measure(self, name, owner, guests, work, channel, seconds=PHASE, probe=True, **extra):
        """Runs `work(until)` for `seconds` while the owner's process and its own window are watched."""
        self.crowd.reset()
        before = sum(g.bytes for g in guests), sum(g.messages for g in guests)
        began, mine0 = time.monotonic(), os.times().user + os.times().system
        page = asyncio.create_task(self.page(owner, seconds))
        lists = asyncio.create_task(self.lists(owner, channel) if probe else asyncio.sleep(0, []))
        result = await work(began + seconds) if work else await asyncio.sleep(seconds)
        await asyncio.gather(page, lists)
        end = time.monotonic()
        span = end - began
        mine = (os.times().user + os.times().system - mine0) / span
        row = dict(phase=name, **self.proc.window(began, end), clients_cpu=round(100 * mine, 1),
                   in_kbs=round((sum(g.bytes for g in guests) - before[0]) / span / 1024, 1),
                   msgs_s=round((sum(g.messages for g in guests) - before[1]) / span, 1),
                   edit_p50=_ms(pct(self.crowd.latency, 50)), edit_p95=_ms(pct(self.crowd.latency, 95)),
                   edits=len(self.crowd.latency), list_p50=_ms(pct(lists.result(), 50)), list_p95=_ms(pct(lists.result(), 95)), list_kb=round(getattr(self, "list_bytes", 0) / 1024, 1),
                   page_kb=round(page.result()["bytes"] / 1024, 1), page_lists=page.result()["workspaces"],
                   gaps=self.crowd.gaps, stale=self.crowd.stale, polls=dict(self.crowd.polls), limited=self.crowd.limited, **extra, **(result or {}))
        self.report.append(row)
        print(json.dumps(row), flush=True)
        return row

    async def drained(self, judges, rounds=20):
        """Every judge's window pulled until all of them hold the same version twice in a row: no write is still on its way."""
        last = None
        for _ in range(rounds):
            await asyncio.gather(*(j.pull() for j in judges if j.doc))
            now = {j.channel: (j.version, j.text) for j in judges if j.doc}
            if now == last and len({v for v, _ in now.values()}) == 1:
                break
            last = now
            await asyncio.sleep(1)
        return {j.channel: j.doc and dict(text=j.text, version=j.version) for j in judges}

    def markers(self, truths):
        """Every edit an editor's window counts as accepted must be in the owner's text exactly once; none may be doubled."""
        import re
        from collections import Counter
        seen = {c: Counter(re.findall(r"<[^<>\s]+-\d+>", t["text"])) for c, t in truths.items() if t}
        state = Counter(v.split()[0] for v in self.crowd.edits.values())
        accepted = [m for m, v in self.crowd.edits.items() if v == "accepted"]
        # every judge (one per channel) is checked, each accepted marker in the text of its own channel and in every other
        missing = sorted({m for m in accepted for c in seen if seen[c][m] == 0})
        doubled = sorted({m for c in seen for m, n in seen[c].items() if n > 1})
        stray = sorted({m for c in seen for m in seen[c] if self.crowd.edits.get(m) not in ("accepted", None)})
        versions = {c: t and t["version"] for c, t in truths.items()}
        return dict(judges=len(seen), judge_versions=sorted(set(versions.values()), key=str), judges_same_text=len({t["text"] for t in truths.values() if t}) == 1,
                    edits=len(self.crowd.edits), by_state=dict(state), accepted_missing=len(missing), doubled=len(doubled),
                    in_text_not_marked_accepted=len(stray), examples=(missing + doubled + stray)[:5], lost_echo=self.crowd.lost_echo,
                    tries=dict(sorted(self.crowd.tries.items())), stale=self.crowd.stale)

    def check_markers(self, label, got):
        """A lost, doubled or unexpected edit fails the run (MC27: accepted_missing=1 once ended OK)."""
        self.assertEqual(got["accepted_missing"], 0, f"{label}: accepted edits missing from the owner's text {got['examples']}")
        self.assertEqual(got["doubled"], 0, f"{label}: edits in the owner's text twice {got['examples']}")
        self.assertEqual(got["in_text_not_marked_accepted"], 0, f"{label}: edits in the text that no window counted {got['examples']}")
        self.assertTrue(got["judges_same_text"] and len(got["judge_versions"]) == 1, f"{label}: channels end with different texts {got['judge_versions']}")

    # --- the phases ---

    async def phases(self, label, owner, team, guests, proj):
        channel = guests[0].channel if guests else "c0001"
        results = {}
        # idle rows without the list probe (it is traffic of its own); the probe follows as a row of its own
        results["a"] = await self.measure(f"{label} a idle membership", owner, guests, None, "c0001", probe=False)
        results["a0"] = await self.measure(f"{label} a' list probe, idle", owner, guests, None, "c0001")
        for g in guests:
            g.start()
        await asyncio.sleep(2)
        results["b"] = await self.measure(f"{label} b {len(guests)} connected idle", owner, guests, None, "c0001", probe=False)
        files = [str(p.relative_to(proj)) for p in sorted(proj.rglob("*.py"))]

        async def readers(until):
            times, errors = [], 0
            async def one(g, i):
                nonlocal errors
                while time.monotonic() < until:
                    op = i % 3
                    began = time.monotonic()
                    try:
                        if op == 0:
                            got = await g.open(team[g.channel], files[(i * 7 + int(began)) % len(files)])
                            if g.doc:
                                await g.ask("leave", {"doc": g.doc, "client": g.client})
                        elif op == 1:
                            got = await g.ask("search", {"workspace": team[g.channel], "owner": "owner", "words": "needle3"})
                        else:
                            got = await g.ask("files", {"workspace": team[g.channel], "owner": "owner", "find": "mod1"})
                        errors += "error" in got
                        times.append(time.monotonic() - began)
                    except (TimeoutError, ConnectionError):
                        errors += 1
            await asyncio.gather(*(one(g, i) for i, g in enumerate(guests[:50])))
            for g in guests[:50]:
                g.doc = None
            return dict(ops=len(times), op_p95=_ms(pct(times, 95)), errors=errors)
        results["c"] = await self.measure(f"{label} c 50 readers", owner, guests, readers, channel)
        if os.environ.get("WD_SCALE_UPTO") == "c":  # only the readers (a check after a change of search)
            for g in guests:
                await g.halt()
            return results

        # (d) 20 editors and up to 300 watchers on one file
        editors, watchers = guests[:20], [g for g in guests[20:320] if g not in guests[-len(team):]]
        judges = guests[-len(team):]  # one window per channel that tells the owner's text at the end: opened first
        await asyncio.gather(*(g.open(team[g.channel], "shared.txt") for g in judges))
        opened = await asyncio.gather(*(g.open(team[g.channel], "shared.txt") for g in editors + watchers), return_exceptions=True)
        refused = [o.get("error") if isinstance(o, dict) else type(o).__name__ for o in opened if not (isinstance(o, dict) and "data" in o)]
        open_ok = len(opened) - len(refused)

        async def editing(until):
            done = 0
            async def one(g):
                nonlocal done
                while time.monotonic() < until:
                    if g.doc and await g.type(f"{g.name} "):
                        done += 1
                    await asyncio.sleep(.2)
            await asyncio.gather(*(one(g) for g in editors if g.doc))
            return dict(pushes=done, open_ok=open_ok, open_refused=len(refused), refused_why=sorted(set(map(str, refused)))[:2],
                        people_events=self.crowd.people_events)
        results["d"] = await self.measure(f"{label} d 20 editors + {len(watchers)} watchers", owner, guests, editing, channel)

        if os.environ.get("WD_SCALE_UPTO") == "d":  # only the editing on one file (and its final text)
            slow, drop, fast = [], [], [g for g in watchers if g.doc]
            await asyncio.sleep(3)
            check = [g for g in fast if g.doc]
            truths = await self.drained(judges)
            for g in check:
                truth = truths.get(g.channel)
                if g.behind or truth and g.version < truth["version"]:
                    await g.pull()
            same = [g for g in check if (t := truths.get(g.channel)) and g.text == t["text"] and g.version == t["version"]]
            results["text"] = dict(checked=len(check), equal_to_own_channel=len(same))
            print(json.dumps(dict(phase=f"{label} final text", **results["text"])), flush=True)
            results["markers"] = self.markers(truths)
            print(json.dumps(dict(phase=f"{label} markers", **results["markers"])), flush=True)
            for g in guests:
                await g.halt()
            self.check_markers(label, results["markers"])
            return results

        # (e) 30 slow members reading 1 KB/s while the editing goes on
        slow = [g for g in watchers if g.doc][:30]
        for g in slow:
            await g.halt()
            g.read = 1024
            g.start()
        fast = [g for g in watchers if g.doc and g not in slow]
        results["e"] = await self.measure(f"{label} e 30 slow (1 KB/s)", owner, guests, editing, channel)

        # (f) 50 members drop their connection and come back
        drop = fast[:50]

        async def editing_and_drops(until):
            async def flap(g):
                while time.monotonic() < until - 2:
                    await asyncio.sleep(random.uniform(.5, 2))
                    await g.halt()
                    await asyncio.sleep(random.uniform(.2, 1.5))
                    g.start()
            out = await asyncio.gather(editing(until), *(flap(g) for g in drop))
            return out[0]
        results["f"] = await self.measure(f"{label} f 50 reconnecting", owner, guests, editing_and_drops, channel)

        # no edit is lost: every window ends with the owner's text (slow ones after draining, dropped ones after coming back)
        for g in slow:
            await g.halt()
            g.read = None
            g.start()
        await asyncio.sleep(3)
        truths = await self.drained(judges)  # what the owner's app holds in each channel, once no write is on its way
        check = [g for g in slow + drop + fast[50:80] if g.doc]
        for g in check:
            truth = truths.get(g.channel)
            if g.behind or truth and g.version < truth["version"]:
                await g.pull()
        same = [g for g in check if (t := truths.get(g.channel)) and g.text == t["text"] and g.version == t["version"]]
        texts = {t["text"] for t in truths.values() if t}
        results["text"] = dict(checked=len(check), equal_to_own_channel=len(same), channel_buffers_differ=len(texts) > 1,
                               versions={c: t and t["version"] for c, t in truths.items()})
        print(json.dumps(dict(phase=f"{label} final text", **results["text"])), flush=True)
        results["markers"] = self.markers(truths)
        print(json.dumps(dict(phase=f"{label} markers", **results["markers"])), flush=True)
        self.check_markers(label, results["markers"])

        # revocation reaches a member at once, also one whose line is slow
        if slow and fast:
            victims = [slow[0], fast[-1]]
            await slow[0].halt()
            slow[0].read = 1024
            slow[0].start()
            began = time.monotonic()
            for v in victims:
                await self.grant(owner, team, v, None)
            pushed = await victims[1].type("after revoke ")
            await asyncio.sleep(10)
            results["revoke"] = dict(slow_closed=_ms(victims[0].closed[0][0] - began) if victims[0].closed else "not in 10 s",
                                     fast_closed=_ms(victims[1].closed[0][0] - began) if victims[1].closed else "not in 10 s",
                                     push_after_revoke_accepted=pushed)
            print(json.dumps(dict(phase=f"{label} revoke", **results["revoke"])), flush=True)
        results["flood"] = await self.flood(label, owner, team, guests)
        for g in guests:
            await g.halt()
        return results

    async def flood(self, label, owner, team, guests):
        """One member sends 1,000 edits a second on connections of its own: the others' edits must not slow down."""
        editors = [g for g in guests[1:11] if g.doc]
        flooder = guests[0]
        if not editors or not flooder.doc:
            return {}

        async def typing(until):
            done = 0
            async def one(g):
                nonlocal done
                while time.monotonic() < until:
                    done += bool(await g.type(f"{g.name} "))
                    await asyncio.sleep(.2)
            await asyncio.gather(*(one(g) for g in editors))
            return dict(pushes=done)
        quiet = await self.measure(f"{label} flood off: 10 editors", owner, guests, typing, guests[0].channel, seconds=5, probe=False)
        lines = [Client(flooder.door, flooder.token) for _ in range(4)]
        sent, answers = 0, {}

        async def flood(until):
            nonlocal sent
            async def line(client):
                nonlocal sent
                while time.monotonic() < until:
                    began = time.monotonic()
                    for _ in range(25):  # 4 lines x 25 per 0.1 s = 1,000 a second
                        key = f"f{secrets.token_hex(8)}"
                        body = {"to": "owner", "body": {"live": "push", "ref": secrets.token_hex(12), "data": {
                            "doc": flooder.doc, "client": flooder.client, "version": flooder.version,
                            "updates": [{"id": key, "changes": [[0, "x"], len(flooder.text or "")]}]}}}
                        try:
                            status, _ = await client.call("POST", "/quick", body, seconds=5)
                        except (OSError, TimeoutError):
                            status = "error"
                        answers[status] = answers.get(status, 0) + 1
                        sent += 1
                    await asyncio.sleep(max(0, .1 - (time.monotonic() - began)))
            out = await asyncio.gather(typing(until), *(line(c) for c in lines))
            return dict(out[0], flood_sent=sent, flood_answers={str(k): v for k, v in answers.items()})
        loud = await self.measure(f"{label} flood on: 10 editors + 1 flooding", owner, guests, flood, guests[0].channel, seconds=5, probe=False)
        for c in lines:
            c.close()
        return dict(quiet_p95=quiet["edit_p95"], loud_p95=loud["edit_p95"], flood_sent=sent, answers=answers)

    async def list_changes(self, label, owner, own_id, private, hosted=()):
        """Untag one channel and tag it again while the owner's window is open: the frames it gets, and how long each took.
        The PUT names every channel that stays, hosted ones too: first only one private channel goes (untag_ms), then
        also the hosted ones (untag_hosted_ms: their live windows close), each tagged again after."""
        if len(private) < 2 or len(private) > 256:
            return {}
        hosted = list(hosted)
        page = asyncio.create_task(self.page(owner, 6 if not hosted else 10))
        await asyncio.sleep(.5)
        url = f"/api/workspaces/own/{own_id}/channels"
        row = dict(phase=f"{label} list changes")
        order = ("hosted", "private") if os.environ.get("WD_SCALE_UNTAG_FIRST") == "hosted" else ("private", "hosted")
        for kind in order:  # WD_SCALE_UNTAG_FIRST=hosted: the windows close while the load of (d) still drains
            if kind == "private":
                _, untag = await asyncio.to_thread(owner.timed, "PUT", url, {"channels": private[:-1] + hosted})
                _, retag = await asyncio.to_thread(owner.timed, "PUT", url, {"channels": private + hosted})
                row.update(untag_ms=_ms(untag), retag_ms=_ms(retag))
            elif hosted:
                _, both = await asyncio.to_thread(owner.timed, "PUT", url, {"channels": private[:-1]})
                _, back = await asyncio.to_thread(owner.timed, "PUT", url, {"channels": private + hosted})
                row.update(untag_hosted_ms=_ms(both), retag_hosted_ms=_ms(back))
        got = await page
        row.update(put_all_ms=_ms(self.put_seconds),
                   page_frames=got["frames"], workspaces_frames=got["workspaces"], page_kb=round(got["bytes"] / 1024, 1))
        self.report.append(row)
        print(json.dumps(row), flush=True)
        return row

    async def scenario(self, label, channels, guests, teams):
        self.crowd = Crowd()  # markers <name-k> restart with every scenario: no edit of an earlier one may be counted here (MC27)
        owner, own_id, proj, private, hosted, team = await asyncio.to_thread(self.build, channels, guests, teams)
        self.proc = Proc(_child(owner.process.pid))
        try:
            people = await self.invite_all(owner, hosted, guests) if guests else []
            editor = {"read": True, "modify": True, "review": "end"}
            for start in range(0, len(people), 20):
                await asyncio.gather(*(self.grant(owner, team, g, editor if g.number < 20 else {"read": True})
                                       for g in people[start:start + 20]))
            live = people[:CONNECTED]  # the others stay members without a connection
            print(json.dumps(dict(phase=f"{label} members", joined=len(people), connected=len(live), channels=len(private) + len(hosted))), flush=True)
            results = await self.phases(label, owner, team, live, proj)
            if "d" in results:
                results["lists"] = await self.list_changes(label, owner, own_id, private, hosted)
            return results
        finally:
            self.proc.stop.set()
            await asyncio.to_thread(owner.stop)

    def test_shared_folder_scale(self):
        self.crowd = Crowd()
        if os.environ.get("WD_SCALE_MANY"):  # only the many-channel scenario (a check of one of its phases)
            asyncio.run(self.scenario(f"{CHANNELS}ch", CHANNELS, GUESTS, TEAMS))
            return self.write()
        base = asyncio.run(self.scenario("1ch", 1, GUESTS, 1))
        if os.environ.get("WD_SCALE_ONE"):  # only the one-channel scenario
            return self.write()
        many = asyncio.run(self.scenario(f"{CHANNELS}ch", CHANNELS, GUESTS, TEAMS))
        self.write()
        idle = lambda r: r["a"]["out_kbs"]
        self.assertLessEqual(idle(many), idle(base) * 2 + 5, "idle membership multiplies the owner's traffic")

    # --- 2,000 channels, 5,000 members with their own rights, 500+ connected (suraj #4067), many editors (#4080) ---

    LEVELS = ("none", "read", "write", "full")
    RIGHTS = {"none": None, "read": {"read": True}, "write": {"read": True, "modify": True, "review": "end"},
              "full": {"review": "full"}}

    def simulated_grants(self, owner, count):
        """Members of the private channels: grants written by the gate itself while the app is stopped, never connected."""
        from wingsdesk.server.workspace_gate import Gate
        gate = Gate(owner.data)
        with contextlib.closing(owner.db()) as db:
            links = [t for t, in db.execute("SELECT token FROM links WHERE scope LIKE 'local:%' AND folder IS NOT NULL")]
        made = {level: 0 for level in self.LEVELS}
        for i in range(count):
            level = self.LEVELS[i % 4]
            if level != "none":
                gate.grant(links[i % len(links)], f"sim{i:05d}", self.RIGHTS[level], ack_full=level == "full")
            made[level] += 1
        return dict(links=len(links), **made)

    async def big(self):
        teams = 5
        guests = min(BIG_GUESTS, BIG_MEMBERS)
        owner, own_id, proj, private, hosted, team = await asyncio.to_thread(self.build, BIG_CHANNELS, guests, teams)
        (proj / "lines.txt").write_text("".join(f"line {i}\n" for i in range(800)))
        began = time.monotonic()
        await asyncio.to_thread(owner.stop)
        sims = await asyncio.to_thread(self.simulated_grants, owner, BIG_MEMBERS - guests)
        await asyncio.to_thread(owner.start)
        for channel in hosted:  # the listener's certificate is pinned in the invite: new ones after the start
            self.invites[channel] = [owner.api("POST", f"/api/sharing/{channel}/invites", {"uses": 50})["invite"]
                                     for _ in range(guests // len(hosted) // 50 + 1)]
        print(json.dumps(dict(phase="big setup", channels=len(private) + len(hosted), simulated=sims, grant_seconds=round(time.monotonic() - began, 1),
                              tagging=getattr(self, "over_cap", None), put_all_ms=_ms(self.put_seconds))), flush=True)
        self.proc = Proc(owner.process.pid)
        try:
            people = await self.invite_all(owner, hosted, guests)
            level = {g: self.LEVELS[g.number % 4] for g in people}
            for start in range(0, len(people), 20):
                await asyncio.gather(*(self.grant(owner, team, g, self.RIGHTS[level[g]]) for g in people[start:start + 20]
                                       if level[g] != "none"))
            label = f"{len(private) + len(hosted)}ch"
            await self.measure(f"{label} A idle, {BIG_MEMBERS} members", owner, people, None, "c0001", probe=False)
            await self.measure(f"{label} A' list probe", owner, people, None, "c0001")
            for g in people:
                g.start()
            await asyncio.sleep(3)
            await self.measure(f"{label} B {len(people)} connected idle", owner, people, None, "c0001", probe=False)
            # changing the channels of a workspace in 2,000 channels: one PUT takes 256 at most
            changes = {}
            for name, wanted in (("put_2000", private + hosted), ("untag_one_of_2000", private[1:] + hosted)):
                try:
                    _, took = await asyncio.to_thread(owner.timed, "PUT", f"/api/workspaces/own/{own_id}/channels", {"channels": wanted})
                    changes[name] = f"ok {_ms(took)} ms"
                except AssertionError as error:
                    changes[name] = str(error)[:160]
            print(json.dumps(dict(phase=f"{label} channel changes", **changes)), flush=True)
            sample = await self.rights_sample(owner, team, people, level, proj)
            many = await self.many_editors(label, owner, team, people, level)
            for g in people:
                await g.halt()
            return dict(changes=changes, sample=sample, many=many)
        finally:
            self.proc.stop.set()
            await asyncio.to_thread(owner.stop)

    async def rights_sample(self, owner, team, people, level, proj):
        """200 members: each gets what its own grant allows, and nothing more."""
        files = [str(p.relative_to(proj)) for p in sorted(proj.rglob("*.py"))]
        wrong, counts = [], {}
        sample = people[:200]
        for i in range(0, len(sample), 25):
            async def one(g, n):
                got = await g.open(team[g.channel], files[n % len(files)])
                want = level[g]
                data = got.get("data")
                ok = (data is None) if want == "none" else (data is not None and data["write"] == (want in ("write", "full")))
                if want == "read" and data:  # its edit is refused
                    push = await g.ask("push", {"doc": g.doc, "client": g.client, "version": g.version,
                                                "updates": [{"id": f"r{secrets.token_hex(6)}", "changes": [[0, "no"], len(g.text)]}]})
                    ok = ok and "error" in push
                if data:
                    await g.ask("leave", {"doc": g.doc, "client": g.client})
                g.doc = None
                counts[want] = counts.get(want, 0) + 1
                if not ok:
                    wrong.append((g.name, want, got.get("error") or (data and data.get("write"))))
            await asyncio.gather(*(one(g, i + k) for k, g in enumerate(sample[i:i + 25])))
        none_events = sum(g.messages for g in people if level[g] == "none") - sum(1 for g in sample if level[g] == "none")
        row = dict(phase="rights sample", checked=len(sample), by_level=counts, wrong=len(wrong), examples=wrong[:5],
                   events_to_members_without_rights=none_events)
        print(json.dumps(row), flush=True)
        self.report.append(row)
        return row

    async def many_editors(self, label, owner, team, people, level):
        """Everyone who may write types on a line of its own of one file, a few on the same line, the others watch."""
        writers = [g for g in people if level[g] in ("write", "full")]
        readers = [g for g in people if level[g] == "read"]
        opened = await asyncio.gather(*(g.open(team[g.channel], "lines.txt") for g in writers + readers), return_exceptions=True)
        why = {}
        for o in opened:
            if not (isinstance(o, dict) and "data" in o):
                key = o.get("error") if isinstance(o, dict) else type(o).__name__
                why[key] = why.get(key, 0) + 1
        editors = [g for g in writers if g.doc]
        watchers = [g for g in readers if g.doc]
        same = editors[:3]  # these three type on line 0 together
        mine = {g: (0 if g in same else 1 + i) for i, g in enumerate(editors)}
        done = {g: 0 for g in editors}

        async def typing(until):
            async def one(g):
                while time.monotonic() < until and done[g] < 5:
                    for _ in range(8):
                        if g.behind:
                            await g.pull()
                        lines = g.text.split("\n")
                        at = sum(len(x) + 1 for x in lines[:mine[g]])
                        key = f"e{secrets.token_hex(8)}"
                        self.crowd.sent[key] = time.monotonic()
                        try:
                            got = await g.ask("push", {"doc": g.doc, "client": g.client, "version": g.version, "updates": [
                                {"id": key, "changes": [at, [0, f"<{g.number}>"], len(g.text) - at] if at else [[0, f"<{g.number}>"], len(g.text)]}]})
                        except (TimeoutError, ConnectionError):
                            self.crowd.limited += 1  # no answer within 20 s: the owner's app is overloaded (counted, not fatal)
                            got = {}
                        if (got.get("data") or {}).get("ok"):
                            done[g] += 1
                            break
                        self.crowd.stale += 1
                        await g.pull()
                    await asyncio.sleep(.1)
            await asyncio.gather(*(one(g) for g in editors))
            return dict(editors=len(editors), watchers=len(watchers), refused=why, pushes=sum(done.values()))
        row = await self.measure(f"{label} M {len(editors)} editors on their own lines + {len(watchers)} watchers", owner, people,
                                 typing, people[0].channel, seconds=20, probe=False)
        await asyncio.sleep(2)
        for g in editors + watchers:
            await g.pull()
        texts = {g.text for g in editors + watchers}
        final = next(iter(texts)) if len(texts) == 1 else None
        lost = []
        if final:
            lines = final.split("\n")
            for g in editors:
                line = lines[mine[g]]
                if line.count(f"<{g.number}>") != done[g]:
                    lost.append((g.name, mine[g], done[g], line.count(f"<{g.number}>")))
            others = sum(1 for i, line in enumerate(lines[1:], 1) for g in editors if mine[g] != i and f"<{g.number}>" in line)
        out = dict(phase=f"{label} M result", converged=len(texts) == 1, clients=len(editors) + len(watchers), lost_or_doubled=len(lost),
                   examples=lost[:3], misplaced=final and others, pushes=sum(done.values()), stale=self.crowd.stale)
        print(json.dumps(out), flush=True)
        self.report.append(out)
        return dict(row, **out)

    @unittest.skipUnless(SCALE == "big", "2,000 channels and 5,000 members: WD_SCALE=big")
    def test_thousands_of_channels(self):
        self.crowd = Crowd()
        if not os.environ.get("WD_SCALE_SKIP_BASE"):
            asyncio.run(self.scenario("1ch-big", 1, min(BIG_GUESTS, 600), 1))
        result = asyncio.run(self.big())
        self.write()
        self.assertEqual(result["sample"]["wrong"], 0, result["sample"]["examples"])

    def write(self):
        if OUT:
            Path(OUT).write_text(json.dumps(self.report, indent=1))


def _child(pid):
    """The owner's own process, also when py-spy started it."""
    try:
        children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
        if "py-spy" in Path(f"/proc/{pid}/cmdline").read_text() and children:
            return int(children[0])
    except OSError:
        pass
    return pid


def _ms(seconds):
    return None if seconds is None else round(seconds * 1000, 1)
