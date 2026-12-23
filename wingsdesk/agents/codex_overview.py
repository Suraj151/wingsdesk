"""Read only bounded local CLI telemetry. Never expose transcript contents."""
import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from wingsdesk.former_name import current_path


DAYS = 7
WAIT_TOOLS = {"background task", "wait_agent"}  # "background task" is Codex's "wait" call


def _rows(data):
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and isinstance(row.get("payload"), dict):
            if row.get("type") == "turn_context":
                row["payload"]["_recorded_at"] = row.get("timestamp")
            yield row.get("type", ""), row["payload"]


@lru_cache(maxsize=256)
def _identity(path, inode):
    with path.open("rb") as stream:
        kind, meta = next(_rows(stream.readline(256 * 1024)), ("", {}))
    if kind != "session_meta" or not meta.get("cwd") or not meta.get("id"):
        return None
    parent = meta.get("parent_thread_id")
    if not parent and meta.get("source") != "cli":
        return None
    try:
        started = datetime.fromisoformat(meta["timestamp"].replace("Z", "+00:00")).timestamp()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        started = None
    return current_path(meta["cwd"]).resolve(), meta["id"], parent, meta.get("agent_path", ""), started


RETRY = 10  # seconds before a missing session file is searched for again
_found = {}   # session ID -> rollout path: found once at any age, kept across midnight
_missed = {}  # session ID -> monotonic time of the last fruitless search
_adopted = {}  # (folder, time a new session was selected) -> the ID Codex gave it


def _by_id(root, sid):
    """The rollout of one session wherever its start day is. Searched again only when the file goes."""
    path = _found.get(sid)
    if path is not None and path.is_file() and not path.is_symlink():
        return path
    _found.pop(sid, None)
    if time.monotonic() - _missed.get(sid, float("-inf")) < RETRY:
        return None
    hits = sorted(p for p in root.glob(f"[0-9]*/[0-9]*/[0-9]*/rollout-*-{sid}.jsonl")
                  if p.is_file() and not p.is_symlink())
    for table in (_found, _missed):
        if len(table) > 256:
            table.clear()
    if not hits:
        _missed[sid] = time.monotonic()
        return None
    _missed.pop(sid, None)
    _found[sid] = hits[-1]
    return hits[-1]


def _label(raw):
    return raw if isinstance(raw, str) and re.fullmatch(r"[\w./:-]{1,80}", raw) else ""


def _limits(result, limits):
    """Only report the Codex quota. Separate quota buckets can share a duration."""
    if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
        return
    for slot in ("primary", "secondary"):
        window = limits.get(slot)
        if not isinstance(window, dict):
            continue
        duration = window.get("window_minutes")
        if duration == 10080:
            value_key, reset_key = "weekly_left", "reset"
        elif duration == 300:
            value_key, reset_key = "session_left", "session_reset"
        else:
            continue
        used = window.get("used_percent")
        reset = window.get("resets_at")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            continue
        if reset is not None and (type(reset) is not int or not 0 < reset < 10**11):
            continue
        result[value_key] = 100 - used
        result[reset_key] = reset


def _permissions(p):
    """What one turn_context entry says about the permissions of its turn."""
    result = {"permissions": " · ".join(filter(None, (
        _label((p.get("sandbox_policy") or {}).get("type")),
        _label(p.get("approval_policy")),
        "Automatic review" if p.get("approvals_reviewer") == "auto_review" else "")))}
    # Distinguish a new turn even when the user kept the same permissions.
    if isinstance(p.get("turn_id"), str):
        result["permission_turn"] = hashlib.sha256(p["turn_id"].encode()).hexdigest()[:16]
    return result


_contexts = {}  # path -> (how far it was read, the newest turn_context entry)


def _last_context(path, size, block=4 << 20, reach=48 << 20):
    """The newest turn_context entry, also when a long turn wrote megabytes after it.

    Looked for backwards once. After that only the new part of the file is read."""
    end, found = _contexts.get(path, (0, None))
    known = 0 < end <= size
    if not known:
        end, found = size, None
    with path.open("rb") as stream:
        def newest(start, stop):
            stream.seek(start)
            data = stream.read(stop - start)
            at = len(data)
            while (at := data.rfind(b'"turn_context"', 0, at)) >= 0:
                first, last = data.rfind(b"\n", 0, at) + 1, data.find(b"\n", at)
                if last >= 0 and (first or not start) and at - first < 200:
                    for kind, p in _rows(data[first:last]):
                        if kind == "turn_context":
                            return p
            return None
        overlap = 64 * 1024  # an entry may be cut at the edge of a block
        if known:
            found = newest(max(0, end - overlap), size) or found
        else:
            stop = size
            while not found and stop > 0 and size - stop < reach:
                start = max(0, stop - block)
                found = newest(start, min(size, stop + overlap))
                stop = start
    if len(_contexts) > 64:
        _contexts.clear()
    _contexts[path] = (size, found)
    return found


