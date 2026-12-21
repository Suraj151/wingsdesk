"""Export and import of the room's history."""

import json

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import JSONResponse, Response

from wingsdesk.server import state
from wingsdesk.server.broadcast import broadcast_settings
from wingsdesk.server.settings import _save_settings

routes = APIRouter()


@routes.get("/api/export")
async def export_history():
    """Download a zip archive of project history."""
    from wingsdesk.server import archive as _archive
    import time as _time
    try:
        zip_bytes = _archive.build_export(
            state.store, state.jobs, state.rules, state.summaries,
            app_version=state.config.get("server", {}).get("version", ""),
        )
    except Exception as exc:
        return JSONResponse({"error": f"export failed: {exc}"}, status_code=500)
    filename = f"wingsdesk-export-{_time.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@routes.post("/api/import")
async def import_history(file: UploadFile = File(...)):
    """Upload a zip archive and merge it into current stores."""
    from wingsdesk.server import archive as _archive
    if not file.filename or not file.filename.lower().endswith(".zip"):
        return JSONResponse({"error": "unsupported file type: expected .zip"}, status_code=400)
    content = await file.read()
    if len(content) > _archive.MAX_IMPORT_SIZE:
        return JSONResponse(
            {"error": f"file too large (max {_archive.MAX_IMPORT_SIZE // 1024 // 1024}MB)"},
            status_code=400,
        )
    channel_list = list(state.room_settings.get("channels", ["general"]))
    report = _archive.import_archive(
        content, state.store, state.jobs, state.rules, state.summaries, channel_list,
    )
    if not report.get("ok"):
        error = report.get("error", "import failed")
        status = 409 if "already running" in error else 400
        return JSONResponse({"error": error}, status_code=status)
    # Update channel list if new channels were created
    if report["channels"]["created"]:
        state.room_settings["channels"] = channel_list
        _save_settings()
        await broadcast_settings()
    # Tell all connected clients to reload (picks up imported messages)
    data = json.dumps({"type": "reload"})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)
    return JSONResponse(report)
