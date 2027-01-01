"""Ephemeral activity. Transfer only categories, never terminal text or drafts."""

import asyncio
import logging
import time

from typing import Literal, get_args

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


Presence = Literal["active", "away", "busy", "offline"]
STATES = get_args(Presence)


def member_states(relay, room):
    # The existing long poll already records liveness. No new network heartbeat.
    return {mid: data["presence"] for mid, (_, data) in relay.signals.get(room, {}).items()
            if data.get("presence") in STATES and (mid == "owner" or relay.online(mid))}


class Signal(Body):
    presence: Presence | None = None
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
        self.windows = {}
        self.task = asyncio.create_task(self.run())

    def presence(self, ws, value):
        if value not in STATES:
            return
        if ws not in self.windows:
            self.shown.clear()  # A new page needs a snapshot even if nobody changed.
        self.windows[ws] = value

    def status(self):
        # All windows share the manual setting. Activity in any window counts.
        return next((value for value in ("busy", "active", "away")
                     if value in self.windows.values()), "offline")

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
                    dict(name=n, activity=row["activity"], since=row["since"])
                    for n, row in self.progress.rows.items()
                    if n in names and (row["channel"] == key or key in row.get("also", ()))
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
                signals["owner"] = (now, dict(self.local(channel, names), presence=self.status()))
                # Reading the members of a large channel every second costs: only while somebody is active.
                people = []
                if any(now - when < 7 and (d["typing"] or d["agents"]) for when, d in signals.values()):
                    people = host.info(channel)["members"]
                    people[0]["agents"] = names
                full = dict(snapshot(people, signals, None), presence=member_states(host.relay, room))
                when, last = self.sent.get(room, (0, None))
                # Each notice makes every guest read the channel again. They show typing for 6 seconds.
                if full != last or (full["typing"] and now - when >= 3):
                    if last is None or full["presence"] != last["presence"]:
                        host.presence_versions[room] = host.presence_versions.get(room, 0) + 1
                    self.sent[room] = (now, full)
                    host.notify(room)
                await self.show(channel, dict(snapshot(people, signals, "owner"), presence=full["presence"]))
        # A deleted, renamed or left channel says once that nobody is there. Its name can be given again.
        for key in self.shown.keys() - (host.rooms.keys() if host else set()) - self.guest.all.keys():
            await self.show(key, dict(typing=[], agents=[], presence={}))
            self.shown.pop(key, None)
        for key, m in list(self.guest.all.items()):
            if m.status != "live" or not m.live_supported:
                self.sent.pop(key, None)
                await self.show(key, dict(typing=[], agents=[], presence={}))
                continue
            live = self.guest.local.running()
            data = self.local(key, {r["name"] for r in self.guest.local.rows(key)
                                    if r["offer"] and r["registration"] in live
                                    and live[r["registration"]]["name"] == r["name"]})
            if getattr(m, "presence_supported", False):
                data["presence"] = self.status()
            when, last = self.sent.get(key, (0, dict(typing=False, agents=[])))
            if data != last or ((data["typing"] or data["agents"]) and now - when >= 3):
                if key not in self.pending or self.pending[key].done():
                    self.sent[key] = (now, data)
                    self.pending[key] = asyncio.create_task(self.send(m, data))
            people = m.members
            if isinstance(m.live_names, list):
                people = [dict(p, agents=m.live_names[:64]) if p["member_id"] == "owner" else p for p in people]
            states = {p["member_id"]: value for p in people
                      if (value := getattr(m, "presence", {}).get(p["member_id"])) in STATES}
            if m.member_id not in states and "presence" in data and now - when > 5:
                self.sent.pop(key, None)  # Recover if the host restarted between polls.
            await self.show(key, dict(snapshot(people, getattr(m, "signals", {}), m.member_id),
                                      presence=states))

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
