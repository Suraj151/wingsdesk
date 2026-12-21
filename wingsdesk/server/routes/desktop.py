"""Desktop helpers: platform, open a file, voice, About and updates."""

import asyncio
from pathlib import Path

from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse

routes = APIRouter()


@routes.get("/api/platform")
async def get_platform():
    """Return the server's platform so the web UI can match path formats."""
    import sys
    return JSONResponse({"platform": sys.platform})


@routes.post("/api/open-path")
async def open_path(body: dict):
    """Open a file or directory in the native file manager.

    Cross-platform: Explorer on Windows, Finder on macOS, xdg-open on Linux.

    Security note: This endpoint is intended for local-only use (127.0.0.1).
    Do not expose this server on a public network without additional access controls.
    """
    import subprocess
    import sys

    path = body.get("path", "")
    if not path:
        return JSONResponse({"error": "no path"}, status_code=400)

    p = Path(path)
    try:
        # A name may hold spaces and dots, so a link takes what follows along: "/home/me/a.txt and so on."
        while not p.exists() and (path := path[:-1] if path.endswith(".") else path.rpartition(" ")[0]):
            p = Path(path)
        if sys.platform == "win32":
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)])
            elif p.is_dir():
                subprocess.Popen(["explorer", str(p)])
            else:
                return JSONResponse({"error": "path not found"}, status_code=404)
        elif sys.platform == "darwin":
            if p.is_file():
                subprocess.Popen(["open", "-R", str(p)])
            elif p.is_dir():
                subprocess.Popen(["open", str(p)])
            else:
                return JSONResponse({"error": "path not found"}, status_code=404)
        else:
            # Linux — xdg-open opens the containing folder for files
            if p.is_file():
                subprocess.Popen(["xdg-open", str(p.parent)])
            elif p.is_dir():
                subprocess.Popen(["xdg-open", str(p)])
            else:
                return JSONResponse({"error": "path not found"}, status_code=404)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

    return JSONResponse({"ok": True})


# Keep local About details independent of network availability.
@routes.post("/api/voice")
async def voice_input(request: Request):
    from wingsdesk.server.voice_engine import recognize
    return await recognize(request)


@routes.get("/api/app-info")
async def app_info():
    from wingsdesk.desktop import updates as desktop_updates
    return JSONResponse(await asyncio.to_thread(desktop_updates.info))


@routes.get("/api/version_check")
async def version_check(refresh: bool = False):
    from wingsdesk.desktop import updates as desktop_updates
    return JSONResponse(await asyncio.to_thread(desktop_updates.check, refresh))
