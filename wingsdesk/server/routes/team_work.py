"""Who is working on what, for this computer's own page. The work is in server/team_work.py."""
import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException

from wingsdesk.server import state, workspaces
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.routes import channel_work, sharing
from wingsdesk.server.routes.workspace_use import Sent, run, who

log = logging.getLogger(__name__)
routes = APIRouter(prefix="/api/team-work", dependencies=[Depends(sharing.guard)])
own = [Depends(sharing.owner_window)]   # what leaves this computer is decided in the person's own window
_team = None


def team():
    global _team
    if _team is None or _team.folder != workspaces.directory(state.config):
        from wingsdesk.server.team_work import Team

        async def announce(event):
            await _broadcast(json.dumps(event))
        _team = Team(state.config, channel_work.execute, who, announce)
    return _team


def changed(channel):
    team().came(channel)


async def startup():
    """Work that was shown with an older version is taken back."""
    async def begin():
        try:
            if (workspaces.directory(state.config) / "workspaces.sqlite3").exists():
                team().retire()
                team().start()
        except Exception:
            log.exception("Shared work is not followed")
    asyncio.create_task(begin())


@routes.get("")
async def view(channel: str):
    try:
        who(channel)
    except HTTPException:  # just left, or not open yet
        return {"me": "", "people": {}, "mine": [], "work": [], "met": [], "commits": [], "now": 0}
    return await run(team().view(channel))


@routes.post("/preview", dependencies=own)
async def preview(body: Sent):
    return await run(team().preview(body.get("channel"), body.get("workspace"), body.get("team", "")))


@routes.post("/share", dependencies=own)
async def share(body: Sent):
    await run(team().share(body.get("channel"), body.get("workspace"), body.get("task"), body.get("team", "")))
    return {"ok": True}


@routes.post("/pause", dependencies=own)
async def pause(body: Sent):
    await run(team().pause(body.get("channel"), body.get("workspace"), body.get("on") is True))
    return {"ok": True}


@routes.post("/stop", dependencies=own)
async def stop(body: Sent):
    await run(team().stop(body.get("channel"), body.get("workspace")))
    return {"ok": True}


@routes.post("/quiet", dependencies=own)
async def quiet(body: Sent):
    await run(team().quiet(body.get("channel"), body.get("workspace"), body.get("member")))
    return {"ok": True}


@routes.post("/commits", dependencies=own)
async def commits(body: Sent):
    return {"commits": await run(team().commits(body.get("channel"), body.get("workspace")))}


@routes.post("/commit", dependencies=own)
async def commit(body: Sent):
    await run(team().show_commit(body.get("channel"), body.get("workspace"), body.get("commit"), body.get("note", "")))
    return {"ok": True}


@routes.post("/try", dependencies=own)
async def attempt(body: Sent):
    return await run(team().attempt(body.get("channel"), body.get("workspace"), body.get("commit")))
