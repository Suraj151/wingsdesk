#!/usr/bin/env python3
"""Claude Code PermissionRequest hook -> WingsDesk owner panel (opt-in).

Claude Code runs this when it is about to show a permission dialog. It sends
the request to the private owner panel (owner_panel.py, 127.0.0.1:8312) and
waits for the owner's answer:

  allow -> tells Claude Code to allow this one request
  deny  -> tells Claude Code to deny it, with the owner's feedback
  anything else (defer, timeout, panel down, not paired, bad reply)
        -> prints nothing, so Claude Code shows its normal terminal prompt

One exception needs no answer: reading through WingsDesk's own tools (reads_only), in the dedicated room
and only when the owner allowed chat access. The server still checks what the agent may read.

It fails closed: no answer from the owner never becomes an approval. It never
grants more than the single request (no rule or mode changes), and it never
sends terminal input.

What the owner sees: the tool name, working directory and inputs. Redacted requests
cannot be allowed from the panel. Nothing is stored.
"""
from __future__ import annotations

import json
import http.client
import os
import time
import subprocess
import argparse
import secrets
import hmac
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

PANEL = "http://127.0.0.1:8312"
KEY = Path.home() / ".local/state/wingsdesk/owner-session.key"
WAIT_SECONDS = 305  # the panel answers within its own 300 s (5 min) deadline
MAX_STDIN = 1024 * 1024
MAX_DETAIL = 400

_SECRET = re.compile(
    r"(?i)((?:token|password|passwd|secret|api[_-]?key|bearer|credential|authorization)\S*\s*[:=]?\s*)\S+"
    r"|[A-Za-z0-9_\-]{32,}"
)
_TEST_NAME = re.compile(r"test_(?:[a-z]{1,16}_){2,}[a-z]{1,16}")


def _redact(match):
    # Only exempt readable unittest names in a definition or qualified test path.
    # A bare underscore is common in keys, including keys without digits.
    name = match.group()
    if not match.group(1) and _TEST_NAME.fullmatch(name):
        start = match.start()
        text = match.string
        if (text.endswith("def ", 0, start) and text.startswith("(", match.end())) or text.endswith("tests.", 0, start):
            return name
    return "[masked]"


_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _mask(text: str) -> str:
    text = _CTRL.sub(" ", text)
    text = _SECRET.sub(_redact, text)
    return text[:MAX_DETAIL]


