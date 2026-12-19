"""Files live on the host, outside public uploads. Only published files are shared."""
import mimetypes
from pathlib import Path
import secrets
import time

from fastapi import HTTPException
from fastapi.responses import FileResponse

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

    async def upload(self, room, author, file, label, authorize, channel=None):
        if not room:
            raise HTTPException(404, "Unknown shared channel")
        name = (label or file.filename or "file").replace("\\", "/").split("/")[-1].strip()
        if not name.isprintable() or name in ("", ".", "..") or len(name.encode()) > 255:
            raise HTTPException(422, "Choose a shorter, printable filename")
        ext = Path(name).suffix.lower()
        allowed = {x.lower() for x in self.config.get("attachments", {}).get("allowed_extensions", ["*"])}
        if ext not in IMAGE_UPLOAD_EXTS and "*" not in allowed and ext not in allowed:
            raise HTTPException(400, "Unsupported file type")
        limit = self.max_bytes["images" if ext in IMAGE_UPLOAD_EXTS else "attachments"]
        key = secrets.token_hex(20)
        dest = self.path / key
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
        created = saved = False
        try:
            self.path.mkdir(mode=0o700, exist_ok=True)
            with dest.open("xb") as stream:
                created = True
                while chunk := await file.read(65536):
                    size += len(chunk)
                    if size > min(limit, reservation):
                        raise HTTPException(413, "File too large")
                    stream.write(chunk)
            authorize()
            mime = IMAGES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"
            kind = "image" if ext in IMAGES else "file"
            with self.db:
                self.db.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?,NULL,?)",
                                (key, room, author, name, size, mime, kind, time.time()))
            saved = True
            row = self.db.execute("SELECT * FROM files WHERE file_id=?", (key,)).fetchone()
            return {"file": self.describe(row, channel)}
        except OSError as error:
            raise HTTPException(507, "Cannot save file on host") from error
        finally:
            for key in (room, personal):
                self.pending[key] -= reservation
                if not self.pending[key]:
                    del self.pending[key]
            if created and not saved:
                dest.unlink(missing_ok=True)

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
