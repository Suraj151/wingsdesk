"""A long run of the host with a member who holds Full system access. Opt-in: WD_LOAD=<minutes> python -m unittest tests.co_owner_load

One real app (tests/sharing_server.py) with 50 channels, 20 agents and 2,000 open decision cards. The owner's window and the
holder answer the same cards at the same moment, the holder's app connects again 200 times, pages of the owner come and go,
and one member floods. At the start, in the middle and at the end, after a full collection in the app: memory, open files,
threads and waiting tasks (tests/load_probe). The figures count only while the computer is not busy: its load is shown too."""
import asyncio
import json
import os
from pathlib import Path
import signal
import sqlite3
import tempfile
import time
import unittest
import uuid
from collections import Counter
from contextlib import closing
from unittest.mock import patch
from urllib.error import HTTPError

import websockets

from tests.sharing_server import Client, Door
from tests.test_system_wire import FULL, USE, App
from wingsdesk.server import gate, workspaces as ws
from wingsdesk.sharing import network

MINUTES = float(os.environ.get("WD_LOAD") or 0)
CARDS, CHANNELS, AGENTS, RECONNECTS = (int(os.environ.get("WD_LOAD_" + k, v)) for k, v in (
    ("CARDS", 2000), ("CHANNELS", 50), ("AGENTS", 20), ("RECONNECTS", 200)))
ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("claude", "codex", "gemini", "qwen", "kilo")


class Host(App):
    def start(self):
        settings = self.data / "settings.json"
        saved = json.loads(settings.read_text())
        saved["channels"] = ["general", "one", *(f"room{n}" for n in range(CHANNELS - 2))]
        settings.write_text(json.dumps(saved))
        self.probe = self.root / "probe.json"
        before = os.environ.get("PYTHONPATH", "")
        os.environ.update(WD_PROBE=str(self.probe), PYTHONPATH=os.pathsep.join([str(ROOT / "tests" / "load_probe"), before]))
        try:
            super().start()
        finally:
            os.environ["PYTHONPATH"] = before
            del os.environ["WD_PROBE"]

    def look(self):
        self.probe.unlink(missing_ok=True)
        self.process.send_signal(signal.SIGUSR2)
        for _ in range(600):
            if self.probe.exists():
                return json.loads(self.probe.read_text()) | {"load": round(os.getloadavg()[0], 1)}
            time.sleep(.1)
        raise AssertionError("the app did not answer")

    def register(self, base):
        body = json.dumps({"base": base}).encode()
        key = gate.key_path(self.port, self.home).read_text(encoding="ascii").strip()
        return self.api("POST", "/api/register", {"base": base}, {"X-WingsDesk-Registration": gate.registration_proof(key, body)})


