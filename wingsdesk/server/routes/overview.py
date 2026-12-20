"""Agent overview and changed files, for the local desktop only."""

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.requests import Request
from fastapi.responses import JSONResponse, Response

from wingsdesk.server import state, workspaces
from wingsdesk.server.routes import job_copy
from wingsdesk.server.routes.sharing import guard
from wingsdesk.server.broadcast import _broadcast, _progress
from wingsdesk.server.security import _overview_local

routes = APIRouter()


@routes.get("/api/changes")
async def folder_changes(request: Request, agent: str = "", path: str | None = None,
                         status: bool = False, scope: str = "all", workspace: str = "", channel: str = "", job: int = 0):
    from wingsdesk.server import changes
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return JSONResponse({"error": "Local desktop required"}, status_code=403, headers=headers)
    try:
        token = None
        if job:
            if agent or workspace:
                raise changes.ChangesError(400, "Specify a job only")
            workspace, token = f"job-{job}", "copy:" + job_copy.key(job)
        elif workspace:
            if agent or not channel:
                raise changes.ChangesError(400, "Specify a workspace and its channel only")
            rows = await workspaces.entries(channel)
            token = next((row["link_id"] for row in rows if row["id"] == workspace), None)
            if not token:
                raise changes.ChangesError(404, "Unknown workspace")
        result = await asyncio.to_thread(changes.collect, state.config, state.registry.get_all(),
                                         workspace or agent, path, status=status, scope=scope, link_token=token)
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)
    return JSONResponse(result, headers=headers)


@routes.get("/api/overview")
async def agent_overview(request: Request):
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents import overview
    result = await asyncio.to_thread(overview.collect, state.config, state.registry.get_all(), state.agents.get_status())
    _progress.overview(result["agents"])
    result["ready_jobs"] = [[j["id"], j["ready"]] for j in state.jobs.list_all(status="done") if j.get("ready")]
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@routes.post("/api/overview/preset")
async def overview_preset(request: Request):
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents.launch_settings import propose
    result = await asyncio.to_thread(propose, state.config, state.registry.get_all(), await request.json())
    return JSONResponse({"result": result}, status_code=200 if result == "saved" else 409)


async def _review_response(request, key=None, path=None, channel=None, full=False):
    from wingsdesk.server import changes, reviews
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return Response(status_code=403, headers=headers)
    try:
        if key is None:
            result = {"reviews": await asyncio.to_thread(reviews.cards, state.config, channel)}
        else:
            result = await asyncio.to_thread(reviews.get, state.config, state.registry.get_all(), key, path, full=full)
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)
    except (OSError, RuntimeError, reviews.sqlite3.Error):
        return JSONResponse({"error": "Review unavailable"}, status_code=503, headers=headers)
    return JSONResponse(result, headers=headers)


@routes.get("/api/reviews")
async def review_cards(request: Request, channel: str = "general"):
    return await _review_response(request, channel=channel)


@routes.get("/api/reviews/{key}")
async def review_detail(request: Request, key: str):
    return await _review_response(request, key)


@routes.post("/api/reviews/{key}/file")
async def review_save(request: Request, key: str):
    """The owner's small edit in an explained file."""
    from wingsdesk.server import changes, explain, reviews
    if not _overview_local(request):
        return Response(status_code=403)
    try:
        body = await request.json()
        result = await asyncio.to_thread(explain.save, state.config, key, body.get("path"), body.get("version"), body.get("text"))
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)
    except (ValueError, AttributeError):
        return JSONResponse({"error": "Invalid request"}, status_code=422)
    except (OSError, RuntimeError, reviews.sqlite3.Error):
        return JSONResponse({"error": "The file could not be saved. Nothing was changed."}, status_code=503)
    if result["added"] or result["removed"]:
        # Everybody in a shared channel reads the grey line: the file's name stays here.
        shared = state.sharing and result["channel"] in state.sharing.rooms
        if not shared and result["channel"] in state.room_settings.get("channels", []):
            who = state.room_settings.get("username", "user")
            state.store.add("system", f"{who} edited {body['path']} in {result['workspace']}: {result['added']} lines added, {result['removed']} removed.",
                            msg_type="system", channel=result["channel"])
    return JSONResponse(result)


