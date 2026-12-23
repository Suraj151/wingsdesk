"""Read-only overview of a Claude Code session, for the agent panel.

``snapshot(cwd)`` describes the newest live Claude Code session whose working
directory is exactly ``cwd``. It returns ``{}`` when there is none.

Only reported values are used: no message text, prompts, tool arguments or
raw log lines leave this module. Every read is bounded:
  * the session registry  ~/.claude/sessions/<pid>.json  (small JSON files),
  * the tail (TAIL_BYTES) of the session transcript
    ~/.claude/projects/<cwd-slug>/<session>.jsonl,
  * subagent metadata  <session>/subagents/agent-*.meta.json  and the tail of
    each agent transcript: every unfinished agent among the newest MAX_SCAN,
    plus finished ones until MAX_CHILDREN entries are listed.

Keys (each present only when known):
  state        'working' | 'tool' | 'idle' | 'unknown'
  updated      unix seconds of the last state change
  model        model id of the latest response
  permissions  permission mode as Claude Code records it (e.g. 'default', 'auto')
  tokens       input tokens of the latest request, cache reads/writes included
  tool         name of the tool running now (state 'tool' only; never its input)
  children     [{name, state, updated}] for background agents, newest first;
               state 'waiting' = the agent is waiting for its own background work;
               name is the agent's role and a short id, never its task text

Weekly usage, reset time and context capacity are not written to disk by
Claude Code. They appear only when the owner opts in to claude_telemetry_hook.py
(statusLine wrapper + hooks), which also reports a pending permission prompt:
  capacity, context_left, weekly_left, reset, waiting ('permission'), waiting_since
"""
from __future__ import annotations

import json
from functools import lru_cache
import os
import re
import time
from pathlib import Path

TAIL_BYTES = 256 * 1024
MAX_CHILDREN = 20
MAX_SCAN = 200
MAX_REGISTRY_FILES = 200
MAX_NAME = 60
# A busy session whose registry has not moved for this long is reported as unknown.
STALE_SECONDS = 30 * 60
# A child transcript written this recently counts as running.
RECENT_SECONDS = 5 * 60

_STATES = {"busy": "working", "idle": "idle"}
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def _home(home: Path | None) -> Path:
    return home if home is not None else Path.home() / ".claude"


