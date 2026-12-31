#!/usr/bin/env python3
"""Opt-in Claude Code telemetry capture for the agent panel.

Two entry points, both reading Claude Code's JSON on stdin:

  claude_telemetry_hook.py statusline [-- <existing statusLine command...>]
      Use as the statusLine command. It records context/usage numbers, then
      runs the existing statusLine command (if given) with the same stdin and
      prints that command's output unchanged, so the visible status line is
      preserved. With no command it prints nothing.

  claude_telemetry_hook.py hook
      Use for the Notification, PreToolUse, PostToolUse, UserPromptSubmit,
      Stop, SessionStart and PreCompact hooks. The last two tell the WingsDesk
      wrapper that the agent may have lost its context. It records whether the session is waiting for a permission
      answer. It always exits 0 with no output, so it never blocks or alters
      a tool call.

Only numbers, enums, timestamps and the tool *name* are stored; never prompts,
messages, tool inputs or paths. Files go to
  $WINGSDESK_CLAUDE_TELEMETRY_DIR (default ~/.local/state/wingsdesk/claude-telemetry)
as <session_id>.json, written atomically.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from wingsdesk.agents.live_model import claude_family

MAX_STDIN = 1024 * 1024
_SID = re.compile(r"[A-Za-z0-9-]{1,80}")
_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def telemetry_dir() -> Path:
    env = os.environ.get("WINGSDESK_CLAUDE_TELEMETRY_DIR")
    return Path(env) if env else Path.home() / ".local/state/wingsdesk/claude-telemetry"


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def _epoch(value):
    """Unix seconds from seconds, milliseconds or an ISO string."""
    n = _num(value)
    if n is not None:
        return int(n / 1000) if n > 1e11 else int(n)
    if isinstance(value, str):
        from datetime import datetime

        try:
            return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def _pct_left(block):
    """Remaining percent from a usage block, whichever field Claude Code sends."""
    if not isinstance(block, dict):
        return None
    for key in ("remaining_percentage", "remaining_percent"):
        n = _num(block.get(key))
        if n is not None:
            return max(0.0, min(100.0, float(n)))
    for key in ("used_percentage", "used_percent", "utilization"):
        n = _num(block.get(key))
        if n is not None:
            n = n * 100 if key == "utilization" and n <= 1 else n
            return max(0.0, min(100.0, 100.0 - float(n)))
    return None


def statusline_fields(data: dict) -> dict:
    out: dict = {}
    model = data.get("model")
    model_id = model.get("id") if isinstance(model, dict) else None
    if claude_family(model_id):
        out["active_model"] = model_id
    ctx = data.get("context_window")
    if isinstance(ctx, dict):
        size = _num(ctx.get("context_window_size"))
        if size:
            out["capacity"] = int(size)
        left = _pct_left(ctx)
        if left is not None:
            out["context_left"] = round(left, 1)
    limits = data.get("rate_limits")
    if isinstance(limits, dict):
        week = limits.get("seven_day")
        left = _pct_left(week)
        if left is not None:
            out["weekly_left"] = round(left, 1)
        if isinstance(week, dict):
            reset = _epoch(week.get("resets_at"))
            if reset:
                out["reset"] = reset
        session = limits.get("five_hour")
        left = _pct_left(session)
        if left is not None:
            out["session_left"] = round(left, 1)
            reset = _epoch(session.get("resets_at")) if isinstance(session, dict) else None
            if reset:
                out["session_reset"] = reset
    if isinstance(limits, dict):
        # Names only, to see which limit windows Claude Code reports (e.g. per-model weekly).
        out["seen_limit_keys"] = sorted(k for k in limits if isinstance(k, str) and _NAME.fullmatch(k))[:20]
        windows = {}
        for k, v in limits.items():
            if isinstance(k, str) and _NAME.fullmatch(k) and isinstance(v, dict):
                used = _pct_left(v)
                if used is not None:
                    windows[k] = round(100.0 - used, 1)
        if windows:
            out["limits_used"] = dict(list(windows.items())[:10])
    # Key names only (no values): lets the panel report which fields exist.
    out["seen_keys"] = sorted(k for k in data if isinstance(k, str) and _NAME.fullmatch(k))[:40]
    return out


def hook_fields(data: dict, now: float) -> dict | None:
    event = data.get("hook_event_name")
    if event == "PostModelSwitch":
        model = data.get("to_model")
        if not data.get("agent_id") and claude_family(model):
            return {"active_model": model}
        return None
    if event == "StopFailure":
        # Never persist raw error details, response text or unrecognized values.
        kind = data.get("error")
        state = {"rate_limit": "limited", "usage_limit": "limited",
                 "authentication_failed": "signin", "billing_error": "billing"}.get(
                     kind if isinstance(kind, str) else "", "failed")
        return {"failure": state, "failed_at": int(now), "waiting": None, "waiting_since": None}
    if event == "Notification":
        if data.get("notification_type") == "elicitation_dialog":
            return {"waiting": "question", "waiting_since": int(now)}
        if data.get("notification_type") == "auth_success":
            return {"failure": None, "failed_at": None}
        if data.get("notification_type") == "permission_prompt":
            return {"waiting": "permission", "waiting_since": int(now)}
        return None
    if event == "PreToolUse":
        tool = data.get("tool_name")
        return {"last_tool": tool if isinstance(tool, str) and _NAME.fullmatch(tool) else None}
    if event in ("UserPromptSubmit", "Stop"):
        return {"waiting": None, "waiting_since": None, "failure": None, "failed_at": None}
    if event in ("PostToolUse", "PostToolUseFailure", "SubagentStop"):
        return {"waiting": None, "waiting_since": None}
    return None


def context_lost(data: dict) -> None:
    """SessionStart (startup, resume, clear, compact) or PreCompact: the agent may have lost what WingsDesk told it.
    Leave one word where its wrapper looks (WINGSDESK_CONTEXT_FLAG), so the next prompt brings the full context."""
    event = data.get("hook_event_name")
    if event not in ("SessionStart", "PreCompact"):
        return
    flag = os.environ.get("WINGSDESK_CONTEXT_FLAG", "")
    if not flag.endswith(".context-lost"):
        return
    source = data.get("source") if event == "SessionStart" else "precompact"
    word = source if source in ("startup", "resume", "clear", "compact", "precompact") else "compact"
    try:
        Path(flag).write_text(word, "ascii")
    except OSError:
        pass


def _session_id(data: dict) -> str | None:
    sid = data.get("session_id")
    return sid if isinstance(sid, str) and _SID.fullmatch(sid) else None


def record(sid: str, fields: dict, now: float, folder: Path | None = None) -> None:
    folder = folder or telemetry_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sid}.json"
    try:
        current = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(current, dict):
            current = {}
    except (OSError, ValueError):
        current = {}
    for key, value in fields.items():
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    current["updated"] = int(now)
    # Usage figures carry their own timestamp, so unrelated hook events
    # (tool use, prompts) never make an old weekly figure look fresh.
    # Each window has its own freshness: a context-only refresh never
    # makes an older weekly or 5-hour figure look current.
    for stamp, keys in (("model_updated", ("active_model",)),
                        ("context_updated", ("capacity", "context_left")),
                        ("weekly_updated", ("weekly_left", "reset")),
                        ("session_updated", ("session_left", "session_reset"))):
        if any(fields.get(k) is not None for k in keys):
            current[stamp] = int(now)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(current, f)
    os.replace(tmp, path)


def _read_stdin() -> tuple[bytes, dict]:
    raw = sys.stdin.buffer.read(MAX_STDIN)
    try:
        data = json.loads(raw)
    except ValueError:
        data = {}
    return raw, data if isinstance(data, dict) else {}


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    raw, data = _read_stdin()
    now = time.time()
    sid = _session_id(data)
    try:
        if sid and mode == "statusline":
            record(sid, statusline_fields(data), now)
        if mode == "hook":
            context_lost(data)
        if sid and mode == "hook":
            fields = hook_fields(data, now)
            if fields:
                record(sid, fields, now)
                directory = os.environ.get("WINGSDESK_CLAUDE_MODEL_DIR")
                if (directory and data.get("hook_event_name") == "PostModelSwitch"
                        and data.get("source") in ("command", "picker") and "requested_model" in data):
                    from wingsdesk.agents.launch_settings import remember_claude, models
                    choice = data["requested_model"]
                    allowed = models("claude")
                    if choice is None:  # Explicit default in the model-switch protocol.
                        choice = "default"
                    elif choice == "":
                        choice = claude_family(data.get("to_model"))
                    elif isinstance(choice, str) and choice not in allowed:
                        choice = claude_family(choice) or claude_family("claude-" + choice)
                    if choice in allowed:
                        try:
                            remember_claude(directory, choice)
                        except ValueError:
                            pass  # Leave invalid permission settings untouched.
    except OSError:
        pass  # telemetry must never break the CLI
    if mode == "statusline" and "--" in argv:
        cmd = argv[argv.index("--") + 1:]
        if cmd:
            try:
                done = subprocess.run(cmd, input=raw, capture_output=True, timeout=10)
                sys.stdout.buffer.write(done.stdout)
            except (OSError, subprocess.TimeoutExpired):
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
