"""What the owner expects, for the owner's own window: the points under an answer, the lasting decisions, and the owner's
corrections. Agents use chat_expect instead; only the owner makes a point hold everywhere, rejects a report or deletes a point.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from wingsdesk.server.jobs import accepts_work
from wingsdesk.server import state
from wingsdesk.server.expectations import MAX_WORDS, ExpectationError
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.routes.skills import team_channel
from wingsdesk.team.service import Body

routes = APIRouter(prefix="/api/expectations", dependencies=[Depends(guard), Depends(owner_window)])


class Scope(Body):
    scope: Literal["task", "channel", "everywhere"]


class Rejection(Body):
    channel: str = Field(max_length=200)
    request: int = Field(ge=0)
    note: str = Field("", max_length=MAX_WORDS)


class Request(Body):
    request: int | None = Field(None, ge=0)


class Decided(Body):
    request: int = Field(ge=0)


def said(call, *args):
    try:
        return call(*args)
    except ExpectationError as error:
        raise HTTPException(409, str(error)) from None


@routes.get("")
async def listed(channel: str, request: int | None = None):
    """The points of one request, or the lasting decisions of a channel. A team channel has none."""
    if team_channel(channel):
        return {"points": [], "team": True}
    if request is not None:
        return {"points": state.expectations.of_request(channel, request)}
    return {"points": state.expectations.lasting(channel), **state.expectations.room(channel)}


@routes.get("/counts")
async def counts(channel: str):
    """For the line under the messages of a channel: request -> how many points are in which state."""
    return {"counts": {} if team_channel(channel) else state.expectations.counts(channel)}


@routes.get("/changes")
async def changes(channel: str, request: int):
    """What one message did to earlier points: retired, an exception, taken back, or to be decided by the person."""
    return {"points": [] if team_channel(channel) else state.expectations.changes(channel, request)}


@routes.get("/earlier")
async def earlier(channel: str):
    """The decisions of a channel that no longer count, the last one first."""
    return {"points": [] if team_channel(channel) else state.expectations.earlier(channel)}


@routes.post("/{number}/restore")
async def restore(number: int, data: Request):
    """Undo, Keep both, Bring back: it counts again, beside the newer one."""
    return said(state.expectations.restore, number, data.request)


@routes.post("/{number}/confirm")
async def confirm(number: int, data: Decided):
    return said(state.expectations.confirm, number, data.request)


@routes.put("/{number}/scope")
async def scope(number: int, data: Scope):
    return said(state.expectations.set_scope, number, data.scope)


@routes.post("/{number}/reject")
async def reject(number: int, data: Rejection):
    return said(state.expectations.reject, number, data.channel, data.request, data.note)


@routes.delete("/{number}")
async def delete(number: int):
    state.expectations.delete(number)  # deleted in another window already: the same result
    return {"ok": True}


def _room(channel):
    from wingsdesk.server.routes import shared
    room = state.sharing.rooms.get(channel) if state.sharing else None
    if shared.guest and channel in shared.guest.all:
        member = shared.guest.get(channel)
        if member.status != "live" or member.doubt is not None:  # access ended, or not confirmed: nothing to show, no error
            return None
        room = member.channel_id
    return room or ""


@routes.get("/pending")
async def pending(channel: str):
    """Owner window only. Read the local records for the current room identity."""
    room = _room(channel)
    if room is None:
        return {"requests": []}
    result = []
    for ledger in state.expectations.ledgers():
        place, identity, job = ledger._destination or (channel, "", 0)
        if place != channel or identity != (room or ""):
            continue
        if job:
            if not identity:
                thread = state.jobs.get(job)
                if not accepts_work(thread) or thread["channel"] != channel:
                    continue
            elif state.sharing and state.sharing.rooms.get(channel) == identity:
                if not accepts_work(state.sharing.work(identity).jobs.get(job)):
                    continue
        for row in ledger.pending_tasks(channel, include_reasons=True):
            if row["phase"] in ("reply", "no_work"):
                result.append(dict(row, job=job, state="open"))
                continue
            source = ledger.get(row["id"])
            if not source:
                continue
            report = ledger.report_of(source, row["request"]) or {}
            result.append(dict(row, job=job, proof=report.get("proof", ""), note=report.get("note", ""),
                               state=report.get("state", "open"), reminded=bool(source.get("reminder")),
                               alerted=bool(source.get("alert"))))
    return {"room": room, "requests": sorted(result, key=lambda r: r["updated"], reverse=True)}


class StopTracking(Body):
    channel: str = Field(max_length=200)
    room: str = Field(max_length=200)
    job: int = Field(ge=0)
    request: int = Field(ge=0)


@routes.post("/stop")
async def stop_tracking(data: StopTracking):
    if _room(data.channel) != data.room:
        raise HTTPException(409, "Channel changed. Open the request again.")
    for ledger in state.expectations.ledgers():
        if (ledger._destination or (data.channel, "", 0)) == (data.channel, data.room, data.job):
            ledger.stop_tracking(data.channel, data.request)
            return {"stopped": True}
    raise HTTPException(404, "Request unavailable.")
