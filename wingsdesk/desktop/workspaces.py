"""Start another desktop room from this installation, never from project code."""
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading

from wingsdesk.desktop.agents import checked_folder

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Workspace:
    project: Path
    state: Path
    ports: tuple[int, int, int]


def _ports(key):
    # Prefer stable ports. Hold all three during the probe. The desktop's
    # existing conflict check handles a race after releasing these sockets.
    start = int(key[:8], 16) % 4000
    for offset in range(32):
        first = 20000 + 3 * ((start + offset) % 4000)
        ports = (first, first + 1, first + 2)
        try:
            with ExitStack() as stack:
                for port in ports:
                    sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                    sock.bind(("127.0.0.1", port))
                return ports
        except OSError:
            continue
    raise ValueError("No free room ports found. Close an unused workspace and try again.")


def _location(project):
    project = checked_folder(Path(project))
    base = Path.home() / ".local" / "state" / "agentchattr" / "workspaces"
    if (base.resolve() != base or base.is_relative_to(project) or project.is_relative_to(base)):
        raise ValueError("Choose a project outside the workspace storage directory.")
    digest = hashlib.sha256(os.fsencode(os.path.normcase(str(project)))).hexdigest()[:20]
    return project, base / digest


def plan(project):
    folder, state = _location(project)
    return Workspace(folder, state, _ports(state.name))


def _prepare(state):
    for folder in (state.parent, state, state / "data", state / "uploads"):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = folder.lstat()
        if (folder.is_symlink() or not folder.is_dir()
                or os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
            raise ValueError("Workspace storage must be a private folder owned by you.")


def launch(room):
    if _location(room.project) != (room.project, room.state):
        raise ValueError("The selected folder changed. Choose it again.")
    _prepare(room.state)
    port, http, sse = room.ports
    cmd = [sys.executable, str(ROOT / "desktop.py"),
           "--data-dir", str(room.state / "data"), "--upload-dir", str(room.state / "uploads"),
           "--port", str(port), "--mcp-http-port", str(http), "--mcp-sse-port", str(sse)]
    env = os.environ.copy()
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    env.update(AGENTCHATTR_WORKSPACE=str(room.project), TMUX_TMPDIR=str(room.state))
    return subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=os.name != "nt",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def position_workspace(window):
    """Leave part of the main window visible even on a small screen."""
    if not os.environ.get("AGENTCHATTR_WORKSPACE") or window.isMaximized() or window.isFullScreen():
        return
    from qtpy import QtWidgets
    # pywebview's window keeps a size in an attribute called "screen", which hides the method.
    area = QtWidgets.QWidget.screen(window).availableGeometry()
    width = min(window.width(), max(window.minimumWidth(), area.width() - 112))
    height = min(window.height(), max(window.minimumHeight(), area.height() - 112))
    window.resize(width, height)
    dx, dy = max(0, area.width() - width), max(0, area.height() - height)
    window.move(area.x() + max(0, min(dx - 8, dx // 2 + 40)), area.y() + max(0, min(dy - 8, dy // 2 + 40)))


def show_workspaces(ui, parent):
    """Choose an existing project. desktop.Instance focuses an already open room."""
    from qtpy import QtCore, QtWidgets as W
    from wingsdesk.desktop.theme import FileDialog, MessageBox
    if getattr(getattr(ui, "room_server", None), "guest", False):
        return
    path = FileDialog.getExistingDirectory(parent, "Open project workspace")
    if not path:
        return
    try:
        room = plan(path)
        if ui is not None and Path(ui.data_dir).resolve() == room.state / "data":
            MessageBox.information(parent, "Workspace", "This workspace is already open here.")
            return
        box = MessageBox(parent)
        box.setWindowTitle("Open workspace")
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(f"Open {room.project.name} in a separate window?")
        box.setInformativeText(
            f"Project folder for new agents\n{room.project}\n\n"
            "The current window and agents stay open. Each workspace has its own chat and uploads. "
            "Use the terminal for approvals. No agent starts automatically.\n\n"
            "Choose the same folder again to return to this workspace.")
        port, http, sse = room.ports
        box.setDetailedText(f"Storage: {room.state}\nProposed chat port: {port}\nMCP ports: {http}, {sse}")
        go = box.addButton("Open workspace", box.ButtonRole.AcceptRole)
        cancel = box.addButton(box.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is go:
            child = launch(room)
            # Reap the second invocation even when it only focuses an existing room.
            threading.Thread(target=child.wait, daemon=True).start()
    except (OSError, ValueError) as exc:
        MessageBox.warning(parent, "Could not open workspace", str(exc))
