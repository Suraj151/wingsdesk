"""Read-only overview of a Claude Code session, for the agent panel.

``snapshot(cwd)`` describes the newest live Claude Code session whose working
directory is exactly ``cwd``. It returns ``{}`` when there is none.

Only reported values are used. Of the session itself no message text, prompt,
tool argument or raw log line leaves this module. Of its background workers the
owner sees more: name, first line of the latest message and the worker's own
words for a running call; ``worker()`` gives the task and last report of one
worker when its row is opened. Commands, paths and file contents never leave.
Every read is bounded:
  * the session registry  ~/.claude/sessions/<pid>.json  (small JSON files),
  * the tail (TAIL_BYTES) of the session transcript
    ~/.claude/projects/<cwd-slug>/<session>.jsonl,
  * subagent metadata  <session>/subagents/agent-*.meta.json  and the tail of
    each agent transcript: every unfinished agent among the newest MAX_SCAN,
    plus finished ones until MAX_CHILDREN entries are listed;
  * for the number of tool uses each listed transcript is read once, at most
    workers.COUNT_BYTES per call, and then only what was added.

Keys (each present only when known):
  state        'working' | 'tool' | 'idle' | 'unknown'
  updated      unix seconds of the last state change
  model        model id of the latest response
  permissions  permission mode as Claude Code records it (e.g. 'default', 'auto')
  tokens       input tokens of the latest request, cache reads/writes included
  tool         name of the tool running now (state 'tool' only; never its input)
  children     background agents, newest first; the fields are in workers.py;
               state 'waiting' = the agent is waiting for its own background work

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

from wingsdesk.agents.live_model import claude_family

from wingsdesk.agents import workers

TAIL_BYTES = 256 * 1024
MAX_CHILDREN = 20
MAX_SCAN = 200
MAX_REGISTRY_FILES = 200
HEAD_BYTES = 256 * 1024
FORK_HEAD_BYTES = 4 * 1024 * 1024  # a fork starts with a copy of the conversation it came from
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
            # Claude writes error notices as synthetic assistant responses.
            if (isinstance(model, str) and model != "<synthetic>" and isinstance(usage, dict)
                    and (since is None or (_timestamp(rec) or 0) >= since)):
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


def _words(rec: dict) -> str:
    """The first text of a turn."""
    content = (rec.get("message") or {}).get("content") if isinstance(rec.get("message"), dict) else None
    if isinstance(content, list):
        content = next((c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"), None)
    return content if isinstance(content, str) else ""


def _child_state(records: list[dict]) -> str:
    last = _last_turn_record(records)
    if last is None:
        return "unknown"
    if _handed_back(records):
        return "idle"
    if _is_tool_call(last):
        return "waiting" if _tool_name(last) in _WAIT_TOOLS else "tool"
    msg = last.get("message")
    if last.get("type") == "assistant" and isinstance(msg, dict) and msg.get("stop_reason") in ("end_turn", "stop_sequence"):
        return "idle" if msg["stop_reason"] == "end_turn" else "stopped"  # a usage limit or an error ended it
    if last.get("type") == "user" and _words(last).startswith("[Request interrupted by user"):
        return "stopped"
    return "working"


def _latest_message(records: list[dict]) -> tuple[str, bool]:
    """(text, is it the final report) of the newest thing the worker said."""
    for rec in reversed(records):
        msg = rec.get("message")
        content = msg.get("content") if rec.get("type") == "assistant" and isinstance(msg, dict) else None
        for item in reversed(content if isinstance(content, list) else []):
            if not isinstance(item, dict):
                continue
            given = item.get("input")
            if item.get("type") == "tool_use" and item.get("name") in _DONE_TOOLS and isinstance(given, dict):
                if isinstance(given.get("message"), str) and given["message"].strip():
                    return given["message"], True
            if item.get("type") == "text" and isinstance(item.get("text"), str) and item["text"].strip():
                return item["text"], False
    return "", False


def _call_words(rec: dict) -> str:
    """What the worker wrote about its running call. Only the field made for people, never the command."""
    content = rec.get("message", {}).get("content")
    for item in reversed(content if isinstance(content, list) else []):
        if isinstance(item, dict) and item.get("type") == "tool_use":
            given = item.get("input")
            return workers.line(given.get("description"), 100) if isinstance(given, dict) else ""
    return ""


@lru_cache(maxsize=MAX_SCAN + 56)
def _cached_child(log: Path, stamp: tuple) -> dict:
    """State and short facts from the tail. The transcript itself stays out of the cache."""
    records = _tail_records(log, TAIL_BYTES // 4)
    if stamp[2] > TAIL_BYTES // 4 and not any(rec.get("type") == "assistant" for rec in records):  # a long note behind its last call, often the hand-back
        records = _tail_records(log)
    out = {"state": _child_state(records)}
    if out["state"] == "tool":
        last = _last_turn_record(records)
        out.update(tool=_tool_name(last), doing=_call_words(last))
    said, reported = _latest_message(records)
    if said:
        out.update(said=workers.line(said, 160), reported=reported)
    usage = _usage(records)
    out.update({k: usage[k] for k in ("model", "tokens") if usage.get(k)})
    return {k: v for k, v in out.items() if v}


def _head_records(path: Path, limit: int = HEAD_BYTES):
    """JSON objects from the first ``limit`` bytes, one at a time; a cut last line is dropped."""
    try:
        with path.open("rb") as f:
            left = limit
            while left > 0:
                line = f.readline(left)
                if not line.endswith(b"\n"):
                    return
                left -= len(line)
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    yield rec
    except OSError:
        return


_starts: dict = {}  # (transcript, inode) -> when it began; kept only once known


def _started(log: Path, inode: int) -> float | None:
    known = _starts.get((log, inode))
    if known is None:
        known = next(filter(None, map(_timestamp, _head_records(log))), None)
        if known is not None:
            if len(_starts) > 1000:
                _starts.clear()
            _starts[log, inode] = known
    return known


def _uses(line: bytes) -> int:
    """Tool uses in one line of a transcript."""
    if b'"type":"assistant"' not in line and b'"type": "assistant"' not in line:
        return 0
    try:
        rec = json.loads(line)
        content = rec["message"]["content"] if rec.get("type") == "assistant" else ()
        return sum(isinstance(c, dict) and c.get("type") == "tool_use" for c in content)
    except (ValueError, KeyError, TypeError, AttributeError):
        return 0


_tools = workers.Counter(_uses)


def _children(session_dir: Path, began: float | None = None, now: float | None = None) -> list[dict]:
    """The workers of a session. ``began``: when the program that runs it was started; a worker lives inside that program."""
    now = time.time() if now is None else now
    folder = session_dir / "subagents"
    try:
        logs = sorted(folder.glob("agent-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    budget = [workers.COUNT_BYTES]
    for log in logs[:MAX_SCAN]:
        meta = _read_json(log.with_suffix(".meta.json")) or {}
        role = meta.get("agentType")
        role = role if isinstance(role, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,40}", role) else "agent"
        full = log.stem[len("agent-"):]
        short = full[:7]
        name = f"{role} {short}" if re.fullmatch(r"[A-Za-z0-9]{1,7}", short) else role
        st = None
        facts = {}
        try:
            st = log.stat()
            facts = dict(_cached_child(log, (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)))
        except OSError:
            pass
        updated = st.st_mtime if st else None
        state = facts.pop("state", "unknown")
        # A fresh transcript with no turn yet in its tail is a starting agent.
        if state == "unknown" and updated is not None and now - updated < RECENT_SECONDS:
            state = "working"
        # Cut off by a restart it never wrote an end: nothing of it can run in a program started after its last line.
        if state not in ("idle", "stopped") and updated is not None and began and updated < began:
            state = "stopped"
            facts.pop("tool", None)
            facts.pop("doing", None)
        elif state == "working" and updated is not None and now - updated > STALE_SECONDS:
            state = "unknown"
        # Unfinished agents are all listed, so the panel can count them;
        # finished ones only while the list is short.
        if state in ("idle", "stopped") and len(out) >= MAX_CHILDREN:
            continue
        child = {"name": _clean(str(name)), "state": state, "kind": role, **facts}
        if workers.valid_id(full):
            child["id"] = full
        title = workers.line(meta.get("description"))
        if title:
            child["title"] = title
        # Before its first answer only the model it was started with is known.
        model = child.get("model") or meta.get("model")
        if isinstance(model, str) and model != "<synthetic>" and _clean(model):
            child["model"] = _clean(model)
        if updated is not None:
            child["updated"] = int(updated)
            started = _started(log, st.st_ino)
            if started:
                child["started"] = int(started)
            # A fork's transcript also holds the calls of the conversation it came from.
            if not meta.get("isFork"):
                tools = _tools.read(log, st.st_ino, st.st_size, budget)
                if tools is not None:
                    child["tools"] = tools
        out.append(child)
    return out


def _task(log: Path, fork: bool) -> str:
    """The text the worker was started with."""
    for rec in _head_records(log, FORK_HEAD_BYTES if fork else HEAD_BYTES):
        msg = rec.get("message")
        if rec.get("type") != "user" or not isinstance(msg, dict):
            continue
        content = msg.get("content")
        parts = [content] if isinstance(content, str) else [
            c["text"] for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)
        ] if isinstance(content, list) else []
        if not fork:
            return "\n".join(parts)
        for part in parts:
            if part.lstrip().startswith("<fork-boilerplate>") and "</fork-boilerplate>" in part:
                return part.split("</fork-boilerplate>", 1)[1]
    return ""


def worker(cwd: Path, worker_id: str, *, home: Path | None = None) -> dict | None:
    """Task and last report of one worker of the current session; None when it is not there."""
    place = _place(cwd, _home(home))
    if place is None or not workers.valid_id(worker_id):
        return None
    log = place[1] / place[2] / "subagents" / f"agent-{worker_id}.jsonl"
    if not log.is_file():
        return None
    meta = _read_json(log.with_suffix(".meta.json")) or {}
    task, task_cut = workers.text(_task(log, meta.get("isFork") is True))
    said, reported = _latest_message(_tail_records(log))
    said, said_cut = workers.text(said)
    return {"task": task, "task_cut": task_cut, "said": said, "said_cut": said_cut, "reported": reported}


# Opt-in capture written by claude_telemetry_hook.py (statusLine + hooks).
TELEMETRY_MAX_AGE = 6 * 3600


def telemetry_dir() -> Path:
    env = os.environ.get("WINGSDESK_CLAUDE_TELEMETRY_DIR")
    return Path(env) if env else Path.home() / ".local/state/wingsdesk/claude-telemetry"


def _model_limit(records, login_at, now):
    """Only structured model limits can be released by switching models."""
    for rec in reversed(records):
        if rec.get("isApiErrorMessage") is not True:
            continue
        params, quota = rec.get("apiErrorParams"), rec.get("quotaLimits")
        if (rec.get("apiErrorType") != "rate_limit_error" or not isinstance(params, dict)
                or params.get("limit_kind") != "model" or not isinstance(quota, dict)):
            return None
        name, reset = params.get("limit_model"), quota.get("resetsAt")
        at = _timestamp(rec) or 0
        if (isinstance(name, str) and name.lower() in ("opus", "sonnet", "haiku", "fable")
                and isinstance(reset, (float, int)) and reset > now and at >= login_at):
            return name.lower(), reset, at
        return None


def _telemetry(session_id: str, state: str, now: float, login_at=0, *, since=None, records=()) -> dict:
    data = _read_json(telemetry_dir() / f"{session_id}.json", 16 * 1024)
    if not data:
        return {}
    updated = data.get("updated")
    if not isinstance(updated, (int, float)) or now - updated > TELEMETRY_MAX_AGE:
        return {}
    out: dict = {}
    def fresh(stamp):
        at = data.get(stamp)
        return isinstance(at, (int, float)) and not isinstance(at, bool) and at >= login_at and now - at <= TELEMETRY_MAX_AGE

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
    model = data.get("active_model")
    if (fresh("model_updated") and data["model_updated"] >= int(since or 0)
            and claude_family(model)):
        out["model"] = model
    failure = data.get("failure")
    if fresh("failed_at") and failure in ("limited", "signin", "billing", "failed"):
        expired = any(data.get(left) == 0 and isinstance(data.get(reset), (int, float))
                      and data[reset] <= now and data[reset] >= data["failed_at"]
                      for left, reset in (("weekly_left", "reset"), ("session_left", "session_reset")))
        if failure != "limited" or not expired:
            out["state"] = failure
    if out.get("state") == "limited" and out.get("weekly_left") != 0 and out.get("session_left") != 0:
        limit = _model_limit(records, login_at, now)
        if limit and abs(limit[2] - data["failed_at"]) <= 10:
            family, reset, at = limit
            out.update(limit_model=family, limit_reset=reset)
            if "model" in out and data["model_updated"] > at and claude_family(model) != family:
                out.pop("state")
    # A permission wait only counts while the session is still busy.
    since = data.get("waiting_since")
    if data.get("waiting") in ("permission", "question") and state in ("working", "tool") and isinstance(since, (int, float)):
        out["waiting"] = data["waiting"]
        out["waiting_since"] = int(since)
    return out


def _place(cwd: Path, home: Path) -> tuple[dict, Path, str] | None:
    """(registry entry, project folder, session ID) of the newest live session in exactly ``cwd``."""
    try:
        cwd = Path(cwd).resolve()
    except OSError:
        return None
    entry = _session_entry(cwd, home)
    session_id = entry.get("sessionId") if entry else None
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,80}", session_id):
        return None
    return entry, home / "projects" / project_slug(cwd), session_id


def snapshot(cwd: Path, *, home: Path | None = None, since=None, now: float | None = None, login_at=0) -> dict:
    """Overview of the newest live Claude Code session in exactly ``cwd``; {} if none."""
    import time

    home = _home(home)
    now = time.time() if now is None else now
    place = _place(cwd, home)
    if place is None:
        return {}
    entry, project, session_id = place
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
    out.update(_telemetry(session_id, state, now, login_at, since=since, records=records))
    began = entry.get("startedAt")
    children = _children(project / session_id, began / 1000 if isinstance(began, (int, float)) and began > 0 else None, now)
    if children:
        out["children"] = children
    return out
