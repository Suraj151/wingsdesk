"""What the owner expects, for the owner's own window: the points under an answer, the lasting decisions, and the owner's
corrections. Agents use chat_expect instead; only the owner makes a point hold everywhere, rejects a report or deletes a point.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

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
    return {"points": state.expectations.lasting(channel) if request is None else state.expectations.of_request(channel, request)}


@routes.get("/counts")
async def counts(channel: str):
    """For the line under the messages of a channel: request -> how many points are in which state."""
    return {"counts": {} if team_channel(channel) else state.expectations.counts(channel)}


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
