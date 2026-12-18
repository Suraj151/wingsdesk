"""Channels shared by other people, for this computer's own page. The work is in sharing/guest.py."""

import json
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.requests import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.security import _overview_local
from wingsdesk.sharing.guest import Guest, SharedError, is_picture


async def _send(event):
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


guest: Guest | None = None


async def _guest():
    global guest
    if guest is None:
        guest = Guest(_data(), _send, picture=_own_picture)
    opened = guest
    await opened.open()
    return opened


async def open_shared_channels():
    await _guest()


async def close_shared_channels():
    global guest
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
    return await _answer(request, lambda g, invite, name: g.join(invite, name), "invite", "name")


@routes.get("/api/shared/{key}/messages")
async def shared_history(request: Request, key: str, before: int | None = Query(None, ge=0, le=2**53 - 1),
                         limit: int = Query(100, ge=1, le=200)):
    return await _answer(request, lambda g: g.history(key, before, limit))


@routes.post("/api/shared/{key}/messages")
async def send_shared_message(request: Request, key: str):
    return await _answer(request, lambda g, *values: g.post(key, *values), "text", "client_id", "file_ids", "reply_to")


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


@routes.post("/api/shared/{key}/leave")
async def leave_shared_channel(request: Request, key: str):
    return await _answer(request, lambda g, forget: g.leave(key, forget is True), "forget")
