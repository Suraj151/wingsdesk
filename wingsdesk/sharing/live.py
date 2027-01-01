"""Ephemeral activity. Transfer only categories, never terminal text or drafts.

`agents`: work asked for in this channel. `quiet`: the state of the other agents there, sent only when it changes, as
the status of a person is. Both come from what the owner sees (channel_activity.py), and `clean` is the one filter
on both sides. A WingsDesk from before these states reads each "waiting:…" as "waiting" and does not know `quiet`.
"""

import asyncio
import logging
import time

from typing import Literal, get_args

from pydantic import Field, StrictBool
from wingsdesk.server.channel_activity import WAIT as STUCK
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
    *("waiting:" + state for state in STUCK),
}
QUIET = {c for c in CATEGORIES if c.startswith("waiting:")} | {"waiting", "working", "unknown", "background"}


Presence = Literal["active", "away", "busy", "offline"]
STATES = get_args(Presence)


def member_states(relay, room):
    # The existing long poll already records liveness. No new network heartbeat.
    return {mid: data["presence"] for mid, (_, data) in relay.signals.get(room, {}).items()
            if data.get("presence") in STATES and (mid == "owner" or relay.online(mid))}


def agent_states(relay, room):
    """What the agents of each member do. A computer that does not tell it (an older WingsDesk) is not in the answer."""
    return {mid: data["quiet"] for mid, (_, data) in relay.signals.get(room, {}).items()
            if data.get("quiet") is not None and (mid == "owner" or relay.online(mid))}


class Signal(Body):
    presence: Presence | None = None
    typing: StrictBool
    agents: list[dict] = Field(max_length=64)
    quiet: list[dict] | None = Field(None, max_length=64)
    now: float | None = None


def clock(theirs, heard, before=0):
    """How far this computer's clock is ahead of the one that sent its time; `heard`: ours when that came. Times of agents are moved by it: two computers
    seldom agree. Small differences are the way of the message and stay as they were, or every answer would look new."""
    if type(theirs) not in (int, float) or not 0 < theirs < 1e11:
        return before
    ahead = heard - theirs
    return ahead if abs(ahead - before) > 2 else before


def clean(rows, quiet=False, ahead=0):
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows[:64]:
        if not isinstance(row, dict):
            continue
        name, value, since = row.get("name"), row.get("activity"), row.get("since")
        if not isinstance(name, str) or not isinstance(value, str) or since is not None and type(since) not in (int, float):
            continue
        if not 0 < len(name) <= 64 or not name.isprintable():
            continue  # It goes into everybody's answer: half a character would make that answer fail.
        known = QUIET if quiet else CATEGORIES
        if value not in known and value.startswith("waiting:"):
            value = "waiting"
        if value in known and (since is None or 0 < since + ahead < float("inf")):
            result.append(dict(name=name, activity=value))
            # An older WingsDesk does not send its clock. A time still to come is then left out, and not the agent.
            if since is not None and since + ahead <= time.time() + 60:
                result[-1]["since"] = since + ahead
            until = row.get("until")
            if value == "waiting:limited" and type(until) in (int, float) and 0 < until + ahead <= time.time() + 400 * 86400:
                result[-1]["until"] = until + ahead
    return result


def snapshot(people, signals, omit, fresh=7, ahead=0):
    typing, agents = [], []
    for p in people:
        mid = p["member_id"]
        if mid == omit or mid not in signals:
            continue
        when, data = signals[mid]
        age = time.monotonic() - when
        if age < 6 and data["typing"]:
            typing.append(dict(member_id=mid, name=p["name"]))
        if age < fresh:
            for row in clean(data["agents"], ahead=ahead):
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
        agents, quiet = [], []
        for n in sorted(names):
            row, state = self.progress.rows.get(n), self.progress.states.get(n)
            if row and (row["channel"] == key or key in row.get("also", ())):
                stuck = state and state["activity"].startswith("waiting:")
                agents.append(dict(state if stuck else row, name=n, since=row["since"]))
            elif state:
                quiet.append(dict(state, name=n))
        return dict(typing=any(k == key for k, t in self.typing.values()), agents=clean(agents), quiet=clean(quiet, True))

    async def send(self, m, data):
        from wingsdesk.sharing.guest import Refused, Offline

        try:
            await m.link.call("POST", "/live", dict(data, now=time.time()) if "quiet" in data else data)
        except (Refused, Offline):
            self.sent.pop(m.key, None)

    async def show(self, key, data):
        if self.shown.get(key) != data or data["typing"]:
            self.shown[key] = data
            await self.guest.send(dict(type="channel_live", channel=key, **data))

    async def tick(self):
        from wingsdesk.sharing.guest import TIMEOUT, WAIT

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
                full = dict(snapshot(people, signals, None), presence=member_states(host.relay, room),
                            states=agent_states(host.relay, room))
                when, last = self.sent.get(room, (0, None))
                # Each notice makes every guest read the channel again. They show typing for 6 seconds.
                if full != last or (full["typing"] and now - when >= 3):
                    if last is None or any(full[k] != last[k] for k in ("agents", "presence", "states")):
                        host.presence_versions[room] = host.presence_versions.get(room, 0) + 1
                    self.sent[room] = (now, full)
                    host.notify(room)
                await self.show(channel, dict(snapshot(people, signals, "owner"), presence=full["presence"],
                                              states={mid: rows for mid, rows in full["states"].items() if mid != "owner"}))
        # A deleted, renamed or left channel says once that nobody is there. Its name can be given again.
        for key in self.shown.keys() - (host.rooms.keys() if host else set()) - self.guest.all.keys():
            await self.show(key, dict(typing=[], agents=[], presence={}, states={}))
            self.shown.pop(key, None)
        for key, m in list(self.guest.all.items()):
            if m.status != "live" or not m.live_supported:
                self.sent.pop(key, None)
                await self.show(key, dict(typing=[], agents=[], presence={}, states={}))
                continue
            live = self.guest.local.running()
            data = self.local(key, {r["name"] for r in self.guest.local.rows(key)
                                    if r["offer"] and r["registration"] in live
                                    and live[r["registration"]]["name"] == r["name"]})
            if getattr(m, "presence_supported", False):
                data["presence"] = self.status()
            if not m.states_supported:
                del data["quiet"]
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
            m.clock_ahead = clock(*m.clock, m.clock_ahead)
            doing = {p["member_id"]: clean(m.agent_states[p["member_id"]], True, m.clock_ahead) for p in people
                     if p["member_id"] in m.agent_states and p["member_id"] != m.member_id}
            # Such a host answers each change at once, and otherwise after WAIT seconds: until then nothing changed.
            fresh = WAIT + TIMEOUT if m.states_supported else 7
            await self.show(key, dict(snapshot(people, getattr(m, "signals", {}), m.member_id, fresh, m.clock_ahead), presence=states,
                                      states=doing))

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
