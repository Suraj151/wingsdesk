"""Editing a file together, for this computer's own page and for the messages of the other members' apps."""
import asyncio
import json
import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException

from wingsdesk.server import file_answers, state
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.routes import channel_work, shared, sharing, workspace_use
from wingsdesk.server.routes.workspace_use import Sent, run
from wingsdesk.server.store import reserved_channel
from wingsdesk.server.workspace_live import Live, mark
from wingsdesk.sharing.guest import Offline, Refused, SharedError

log = logging.getLogger(__name__)
routes = APIRouter(prefix="/api/workspace-use/live", dependencies=[Depends(sharing.guard)])
_live = None
_tasks = set()
_told = {}  # (room, file) -> (when, the people the channel was told about)
AGAIN = 600  # the same people in the same file are news again after so many seconds
_talks = {}  # (channel, workspace, file) -> what was said since the last note
PAUSE, APART = 20, 300  # one note when the talk pauses for so long, and the next one not sooner than that


async def send(channel, member, body):
    if not reserved_channel(channel):
        host = state.sharing
        if not host or channel not in host.rooms:
            raise HTTPException(404, "Unknown team channel")
        return host.quick.send(host.rooms[channel], "owner", {"to": member, "body": body})
    try:
        at = shared.guest.current(channel)
        if not at.quick:
            raise HTTPException(409, "The host’s WingsDesk is older and can’t edit files together yet.")
        return await at.link.call("POST", "/quick", {"to": member, "body": body})
    except Refused as error:
        raise HTTPException(error.status, "The host did not pass this on.") from None
    except (SharedError, Offline, AttributeError):
        raise HTTPException(503, "The channel host is unavailable.") from None


def live():
    global _live
    access = workspace_use.access()
    if _live is None or _live.gate is not access.gate:
        async def announce(event):
            await _broadcast(json.dumps(event))
        _live = Live(access.gate, workspace_use.whose, access.linked, send, announce, edited, talked, access.allowed, access.lost, access.ended)
    return _live


def edited(file, windows):
    """Tells the channel who works on a file, once for a while of typing."""
    for channel, room, workspace in {(w.channel, w.room, w.workspace) for w in windows if not w.room.startswith("local:")}:
        people = {w.member for w in windows if w.room == room}
        at, told = _told.get((room, file.id), (0, set()))
        now = time.monotonic()
        if people <= told and now - at < AGAIN:
            continue
        for key in [k for k, (t, _) in _told.items() if now - t > AGAIN]:
            del _told[key]
        _told[room, file.id] = now, people | (told if now - at < AGAIN else set())
        later(tell(channel, workspace, mark(file.link, file.path), sorted(_told[room, file.id][1])))


def talked(channel, room, workspace, file, member, do):
    """Collects what is said about a file, for one note in the channel instead of many."""
    if room.startswith("local:"):
        return
    key, now = (channel, workspace, file), time.monotonic()
    talk = _talks.get(key)
    if not talk:
        talk = _talks[key] = dict(people=[], said=0, done=0, told=-APART, waiting=False)
    talk["last"] = now
    if member not in talk["people"]:
        talk["people"].append(member)
    talk["said"] += do in ("add", "reply")
    talk["done"] += {"done": 1, "open": -1}.get(do, 0)
    if not talk["waiting"]:
        talk["waiting"] = True
        later(note(key, talk))


async def note(key, talk):
    while (left := max(talk["last"] + PAUSE, talk["told"] + APART) - time.monotonic()) > 0:
        await asyncio.sleep(left)
    people, said, done = talk["people"], talk["said"], max(talk["done"], 0)
    talk.update(people=[], said=0, done=0, told=time.monotonic(), waiting=False)
    if said or done:
        await tell(*key, people, said=said, done=done)
    for old in [k for k, t in _talks.items() if not t["waiting"] and time.monotonic() - t["told"] > APART]:
        del _talks[old]


async def tell(channel, workspace, file, people, **talk):
    try:
        await channel_work.execute(channel, "POST", "edited", {"workspace": workspace, "file": file, "people": people, **talk})
    except Exception as error:  # an older host, or away: the file itself shows who was there
        log.debug("The channel was not told about an edit: %s", type(error).__name__)


def later(work):
    task = asyncio.create_task(work)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def came(channel, sender, body):
    """A quick message for this app. One after the other would let a slow one hold up the rest; the order is kept per file."""
    async def handle():
        try:
            await live().came(channel, sender, body)
        except Exception as error:
            log.debug("A quick message was not handled: %s", type(error).__name__)
    later(handle())


@routes.post("/answers")
async def answers(body: Sent):
    """What agents answered in this channel about one file. Only from messages this person can read there anyway."""
    channel, about, since = body.get("channel"), body.get("mark"), body.get("since", 0)
    if not isinstance(channel, str) or not isinstance(about, str) or not re.fullmatch("[0-9a-f]{24}", about) or type(since) not in (int, float):
        raise HTTPException(422, "Invalid request")
    return await file_answers.of(channel, workspace_use.whose(channel)[2], about, since)


@routes.post("/{op}")
async def ask(op: str, body: Sent):
    # Only our local authenticated page may write Git. Never add this to peer OPS.
    if op == "git":
        from wingsdesk.server.workspace_git import apply
        channel = body.get("channel")
        if body.get("owner") not in ("me", workspace_use.whose(channel)[1]):
            raise HTTPException(403, "Git actions are only available in your own workspace.")
        link = await workspace_use.access().linked(channel, body.get("workspace"))
        return await run(asyncio.to_thread(apply, live().gate, link, body))
    return await run(live().page(body.get("channel"), op, {k: v for k, v in body.items() if k != "channel"}))


async def end():
    if _live:
        await _live.end()
