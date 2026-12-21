"""The picture of this computer's own user: <data_dir>/profile/avatar.png. Shared channels read the same file."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from wingsdesk.server import state
from wingsdesk.server.security import _overview_local
from wingsdesk.server.work_store import replacing
from wingsdesk.sharing.avatars import clean_png, picture

MOST = 64 * 1024


def guard(request: Request, response: Response):
    if not _overview_local(request):
        raise HTTPException(403, "Local desktop required")
    response.headers["Cache-Control"] = "no-store"


routes = APIRouter(prefix="/api/profile/avatar", dependencies=[Depends(guard)])


def _file():
    return Path(state.config.get("server", {}).get("data_dir", "./data")) / "profile" / "avatar.png"


@routes.get("")
async def show():
    try:
        return picture(_file().read_bytes())
    except OSError:
        return Response(status_code=204)  # no picture is the normal case, not an error


@routes.put("")
async def save(request: Request):
    if request.headers.get("content-type") != "image/png":
        raise HTTPException(415, "Send a PNG picture")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MOST:
            raise HTTPException(413, "The picture is too big")
    image = clean_png(bytes(data))
    target = _file()
    target.parent.mkdir(parents=True, exist_ok=True)
    with replacing(target, "wb") as stream:
        stream.write(image)
    return {"ok": True}


@routes.delete("")
async def remove():
    _file().unlink(missing_ok=True)
    return {"ok": True}
