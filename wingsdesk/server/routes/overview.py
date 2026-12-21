"""Agent overview and changed files, for the local desktop only."""

import asyncio
import json
import math
import threading

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.requests import Request
from fastapi.responses import JSONResponse, Response

from wingsdesk.server import state, workspaces
from wingsdesk.server.routes import job_copy, shared
from wingsdesk.server.routes.sharing import guard
from wingsdesk.server.broadcast import _broadcast, _progress
from wingsdesk.server.security import _overview_local
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.guest import SharedError

routes = APIRouter()


@routes.get("/api/changes")
async def folder_changes(request: Request, agent: str = "", path: str | None = None,
                         status: bool = False, scope: str = "all", workspace: str = "", channel: str = "", job: int = 0, offset: int = 0,
                         selected: str = "", history: bool = False):
    from wingsdesk.server import changes
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return JSONResponse({"error": "Local desktop required"}, status_code=403, headers=headers)
    try:
        if offset < 0:
            raise changes.ChangesError(400, "Invalid page")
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
        cancel = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(
            changes.collect, state.config, state.registry.get_all(), workspace or agent, path,
            status=status, scope=scope, link_token=token, offset=offset, selected=selected,
            history=history, cancel=cancel))
        try:
            while not task.done():
                done, _ = await asyncio.wait([task], timeout=.25)
                if not done and await request.is_disconnected():
                    cancel.set()
            result = await task
        finally:
            cancel.set()
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)
    return JSONResponse(result, headers=headers)


@routes.get("/api/overview")
async def agent_overview(request: Request):
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents import overview
    result = await asyncio.to_thread(overview.collect, state.config, state.registry.get_all(), state.agents.get_status())
    if request.query_params.get("quit") == "1":
        from wingsdesk.server.quit_activity import room_reasons, store_reasons
        from wingsdesk.server.mcp_bridge import mentions
        reasons = await asyncio.to_thread(store_reasons, state)
        for name in mentions.waiting_agents():
            reasons[name] = "Unread request"
        result["hosting"] = bool(state.sharing and state.sharing.one("SELECT 1 FROM members LIMIT 1"))
        result["quit_reasons"] = room_reasons(state, shared.guest, reasons)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    _progress.overview(result["agents"])
    reports = request.headers.get("X-WingsDesk-Reports")
    if reports is None:
        # Older desktop clients expect the complete list.
        jobs = await asyncio.to_thread(state.jobs.list_all, status="done")
        result["ready_jobs"] = [[j["id"], j["ready"]] for j in jobs if j.get("ready")]
    elif reports != "skip":
        try:
            after = None if reports == "baseline" else float(reports)
            if after is not None and (not math.isfinite(after) or after < 0):
                raise ValueError
        except ValueError:
            return Response(status_code=400)
        result["report_summary"] = await asyncio.to_thread(state.jobs.ready_summary, after)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@routes.post("/api/overview/preset")
async def overview_preset(request: Request):
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents.launch_settings import propose
    result = await asyncio.to_thread(propose, state.config, state.registry.get_all(), await request.json())
    return JSONResponse({"result": result}, status_code=200 if result == "saved" else 409)


async def _review_response(request, key=None, path=None, channel=None, full=False, before=""):
    from wingsdesk.server import changes, reviews
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return Response(status_code=403, headers=headers)
    try:
        if key is None:
            result = await asyncio.to_thread(reviews.card_page, state.config, channel, before)
        else:
            result = await asyncio.to_thread(reviews.get, state.config, state.registry.get_all(), key, path, full=full)
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)
    except (OSError, RuntimeError, reviews.sqlite3.Error):
        return JSONResponse({"error": "Review unavailable"}, status_code=503, headers=headers)
    return JSONResponse(result, headers=headers)


@routes.get("/api/reviews")
async def review_cards(request: Request, channel: str = "general", before: str = ""):
    return await _review_response(request, channel=channel, before=before)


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
async def tags(channel: str, q: str = "", workspace: str = "", owner: str = ""):
    """Commits, reviews and session results for the # list, or one folder of a workspace for #workspace/…"""
    from wingsdesk.server import refs
    if workspace and (reserved_channel(channel) or state.sharing and channel in state.sharing.rooms):
        return {"tags": await refs.shared_paths(channel, q[:300], workspace[:128], owner[:128])}
    if workspace:
        rows, exact = await asyncio.to_thread(refs.paths, channel, q[:300], workspace[:128])
        return {"tags": rows, "exact": exact}
    if state.sharing and channel in state.sharing.rooms:  # the host's database belongs to this thread
        return {"tags": refs.search(channel, q[:80])}
    return {"tags": await asyncio.to_thread(refs.search, channel, q[:80]) if q else []}


@routes.get("/api/workspaces", dependencies=[Depends(guard)])
async def workspace_list(channel: str):
    return {"workspaces": await workspaces.entries(channel)}


@routes.get("/api/workspaces/elsewhere", dependencies=[Depends(guard)])
async def workspace_elsewhere(channel: str):
    """Those of every other channel of this person, for "All workspaces". A channel whose host is away is left out."""
    async def of(name):
        try:
            return [dict(row, channel=name) for row in await asyncio.wait_for(workspaces.entries(name), 3)]
        except (HTTPException, SharedError, TimeoutError):
            return []
    # One look for all private channels without a workspace: opening the database for each of them held up every other request.
    rooms, used = state.sharing.rooms if state.sharing else {}, workspaces.used(state.config)
    names = [*(c for c in state.room_settings["channels"] if c in rooms or c in used or reserved_channel(c)),
             *(c["key"] for c in (shared.guest.channels() if shared.guest else []))]
    return {"workspaces": [row for rows in await asyncio.gather(*(of(n) for n in names if n != channel)) for row in rows]}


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
