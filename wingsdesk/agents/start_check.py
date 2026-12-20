"""Before an agent starts: find settings that would stop it, and repair them where that is safe.

Only files in the app's own agents' folder are ever changed, and a file is put aside, never deleted.
Putting one aside can only take permissions away, so the agent asks more often, never less.
A project folder and the owner's own agent settings are named in the message and left alone.
"""
from itertools import count
import json
import os
from pathlib import Path
import subprocess
import time

from wingsdesk import former_name, paths

SETTINGS = {"codex": ".codex/config.toml", "claude": ".claude/settings.local.json"}


def own_room(folder, root, home=None):
    """Is this the folder the app made for its agents, and not one of the owner's projects?"""
    folder = Path(folder).resolve()
    rooms = [paths.current(root).data / "desktop-room", *(s / "room" for s in former_name._states(home or Path.home()))]
    return any(room.is_dir() and room.resolve() == folder for room in rooms)


def _codex_problem(command, args, folder, env):
    """What Codex itself says about its settings, or "". It starts no session and sends no message."""
    flags, rest = [], iter(args)
    for arg in rest:
        if arg == "--no-daemon":
            flags.append(arg)
        elif arg in ("-c", "--config"):
            flags += [arg, next(rest, "")]
    try:
        done = subprocess.run([command, *flags, "mcp", "list"], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""  # not an answer about the settings: let the agent start and speak for itself
    said = done.stderr.decode("utf-8", "replace").strip()
    return said[:600] if done.returncode and "config" in said.lower() else ""


def _claude_problem(folder):
    path = Path(folder) / SETTINGS["claude"]
    try:
        if not isinstance(json.loads(path.read_text("utf-8")), dict):
            return f"{path} has no settings in it"
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        return f"{path}: {exc}"
    return ""


def _put_aside(path):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    kept = next(p for n in count() if not os.path.lexists(
        p := path.with_name(f"{path.name}.broken-{stamp}" + (f"-{n}" if n else ""))))
    path.rename(kept)
    return kept


def check(provider, command, args, folder, env, root, home=None):
    """(can it start, what to tell the owner). Repairs at most: the former name, then the file put aside."""
    if provider not in SETTINGS:
        return True, []
    look = (lambda: _codex_problem(command, args, folder, env)) if provider == "codex" else (lambda: _claude_problem(folder))
    problem = look()
    if not problem:
        return True, []
    name, path = provider.capitalize(), Path(folder) / SETTINGS[provider]
    said = [f"{name} can't read its settings:", *("  " + line for line in problem.splitlines() if line.strip())]
    if not own_room(folder, root, home) or path.is_symlink() or not path.is_file():
        return False, said + ["Nothing was changed, because these settings are your own. Correct the file named above, then start again."]
    kept = None
    try:
        # Check global settings before rewriting any room-specific names.
        if provider == "codex":
            kept = _put_aside(path)
            try:
                outside = look()
            finally:
                kept.rename(path)
                kept = None
            if outside:
                return False, said + ["Nothing was changed, because the fault is not in WingsDesk's own file. Correct the file named above, then start again."]
        if former_name._rewrite(path, former_name._tables(former_name._chat_tools, False) if provider == "codex" else former_name._chat_tools) and not look():
            return True, [f"Repaired: {name}'s settings still had the app's former name. A copy of them is kept."]
        kept = _put_aside(path)
        if look():
            kept.rename(path)
            return False, said + [f"Could not repair {path}. Check the settings above before starting again."]
    except OSError as exc:
        where = f" The saved file is at {kept}." if kept else ""
        return False, said + [f"Could not repair {path}: {exc}.{where} Check folder permissions and free space, then try again."]
    return True, said + [f"Repaired: WingsDesk put its settings for {name} aside and starts without them.",
                         f"  Kept as {kept}", f"  {name} may ask for permission more often until they are set up again."]
