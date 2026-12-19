"""Which terminals belong to this room's agents, and how to show one. terminal_window.py is the window.

Only the owner's keyboard reaches a terminal: no call here or there takes text from the chat page, an agent or a member.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess

from wingsdesk.server.config import desktop_tools
from wingsdesk.desktop.agents import control_path, in_window, live_instances

_ID = "#{pid} #{session_id} #{pane_id} #{pane_pid} #{pane_current_command} #{pane_dead} #{pane_in_mode}"


@dataclass(frozen=True, repr=False)
class Target:
    name: str
    provider: str
    token: str
    nonce: bytes
    identity: bytes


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
    # The last figure: somebody reads back in the terminal.
    expected = [selected.identity + b" " + selected.provider.encode() + b" 0 " + mode for mode in (b"0", b"1")]
    env = os.environ.copy()

    def ask(what):
        return subprocess.run([tmux, "display-message", "-p", "-t", pane, what], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, timeout=1, check=True).stdout.strip()

    try:
        found = ask(_ID) in expected
    except (OSError, subprocess.SubprocessError):
        found = False
    if not found:
        env.pop("TMUX", None)
        env.pop("TMUX_PANE", None)
        env["TMUX_TMPDIR"] = str(Path(directory).resolve() / ("tmux-" + selected.provider))
        if ask(_ID) not in expected:
            raise ValueError
    # Named here: a terminal program may not pass our environment on.
    socket = ask("#{socket_path}").decode()
    if not Path(socket).is_absolute() or ask(_ID) not in expected or selected != target(directory, selected.name):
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
