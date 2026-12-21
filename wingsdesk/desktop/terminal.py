"""Which terminals belong to this room's agents, and how to show one. terminal_window.py is the window.

Only the owner's keyboard reaches a terminal: no call here or there takes text from the chat page, an agent or a member.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from wingsdesk.server.config import desktop_tools
from wingsdesk.desktop.agents import control_path, in_window, live_instances

_ID = "#{pid} #{session_id} #{pane_id} #{pane_pid} #{pane_dead}"


@dataclass(frozen=True, repr=False)
class Target:
    name: str
    provider: str
    token: str
    nonce: bytes
    identity: bytes


@dataclass(frozen=True)
class Ended:
    """An agent that closed twice right after its start and is not started again: what it said last."""
    name: str
    provider: str
    time: int
    screen: str


def ended(directory):
    from wingsdesk.agents.wrapper_unix import last_screen_path
    found = []
    for provider in ("claude", "codex"):
        path = last_screen_path(directory, provider)
        try:
            if path.is_symlink() or path.stat().st_size > 65536:
                continue
            raw = json.loads(path.read_text("utf-8"))
            found.append(Ended(provider, provider, int(raw["time"]), str(raw["screen"])))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def forget_ended(directory, provider):
    from wingsdesk.agents.wrapper_unix import last_screen_path
    last_screen_path(directory, provider).unlink(missing_ok=True)


def target(directory, name, rows=None):
    row = (live_instances(directory) if rows is None else rows).get(name, {})
    if row.get("state") != "active" or row.get("base") not in ("claude", "codex"):
        raise ValueError
    ready = control_path(directory, row["token"])
    ticket, marker = ready.with_suffix(".sessions"), ready.with_suffix(".pane")
    if (any(p.is_symlink() or not p.is_file() or p.stat().st_size > 256
            for p in (ready, ticket, marker))
            or any(ready.with_suffix(s).exists() for s in (".stop", ".switch"))):
        raise ValueError
    nonce, _, owner = marker.read_bytes().partition(b" ")
    if (not re.fullmatch(rb"[0-9a-f]{32}", nonce) or ticket.read_bytes() != nonce
            or not re.fullmatch(rb"\d+ \$\d+ %\d+ \d+", owner)):
        raise ValueError
    return Target(name, row["base"], row["token"], nonce, owner)


def attach_command(directory, selected):
    """The tmux command that shows the verified agent's terminal. Ending it leaves the agent running."""
    tmux = desktop_tools().get("tmux") or shutil.which("tmux")
    if not tmux or selected != target(directory, selected.name):
        raise ValueError
    session, pane = (part.decode("ascii") for part in selected.identity.split()[1:3])

    def matches(info):
        # The wrapper wrote down which tmux server, session, pane and process are its agent's. The name of the program says
        # nothing more and changes with updates. Whoever types for the owner (messages, permissions, compact) also checks that.
        return info == selected.identity + b" 0"

    env = os.environ.copy()

    def ask(what):
        return subprocess.run([tmux, "display-message", "-p", "-t", pane, what], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, timeout=1, check=True).stdout.strip()

    try:
        found = matches(ask(_ID))
    except (OSError, subprocess.SubprocessError):
        found = False
    if not found:
        env.pop("TMUX", None)
        env.pop("TMUX_PANE", None)
        env["TMUX_TMPDIR"] = str(Path(directory).resolve() / ("tmux-" + selected.provider))
        if not matches(ask(_ID)):
            raise ValueError
    # Named here: a terminal program may not pass our environment on.
    socket = ask("#{socket_path}").decode()
    if not Path(socket).is_absolute() or not matches(ask(_ID)) or selected != target(directory, selected.name):
        raise ValueError
    return [str(tmux), "-u", "-S", socket, "attach-session", "-t", session]


def open_outside(directory, selected):
    """The agent's terminal in the system's own terminal program."""
    cmd, flags = in_window(["env", "-u", "TMUX", "-u", "TMUX_PANE", *attach_command(directory, selected)])
    subprocess.Popen(cmd, creationflags=flags, start_new_session=os.name != "nt", stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def targets(directory):
    rows, found = live_instances(directory), []
    for name in sorted(rows):
        try:
            found.append(target(directory, name, rows))
        except (ValueError, OSError):
            continue
    return found
