"""Short-lived desktop pairing. A room carries connection offers, never keystrokes or grants."""
import asyncio
import re
import time
from dataclasses import dataclass
from fastapi import HTTPException

PENDING = 180
MAX_MINUTES = 1440


@dataclass
class Request:
    channel: str
    room: str
    me: str
    peer: str
    name: str
    workspace: str
    project: str
    incoming: bool
    expires: float
    offer: str
    link: str
    minutes: int = 0
    deadline: float = 0
    answered: bool = False
    opened: object = None


class Pairings:
    def __init__(self, access):
        self.access = access
        self.items = {}

    def drop(self, key):
        item = self.items.pop(key, None)
        if item and item.opened:
            item.opened.end("Terminal sharing ended.")

    def current(self, key):
        item = self.items.get(key)
        if item and item.expires > time.monotonic() and (not item.deadline or item.deadline > time.time()):
            try:
                room, me, people = self.access.who(item.channel)
                if (room, me, people.get(item.peer)) == (item.room, item.me, item.name):
                    return item
            except (HTTPException, KeyError):
                pass
        self.drop(key)
        raise HTTPException(403, "Terminal request ended.")

    async def signal(self, channel, peer, body, incoming=False):
        key, workspace = body.get("id"), body.get("workspace")
        step, sdp = body.get("step"), body.get("sdp", "")
        if (not isinstance(channel, str) or not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key)
                or not isinstance(workspace, str) or not isinstance(peer, str)
                or step not in ("offer", "answer", "end") or not isinstance(sdp, str)
                or len(sdp) > 32768 or (step != "end" and (
                    not sdp.startswith("v=0") or len(re.findall(r"^m=", sdp, re.M)) != 1
                    or not re.search(r"^m=application .*webrtc-datachannel", sdp, re.M)))):
            raise HTTPException(422, "Invalid terminal request.")
        room, me, people = self.access.who(channel)
        if peer == me or peer not in people:
            raise HTTPException(403, "Choose another channel member.")
        if "owner" not in (me, peer):
            raise HTTPException(403, "Use a channel hosted by you or the other person.")
        now = time.monotonic()
        if step == "offer":
            for previous, item in list(self.items.items()):
                if item.expires <= now:
                    self.drop(previous)
            row = await self.access.row(channel, workspace)
            if incoming and not row.get("linked"):
                raise HTTPException(403, "Workspace unavailable.")
            if not incoming and peer not in row.get("copies", []):
                raise HTTPException(403, "Workspace unavailable.")
            if key in self.items or len(self.items) >= 16 or any(
                    (r.room, r.peer, r.incoming) == (room, peer, incoming) for r in self.items.values()):
                raise HTTPException(409, "End the existing terminal request first.")
            item = self.items[key] = Request(channel, room, me, peer, people[peer], workspace,
                                             row["name"], incoming, now + PENDING, sdp, row.get("link_id"))
        else:
            item = self.current(key)
            if (item.channel, item.peer, item.workspace) != (channel, peer, workspace):
                raise HTTPException(403, "Wrong terminal request.")
            if step == "answer":
                if item.incoming == incoming or item.answered:
                    raise HTTPException(409, "Unexpected terminal answer.")
                if not incoming and body.get("offer") != item.offer:
                    raise HTTPException(403, "The request changed.")
                minutes = body.get("minutes")
                if type(minutes) is not int or not 1 <= minutes <= MAX_MINUTES:
                    raise HTTPException(422, "Choose 1 to 1440 whole minutes.")
                item.minutes = minutes
                item.answered = True
                item.deadline = time.time() + minutes * 60
                item.expires = now + minutes * 60
            else:
                self.drop(key)
        packet = dict(id=key, workspace=workspace, step=step, sdp=sdp)
        if step == "answer":
            packet["minutes"] = item.minutes
        if incoming:
            # No top-level channel: these distinct events must never be coalesced.
            await self.access.announce(dict(type="terminal_pair", request=dict(
                **packet, channel=channel, member=peer, name=item.name, project=item.project)))
        else:
            try:
                await self.access.write(channel, peer, "termpair", **packet)
            except Exception:
                self.drop(key)
                raise
        return dict(name=item.name, project=item.project)

    async def guard(self, key, opened):
        try:
            while (item := self.current(key)).opened is opened:
                await asyncio.sleep(min(1, max(0, item.expires - time.monotonic())))
        except HTTPException:
            pass
        finally:
            opened.end("Terminal sharing ended.")

    def bind(self, key, channel, workspace, opened):
        item = self.current(key)
        if (not item.incoming or not item.answered or item.opened is not None
                or item.link != opened.link or (channel, workspace) != (item.channel, item.workspace)):
            raise HTTPException(403, "This request cannot open a terminal.")
        item.opened = opened
        return asyncio.create_task(self.guard(key, opened))
