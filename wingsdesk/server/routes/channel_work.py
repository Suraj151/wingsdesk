"""One desktop facade for locally hosted and joined channel work."""

import re
from fastapi import APIRouter, Depends, HTTPException, Request
from wingsdesk.server import state
from wingsdesk.server.routes import sharing, shared
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.work import Actor, JoinedChannel
from wingsdesk.sharing.guest import Offline, Refused, SharedError

routes = APIRouter(prefix="/api/channel-work", dependencies=[Depends(sharing.guard)])


async def execute(channel, method="GET", path="", data=None, inst=None, expected=None):
    if inst and inst.get("private_tools"):
        raise HTTPException(403, "This agent is private while added Tools are active.")
    data = {} if data is None else data
    try:
        if reserved_channel(channel):
            guest = await shared._guest()
            member = guest.current(channel)
            # A host that is known to be away is not searched for again by a read: the search takes seconds, and pages that
            # read many channels (Rules, all jobs) would wait for it. The channel's own connection notices when it is back.
            if method == "GET" and member.status == "offline":
                raise SharedError(503, guest.UNREACHABLE)
            if expected and member.channel_id != expected:
                raise HTTPException(403,"Channel identity changed")
            offer = ""
            if inst:
                registration = f"{inst['identity_id']}:{inst['epoch']}"
                row = next(
                    (
                        r
                        for r in guest.local.rows(channel)
                        if r["registration"] == registration and r["offer"]
                    ),
                    None,
                )
                if not row or registration not in guest.local.running() or member.status != "live":
                    raise HTTPException(403, "Agent unavailable")
                offer = row["offer"]
            actor = Actor(member.member_id, member.name, offer)
            work = JoinedChannel(member)
        else:
            host = sharing.current()
            room = host.rooms.get(channel)
            if expected and room != expected:
                raise HTTPException(403,"Channel identity changed")
            work = host.work(room)
            if inst and not host.selection.includes(room, inst["name"]):
                raise HTTPException(403, "Agent not added to this channel")
            actor = Actor("owner", host.owner, inst["name"] if inst else "")
        return await work.run(channel, actor, method, path, data)
    except SharedError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except Refused as exc:
        if exc.status == 412:
            raise HTTPException(412, "Someone changed this while you were editing. Copy your text and reopen the editor.") from None
        if exc.status == 507:
            raise HTTPException(507, "Could not save. Ask the host to check storage and reload the board.") from None
        if exc.status == 429:
            raise HTTPException(429, "Too many requests at once. Wait a minute, then try again.",
                                {"Retry-After": str(exc.retry_after)} if exc.retry_after else None) from None
        raise HTTPException(exc.status, "The host did not allow this action.") from None
    except Offline:
        raise HTTPException(503, "The channel host is unavailable.") from None


@routes.get("/{channel}")
async def snapshot(channel: str):
    return await execute(channel)


@routes.api_route("/{channel}/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
async def handle(request: Request, channel: str, path: str):
    if not re.fullmatch(
        r"(?:rules|jobs(?:/reorder|/[0-9]{1,16}(?:/messages(?:/[0-9]{1,16}(?:/(?:resolve|react))?)?)?)?)", path
    ):
        raise HTTPException(404, "Unknown channel operation")
    if request.method in ("POST", "PATCH"):
        try:
            data = await request.json()
        except (ValueError, RecursionError):
            raise HTTPException(400, "Invalid request") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "Invalid request")
    else:
        data = dict(
            permanent=request.query_params.get("permanent") == "true",
            status=request.query_params.get("status"),
        )
    if (
        path == "rules"
        and request.method == "POST"
        and data.get("action") != "propose"
        and not reserved_channel(channel)
    ):
        sharing.owner_window(request)
    return await execute(channel, request.method, path, data)
