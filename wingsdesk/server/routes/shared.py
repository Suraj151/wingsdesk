"""Channels shared by other people, for this computer's own page. The work is in sharing/guest.py."""

import json
import logging
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, Query
from fastapi.requests import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from wingsdesk.sharing import safe_db
from wingsdesk.sharing.member_agents import MemberAgents
from wingsdesk.sharing.guest import Offline, Refused
from wingsdesk.server.routes.sharing import owner_window
from wingsdesk.server import channel_agents, state
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.security import _overview_local
from wingsdesk.sharing.guest import Guest, SharedError, is_picture


async def _send(event):
    if event.get("type") == "letters":  # for this app, not for its pages
        from wingsdesk.server.routes import workspace_use
        return workspace_use.letters(event["channel"])
    if event.get("type") == "quick":
        from wingsdesk.server.routes import workspace_live
        return workspace_live.came(event["channel"], event["sender"], event["body"])
    if event.get("type") == "channel_deleted":  # for this app: the host deleted a joined channel
        from wingsdesk.server import workspace_teams
        return workspace_teams.channel_gone(event["channel"])
    if event.get("type") == "connected":  # for this app: the host of a joined channel answers again
        from wingsdesk.server import workspace_teams
        from wingsdesk.server.routes import workspace_use
        workspace_use.letters(event["channel"])  # a letter that could not be fetched while the host was away
        return workspace_teams.connected(event["channel"])
    if event.get("type") == "team_work":
        from wingsdesk.server.routes import team_work
        return team_work.changed(event["channel"])
    if event.get("type") == "shared_channels":  # also after each change of who is in them
        channel_agents.settle()
        from wingsdesk.server.routes import workspace_use
        workspace_use.listed([c["key"] for c in event["channels"]])
    await _broadcast(json.dumps(event))


def _data():
    return Path(state.config.get("server", {}).get("data_dir", "./data"))


def _own_picture():
    """The picture chosen in Settings, or None."""
    try:
        with (_data() / "profile" / "avatar.png").open("rb") as stream:
            picture = stream.read(1024 * 1024)
    except OSError:
        return None
    return picture if is_picture(picture) else None


def _asked(member, name, number):
    """This computer's own person asked their agent in a joined channel: it may answer there also after its next prompt."""
    from wingsdesk.server import mcp_bridge
    if inst := state.registry.get_instance(name) if state.registry else None:
        mcp_bridge.handed(inst, member.key, 0, member.channel_id, [number])


guest: Guest | None = None


async def _guest():
    global guest
    if guest is None:
        new = Guest(_data(), _send, picture=_own_picture)
        new.local = MemberAgents(new,lambda: state.registry.get_all() if state.registry else {},
                                 lambda *a,**kw: state.agents.trigger(*a,**kw))
        from wingsdesk.server.routes import workspace_use
        new.local.served = workspace_use.served
        new.local.system = lambda key, writer: workspace_use.access().system_now(key, writer)
        new.local.order = lambda key, writer, number, name, grant: workspace_use.access().system_order(key, writer, number, name, grant)
        new.local.ordered = workspace_use.ordered
        new.local.asked = _asked
        guest = new
    opened = guest
    await opened.open()
    return opened


live = None

async def open_shared_channels():
    global live
    from wingsdesk.sharing.live import Live
    from wingsdesk.server.broadcast import _progress
    if live is None:
        try:
            live=Live(await _guest(),lambda:state.sharing,_progress)
        except (OSError, SharedError, sqlite3.Error):  # read-only or locked: everything else still works
            logging.getLogger(__name__).exception("Channels of other people are offline")
            safe_db.tell("channels other people share with you")


async def close_shared_channels():
    global guest,live
    if live:
        await live.close()
        live=None
    closing, guest = guest, None
    if closing:
        await closing.close()


routes = APIRouter(on_startup=[open_shared_channels], on_shutdown=[close_shared_channels])


async def _answer(request, work, *fields):
    """`work` gets the guest side and the named body fields. Errors are plain sentences."""
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return JSONResponse({"error": "Local desktop required"}, status_code=403, headers=headers)
    try:
        body = {}
        if fields:
            raw = await request.body()
            try:
                body = json.loads(raw) if raw else {}
            except (ValueError, RecursionError):
                body = None
            if not isinstance(body, dict):
                raise SharedError(400, "Invalid request")
        result = await work(await _guest(), *(body.get(f) for f in fields))
        return result if isinstance(result, Response) else JSONResponse(result, headers=headers)
    except (Offline,Refused):
        return JSONResponse({"error":"Channel unavailable. Refresh and try again."},status_code=409,headers=headers)
    except ClientDisconnect:
        return JSONResponse({"error": "Stopped"}, status_code=400, headers=headers)
    except SharedError as error:
        return JSONResponse({"error": str(error), **error.more}, status_code=error.status, headers=headers)


@routes.get("/api/shared")
async def shared_channels(request: Request):
    async def work(g):
        g.nudge()
        return {"channels": g.channels()}
    return await _answer(request, work)


@routes.post("/api/shared/preview")
async def preview_shared_channel(request: Request):
    return await _answer(request, lambda g, invite: g.preview(invite), "invite")


@routes.post("/api/shared/name")
async def check_shared_username(request: Request):
    return await _answer(request, lambda g, invite, name: g.name(invite, name), "invite", "name")


