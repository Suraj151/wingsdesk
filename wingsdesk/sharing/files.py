"""Files live on the host, outside public uploads. Only published files are shared."""
import mimetypes
import os
from pathlib import Path
import secrets
import time

from fastapi import HTTPException
from fastapi.responses import FileResponse

from wingsdesk.server import once
from wingsdesk.server.routes.uploads import IMAGE_UPLOAD_EXTS

IMAGES = {".png": "image/png", ".jpeg": "image/jpeg", ".jpg": "image/jpeg",
          ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}


class Files:
    def __init__(self, directory, db, config):
        self.path = Path(directory) / "shared-files"
        self.db = db
        self.config = config
        self.pending = {}
        self.db.execute("""CREATE TABLE IF NOT EXISTS files(
            file_id TEXT PRIMARY KEY, room TEXT REFERENCES rooms ON DELETE CASCADE,
            author TEXT, name TEXT, size INTEGER, mime TEXT, kind TEXT, uid TEXT, created INTEGER)""")
        self.max_bytes = {k: int(config.get(k, {}).get("max_size_mb", default) * 1024**2)
                          for k, default in (("images", 10), ("attachments", 25))}
        self.quota = int(config.get("attachments", {}).get("channel_max_mb", 512) * 1024**2)

    def purge(self, clause, args):
        rows = self.db.execute("SELECT file_id FROM files WHERE " + clause, args).fetchall()
        with self.db:
            for row in rows:
                (self.path / row[0]).unlink(missing_ok=True)
                self.db.execute("DELETE FROM files WHERE file_id=?", (row[0],))

    def describe(self, row, channel=None):
        result = {key: row[key] for key in ("file_id", "name", "size", "mime", "kind")}
        if channel:
            result.update(media_type=row["mime"], url=f"/api/sharing/{channel}/files/{row['file_id']}")
        return result

    async def upload(self, room, author, file, label, authorize, channel=None, client_id=None):
        if not room:
            raise HTTPException(404, "Unknown team channel")
        name = (label or file.filename or "file").replace("\\", "/").split("/")[-1].strip()
        if not name.isprintable() or name in ("", ".", "..") or len(name.encode()) > 255:
            raise HTTPException(422, "Choose a shorter, printable filename")
        ext = Path(name).suffix.lower()
        allowed = {x.lower() for x in self.config.get("attachments", {}).get("allowed_extensions", ["*"])}
        if ext not in IMAGE_UPLOAD_EXTS and "*" not in allowed and ext not in allowed:
            raise HTTPException(400, "Unsupported file type")
        limit = self.max_bytes["images" if ext in IMAGE_UPLOAD_EXTS else "attachments"]
        key = once.digest("file", room, author, client_id, name, file.size)[:40] if client_id else secrets.token_hex(20)
        if client_id and (row := self.sent(room, key)):  # its answer was lost
            if not await self.same(key, file):
                raise once.Reused
            authorize()
            return {"file": self.describe(row, channel)}
        dest, part = self.path / key, self.path / (secrets.token_hex(20) + ".part")
        size = 0
        self.purge("uid IS NULL AND created<?", (time.time() - 86400,))
        used = self.db.execute("SELECT coalesce(sum(size),0) FROM files WHERE room=?", (room,)).fetchone()[0]
        reservation = file.size if file.size is not None else limit
        if reservation > limit:
            raise HTTPException(413, "File too large")
        if used + self.pending.get(room, 0) + reservation > self.quota:
            raise HTTPException(507, "Channel storage is full")
        # Count both unfinished uploads and completed drafts. Sending releases
        # the draft allowance, while the channel quota still covers sent files.
        personal = (room, author)
        drafts = self.db.execute("""SELECT coalesce(sum(size),0) FROM files
                WHERE room=? AND author=? AND uid IS NULL""", personal).fetchone()[0]
        if author != "owner" and drafts + self.pending.get(personal, 0) + reservation > self.quota // 4:
            raise HTTPException(507, "Send or discard pending attachments before adding more")
        self.pending[personal] = self.pending.get(personal, 0) + reservation
        self.pending[room] = self.pending.get(room, 0) + reservation
        created = False
        try:
            self.path.mkdir(mode=0o700, exist_ok=True)
            with part.open("xb") as stream:
                created = True
                while chunk := await file.read(65536):
                    size += len(chunk)
                    if size > min(limit, reservation):
                        raise HTTPException(413, "File too large")
                    stream.write(chunk)
            authorize()
            if client_id and (row := self.sent(room, key)):  # the same request came while this one was read, and was first
                return {"file": self.describe(row, channel)}
            os.replace(part, dest)
            created = False
            mime = IMAGES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"
            kind = "image" if ext in IMAGES else "file"
            try:
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,NULL,?)",
                                    (key, room, author, name, size, mime, kind, time.time()))
            except BaseException:
                dest.unlink(missing_ok=True)
                raise
            row = self.db.execute("SELECT * FROM files WHERE file_id=?", (key,)).fetchone()
            return {"file": self.describe(row, channel)}
        except OSError as error:
            raise HTTPException(507, "Cannot save file on host") from error
        finally:
            for who in (room, personal):
                self.pending[who] -= reservation
                if not self.pending[who]:
                    del self.pending[who]
            if created:
                part.unlink(missing_ok=True)

    def sent(self, room, key):
        row = self.db.execute("SELECT * FROM files WHERE room=? AND file_id=?", (room, key)).fetchone()
        return row if row and (self.path / key).is_file() else None

    async def same(self, key, file):
        """The file that arrived before has these bytes."""
        with (self.path / key).open("rb") as stream:
            while chunk := await file.read(65536):
                if stream.read(len(chunk)) != chunk:
                    return False
            return not stream.read(1)

    def drafts(self, room, author, ids, channel):
        if len(ids) > 20 or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
            raise HTTPException(422, "Choose up to 20 different files")
        result = []
        for key in ids:
            row = self.db.execute("""SELECT * FROM files WHERE room=? AND author=?
                                  AND file_id=? AND uid IS NULL""", (room, author, key)).fetchone()
            if row is None:
                raise HTTPException(404, "Attachment unavailable")
            result.append(self.describe(row, channel))
        return result

    def download(self, room, key, author=None):
        row = self.db.execute("""SELECT * FROM files WHERE room=? AND file_id=?
                               AND (uid IS NOT NULL OR author=?)""", (room, key, author)).fetchone()
        if not row or not (self.path / key).is_file():
            raise HTTPException(404, "File unavailable")
        image = row["kind"] == "image"
        return FileResponse(self.path / key, media_type=row["mime"] if image else "application/octet-stream",
                            filename=None if image else row["name"], headers={"Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})