@unittest.skipUnless(MINUTES, "long: WD_LOAD=10")
class Load(unittest.IsolatedAsyncioTestCase):
    def prepare(self):
        self.enterContext(patch.object(network, "private", lambda ip: ip == "127.0.0.1"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = host = Host(root / "host")
        self.addCleanup(host.stop)
        code = host.api("POST", "/api/sharing/one/invites", {"uses": 5})["invite"]
        made = host.api("POST", "/api/workspaces?channel=one", {"name": "shop"})
        folder = host.root / "shop"
        folder.mkdir()
        ws.link(host.data, made["link_id"], folder.resolve())
        self.door, self.shop = Door(code), made["id"]
        return Door(code)

    def fill(self):
        """Open cards of 20 agents, as the app saves them: 500 in the shared channel, the others everywhere."""
        host = self.host
        host.stop()
        with closing(sqlite3.connect(host.data / "channel-sharing.sqlite3")) as db:
            room = db.execute("SELECT id FROM rooms WHERE channel='one'").fetchone()[0]
        log = next(p for p in host.data.glob("*.jsonl") if p.stat().st_size)
        first = max(json.loads(line)["id"] for line in log.read_text().splitlines()) + 1
        with log.open("a") as out:
            for n in range(CARDS):
                channel = "one" if n % 4 == 0 else f"room{n % (CHANNELS - 2)}"
                row = dict(id=first + n, uid=str(uuid.uuid4()), sender=f"{FAMILIES[n % 5]}-{n % AGENTS}", text=f"Question {n}?", type="decision",
                           timestamp=time.time(), time="12:00:00", attachments=[], channel=channel, metadata={"choices": ["Yes", "No"], "resolved": False})
                if channel == "one":
                    row.update(origin="agent", shared_channel_id=room, member_id="owner")
                out.write(json.dumps(row) + "\n")
        host.start()
        self.log = log
        self.cards = {first + n: "one" if n % 4 == 0 else "room" for n in range(CARDS)}

    async def test_long_run(self):
        door = await asyncio.to_thread(self.prepare)
        host, ben, flood = self.host, Client(door), Client(door)
        for client, name in ((ben, "ben"), (flood, "flood")):
            status, said = await client.call("POST", "/join", dict(invite=door.invite, name=name))
            self.assertEqual(status, 200, said)
            client.token, client.member = said["token"], said["member_id"]
        api = lambda *a: asyncio.to_thread(host.api, *a)
        await asyncio.to_thread(self.fill)
        await api("POST", USE + "/answer", dict(channel="one", workspace=self.shop, member=ben.member, rights=FULL, ack_full=True,
                                                system={"minutes": 0}, ack_system=True))
        agents = [await asyncio.to_thread(host.register, FAMILIES[n % 5]) for n in range(AGENTS)]
        self.assertEqual(len({a["name"] for a in agents}), AGENTS)
        done, answers = Counter(), Counter()
        with closing(sqlite3.connect(host.data / "channel-sharing.sqlite3")) as db:
            feed = dict(db.execute("SELECT uid,id FROM feed"))
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        number = {r["id"]: feed[r["uid"]] for r in rows if r["uid"] in feed}

        async def owner(card, choice="Yes"):
            try:
                await api("POST", f"/api/messages/{card}/resolve_decision", {"choice": choice})
                return 200
            except HTTPError as error:
                error.close()
                return error.code

        async def holder(card, choice="No"):
            status, said = await ben.call("POST", f"/messages/{number[card]}/decide", {"choice": choice})
            return 409 if status == 200 and said["already"] else status  # late: it is told what the owner chose

        async def page():
            origin = f"http://127.0.0.1:{host.port}"
            async with websockets.connect(f"ws://127.0.0.1:{host.port}/ws", subprotocols=["wingsdesk", "session." + host.desktop["x-session-token"]],
                                          origin=origin, max_size=None, proxy=None) as line:
                while json.loads(await line.recv())["type"] != "history_complete":
                    pass
            done["pages"] += 1

        async def again():
            ben.close()
            status, said = await ben.call("GET", "/sync")
            self.assertEqual(status, 200)
            done["reconnects"] += 1

        async def small(n):
            agent = agents[n % AGENTS]
            await api("POST", f"/api/heartbeat/{agent['name']}", {"active": bool(n % 2)}, {"Authorization": "Bearer " + agent["token"]})
            done["heartbeats"] += 1

        feature = (await ben.call("POST", "/messages/1/decide", {"choice": "x"}))[1] != {"detail": "Not Found"}
        more = (await ben.call("POST", "/own", dict(action="look", data={})))[0] == 200
        made = None
        cards = list(self.cards.items())
        for card, _ in cards[:40]:  # warm: everything that is made once is there
            await owner(card)
        await page()
        await again()
        looks = [await asyncio.to_thread(host.look)]
        cards, began, span, slow = cards[40:], time.monotonic(), MINUTES * 60, 0
        for n, (card, where) in enumerate(cards):
            both = [owner(card)] + ([holder(card)] if feature and where == "one" else [])
            at = time.monotonic()
            got = await asyncio.gather(*both)
            slow = max(slow, time.monotonic() - at)
            self.assertEqual(got.count(200), 1, (card, got))
            answers["owner" if got[0] == 200 else "holder"] += 1
            done["clicks"] += len(got)
            again_by = await owner(card, "No")
            self.assertNotEqual(again_by, 200, "a second click")
            done["clicks"] += 1
            await small(n)
            if more and n % 4 == 0:  # under the limit of 240 a minute, what else a co-owner does: a scheduled message made, changed and deleted, and his page looks
                for action, data in (("schedule-add", dict(prompt=f"Number {n}", targets=["claude"], spec="every 2h")), ("schedule-edit", dict(prompt="Other words")),
                                     ("look", {}), ("schedule-delete", {})):
                    status, said = await ben.call("POST", "/own", dict(action=action, data=data | ({"id": made} if action in ("schedule-edit", "schedule-delete") else {})))
                    self.assertEqual((status, "result" in said), (200, True), (action, said))
                    made = said["result"]["id"] if action == "schedule-add" else made
                    done["own"] += 1
            if n % max(1, len(cards) // RECONNECTS) == 0:
                await again()
                await page()
            if n == len(cards) // 2:
                looks.append(await asyncio.to_thread(host.look))
            await asyncio.sleep(max(0, began + span * (n + 1) / len(cards) - time.monotonic()))
        looks.append(await asyncio.to_thread(host.look))
        seconds = time.monotonic() - began

        # a flood of one member: refused in plain words, and everybody else goes on
        told = Counter()
        for n in range(400):
            status, said = await flood.call("POST", "/messages", dict(client_id=uuid.uuid4().hex, text="x"))
            told[status] += 1
            if status == 429:
                self.assertEqual(said, {"detail": "Please slow down"})
        at = time.monotonic()
        self.assertEqual((await ben.call("GET", "/sync"))[0], 200)
        calm = time.monotonic() - at
        self.assertEqual(set(told), {200, 429}, told)
        self.assertLess(told[200], 130)

        saved = [json.loads(line) for line in self.log.read_text().splitlines()]
        replies = Counter(r["reply_to"] for r in saved if r.get("reply_to") in self.cards)
        self.assertEqual({c: replies[c] for c in self.cards if replies[c] != 1}, {}, "every card has exactly one answer")
        actions = sum(done.values())
        first, _, last = looks
        report = dict(feature=feature, own=more, seconds=round(seconds), actions=actions, done=done, answers=answers, slowest_answer=round(slow, 2),
                      sync_after_flood=round(calm, 3), flood=told, looks=[{k: v for k, v in x.items() if k != "top"} for x in looks],
                      per_1000={k: round((last[k] - first[k]) / actions * 1000) for k in ("traced", "rss", "objects")},
                      grew=sorted(((v - first["top"].get(k, 0), k) for k, v in last["top"].items()), reverse=True)[:8])
        print("\nLOAD " + json.dumps(report, indent=1))
        self.assertLessEqual(last["threads"], first["threads"] + 8)
        self.assertLessEqual(last["fds"], first["fds"] + 12)
        self.assertLessEqual(last["tasks"], first["tasks"] + 12)
        self.assertNotIn("Traceback", host.log())


if __name__ == "__main__":
    unittest.main()
