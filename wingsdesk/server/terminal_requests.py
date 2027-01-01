"""Short-lived desktop pairing. A room carries connection offers, never keystrokes or grants."""
import asyncio
import math
import re
import time
from dataclasses import dataclass, field
from fastapi import HTTPException

PENDING = 180
MAX_MINUTES = 1440
MAX_SHELLS = 8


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
    opened: set = field(default_factory=set)
    revoked: bool = False
    system: str = ""  # the grant of Full system access it lives under: no question, and it ends with that one
    stopped: asyncio.Event = field(default_factory=asyncio.Event)
    watch: asyncio.Task | None = None


class Pairings:
    def __init__(self, access):
        self.access = access
        self.items = {}
        self.standing = lambda channel, member: None  # who needs no question now, see Access.system_now

    async def end_standing(self, grant):
        for key, item in list(self.items.items()):
            if item.system == grant:
                await self.close(key, item)

    async def close(self, key, item):
        """Ends the shells first, then tells this app's pages."""
        self.drop(key)
        await self.access.announce(dict(type="terminal_pair", request=dict(
            id=key, workspace=item.workspace, step="end", channel=item.channel,
            member=item.peer, name=item.name, project=item.project, sdp="")))

    def drop(self, key):
        item = self.items.pop(key, None)
        if item:
            item.stopped.set()
            for opened in list(item.opened):
                opened.end("Terminal sharing ended.")

    async def revoke_member(self, channel, workspace, member):
        for key, item in list(self.items.items()):
            if item.incoming and (item.channel, item.workspace, item.peer) == (channel, workspace, member):
                await self.close(key, item)

    def invalidate_link(self, token):
        # Folder hooks can run on worker threads. The event loop owns removal.
        for item in list(self.items.values()):
            if item.incoming and item.link == token:
                item.revoked = True

    def release(self, key, opened):
        item = self.items.get(key)
        if item:
            item.opened.discard(opened)

    def current(self, key):
        item = self.items.get(key)
        if item and not item.revoked and item.expires > time.monotonic() and (not item.deadline or item.deadline > time.time()):
            try:
                room, me, people = self.access.who(item.channel)
                if (room, me, people.get(item.peer)) == (item.room, item.me, item.name) and (
                        not item.system or (self.standing(item.channel, item.peer) or {}).get("id") == item.system):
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
                if item.revoked or item.expires <= now or (item.deadline and item.deadline <= time.time()):
                    self.drop(previous)
            row = await self.access.row(channel, workspace)
            if incoming and not row.get("linked"):
                raise HTTPException(403, "Workspace unavailable.")
            if not incoming and peer not in row.get("copies", []):
                raise HTTPException(403, "Workspace unavailable.")
            system = (self.standing(channel, peer) or {}) if incoming else {}
            if system:  # after a lost connection or a reload the holder simply opens it again
                for previous, item in list(self.items.items()):
                    if previous != key and item.system and (item.room, item.peer, item.incoming, item.workspace) == (room, peer, True, workspace):
                        await self.close(previous, item)
            if incoming and key not in self.items:  # asked again: the word that the first one ended was lost. Never one that was answered
                for previous, item in list(self.items.items()):
                    if not item.answered and (item.room, item.peer, item.incoming, item.workspace) == (room, peer, True, workspace):
                        await self.close(previous, item)
            if key in self.items or len(self.items) >= 16 or any(
                    (r.room, r.peer, r.incoming, r.workspace) == (room, peer, incoming, workspace)
                    for r in self.items.values()):
                raise HTTPException(409, "End the existing terminal request first.")
            item = self.items[key] = Request(channel, room, me, peer, people[peer], workspace,
                                             row["name"], incoming, now + PENDING, sdp, row.get("link_id"),
                                             system=system.get("id", ""))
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
                if item.system:  # the server's own time, whatever the page says
                    minutes = min(minutes, self.minutes(self.standing(channel, peer)))
                item.minutes = minutes
                item.answered = True
                item.deadline = time.time() + minutes * 60
                item.expires = now + minutes * 60
                if item.incoming:
                    item.watch = asyncio.create_task(self.guard(key, item))
            else:
                self.drop(key)
        packet = dict(id=key, workspace=workspace, step=step, sdp=sdp)
        if step == "answer":
            packet["minutes"] = item.minutes
        if incoming:
            # No top-level channel: these distinct events must never be coalesced.
            await self.access.announce(self.offered(key, item, system) if step == "offer" else dict(type="terminal_pair", request=dict(
                **packet, channel=channel, member=peer, name=item.name, project=item.project)))
        else:
            try:
                await self.access.write(channel, peer, "termpair", **packet)
            except Exception:
                self.drop(key)
                raise
        return dict(name=item.name, project=item.project)

    def offered(self, key, item, system):
        return dict(type="terminal_pair", request=dict(
            id=key, workspace=item.workspace, step="offer", sdp=item.offer, channel=item.channel, member=item.peer, name=item.name,
            project=item.project,
            **(dict(standing=dict(minutes=self.minutes(system))) if system else {})))

    def waiting(self):
        """What members ask for now, for a page that was not open when it came. Checked again as at any other use."""
        found = []
        for key, item in list(self.items.items()):
            if item.incoming and not item.answered:
                try:
                    self.current(key)
                except HTTPException:
                    continue
                event = self.offered(key, item, self.standing(item.channel, item.peer) if item.system else None)
                event["request"]["seconds"] = max(1, math.ceil(item.expires - time.monotonic()))
                found.append(event)
        return found

    @staticmethod
    def minutes(system):
        return min(MAX_MINUTES, max(1, math.ceil((system["until"] - time.time()) / 60))) if system["until"] else MAX_MINUTES

    async def guard(self, key, item):
        # Check membership even between tabs, once per grant.
        try:
            while self.items.get(key) is item:
                self.current(key)
                delay = min(1, max(0, item.expires - time.monotonic()))
                try:
                    await asyncio.wait_for(item.stopped.wait(), delay)
                except asyncio.TimeoutError:
                    continue
                break
        except HTTPException:
            pass
        finally:
            if self.items.get(key) is item:
                self.drop(key)

    def bind(self, key, channel, workspace, opened):
        item = self.current(key)
        if (not item.incoming or not item.answered or opened in item.opened
                or item.link != opened.link or (channel, workspace) != (item.channel, item.workspace)):
            raise HTTPException(403, "This request cannot open a terminal.")
        if len(item.opened) >= MAX_SHELLS:
            raise HTTPException(409, "Close a shared terminal tab first.")
        item.opened.add(opened)
        return item.watch
