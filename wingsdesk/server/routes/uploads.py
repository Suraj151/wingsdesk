"""Attachments: upload and download."""

import hashlib
import os
import re as _re
from typing import Annotated
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from wingsdesk.server import once, state

routes = APIRouter()


IMAGE_UPLOAD_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg'}
ALLOWED_UPLOAD_EXTS = IMAGE_UPLOAD_EXTS  # backwards-compatible image policy
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB default


@routes.post("/api/upload")
async def upload_image(file: UploadFile = File(...), display_name: str | None = Form(None),
                       client_id: Annotated[str | None, Form(min_length=1, max_length=once.LONGEST)] = None):
    upload_dir = Path(state.config.get("images", {}).get("upload_dir", "./uploads"))
    upload_dir.mkdir(parents=True, exist_ok=True)

    # Uploaded names are display labels only; never use them as disk paths.
    name = (display_name or file.filename or "file").replace("\\", "/").rsplit("/", 1)[-1]
    ext = Path(name).suffix.lower()
    file_cfg = state.config.get("attachments", {})
    allowed_files = {str(value).lower() for value in file_cfg.get("allowed_extensions", ["*"])}
    is_image = ext in IMAGE_UPLOAD_EXTS
    if not is_image and "*" not in allowed_files and ext not in allowed_files:
        return JSONResponse({"error": f"unsupported file type: {ext or '(no extension)'}"}, status_code=400)

    policy = state.config.get("images", {}) if is_image else file_cfg
    max_mb = policy.get("max_size_mb", 10 if is_image else 25)
    max_bytes = int(max_mb * 1024 * 1024)
    # Keep storage URLs simple even for names with unusual suffixes (e.g. .c++).
    storage_ext = ext if not ext or _re.fullmatch(r"\.[a-z0-9_-]{1,32}", ext) else ".bin"
    filename = f"{uuid.uuid4().hex}{storage_ext}"
    filepath = upload_dir / filename
    size, words = 0, hashlib.sha256()
    destination = filepath.open("xb")  # Only clean up a file we created.
    try:
        with destination:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError(f"file too large (max {max_mb} MB)")
                destination.write(chunk)
                words.update(chunk)
    except ValueError as exc:
        filepath.unlink(missing_ok=True)
        return JSONResponse({"error": str(exc)}, status_code=413)
    except BaseException:
        filepath.unlink(missing_ok=True)
        raise

    if client_id:  # the same file sent again has the same address: it replaces itself
        filename = once.digest("file", client_id, name, words.hexdigest())[:32] + storage_ext
        os.replace(filepath, upload_dir / filename)

    import mimetypes

    return JSONResponse({
        "name": name,
        "url": f"/uploads/{filename}",
        "size": size,
        "media_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
        "kind": "image" if is_image else "file",
    })


@routes.get("/uploads/{filename}")
async def serve_upload(filename: str):
    upload_dir = Path(state.config.get("images", {}).get("upload_dir", "./uploads"))
    filepath = (upload_dir / filename).resolve()
    if not filepath.is_relative_to(upload_dir.resolve()):
        return JSONResponse({"error": "invalid path"}, status_code=400)
    if filepath.is_file():
        if filepath.suffix.lower() in IMAGE_UPLOAD_EXTS:
            return FileResponse(filepath, headers={"Content-Security-Policy": "sandbox; default-src 'none'",
                                                   "X-Content-Type-Options": "nosniff"})
        # Documents are downloads, never executable same-origin pages.
        return FileResponse(filepath, media_type="application/octet-stream",
                            filename=filepath.name,
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
                                     "Content-Security-Policy": "sandbox; default-src 'none'"})
    return JSONResponse({"error": "not found"}, status_code=404)