@routes.get("/api/reviews/{key}/file")
async def review_file(request: Request, key: str, path: str, full: bool = False):
    return await _review_response(request, key, path, full=full)


@routes.get("/api/tags", dependencies=[Depends(guard)])
async def tags(channel: str, q: str = "", workspace: str = ""):
    """Commits, reviews and session results for the # list, or one folder of a workspace for #workspace/…"""
    from wingsdesk.server import refs
    if workspace:
        rows, exact = await asyncio.to_thread(refs.paths, channel, q[:300], workspace[:128])
        return {"tags": rows, "exact": exact}
    if state.sharing and channel in state.sharing.rooms:  # the host's database belongs to this thread
        return {"tags": refs.search(channel, q[:80])}
    return {"tags": await asyncio.to_thread(refs.search, channel, q[:80]) if q else []}


@routes.get("/api/workspaces", dependencies=[Depends(guard)])
async def workspace_list(channel: str):
    return {"workspaces": await workspaces.entries(channel)}


async def _listed(channel):
    """Every window of this person shows the list of workspaces, also the ones that did not make the change."""
    await _broadcast(json.dumps({"type": "workspaces", "channel": channel}))


@routes.post("/api/workspaces", dependencies=[Depends(guard)])
async def workspace_add(channel: str, body: dict):
    made = await workspaces.create(channel, body.get("name"), body.get("folder"))
    await _listed(channel)
    return made


@routes.put("/api/workspaces/{key}/link", dependencies=[Depends(guard)])
async def workspace_link(channel: str, key: str, body: dict):
    row = await workspaces.relink(channel, key, body.get("folder"))
    await _listed(channel)
    return row


@routes.post("/api/workspaces/{key}/track", dependencies=[Depends(guard)])
async def workspace_track(channel: str, key: str):
    from wingsdesk.server.changes import ChangesError
    for row in await workspaces.entries(channel):
        if row["id"] == key:
            try:
                await asyncio.to_thread(workspaces.track, state.config, row["link_id"])
            except ChangesError as exc:
                raise HTTPException(exc.status, str(exc)) from None
            return {"git": True}
    raise HTTPException(404, "Unknown workspace")


@routes.delete("/api/workspaces/{key}/link", dependencies=[Depends(guard)])
async def workspace_unlink(channel: str, key: str):
    for row in await workspaces.entries(channel):
        if row["id"] == key:
            workspaces.link(workspaces.directory(state.config), row["link_id"], None)
            await _listed(channel)
            return {"linked": False}
    raise HTTPException(404, "Unknown workspace")


@routes.delete("/api/workspaces/{key}", dependencies=[Depends(guard)])
async def workspace_remove(channel: str, key: str):
    await workspaces.edit(channel, key)
    await _listed(channel)
    return {"ok": True}


@routes.patch("/api/workspaces/{key}", dependencies=[Depends(guard)])
async def workspace_rename(channel: str, key: str, request: Request):
    body = await request.json()
    new = body.get("name") if isinstance(body, dict) else None
    if not isinstance(new, str):
        raise HTTPException(422, "Write a name.")
    await workspaces.edit(channel, key, new)
    await _listed(channel)
    return {"ok": True}


@routes.get("/api/reviews/{key}/export", dependencies=[Depends(guard)])
async def export_review(key: str, path: list[str] = Query(default=[])):
    from wingsdesk.server import review_share, changes
    try:
        raw = await asyncio.to_thread(review_share.export, state.config, state.registry.get_all(), key, path)
    except changes.ChangesError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store"})