def project_slug(cwd: Path) -> str:
    """Claude Code's project folder name: every non-alphanumeric becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def _alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_json(path: Path, limit: int = 64 * 1024):
    try:
        with path.open("rb") as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            return None
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _tail_records(path: Path, limit: int = TAIL_BYTES) -> list[dict]:
    """JSON objects from the last ``limit`` bytes; a cut first line is dropped."""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - limit)
            f.seek(start)
            data = f.read(limit)
    except OSError:
        return []
    lines = data.split(b"\n")
    if start > 0 and lines:
        lines = lines[1:]
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _session_entry(cwd: Path, home: Path) -> dict | None:
    """Newest registry entry for a live process with exactly this cwd."""
    folder = home / "sessions"
    try:
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    want = str(cwd)
    best = None
    for path in files[:MAX_REGISTRY_FILES]:
        entry = _read_json(path)
        if not entry or entry.get("cwd") != want or not _alive(entry.get("pid")):
            continue
        if best is None or (entry.get("updatedAt") or 0) > (best.get("updatedAt") or 0):
            best = entry
    return best


def _is_tool_call(rec: dict) -> bool:
    msg = rec.get("message")
    return (
        rec.get("type") == "assistant"
        and isinstance(msg, dict)
        and msg.get("stop_reason") == "tool_use"
    )


def _last_turn_record(records: list[dict]) -> dict | None:
    for rec in reversed(records):
        if rec.get("type") in ("assistant", "user"):
            return rec
    return None



_TOOL = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")


def _tool_name(rec: dict) -> str | None:
    """Name of the tool being called (built-in names or mcp__server__tool), never its input."""
    content = rec.get("message", {}).get("content")
    if not isinstance(content, list):
        return None
    for item in reversed(content):
        if isinstance(item, dict) and item.get("type") == "tool_use":
            name = item.get("name")
            if isinstance(name, str):
                short = name.rsplit("__", 1)[-1] if name.startswith("mcp__") else name
                return short if _TOOL.fullmatch(short) else None
    return None

def _usage(records: list[dict], since=None) -> dict:
    out: dict = {}
    # The "permission-mode" entries carry no time: they are as new as the last entry before them that has one.
    written = None
    for rec in records:
        written = _timestamp(rec) or written
        mode = rec.get("permissionMode")
        if (rec.get("type") in ("permission-mode", "user") and isinstance(mode, str)
                and (since is None or (written or 0) >= since)):
            out["permissions"] = _clean(mode)
    for rec in reversed(records):
        msg = rec.get("message")
        if "model" not in out and rec.get("type") == "assistant" and isinstance(msg, dict):
            usage = msg.get("usage")
            model = msg.get("model")
            if isinstance(model, str) and isinstance(usage, dict):
                out["model"] = _clean(model)
                total = 0
                for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                    value = usage.get(key)
                    if isinstance(value, int) and value >= 0:
                        total += value
                out["tokens"] = total
        if "permissions" in out and "model" in out:
            break
    return out


def _clean(text: str) -> str:
    return _CTRL.sub(" ", text).strip()[:MAX_NAME]


def _timestamp(rec: dict | None) -> float | None:
    from datetime import datetime

    value = rec.get("timestamp") if rec else None
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


_DONE_TOOLS = {"SubagentHandback"}
# Calls that only wait for the agent's own background tasks or workers.
_WAIT_TOOLS = {"Yield"}


def _handed_back(records: list[dict]) -> bool:
    """The agent's last call was its hand-back: it has finished."""
    for rec in reversed(records):
        msg = rec.get("message")
        if rec.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        calls = [c.get("name") for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]
        if calls:
            return any(name in _DONE_TOOLS for name in calls)
    return False


def _child_state(records: list[dict]) -> str:
    last = _last_turn_record(records)
    if last is None:
        return "unknown"
    if _handed_back(records):
        return "idle"
    if _is_tool_call(last):
        return "waiting" if _tool_name(last) in _WAIT_TOOLS else "tool"
    msg = last.get("message")
    if last.get("type") == "assistant" and isinstance(msg, dict) and msg.get("stop_reason") == "end_turn":
        return "idle"
    return "working"


