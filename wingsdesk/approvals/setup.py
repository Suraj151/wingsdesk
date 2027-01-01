"""Opt-in local desktop approvals. Never run the checkout as root."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from wingsdesk import former_name, paths, places
from wingsdesk.approvals.owner_setup import setup

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "org.wingsdesk.pair.policy"
DEST = Path("/usr/share/polkit-1/actions") / POLICY.name
# The file an earlier release installed keeps working, so nobody has to enter a password again.
EARLIER = DEST.with_name(former_name.POLICY + ".policy")


def _data():
    try:
        return paths.current(ROOT).data
    except places.RecoveryRequired:  # the start stops with this message anyway
        return ROOT.parent / "data"


MARKER = _data() / "desktop-pairing.json"
ROOM = MARKER.with_name("desktop-room")
FILES = {"codex": ".codex/hooks.json", "claude": ".claude/settings.local.json"}


def installed():
    """The system policy file in use, or None."""
    return next((path for path in (DEST, EARLIER)
                 if path.is_file() and not path.is_symlink() and path.stat().st_uid == 0
                 and not path.stat().st_mode & 0o022 and _known(path, path.read_bytes())), None)


def _known(path, content):
    if path == DEST:
        return content == POLICY.read_bytes()
    return hashlib.sha256(content).hexdigest() in former_name.POLICY_HASHES


def action():
    """The name under which the system asks for the owner's password."""
    return (installed() or DEST).name.removesuffix(".policy")


def install_action():
    if installed():
        return False
    if DEST.is_symlink() or DEST.exists():
        raise SystemExit(f"Different system policy already exists at {DEST}. Left unchanged.")
    subprocess.run(["/usr/bin/pkexec", "/usr/bin/install", "-o", "root", "-g", "root",
                    "-m", "0644", str(POLICY), str(DEST)], check=True)
    if not installed():
        raise SystemExit("Could not verify installed action")
    return True


def enroll(room):
    # New installations own only a dedicated, ignored room. Never edit a
    # parent directory, an existing project, or global CLI configuration.
    if room.is_symlink() or room.parent.is_symlink():
        raise ValueError("Refusing linked room")
    room.mkdir(mode=0o700, parents=True, exist_ok=True)
    saved = {}
    try:
        for name, relative in FILES.items():
            path = room / relative
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("Refusing linked hook file")
            before = path.read_bytes() if path.exists() else None
            setup(room, name)
            saved[relative] = [None if before is None else before.decode(), path.read_text()]
    except Exception:
        restore(room, saved)
        raise
    return saved


def restore(room, saved):
    for relative in FILES.values():
        if relative not in saved:
            continue
        path = room / relative
        before, after = saved[relative]
        if room.is_symlink() or path.parent.is_symlink() or path.is_symlink():
            raise ValueError("Refusing linked hook file")
        if not path.exists():
            continue
        if path.read_text() != after:
            raise ValueError(f"Changed since setup. Review before removing {path}")
    for relative in FILES.values():
        if relative not in saved:
            continue
        path = room / relative
        before, after = saved[relative]
        if not path.exists():
            continue
        if before is None:
            path.unlink()
        else:
            path.write_bytes(before.encode())


def available():
    """In-app approvals need a regular Linux desktop user with polkit (pkexec and pkcheck)."""
    return (sys.platform.startswith("linux") and os.getuid() != 0
            and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
            and all(Path("/usr/bin", exe).is_file() for exe in ("pkexec", "pkcheck")))


def enable(chat_access=False):
    """Enable in-app approvals after the user's explicit consent (setup window or terminal).

    Writes the room hooks, installs the system authentication action (pkexec asks for the
    password) and records the marker. Any failure restores the room hooks. Never called
    without consent; never called by --no-launch or unattended installs."""
    if MARKER.exists():
        return False
    if MARKER.is_symlink() or MARKER.parent.is_symlink():
        raise ValueError("Refusing linked setup metadata")
    MARKER.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    hooks = enroll(ROOM)
    try:
        created = install_action()
        with MARKER.open("x") as stream:
            json.dump(dict(hooks=hooks, created_policy=created, chat_access=bool(chat_access),
                           chat_access_asked=True), stream)
    except BaseException:
        restore(ROOM, hooks)
        raise
    return True


def refresh_alerts():
    """Update only a previously enrolled, unchanged room. Preserve uninstall history."""
    if MARKER.is_symlink() or MARKER.parent.is_symlink():
        raise ValueError("Refusing linked setup metadata")
    if not MARKER.is_file():
        return False
    state = json.loads(MARKER.read_text())
    key = FILES["claude"]
    path = ROOM / key
    if ROOM.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Refusing linked room settings")
    _, previous = state["hooks"][key]
    if path.read_text() != previous:
        raise ValueError("Claude settings changed since setup. Leaving them untouched.")
    config = json.loads(previous)
    from wingsdesk.approvals.owner_setup import add_notifications
    # Use the original enrolled interpreter, even when updating from another Python.
    import shlex
    notification = None
    for entry in config["hooks"].get("Notification", []):
        hooks = entry.get("hooks", [])
        if entry.get("matcher") != "permission_prompt" or len(hooks) != 1:
            continue
        args = shlex.split(hooks[0].get("command", ""))
        if (len(args) == 4 and args[1:] == ["-B", str(ROOT / "claude_telemetry_hook.py"), "hook"]
                and hooks[0].get("type") == "command" and hooks[0].get("timeout") == 5):
            notification = entry
            break
    if not notification:
        raise ValueError("No managed Claude notification hook found")
    add_notifications(config["hooks"], existing=notification)
    if config == json.loads(previous):
        return False
    new = json.dumps(config, indent=2) + "\n"
    state["hooks"][key][1] = new
    _replace_private(path, new)
    try:
        _replace_private(MARKER, json.dumps(state))
    except BaseException:
        _replace_private(path, previous)
        raise
    return True