@lru_cache(maxsize=128)
def _summary(path, stamp, size):
    result = {"state": "unknown", "updated": stamp / 1e9}
    with path.open("rb") as stream:
        stream.seek(max(0, size - 512 * 1024))
        for kind, p in _rows(stream.read(512 * 1024)):
            event = p.get("type")
            if kind == "turn_context":
                result["_permission_time"] = p.get("_recorded_at")
                result.pop("permission_turn", None)
                result["model"] = _label(p.get("model"))
                result.update(_permissions(p))
            elif kind == "event_msg" and event == "error":
                code = p.get("codex_error_info")
                if isinstance(code, dict):
                    code = next(iter(code), "")
                message = str(p.get("message", ""))[:200]
                if code in ("usage_limit_exceeded", "usageLimitExceeded", "rate_limit_exceeded") or re.search(
                        r"(?i)^(?:you.ve hit your usage limit|usage limit reached|rate limit exceeded)", message):
                    result["state"] = "limited"
                elif code in ("context_window_exceeded", "contextWindowExceeded"):
                    result["state"] = "context_full"
                elif code in ("unauthorized", "authentication_failed"):
                    result["state"] = "signin"
                else:
                    result["state"] = "failed"
            elif kind == "event_msg" and event in ("task_complete", "turn_aborted"):
                if result["state"] in ("limited", "context_full", "signin", "failed"):
                    continue
                result["state"] = "idle"
            elif kind == "event_msg" and event == "task_started":
                result["state"] = "working"
            elif kind == "response_item":
                if event in ("function_call", "custom_tool_call"):
                    result["state"] = "tool"
                    name = _label(p.get("name"))
                    if name:
                        result["tool"] = {"exec": "tools", "exec_command": "shell", "wait": "background task"}.get(name, name)
                elif event in ("function_call_output", "custom_tool_call_output", "reasoning"):
                    result["state"] = "working"
            elif kind == "event_msg" and event == "token_count":
                info = p.get("info") if isinstance(p.get("info"), dict) else {}
                last = info.get("last_token_usage")
                tokens = last.get("total_tokens") if isinstance(last, dict) else None
                capacity = info.get("model_context_window")
                if type(tokens) is int and tokens >= 0:
                    result["tokens"] = tokens
                if type(capacity) is int and capacity > 0:
                    result["capacity"] = capacity
                _limits(result, p.get("rate_limits"))
    return result


def _read(path, since=None):
    stat = path.stat()
    report = _summary(path, stat.st_mtime_ns, stat.st_size).copy()
    stamp = report.pop("_permission_time", None)
    if since is not None and not report.get("permissions"):
        context = _last_context(path, stat.st_size)
        if context:
            stamp = context.get("_recorded_at")
            report.setdefault("model", _label(context.get("model")))
            report.update(_permissions(context))
    if since is not None:
        try:
            fresh = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() >= since
        except (AttributeError, TypeError, ValueError, OverflowError, OSError):
            fresh = False
        if not fresh:
            report.pop("permissions", None)
            report.pop("permission_turn", None)
    if time.time() - report["updated"] > 300 and report["state"] in ("working", "tool"):
        report["state"] = "unknown"
    for key, reset in (("weekly_left", "reset"), ("session_left", "session_reset")):
        if report.get(reset) and report[reset] <= time.time():
            if report.get(key) == 0 and report["state"] == "limited":
                report["state"] = "unknown"
            report.pop(key, None)
            report.pop(reset, None)
    return report


def snapshot(cwd: Path, *, since=None, session=None) -> dict:
    """`session`: (ID or "" for a new one, time it was selected) as the wrapper published it, else None.
    A known ID is read at any age, and only its own workers count; without one, recent rollouts are scanned."""
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    wanted = picked = None
    if session is not None:
        wanted = session[0] or _adopted.get((cwd, session[1]))
        if wanted and not re.fullmatch(r"[A-Za-z0-9-]{8,64}", wanted):
            return {}
        if wanted:
            picked = _by_id(root, wanted)
            if picked is None:
                return {}  # Never show another session while the selected one is unavailable.
    # Rollouts sit in the folder of the day they started. Workers of an old session are recent.
    folders = {root / (date.today() - timedelta(days=days)).strftime("%Y/%m/%d") for days in range(DAYS)}
    if picked is not None:
        folders.add(picked.parent)
    files = []
    for folder in folders:
        for path in folder.glob("rollout-*.jsonl"):
            try:
                files.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
    matches = []
    # Most recently written first: the live session and its running workers.
    for _, path in sorted(files, reverse=True)[:96]:
        if path.is_symlink() or not path.is_file():
            continue
        try:
            meta = _identity(path, path.stat().st_ino)
            if meta and meta[0] == cwd:
                matches.append((path, *meta[1:]))
        except (OSError, ValueError, TypeError):
            continue
    if picked is not None:
        try:
            meta = _identity(picked, picked.stat().st_ino)
        except (OSError, ValueError, TypeError):
            meta = None
        if not meta or meta[0] != cwd or meta[1] != wanted:
            return {}
        path, session_id = picked, wanted
    else:
        roots = [item for item in matches if not item[2]]
        if session is not None:
            # A new session: only a rollout started after it was selected, never the previous one.
            roots = [item for item in roots if item[4] is not None and item[4] >= session[1] - 5]
        if not roots:
            return {}
        path, session_id = max(roots, key=lambda item: item[0].stat().st_mtime_ns)[:2]
        if session is not None:
            if len(_adopted) > 64:
                _adopted.clear()
            _adopted[cwd, session[1]] = session_id
    report = _read(path, since)
    # Long turns can move the last permission record out of the tail.
    if since is None and not report.get("permissions"):
        with path.open("rb") as source:
            for kind, p in _rows(source.read(512 * 1024)):
                if kind == "turn_context":
                    report.setdefault("model", _label(p.get("model")))
                    sandbox = _label((p.get("sandbox_policy") or {}).get("type"))
                    approval = _label(p.get("approval_policy"))
                    if sandbox or approval:
                        report["permissions"] = " · ".join(filter(None, (sandbox, approval))) + " (at start)"
                    break
    report["children"] = []
    for child, _, parent, label, _ in matches:
        if parent == session_id:
            data = _read(child)
            state = data["state"]
            # A worker whose open call only waits for its own background work or workers.
            if state == "tool" and data.get("tool") in WAIT_TOOLS:
                state = "waiting"
            report["children"].append({"name": _label(label) or "Worker",
                                       "state": state, "updated": data["updated"]})
    return report
