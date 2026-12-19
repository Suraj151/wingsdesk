"""Read bounded local Claude Code metadata. No transcript text goes to the webview."""
import json
import os
from pathlib import Path
import re

from wingsdesk.former_name import current_path
from wingsdesk.agents.claude_overview import _alive, _read_json, project_slug


def list_sessions(folder: Path):
    folder = Path(folder).resolve()
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve()
    directory = home / "projects" / project_slug(folder)
    if directory.resolve() != directory:
        return []
    live = set()
    for path in (home / "sessions").glob("*.json"):
        if path.is_symlink():
            continue
        entry = _read_json(path)
        if isinstance(entry, dict) and isinstance(entry.get("sessionId"), str) and (os.name == "nt" or _alive(entry.get("pid"))):
            live.add(entry["sessionId"])
    rows = []
    def last_write(path):
        try:
            return path.lstat().st_mtime
        except OSError:
            return 0
    for path in sorted(directory.glob("*.jsonl"), key=last_write, reverse=True)[:200]:
        sid = path.stem
        if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid):
            continue
        try:
            if path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            with path.open("rb") as stream:
                first = stream.read(128 * 1024)
                if stat.st_size > len(first):
                    stream.seek(max(len(first), stat.st_size - 32768))
                    first += b"\n" + stream.read(32768)
            title = None
            valid = False
            for raw in first.splitlines():
                try:
                    event = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(event, dict) or event.get("sessionId") != sid:
                    continue
                if event.get("type") == "custom-title":
                    title = event.get("customTitle")
                if event.get("type") not in ("user", "assistant") or event.get("isSidechain"):
                    continue
                if not valid and str(current_path(event.get("cwd") or "")) != str(folder):
                    break
                valid = True
                if not title and event.get("type") == "user" and not event.get("isMeta"):
                    content = (event.get("message") or {}).get("content")
                    if isinstance(content, str):
                        title = content[:140]
            if valid:
                rows.append(dict(id=sid, title=title if isinstance(title, str) else "Claude session",
                                 updated=stat.st_mtime, size=stat.st_size, active=sid in live))
        except (OSError, AttributeError, TypeError, ValueError):
            continue
    return sorted(rows, key=lambda item: item["updated"], reverse=True)
