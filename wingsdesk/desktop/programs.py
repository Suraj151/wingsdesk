"""Which programs of one installation are running: windows, chat servers and agents. Read only.

Files that are being replaced must not be in use, and the locks and lists in the data folder don't show everything: an agent
that is still starting, a server whose window crashed, another window with its own data folder.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple

KINDS = {"desktop.py": "window", "run.py": "server", "wrapper.py": "agent"}
API_AGENT = "wingsdesk.agents.wrapper_api"
_WINDOWS = ("Get-CimInstance Win32_Process | Where-Object CommandLine | "
            "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")


class Program(NamedTuple):
    pid: int
    kind: str
    agent: str = ""
    data: str = ""   # only if it was started for another data folder
    port: int = 0


def _linux():
    for folder in Path("/proc").iterdir():
        if folder.name.isdecimal():
            try:
                if folder.stat().st_uid == os.getuid() and (raw := (folder / "cmdline").read_bytes()):
                    parent = int((folder / "stat").read_bytes().rpartition(b")")[2].split()[1])
                    yield int(folder.name), parent, [os.fsdecode(a) for a in raw.rstrip(b"\0").split(b"\0")], os.readlink(folder / "cwd")
            except OSError:
                continue  # it has just ended


def _others():
    """The arguments come as one text, so a program is known by its full path only."""
    if os.name == "nt":
        text = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS],
                              capture_output=True, timeout=30, check=True).stdout.decode("utf-8", "replace")
        rows = json.loads(text)
        yield from ((r["ProcessId"], r["ParentProcessId"], r["CommandLine"], "") for r in (rows if isinstance(rows, list) else [rows]))
        return
    text = subprocess.run(["ps", "-xww", "-o", "pid=,ppid=,command="], capture_output=True, timeout=10, check=True).stdout
    for line in text.decode("utf-8", "replace").splitlines():
        pid, parent, command = line.split(None, 2) if len(line.split(None, 2)) == 3 else (0, 0, "")
        yield int(pid), int(parent), command, ""


def _match(app, command, cwd):
    """(kind, the text after the program's file) or None."""
    if isinstance(command, str):
        for name, kind in KINDS.items():
            if found := re.search(re.escape(str(app / name)) + r'"?(?=\s|$)', command):
                return kind, command[found.end():]
        return None
    folders = (app, app.with_name("app.previous"))  # replaced under a running program: its folder has the new name
    if command[1:3] == ["-m", API_AGENT] and Path(cwd) in folders:
        return "agent", command[3:]
    for i, arg in enumerate(command[1:4], 1):
        if Path(arg).name in KINDS:
            return (KINDS[Path(arg).name], command[i + 1:]) if Path(cwd, arg).parent in folders else None
    return None


def _option(rest, name):
    if isinstance(rest, str):
        found = re.search(rf'\s"?{name}"?[= ]"?(.+?)"?(?=\s+"?--[a-z]|\s*$)', rest)
        return found[1] if found else ""
    for i, arg in enumerate(rest):
        if arg == name and i + 1 < len(rest):
            return rest[i + 1]
        if arg.startswith(name + "="):
            return arg.partition("=")[2]
    return ""


def running(app, rows=None):
    """The programs that run from this folder, or None if this computer doesn't say."""
    try:
        rows = list(rows if rows is not None else _linux() if sys.platform == "linux" else _others())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None
    found = {}
    for pid, parent, command, cwd in rows:
        match = _match(Path(app), command, cwd)
        if match and pid != os.getpid():
            kind, rest = match
            words = rest.replace('"', ' ').split() if isinstance(rest, str) else rest
            port = _option(rest, "--port")
            found[pid] = parent, Program(pid, kind, words[0] if kind == "agent" and words else "",
                                         _option(rest, "--data-dir"), int(port) if port.isdecimal() else 0)
    # Python of a Windows environment starts itself once more, and a program that starts another is seen twice for a moment.
    return [p for parent, p in found.values() if not (parent in found and found[parent][1][1:] == p[1:])]