@lru_cache(maxsize=MAX_SCAN + 56)
def _cached_child_state(log: Path, stamp: tuple) -> str:
    # Retain only the derived state. Transcript text stays out of the cache.
    return _child_state(_tail_records(log, TAIL_BYTES // 4))


def _children(session_dir: Path) -> list[dict]:
    folder = session_dir / "subagents"
    try:
        logs = sorted(folder.glob("agent-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for log in logs[:MAX_SCAN]:
        meta = _read_json(log.with_suffix(".meta.json")) or {}
        # Role plus a short id only: descriptions can carry user text.
        role = meta.get("agentType")
        role = role if isinstance(role, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,40}", role) else "agent"
        short = log.stem[len("agent-"):][:7]
        name = f"{role} {short}" if re.fullmatch(r"[A-Za-z0-9]{1,7}", short) else role
        try:
            st = log.stat()
            updated = st.st_mtime
            state = _cached_child_state(log, (st.st_dev, st.st_ino, st.st_size,
                                              st.st_mtime_ns, st.st_ctime_ns))
        except OSError:
            updated = None
            state = "unknown"
        # A fresh transcript with no turn yet in its tail is a starting agent.
        if state == "unknown" and updated is not None and time.time() - updated < RECENT_SECONDS:
            state = "working"
        # Unfinished agents are all listed, so the panel can count them;
        # finished ones only while the list is short.
        if state == "idle" and len(out) >= MAX_CHILDREN:
            continue
        child = {"name": _clean(str(name)), "state": state}
        if updated is not None:
            child["updated"] = int(updated)
        out.append(child)
    return out



# Opt-in capture written by claude_telemetry_hook.py (statusLine + hooks).
TELEMETRY_MAX_AGE = 6 * 3600


def telemetry_dir() -> Path:
    env = os.environ.get("WINGSDESK_CLAUDE_TELEMETRY_DIR")
    return Path(env) if env else Path.home() / ".local/state/wingsdesk/claude-telemetry"


def _telemetry(session_id: str, state: str, now: float) -> dict:
    data = _read_json(telemetry_dir() / f"{session_id}.json", 16 * 1024)
    if not data:
        return {}
    updated = data.get("updated")
    if not isinstance(updated, (int, float)) or now - updated > TELEMETRY_MAX_AGE:
        return {}
    out: dict = {}
    def fresh(stamp):
        at = data.get(stamp)
        return isinstance(at, (int, float)) and not isinstance(at, bool) and now - at <= TELEMETRY_MAX_AGE

    def take(keys):
        for key, lo, hi in keys:
            value = data.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi:
                out[key] = value

    if fresh("context_updated"):
        take((("capacity", 1, 10**8), ("context_left", 0, 100)))
    for stamp, left, reset in (("weekly_updated", "weekly_left", "reset"),
                               ("session_updated", "session_left", "session_reset")):
        if fresh(stamp):
            take(((left, 0, 100), (reset, 1, 10**11)))
            # After its reset the stored figure belongs to the old window.
            if reset in out and now >= out[reset]:
                out.pop(left, None)
                out.pop(reset, None)
    failure = data.get("failure")
    if fresh("failed_at") and failure in ("limited", "signin", "billing", "failed"):
        expired = any(data.get(left) == 0 and isinstance(data.get(reset), (int, float))
                      and data[reset] <= now and data[reset] >= data["failed_at"]
                      for left, reset in (("weekly_left", "reset"), ("session_left", "session_reset")))
        if failure != "limited" or not expired:
            out["state"] = failure
    # A permission wait only counts while the session is still busy.
    since = data.get("waiting_since")
    if data.get("waiting") in ("permission", "question") and state in ("working", "tool") and isinstance(since, (int, float)):
        out["waiting"] = data["waiting"]
        out["waiting_since"] = int(since)
    return out

def snapshot(cwd: Path, *, home: Path | None = None, since=None, now: float | None = None) -> dict:
    """Overview of the newest live Claude Code session in exactly ``cwd``; {} if none."""
    import time

    home = _home(home)
    now = time.time() if now is None else now
    try:
        cwd = Path(cwd).resolve()
    except OSError:
        return {}
    entry = _session_entry(cwd, home)
    if entry is None:
        return {}
    session_id = entry.get("sessionId")
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,80}", session_id):
        return {}

    project = home / "projects" / project_slug(cwd)
    records = _tail_records(project / f"{session_id}.jsonl")

    out: dict = {}
    status = entry.get("status")
    changed = entry.get("statusUpdatedAt") or entry.get("updatedAt")
    updated = changed / 1000 if isinstance(changed, (int, float)) and changed > 0 else None
    state = _STATES.get(status, "unknown")
    if state == "working":
        last = _last_turn_record(records)
        if last is not None and _is_tool_call(last):
            state = "tool"
            updated = _timestamp(last) or updated
            name = _tool_name(last)
            if name:
                out["tool"] = name
        if updated is not None and now - updated > STALE_SECONDS:
            state = "unknown"
    out["state"] = state
    if updated is not None:
        out["updated"] = int(updated)
    out.update(_usage(records, since))
    out.update(_telemetry(session_id, state, now))
    children = _children(project / session_id)
    if children:
        out["children"] = children
    return out
