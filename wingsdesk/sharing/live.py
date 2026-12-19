"""Ephemeral activity. Transfer only categories, never terminal text or drafts."""

import asyncio
import logging
import time

from pydantic import Field, StrictBool
from wingsdesk.team.service import Body

CATEGORIES = {
    "queued",
    "thinking",
    "waiting",
    "tool:read",
    "tool:edit",
    "tool:command",
    "tool:search",
    "tool:chat",
    "tool:other",
}


class Signal(Body):
    typing: StrictBool
    agents: list[dict] = Field(max_length=64)


def clean(rows):
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows[:64]:
        if not isinstance(row, dict):
            continue
        name, value, since = row.get("name"), row.get("activity"), row.get("since")
        if not isinstance(name, str) or not isinstance(value, str) or type(since) not in (int, float):
            continue
        if not 0 < len(name) <= 64 or not name.isprintable():
            continue  # It goes into everybody's answer: half a character would make that answer fail.
        if value.startswith("waiting:"):
            value = "waiting"
        if value in CATEGORIES and 0 < since <= time.time() + 60:
            result.append(dict(name=name, activity=value, since=since))
    return result


def snapshot(people, signals, omit):
    typing, agents = [], []
    for p in people:
        mid = p["member_id"]
        if mid == omit or mid not in signals:
            continue
        when, data = signals[mid]
        age = time.monotonic() - when
        if age < 6 and data["typing"]:
            typing.append(dict(member_id=mid, name=p["name"]))
        if age < 7:
            for row in clean(data["agents"]):
                if row["name"] in p["agents"]:
                    agents.append(
                        dict(**row, owner_id=mid, owner=p["name"], tag=p["name"] + "/" + row["name"])
                    )
    return dict(typing=typing, agents=agents)


class Live:
    def __init__(self, guest, host, progress):
        self.guest, self.host, self.progress = guest, host, progress
        self.typing, self.sent, self.shown, self.pending = {}, {}, {}, {}
        self.task = asyncio.create_task(self.run())

    def type(self, ws, channel, active):
        if isinstance(channel, str) and len(channel) <= 128 and isinstance(active, bool):
            self.typing.pop(ws, None)
            if active:
                self.typing[ws] = (channel, time.monotonic())

    def local(self, key, names):
        return dict(
            typing=any(k == key for k, t in self.typing.values()),
            agents=clean(
                [
                    dict(name=n, **row)
                    for n, row in self.progress.rows.items()
                    if n in names and row["channel"] == key
                ]
            ),
        )

    async def send(self, m, data):
        from wingsdesk.sharing.guest import Refused, Offline

        try:
            await m.link.call("POST", "/live", data)
        except (Refused, Offline):
            self.sent.pop(m.key, None)

    async def show(self, key, data):
        if self.shown.get(key) != data or data["typing"]:
            self.shown[key] = data
            await self.guest.send(dict(type="channel_live", channel=key, **data))

    async def tick(self):
        now = time.monotonic()
        self.typing = {ws: v for ws, v in self.typing.items() if now - v[1] < 5}
        host = self.host()
        if host:
            for channel, room in list(host.rooms.items()):
                signals = host.relay.signals.setdefault(room, {})
                names = [a["name"] for a in host.policy.added(room).values()]
                signals["owner"] = (now, self.local(channel, names))
                # Reading the members of a large channel every second costs: only while somebody is active.
                people = []
                if any(now - when < 7 and (d["typing"] or d["agents"]) for when, d in signals.values()):
                    people = host.info(channel)["members"]
                    people[0]["agents"] = names
                full = snapshot(people, signals, None)
                when, last = self.sent.get(room, (0, None))
                # Each notice makes every guest read the channel again. They show typing for 6 seconds.
                if full != last or (full["typing"] and now - when >= 3):
                    self.sent[room] = (now, full)
                    host.notify(room)
                await self.show(channel, snapshot(people, signals, "owner"))
        for key, m in list(self.guest.all.items()):
            if m.status != "live" or not m.live_supported:
                await self.show(key, dict(typing=[], agents=[]))
                continue
            live = self.guest.local.running()
            data = self.local(key, {r["name"] for r in self.guest.local.rows(key)
                                    if r["offer"] and r["registration"] in live
                                    and live[r["registration"]]["name"] == r["name"]})
            when, last = self.sent.get(key, (0, dict(typing=False, agents=[])))
            if data != last or ((data["typing"] or data["agents"]) and now - when >= 3):
                if key not in self.pending or self.pending[key].done():
                    self.sent[key] = (now, data)
                    self.pending[key] = asyncio.create_task(self.send(m, data))
            people = m.members
            if isinstance(m.live_names, list):
                people = [dict(p, agents=m.live_names[:64]) if p["member_id"] == "owner" else p for p in people]
            await self.show(key, snapshot(people, getattr(m, "signals", {}), m.member_id))

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                logging.getLogger(__name__).exception("Live activity skipped once")
                await asyncio.sleep(10)
            await asyncio.sleep(1)

    async def close(self):
        tasks = [self.task, *self.pending.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
