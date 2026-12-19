"""Local, read-only index of interactive Codex sessions in the launch folder."""
import json
import os
from pathlib import Path

from wingsdesk.former_name import current_path, earlier_path
import re
import sqlite3
from contextlib import closing


def _in_use(home, sid):
    lock = home / "thread-writer-locks" / (sid + ".lock")
    if lock.is_symlink() or lock.parent.is_symlink():
        return True
    if not lock.exists():
        return False
    try:
        with lock.open("rb") as stream:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBRLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    return False


def _candidates(home, folder):
    # Prefer the CLI index, which records archive state and user-assigned titles.
    db = home / "state_5.sqlite"
    if db.is_file() and not db.is_symlink():
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=.15)) as conn:
                conn.execute("PRAGMA trusted_schema=OFF")
                columns = {r[1] for r in conn.execute("pragma table_info(threads)")}
                title = "coalesce(nullif(name,''),title)" if "name" in columns else "title"
                rows = conn.execute(f"SELECT rollout_path, id, substr({title},1,140) FROM threads "
                                    "WHERE cwd IN (?,?) AND source='cli' AND archived=0 "
                                    "ORDER BY updated_at DESC LIMIT 200", (str(folder), str(earlier_path(folder) or folder))).fetchall()
                return rows
        except sqlite3.Error:
            pass
    # Older CLIs have only rollout files. Never descend into archived sessions.
    paths = []
    for day in sorted((home / "sessions").glob("????/??/??"), reverse=True):
        if day.is_symlink():
            continue
        paths.extend((str(p), None, None) for p in day.glob("rollout-*.jsonl"))
        if len(paths) >= 500:
            break
    return paths[:500]


def list_sessions(folder: Path):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    folder = Path(folder).resolve()
    sessions = home / "sessions"
    result = {}
    for raw, expected, title in _candidates(home, folder):
        try:
            path = Path(raw)
            if (not path.is_relative_to(sessions) or path.resolve() != path or
                    not path.is_file() or not path.name.startswith("rollout-")):
                continue
            with path.open("rb") as stream:
                row = json.loads(stream.readline(256 * 1024))
            meta = row["payload"]
            sid = meta["id"]
            if (row["type"] != "session_meta" or meta.get("source") != "cli"
                    or meta.get("parent_thread_id") or current_path(meta["cwd"]).resolve() != folder
                    or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid)
                    or (expected is not None and expected != sid)
                    or not path.name.endswith("-" + sid + ".jsonl")):
                continue
            stat = path.stat()
            result[sid] = dict(id=sid, title=title or "Codex session", updated=stat.st_mtime,
                               size=stat.st_size, active=_in_use(home, sid))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            continue
    return sorted(result.values(), key=lambda r: r["updated"], reverse=True)