def summary(tool: str, tool_input) -> str:
    """Short, owner-visible description of what the tool would do."""
    if not isinstance(tool_input, dict):
        return tool
    for key in ("command", "file_path", "notebook_path", "path", "url", "pattern"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return _mask(value.strip())
    return tool


def _exchange(body):
    # Only the paired local process may return a decision. No proxy or redirect.
    connection = http.client.HTTPConnection("127.0.0.1", 8312, timeout=WAIT_SECONDS)
    try:
        key = KEY.read_bytes()
        if len(key) != 32:
            return None
        nonce = secrets.token_hex(24)
        sig = hmac.digest(key, nonce.encode() + body, "sha256").hex()
        connection.request("POST", "/request", body,
                           {"Content-Type": "application/json", "X-Nonce": nonce, "X-Signature": sig})
        response = connection.getresponse()
        if response.status != 200:
            return None
        raw = response.read(65536)
        expected = hmac.digest(key, nonce.encode() + raw, "sha256").hex()
        if not hmac.compare_digest(expected, response.getheader("X-Reply", "")):
            return None
        return json.loads(raw)
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def review_program():
    root = Path(__file__).resolve().parents[2]
    binary = root / ".tools/desktop-qt" / ("Scripts/pythonw.exe" if os.name == "nt" else "bin/python")
    script = root / "wingsdesk/desktop/review.py"
    if sys.platform.startswith("linux") and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        return None
    if binary.is_file() and script.is_file():
        return [str(binary), "-I", "-B", str(script)]


def review_locally(program, provider, tool, detail, deadline):
    remaining = deadline - time.monotonic()
    if remaining < 2:
        return None
    payload = json.dumps(dict(provider=provider, tool=tool, detail=detail, deadline=deadline))
    try:
        result = subprocess.run(program, input=payload.encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=remaining, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    if time.monotonic() >= deadline:
        return None
    return {b"allow": {"decision": "allow"}, b"deny": {"decision": "deny"}}.get(result.stdout.strip())


def ask_panel(tool: str, detail: str, opener=None, provider="claude", *, review=False) -> dict | None:
    body = json.dumps({"provider": provider, "tool": tool[:128], "detail": detail, "review": review}).encode()
    if opener is None:
        reply = _exchange(body)
        return reply if isinstance(reply, dict) else None
    req = urllib.request.Request(
        PANEL.rstrip("/") + "/request",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener(req, timeout=WAIT_SECONDS) as resp:
            if resp.status != 200:
                return None
            reply = json.loads(resp.read(64 * 1024))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return reply if isinstance(reply, dict) else None


def decision_output(reply: dict | None) -> dict | None:
    """Claude Code hook output for the owner's answer; None means 'ask in the terminal'."""
    if not reply:
        return None
    answer = reply.get("decision")
    if answer == "allow":
        decision = {"behavior": "allow"}
    elif answer == "deny":
        feedback = reply.get("feedback")
        message = "Denied by the owner in WingsDesk."
        if isinstance(feedback, str) and feedback.strip():
            message += " Owner feedback: " + _CTRL.sub(" ", feedback.strip())[:1000]
        decision = {"behavior": "deny", "message": message}
    else:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


READ_TOOLS = {"mcp__wingsdesk__chat_team_work", "mcp__wingsdesk__chat_read_review"}
WORKSPACE_TOOL = "mcp__wingsdesk__chat_workspace"
# Everything else asks, new actions too: change, copy, ask, answer, once, always, ask_again. "list" asks as well: it can tell
# the channel about this computer's folders, and members that access ended (WorkspaceAccess.view).
READ_ACTIONS = {"files", "read", "changes", "diff", "find", "search", "versions", "compare", "discussion"}


def _data_dir():
    from wingsdesk import paths
    return paths.current(Path(__file__).resolve().parents[2]).data


def reads_only(tool, tool_input, cwd, provider):
    """Is this only reading with WingsDesk's own tools, where the owner allowed chat access?"""
    if tool == WORKSPACE_TOOL:
        action = tool_input.get("action") if isinstance(tool_input, dict) else None
        if not isinstance(action, str) or action not in READ_ACTIONS:
            return False
    elif tool not in READ_TOOLS:
        return False
    if not isinstance(cwd, str) or not cwd:
        return False
    try:
        from wingsdesk.agents.launch_settings import room_chat_args
        return bool(room_chat_args(_data_dir(), cwd, provider))  # the same consent and room as the chat tools
    except Exception:
        return False  # can't be read: the owner is asked


def main(stdin=None, stdout=None, opener=None, provider="claude") -> int:
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout
    try:
        data = json.loads(stdin.read(MAX_STDIN))
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("hook_event_name") != "PermissionRequest":
        return 0
    tool = data.get("tool_name")
    if not isinstance(tool, str) or not tool:
        return 0
    if reads_only(tool, data.get("tool_input"), data.get("cwd"), provider):
        stdout.write(json.dumps(decision_output({"decision": "allow"})))
        return 0
    detail = json.dumps({"cwd": data.get("cwd"), "tool_input": data.get("tool_input")},
                        ensure_ascii=True, indent=2)
    if len(detail) > 64000 or len(tool) > 128:
        return 0  # Never approve a truncated action.
    masked = _SECRET.sub(_redact, detail)
    deadline = time.monotonic() + 300
    hidden = "[masked]" in masked
    program = review_program() if hidden else None
    reply = ask_panel(tool, masked, opener, provider, review=bool(program))
    if hidden and reply:
        if reply.get("decision") == "allow":
            return 0  # No approval on the basis of a partial preview.
        if reply.get("decision") == "review" and program:
            reply = review_locally(program, provider, tool, detail, deadline)
    out = decision_output(reply)
    if out is not None:
        stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("codex", "claude"), default="claude")
    sys.exit(main(provider=parser.parse_args().provider))