def _replace_private(path, text):
    import tempfile
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def set_chat_access(allowed):
    """Turn prompt-free chat, and reading of workspaces the agents may already read, on or off for an existing setup.

    Only the owner runs this (terminal or the setup window). It changes nothing else in the marker;
    agents pick it up for the chat when they next start, for reading workspaces at once. Returns False when desktop approvals are not set up."""
    if MARKER.is_symlink() or MARKER.parent.is_symlink():
        raise ValueError("Refusing linked setup metadata")
    if not MARKER.is_file():
        return False
    state = json.loads(MARKER.read_text())
    state["chat_access"] = bool(allowed)
    state["chat_access_asked"] = True
    tmp = MARKER.with_name(f".{MARKER.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(state, stream)
        os.replace(tmp, MARKER)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return True


def chat_access_unasked():
    """Approvals set up by an older version that never asked about chat access (asked once, then never)."""
    if MARKER.is_symlink() or MARKER.parent.is_symlink() or not MARKER.is_file():
        return False
    try:
        state = json.loads(MARKER.read_text())
    except (OSError, ValueError):
        return False
    # A preserved room keeps its own folder, where the chat-tool flags never apply (launch_settings).
    return (state.get("chat_access") is not True and not state.get("chat_access_asked")
            and not state.get("preserve_room"))


async def start_panel(root):
    if not (paths.current(root).data / "desktop-pairing.json").is_file():
        return None
    if not installed():
        print("Desktop policy unavailable. Using terminal approvals.")
        return None
    try:
        return await asyncio.create_subprocess_exec(
            sys.executable, "-B", str(root / "owner_panel.py"), "--desktop",
            stdin=asyncio.subprocess.DEVNULL)
    except OSError as exc:
        print("Desktop panel unavailable. Using terminal approvals.", exc)
        return None


async def stop_panel(proc):
    if proc and proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), 5)
        except ProcessLookupError:
            pass
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


def main():
    from wingsdesk.server.config import desktop_tools
    desktop_tools()
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--uninstall", action="store_true")
    group.add_argument("--chat-access", choices=("on", "off"),
                       help="let agents use the chat and read workspaces they already have access to without a prompt")
    args = parser.parse_args()
    os.umask(0o077)
    if args.check:
        print("Desktop pairing enabled", MARKER.is_file())
        print("Matching system policy", bool(installed()))
        for name, relative in FILES.items():
            print(name, "room hooks present", (ROOM / relative).is_file())
        print("tmux available", bool(shutil.which("tmux")))
        return
    if not sys.platform.startswith("linux") or os.getuid() == 0:
        sys.exit("Run as a regular Linux desktop user. Other systems can use terminal approvals.")
    if not sys.stdin.isatty():
        sys.exit("Desktop setup requires an interactive terminal.")
    if MARKER.is_symlink() or MARKER.parent.is_symlink():
        sys.exit("Refusing linked setup metadata")
    if args.chat_access:
        if not set_chat_access(args.chat_access == "on"):
            sys.exit("Desktop approvals are not set up. Run this setup first.")
        print(f"Chat access {args.chat_access}. Restart Claude and Codex from the Agents menu to apply it.")
        return
    if args.uninstall:
        if MARKER.exists():
            state = json.loads(MARKER.read_text())
            restore(ROOM, state["hooks"])
            if state["created_policy"] and installed() and input(
                    "Remove shared system policy too? Other clones may use it. [y/N] ").lower() == "y":
                subprocess.run(["/usr/bin/pkexec", "/usr/bin/unlink", str(installed())], check=True)
            MARKER.unlink()
            print("Desktop setup removed. Restart the server and agents.")
        return
    if MARKER.exists():
        print("Already configured. Run with --check to inspect.")
        return
    if not shutil.which("tmux"):
        print("Agent launchers need tmux. Install it with your package manager.")
    if not available():
        print("Desktop authentication unavailable. Use terminal approvals.")
        return
    print("Optional desktop approvals for Codex and Claude on a trusted single-user computer.")
    print("Both agents will start in", ROOM)
    print("Install local approval hooks, Claude telemetry and the system authentication action.")
    print("A paired tab can see command details and answer individual prompts for eight hours.")
    if input("Enable desktop approvals? [y/N] ").strip().lower() != "y":
        print("Keeping terminal approvals.")
        return
    print("Optional chat access lets agents read, send messages including attachments, claim names, join and list people and channels without a prompt.")
    print("They may also read workspaces they already have access to without a prompt. Changing or copying files there is not included.")
    chat_access = input("Allow this for both agents in this room? [y/N] ").strip().lower() == "y"
    enable(chat_access)
    print("Start WingsDesk, trust the room hooks in your CLIs, then select Agents → Owner approvals → Pair.")


if __name__ == "__main__":
    main()