@routes.post("/api/shared/join")
async def join_shared_channel(request: Request):
    async def join(g,invite,name,agents):
        if agents:
            owner_window(request)
        return await g.join(invite,name,agents)
    return await _answer(request,join,"invite","name","agents")


@routes.get("/api/shared/agents")
async def available_agents(request: Request):
    owner_window(request)
    async def choices(g):
        return {"agents":list(g.local.running().values())}
    return await _answer(request,choices)


@routes.post("/api/shared/{key}/agents/add")
@routes.post("/api/shared/{key}/agents/drop")
@routes.post("/api/shared/{key}/agents/decide")
@routes.post("/api/shared/{key}/agents/remove")
async def manage_agents(request: Request,key: str):
    owner_window(request)
    action = request.url.path.split("/")[-1]
    async def change(g,*args):
        return await g.local.change(g.current(key),action,*args)
    return await _answer(request,change,"agent","id","allow","member_id","agent_id")


@routes.post("/api/shared/{key}/find")
async def shared_find(request: Request, key: str):
    async def query(guest):
        member = guest.current(key)
        try:
            body = await request.json()
            if not isinstance(body, dict) or len(json.dumps(body, allow_nan=False)) > 65536:
                raise ValueError
        except (ValueError, RecursionError):
            raise SharedError(400, "Invalid search request.") from None
        try:
            result = await member.link.call("POST", "/find", body, total=30)
        except Refused as exc:
            if exc.status in (400, 403, 404, 409, 429, 503):
                raise SharedError(exc.status, {400: "Check your search pattern or filters.",
                    403: "Channel access ended.", 404: "Host search unavailable.",
                    409: "Channel changed. Retry search."}.get(exc.status, "Search busy.")) from None
            raise
        if guest.current(key) is not member:
            raise SharedError(403, "Channel access ended.")
        if body == {"probe": True}:
            return {"available": result.get("available") is True, "regex": result.get("regex") is True}
        items = result.get("items")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise SharedError(502, "Invalid search response.")
        for item in items:
            item.update(channel=key, job_id=None)
        return result
    return await _answer(request, query)


@routes.get("/api/shared/{key}/messages")
async def shared_history(request: Request, key: str, before: int | None = Query(None, ge=0, le=2**53 - 1),
                         limit: int = Query(100, ge=1, le=200), after: int | None = Query(None, ge=0, le=2**53 - 1),
                         around: int | None = Query(None, ge=1, le=2**53 - 1)):
    if around is not None:
        return await _answer(request, lambda g: g.get(key).around(around, limit))
    if after is not None:
        return await _answer(request, lambda g: g.get(key).following(after, limit))
    return await _answer(request, lambda g: g.history(key, before, limit))


@routes.post("/api/shared/{key}/messages")
async def send_shared_message(request: Request, key: str):
    return await _answer(request, lambda g, *values: g.post(key, *values[:4], tags=values[4]),
                         "text", "client_id", "file_ids", "reply_to", "refs")


@routes.post("/api/shared/{key}/messages/{number}/remove")
async def remove_shared_message(request: Request, key: str, number: int):
    return await _answer(request, lambda g: g.remove_message(key, number))


@routes.post("/api/shared/{key}/messages/{number}/decide", dependencies=[Depends(owner_window)])
async def decide_shared_question(request: Request, key: str, number: int):
    """Only the person's own window: an agent here never answers as a co-owner of the host's computer."""
    return await _answer(request, lambda g, choice, other: g.decide(key, number, choice, other), "choice", "other")


@routes.post("/api/shared/{key}/own", dependencies=[Depends(owner_window)])
async def own_shared_channel(request: Request, key: str):
    """Only the person's own window, as with the answers."""
    return await _answer(request, lambda g, action, data: g.own(key, action, data), "action", "data")


@routes.post("/api/shared/{key}/react")
async def react_shared_message(request: Request, key: str):
    return await _answer(request, lambda g, number, emoji: g.react(key, number, emoji), "id", "emoji")


@routes.post("/api/shared/{key}/upload")
async def upload_shared_file(request: Request, key: str):
    # The form is not opened here: the server's form reader would put larger files in a temporary file.
    return await _answer(request, lambda g: g.upload(key, request.headers.get("content-type"),
                                                     request.headers.get("content-length"), request.stream()))


class _FileResponse(StreamingResponse):
    def __init__(self, download):
        super().__init__(download.chunks(), headers=download.headers)
        self.download = download

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.download.close()


@routes.get("/api/shared/{key}/files/{file_id}")
async def open_shared_file(request: Request, key: str, file_id: str):
    async def work(g):
        return _FileResponse(await g.download(key, file_id))
    return await _answer(request, work)


@routes.get("/api/shared/{key}/avatars/{member_id}")
async def shared_member_picture(request: Request, key: str, member_id: str):
    async def work(g):
        return Response(await g.member_picture(key, member_id), media_type="image/png",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    return await _answer(request, work)


@routes.post("/api/shared/{key}/agents/{agent_id}/request")
async def ask_for_shared_agent(request: Request, key: str, agent_id: str):
    return await _answer(request, lambda g: g.ask_for_agent(key, agent_id))


@routes.post("/api/shared/{key}/reconnect")
async def reconnect_shared_channel(request: Request, key: str):
    owner_window(request)
    return await _answer(request, lambda g, invite: g.reconnect(key, invite), "invite")


@routes.post("/api/shared/{key}/leave")
async def leave_shared_channel(request: Request, key: str):
    return await _answer(request, lambda g, forget: g.leave(key, forget is True), "forget")
