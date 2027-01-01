"""Local reminders for refused replies. Never retain or resend the reply."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time

_lock = threading.RLock()


def _path(folder, agent_key, channel, room, job):
    scope = json.dumps([agent_key, channel, room or "", job or 0], separators=(",", ":"))
    return Path(folder) / (hashlib.sha256(scope.encode()).hexdigest() + ".json")


def _read(path):
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(rows, list) and all(
            isinstance(r, dict) and set(r) == {"message_id", "since"}
            and type(r["message_id"]) is int and r["message_id"] >= 0
            and type(r["since"]) in (int, float) and math.isfinite(r["since"])
            for r in rows
        ):
            return rows
    except FileNotFoundError:
        return []
    except (ValueError, OverflowError, RecursionError):
        pass
    path.rename(path.with_suffix(f".damaged-{time.time_ns()}"))
    return []


def _save(path, rows):
    if not rows:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        name = stream.name
        try:
            stream.write(json.dumps(rows, allow_nan=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def listed(folder, agent_key, channel, room="", job=0):
    with _lock:
        return sorted(_read(_path(folder, agent_key, channel, room, job)), key=lambda r: r["since"])


def note(folder, agent_key, channel, message_id, now, room="", job=0):
    if not agent_key or not channel or type(message_id) is not int or message_id < 0:
        return
    with _lock:
        path = _path(folder, agent_key, channel, room, job)
        rows = _read(path)
        if not any(r["message_id"] == message_id for r in rows):
            _save(path, rows + [dict(message_id=message_id, since=now)])
            return True  # the first refusal


def clear(folder, agent_key, channel, message_id, room="", job=0):
    with _lock:
        path = _path(folder, agent_key, channel, room, job)
        rows = _read(path)
        kept = [r for r in rows if r["message_id"] != message_id]
        if len(kept) != len(rows):
            _save(path, kept)
