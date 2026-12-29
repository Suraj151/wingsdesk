"""Locally confirmed actions for an idle managed tmux pane."""
from pathlib import Path
import os
import re
import secrets
import subprocess
import tempfile
import time


def idle(ui, name, token):
    from wingsdesk.desktop.agents import live_instances
    row = live_instances(ui.data_dir).get(name, {})
    return (ui.snapshot.ok and row.get("token") == token and row.get("base") in ("codex","claude")
            and any(a.name == name and a.state == "idle" for a in ui.snapshot.agents))


def submit(ui, name, token, ticket, nonce, mode=None, *, model=None):
    """Run on the API worker, never block the Qt event loop."""
    if not idle(ui, name, token):
        return "busy"
    if ticket.is_symlink() or ticket.read_text("ascii") != nonce:
        return "unavailable"
    key = secrets.token_hex(16)
    request = ticket.with_suffix(".model" if model else ".permissions" if mode else ".compact")
    if model:
        mode = model
    payload = nonce + ":" + key + (":" + mode if mode else "")
    reply = ticket.with_suffix("." + key)
    fd, temp = tempfile.mkstemp(dir=ticket.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(payload)
        os.link(temp, request)
    finally:
        Path(temp).unlink(missing_ok=True)
    try:
        for _ in range(160 if mode else 60):
            time.sleep(.1)
            if reply.is_file() and not reply.is_symlink():
                value = reply.read_text("ascii")
                if not value:
                    continue
                return value if value in ("sent", "busy", "unavailable", "confirm") else "unconfirmed"
        return "unconfirmed"
    finally:
        if request.exists() and not request.is_symlink():
            if request.read_text("ascii") == payload:
                request.unlink(missing_ok=True)
        reply.unlink(missing_ok=True)


def consume(ticket, callback, *, permissions=False, model=False):
    request = ticket.with_suffix(".model" if model else ".permissions" if permissions else ".compact")
    if not request.is_file() or request.is_symlink():
        return
    try:
        if request.stat().st_size > (146 if model else 100) or time.time() - request.stat().st_mtime > 4:
            return
        nonce, key, *args = request.read_text("ascii").split(":")
        if len(args) != int(permissions or model) or (permissions and not re.fullmatch("[a-zA-Z0-9_-]{1,32}", args[0])):
            return
        if not re.fullmatch("[0-9a-f]{32}", nonce) or nonce != ticket.read_text("ascii") or not re.fullmatch("[0-9a-f]{32}", key):
            return
        outcome = callback(*args)
        with ticket.with_suffix("." + key).open("x", encoding="ascii") as out:
            out.write(outcome)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    finally:
        request.unlink(missing_ok=True)


def compact_pane(identity, provider):
    return send_slash(identity, provider, "/compact")


def send_slash(identity, provider, command):
    """Only a verified empty CLI input. Never submit an existing draft or answer a menu."""
    from wingsdesk.agents.claude_command import is_claude_command
    from wingsdesk.agents.wrapper_unix import _owned_pane
    from wingsdesk.approvals.requests import parse_prompt
    if command != "/compact" and (command != "/permissions" or provider != "codex"):
        from wingsdesk.agents.live_model import command as model_command
        from wingsdesk.agents.claude_launch import MODELS
        if not command or command not in (model_command(provider, m) for m in MODELS):
            return "unavailable"
    pane = _owned_pane(identity)
    if not pane or provider not in ("codex", "claude"):
        return "unavailable"

    def tmux(*args):
        return subprocess.run(["tmux", *args], capture_output=True, check=True,
                              timeout=.75).stdout.decode("utf-8", "replace")

    def prompt():
        if _owned_pane(identity) != pane:
            return None
        info = tmux("display-message", "-p", "-t", pane,
                    "#{cursor_x} #{cursor_y} #{pane_in_mode} #{pane_dead} #{pane_current_command}").strip().split()
        if len(info) != 5 or info[2:4] != ["0", "0"]:
            return None
        if not (is_claude_command(info[4], int(identity.split()[3])) if provider == "claude" else info[4] == provider):
            return None
        screen = tmux("capture-pane", "-p", "-t", pane)
        lines = screen.splitlines()
        y = int(info[1])
        if (y >= len(lines) or parse_prompt(provider, screen) or
                re.search(r"(?i)esc to (interrupt|cancel)|enter to (select|confirm)", screen[-600:])):
            return None
        marker = "›" if provider == "codex" else "❯"
        line = lines[y]
        if not line.lstrip().startswith(marker):
            return None
        return int(info[0]), line.index(marker) + 2, line.lstrip()[1:].strip()

    before = prompt()
    if not before or before[0] != before[1]:
        return "busy"
    # A placeholder and a draft with the cursor at the start look alike.
    # End moves only within a draft. Never send Enter on text we didn't type.
    tmux("send-keys", "-t", pane, "End")
    time.sleep(.12)
    if prompt() != before:
        return "busy"
    tmux("send-keys", "-t", pane, "-l", command)
    time.sleep(.2)
    after = prompt()
    if not after or after[2] != command or after[0] != after[1] + len(command):
        return "unconfirmed"
    tmux("send-keys", "-t", pane, "Enter")
    return "sent"
