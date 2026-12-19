"""Agent overview and changed files, for the local desktop only."""

import asyncio

from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse, Response

from wingsdesk.server import state
from wingsdesk.server.broadcast import _progress
from wingsdesk.server.security import _overview_local

routes = APIRouter()


@routes.get("/api/changes")
async def folder_changes(request: Request, agent: str, path: str | None = None, status: bool = False, scope: str = "all"):
    from wingsdesk.server import changes
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return JSONResponse({"error": "Local desktop required"}, status_code=403, headers=headers)
    try:
        result = await asyncio.to_thread(changes.collect, state.config, state.registry.get_all(), agent, path, status=status, scope=scope)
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


@routes.get("/api/reviews/{key}/file")
async def review_file(request: Request, key: str, path: str, full: bool = False):
    return await _review_response(request, key, path, full=full)
