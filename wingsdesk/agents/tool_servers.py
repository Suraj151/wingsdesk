"""Owner-selected Streamable HTTP connections, private to this WingsDesk installation."""
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
import re
import threading
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from wingsdesk.server.work_store import write_json

LOCK = threading.Lock()
PROVIDERS = ("claude", "codex")


class Conflict(ValueError):
    pass


def address(url):
    message = "Use an HTTPS server URL or local HTTP address without credentials, query or fragment."
    if not isinstance(url, str) or not re.fullmatch(r"https?://[a-zA-Z0-9.\[\]:_-]+(?:/[a-zA-Z0-9._~%/-]*)?", url) or len(url) > 512:
        raise ValueError(message)
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError(message) from None
    if not host or port == 0 or parts.netloc.endswith(":") or '%' in parts.netloc:
        raise ValueError(message)
    if parts.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError(message)
    return url


def clean(row):
    if not isinstance(row, dict) or not isinstance(row.get("name"), str):
        raise ValueError("Enter a server name.")
    name = row["name"].strip()
    if not 1 <= len(name) <= 48 or not name.isprintable():
        raise ValueError("Use a visible name of up to 48 characters.")
    providers = row.get("providers")
    if not isinstance(providers, list) or not providers or any(p not in PROVIDERS for p in providers):
        raise ValueError("Choose Claude or Codex, or both.")
    return dict(name=name, url=address(row.get("url")), providers=sorted(set(providers)))


class Damaged(OSError):
    def __init__(self, raw):
        super().__init__("Invalid server settings")
        self.raw = raw
        self.revision = hashlib.sha256(raw).hexdigest()


def read(directory):
    path = Path(directory) / "agent-tools.json"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return dict(revision="", servers=[])
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError("Expected a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise OSError("Settings replaced during read")
        raw = stream.read()
    try:
        data = json.loads(raw)
        if not isinstance(data["revision"], str) or not isinstance(data["servers"], list):
            raise ValueError
        for row in data["servers"]:
            if not re.fullmatch(r"[a-f0-9]{16}", row["id"]) or row != dict(clean(row), id=row["id"]):
                raise ValueError
        return data
    except (TypeError, KeyError, ValueError, RecursionError) as exc:
        raise Damaged(raw) from exc


def _damaged(directory, revision):
    try:
        read(directory)
    except Damaged as error:
        if revision == error.revision:
            return error.raw
    raise Conflict("Tools changed in another window. Reopen Tools before starting over.")


def recover(directory, body):
    """Only replace the exact damage the owner saw, after a durable private backup."""
    if body.get("confirm") is not True:
        raise ValueError("Confirm that you want to back up the damaged file and start over.")
    with LOCK:
        revision = body.get("revision")
        raw = _damaged(directory, revision)
        with tempfile.NamedTemporaryFile(dir=directory, prefix="agent-tools.json.damaged-", delete=False) as backup:
            try:
                backup.write(raw)
                backup.flush()
                os.fsync(backup.fileno())
            except OSError:
                backup.close()
                Path(backup.name).unlink(missing_ok=True)
                raise
        if os.name == "posix":
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        data = dict(revision=uuid4().hex, servers=[])
        # Unlike a normal settings save, never resolve the destination through a link.
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
            staged = Path(temp.name)
        try:
            write_json(staged, data)
            _damaged(directory, revision)
            os.replace(staged, Path(directory) / "agent-tools.json")
        finally:
            staged.unlink(missing_ok=True)
        return dict(settings=data, backup=Path(backup.name).name)


def update(directory, body):
    with LOCK:
        data = read(directory)
        if body.get("revision") != data["revision"]:
            raise Conflict("Tools changed in another window. Reopen Tools before saving.")
        rows = data["servers"]
        key = body.get("id")
        old = next((item for item in rows if item["id"] == key), None)
        if key is not None and old is None:
            raise Conflict("That server is no longer listed. Reopen Tools.")
        if body.get("remove") is True and old:
            rows.remove(old)
        else:
            new = clean(body)
            if any(r is not old and r["name"].casefold() == new["name"].casefold() for r in rows):
                raise ValueError("That server name is taken. Choose another name.")
            if old:
                old.update(new)
            else:
                if len(rows) >= 20:
                    raise ValueError("Remove a server before adding more than 20.")
                rows.append(dict(new, id=uuid4().hex[:16]))
        data["revision"] = uuid4().hex
        write_json(Path(directory) / "agent-tools.json", data)
        return data


def selected(directory, provider, reserved=()):
    if provider not in PROVIDERS:
        return {}
    try:
        rows = read(directory)["servers"]
    except OSError:
        print("Could not read Tools. Starting without added MCP servers.")
        return {}
    # Both CLIs accept simple ASCII keys. Keep the owner's original labels in the UI.
    taken = {"wingsdesk"} | {name.casefold() for name in reserved}
    servers = {}
    for row in rows:
        if provider not in row["providers"]:
            continue
        name = unicodedata.normalize("NFKD", row["name"].casefold())
        name = "".join(c for c in name if not unicodedata.combining(c))
        base = re.sub("[^a-z0-9]+", "_", name).strip("_")[:48] or "tool"
        key, index = base, 1
        while key in taken:
            index += 1
            key = f"{base}_{index}"
        taken.add(key)
        servers[key] = {"type": "http", "url": row["url"]}
    return servers
