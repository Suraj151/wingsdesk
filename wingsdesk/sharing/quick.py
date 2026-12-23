"""Quick messages between the apps of a channel's members: what must arrive at once and is worthless later.

For editing a file together. Unlike letters they are never stored: the host keeps them in memory for a moment. Who was
away has missed some, and both sides notice that and ask again. Sender and addressee are the verified member IDs.
"""
import asyncio
from collections import deque
import json
import secrets
import time

from fastapi import HTTPException

SIZE, BYTES, COUNT, AGE = 3_000_000, 8_000_000, 1000, 60  # one message; waiting for one member: bytes, messages, seconds
ANSWER = 32_000       # one answer to a member's poll: on a slow line (1 KB/s) an ended access arrives within half a minute
TOTAL = 64_000_000    # waiting for all members together: hundreds of slow members must not grow the owner's memory


def _events(body):
    """The document whose live events this is, or None (a reply or anything else, which is never dropped first)."""
    return body.get("doc") if body.get("live") == "events" and isinstance(body.get("doc"), str) else None


def _closes(body):
    return _events(body) is not None and any(isinstance(e, dict) and e.get("t") == "closed" for e in body.get("events") or ())


class Box:
    def __init__(self):
        self.rows, self.bytes, self.number, self.news, self.asked = deque(), 0, 0, asyncio.Event(), time.monotonic()

    def drop(self):
        size = self.rows.popleft()[4]
        self.bytes -= size
        return size

    def drop_events(self):
        """The oldest live events go first: the member sees the gap and asks for the text again. Answers stay."""
        for index, row in enumerate(self.rows):
            if _events(row[2]) is not None:
                del self.rows[index]
                self.bytes -= row[4]
                return row[4]
        return self.drop()

    def supersede(self, doc):
        """A window of `doc` was closed (its access ended): what still waits about that file is worthless to this member,
        and the close must not wait behind it."""
        kept = deque(r for r in self.rows if _events(r[2]) != doc)
        gone = self.bytes - sum(r[4] for r in kept)
        self.rows, self.bytes = kept, self.bytes - gone
        return gone


class Quick:
    def __init__(self, members, deliver):
        """`members(room)`: the IDs that belong to it; `deliver(room, sender, body)`: for this app itself."""
        self.members, self.deliver = members, deliver
        self.boxes, self.open, self.total = {}, True, 0
        self.start = secrets.token_hex(4)  # after a start of the host the numbers begin again

    def send(self, room, sender, data):
        to, body = data.get("to"), data.get("body")
        if not isinstance(to, str) or to == sender or to not in self.members(room):
            raise HTTPException(404, "Unknown member")
        if not isinstance(body, dict):
            raise HTTPException(422, "Invalid message")
        size = len(json.dumps(body, ensure_ascii=False))
        if size > SIZE:
            raise HTTPException(413, "Too much at once")
        if to == "owner":
            self.deliver(room, sender, body)
            return {"ok": True}
        box = self.boxes.get((room, to))
        if not box or time.monotonic() - box.asked > AGE:
            raise HTTPException(503, "This member is not here now")
        if _closes(body):
            self.total -= box.supersede(body["doc"])
        box.number += 1
        box.rows.append((box.number, sender, body, time.monotonic(), size))
        box.bytes += size
        self.total += size
        while len(box.rows) > COUNT or box.bytes > BYTES and len(box.rows) > 1:
            self.total -= box.drop_events()
        while self.total > TOTAL:  # the member with the most waiting loses its oldest live events first
            fullest = max(self.boxes.values(), key=lambda b: b.bytes)
            if len(fullest.rows) <= 1:
                break
            self.total -= fullest.drop_events()
        box.news.set()
        return {"ok": True}

    async def take(self, room, member, after, wait, still):
        """What came since `after` ("start:number"). Waits for news up to `wait` seconds. `still()`: checks the membership again."""
        box = self.boxes.setdefault((room, member), Box())
        box.asked = time.monotonic()
        start, _, number = after.partition(":")
        number = int(number) if start == self.start and number.isdecimal() and len(number) < 16 else 0
        while box.rows and (box.rows[0][0] <= number or time.monotonic() - box.rows[0][3] > AGE):
            self.total -= box.drop()
        if not box.rows and wait and self.open:
            box.news.clear()
            try:
                await asyncio.wait_for(box.news.wait(), wait)
            except asyncio.TimeoutError:
                pass
            box.asked = time.monotonic()
        still()
        rows, size = [], 0
        for row in box.rows:
            size += row[4]
            if rows and size > ANSWER:
                break
            rows.append(row)
        return {"next": f"{self.start}:{rows[-1][0] if rows else max(number, 0)}", "rows": [{"from": r[1], "body": r[2]} for r in rows]}

    def forget(self, room, member=None):
        for key in [k for k in self.boxes if k[0] == room and member in (None, k[1])]:
            box = self.boxes.pop(key)
            self.total -= box.bytes
            box.news.set()

    def close(self):
        self.open = False
        for box in self.boxes.values():
            box.news.set()
