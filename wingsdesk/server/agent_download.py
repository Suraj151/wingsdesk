"""Explicit downloads of files already shared in a team message."""
import asyncio
import hashlib
import tempfile
from pathlib import Path

from wingsdesk.sharing.guest import FILE_BYTES, FILE_TIME
from . import review_share, state
from .store import reserved_channel


class ChooseFile(ValueError):
    pass


async def save(inst, channel, scope, message_id, file_id):
    from .routes import shared
    room, files = await review_share.message_files(inst, channel, scope, message_id)
    if not file_id and len(files) > 1:
        raise ChooseFile
    file, = [f for f in files if not file_id or f["file_id"] == file_id]
    key, size = file["file_id"], file["size"]
    if not 0 <= size <= FILE_BYTES:
        raise ValueError("Invalid size")
    # Never use a name or URL supplied by a peer as a local path.
    digest = hashlib.sha256()
    written = 0
    out = tempfile.NamedTemporaryFile(prefix="wingsdesk-attachment-", delete=False)
    path = Path(out.name)

    def append(block):
        nonlocal written
        written += len(block)
        if written > size:
            raise ValueError("Too large")
        digest.update(block)
        out.write(block)

    try:
        with out:
            async with asyncio.timeout(FILE_TIME):
                if reserved_channel(channel):
                    download = await shared.guest.download(channel, key)
                    try:
                        async for block in download.chunks():
                            await asyncio.to_thread(append, block)
                    finally:
                        await download.close()
                else:
                    response = state.sharing.files.download(room, key)
                    with Path(response.path).open("rb") as source:
                        while block := await asyncio.to_thread(source.read, 256 * 1024):
                            await asyncio.to_thread(append, block)
        current, remaining = await review_share.message_files(inst, channel, scope, message_id)
        if written != size or room != current or not any(f["file_id"] == key and f["size"] == size for f in remaining):
            raise ValueError("Attachment changed")
        return dict(file_path=str(path), name=file["name"], size=size, sha256=digest.hexdigest())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
