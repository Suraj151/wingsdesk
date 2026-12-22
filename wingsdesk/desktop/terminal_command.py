"""Install the desktop command for the current Unix user, preserving previous launchers."""
import os
from pathlib import Path
import shlex
import stat
import subprocess
import tempfile

from wingsdesk import former_name

HEADER = "#!/bin/sh\n# WingsDesk desktop launcher v1\n"


def _launcher(root, python):
    return HEADER + f"""set -eu
app={shlex.quote(str(root))}
python={shlex.quote(str(python))}
if [ ! -d "$app" ] && [ -d "$app.previous" ]; then  # an update was cut off right here
    mv "$app.previous" "$app"
    if [ -d "$app.new/.tools" ]; then mv "$app.new/.tools" "$app/.tools"; fi
fi
if [ ! -x "$python" ] || [ ! -f "$app/desktop.py" ]; then
    echo 'WingsDesk is incomplete. Run the desktop installer again.' >&2
    exit 1
fi
cd "$app"
case "${{1-}}" in
    open|start) shift ;;
    update) shift; exec "$python" "$app/install_desktop.py" --download "$@" ;;
    uninstall) exec "$python" "$app/uninstall_desktop.py" ;;
    status|stop|claude|codex) exec "$python" -m wingsdesk.desktop.terminal_command "$1" ;;
esac
exec "$python" "$app/desktop.py" "$@"
"""


def _previous(path):
    if not os.path.lexists(path):
        return None
    info = path.lstat()
    if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_size <= 65536:
        body = path.read_bytes()
        if body.startswith(HEADER.encode()) or (
            f'base="$HOME/.local/share/{path.name}"'.encode() in body
            and b"systemd-run" in body and b"tmux attach-session" in body
            and b"launch_settings.py" in body
        ):
            return body
    raise FileExistsError(f"An unrelated command exists at {path}. Move it aside and retry installation.")


def install(root, python):
    """Return the new command. Only call for an installed desktop, after its startup check."""
    folder = Path.home() / ".local/bin"
    folder.mkdir(parents=True, exist_ok=True)
    command, old = folder / "wingsdesk", folder / former_name.NAME
    body = _launcher(root, python).encode()
    current = _previous(command)
    try:
        legacy = _previous(old)
    except FileExistsError:
        legacy = None  # An unrelated command under the old name belongs to its author.
    if current != body:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
            temp = Path(out.name)
            out.write(body)
            out.flush()
            os.fchmod(out.fileno(), 0o700)
            os.fsync(out.fileno())
        try:
            if current is not None:
                _archive(command, current)
                os.replace(temp, command)
            else:
                os.link(temp, command)
        finally:
            temp.unlink(missing_ok=True)
    else:
        command.chmod(0o700)
    if legacy is not None:
        _archive(old, legacy)
        old.unlink()
    return command


def _archive(path, body):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-before-install-", delete=False) as out:
        out.write(body)
        out.flush()
        os.fsync(out.fileno())
    print(f"Previous command saved at {out.name}. To undo, restore it as {path} and make it executable.")


def running(data):
    """Probe the desktop lock without starting or focusing another window."""
    from wingsdesk.desktop.install_app import held

    return held(Path(data), ".desktop/instance.lock")


def manage(action, data):
    if action == "status":
        from wingsdesk.desktop.agents import live_instances
        print("WingsDesk desktop", "running" if running(data) else "stopped")
        for name, row in sorted(live_instances(data).items()):
            if row.get("state") == "active":
                print(name, "active")
        return 0
    if action == "stop":
        if not running(data):
            print("The desktop is already stopped.")
            return 0
        for name in ("confirm-quit", "show-window"):
            (data / ".desktop" / name).touch()
        print("Confirm Quit in the WingsDesk window.")
        return 0
    if action in ("claude", "codex"):
        from wingsdesk.desktop import terminal
        try:
            command = terminal.attach_command(data, terminal.target(data, action))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"No verified {action} terminal. Open Agents and start {action} first.") from exc
        env = os.environ.copy()
        env.pop("TMUX", None)
        env.pop("TMUX_PANE", None)
        os.execvpe(command[0], command, env)
    return 2


if __name__ == "__main__":
    import sys
    from wingsdesk import paths
    try:
        sys.exit(manage(sys.argv[1] if len(sys.argv) == 2 else "", paths.current().data))
    except (OSError, RuntimeError) as error:
        sys.exit(f"WingsDesk could not complete the command. {error}")
