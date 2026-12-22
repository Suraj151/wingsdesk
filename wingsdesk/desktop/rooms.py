"""Native room recovery and server lifecycle actions. Never exposed to page scripts."""
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from wingsdesk import former_name
from wingsdesk.desktop import APP_ID


class StartupError(Exception):
    pass


class Conflict(StartupError):
    def __init__(self, message, tag=None, separate=True):
        super().__init__(message)
        self.tag = tag
        self.separate = separate


def choose(conflict):
    from qtpy import QtWidgets, QtWebEngineWidgets  # initialize WebEngine before QApplication
    from wingsdesk.desktop.theme import MessageBox
    global _app
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([APP_ID])
    from wingsdesk.desktop.ui import widen_dialogs
    widen_dialogs(_app)
    box = MessageBox()
    box.setWindowTitle("WingsDesk")
    box.setText("Choose a room")
    box.setInformativeText(str(conflict))
    role = box.ButtonRole
    options = {}
    if conflict.tag:
        options[box.addButton("Use Running Room", role.AcceptRole)] = "reuse"
    if conflict.separate:
        options[box.addButton("Start Separately", role.ActionRole)] = "separate"
    options[box.addButton("Retry", role.ActionRole)] = "retry"
    cancel = box.addButton(box.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return options.get(box.clickedButton())


def recover(server, conflict, ask=choose):
    from wingsdesk.desktop import main as desktop
    action = ask(conflict)
    if action == "reuse" and conflict.tag:
        # Confirm the same room is still there after the user decides.
        if not desktop.is_chat(server.port, expected_tag=conflict.tag):
            raise desktop.StartupError("The running room changed. Reopen WingsDesk to choose again.")
        server.guest = True
        return True
    if action == "retry" or (action == "separate" and conflict.separate):
        if action == "separate":
            for base in range(18200, 48200, 1000):
                if not any(desktop.listening(p) for p in (base, base+1, base+100)):
                    os.environ.update(WINGSDESK_PORT=str(base+100),
                                      WINGSDESK_MCP_HTTP_PORT=str(base),
                                      WINGSDESK_MCP_SSE_PORT=str(base+1))
                    server.port, server.mcp = base+100, (base, base+1)
                    server.url = f"http://127.0.0.1:{server.port}/?desktop=1"
                    break
            else:
                raise desktop.StartupError("No free local ports found. Close an unused room and try again.")
        return "again"
    return False


UNIT = former_name.service_unit("server")


def managed_pid(port):
    """Only control our named user service if its process owns this loopback listener."""
    if sys.platform != "linux" or port != 8300:
        return None
    try:
        raw = subprocess.check_output(
            ["systemctl", "--user", "show", UNIT, "-p", "MainPID", "--value"],
            text=True, timeout=3, stderr=subprocess.DEVNULL).strip()
        if not raw.isdecimal() or int(raw) <= 1:
            return None
        proc = Path("/proc") / raw
        if proc.stat().st_uid != os.getuid():
            return None
        sockets = {"socket:[" + row[9] + "]" for line in Path("/proc/net/tcp").read_text().splitlines()[1:]
                   if len(row := line.split()) > 9 and row[1] == f"0100007F:{port:04X}" and row[3] == "0A"}
        for fd in (proc / "fd").iterdir():
            try:
                if os.readlink(fd) in sockets:
                    return int(raw)
            except FileNotFoundError:
                continue
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def control(server, restart):
    from wingsdesk.desktop import main as desktop
    if server.child is not None:
        server.close()
        if restart:
            server.stopping = threading.Event()
            if any(desktop.listening(p) for p in (server.port, *server.mcp)):
                raise desktop.StartupError("The ports are still busy. Reopen the app to choose a room.")
            server.start()
        return
    if not server.service_pid or managed_pid(server.port) != server.service_pid:
        raise desktop.StartupError("Server ownership changed. Reopen WingsDesk before trying again.")
    subprocess.run(["systemctl", "--user", "restart" if restart else "stop", UNIT],
                   check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if restart:
        for _ in range(100):
            if desktop.is_chat(server.port, None if server.guest else server.data):
                pid = managed_pid(server.port)
                if pid and all(desktop.listening(p) for p in server.mcp):
                    server.service_pid = pid
                    return
            time.sleep(0.15)
        raise desktop.StartupError("The service restarted but chat or MCP is unavailable. Reopen WingsDesk.")


def add_controls(menu, ui):
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import MessageBox
    server = getattr(ui, "room_server", None)
    if server is None:
        return
    parent = ui.window.native
    sub = menu.addMenu("Server")
    ui.server_menu = sub
    owned = server.child is not None
    label = "Started by this app" if owned else "User service" if server.service_pid else "External server"
    sub.addAction(f"{label} · port {server.port}").setEnabled(False)
    if not owned and not server.service_pid:
        sub.addAction("Manage in the app that started this server").setEnabled(False)
        return

    class Result(QtCore.QObject):
        done = QtCore.Signal(bool, str)

        @QtCore.Slot(bool, str)
        def finish(self, restart, error):
            ui.server_busy = False
            sub.setEnabled(True)
            if error:
                MessageBox.warning(parent, "WingsDesk server", error)
            elif restart:
                parent.webview.reload()
            else:
                threading.Thread(target=ui.quit, daemon=True).start()

    result = Result(parent)
    result.done.connect(result.finish)
    ui.server_result = result
    def request(restart):
        if getattr(ui, "server_busy", False):
            return
        box = MessageBox
        title = "Restart Server" if restart else "Stop Server and Quit"
        detail = ("Chat will reconnect. Pair again for approvals." if restart else
                  "The desktop will close. Other clients will lose chat until the server starts again.")
        if box.question(parent, title + "?", f"{label} on port {server.port}.\n"
                        "This disconnects everyone in this room, including agents. Save unsent text first.\n" +
                        detail, box.StandardButton.Yes | box.StandardButton.Cancel,
                        box.StandardButton.Cancel) != box.StandardButton.Yes:
            return
        ui.server_busy = True
        sub.setEnabled(False)
        def work():
            try:
                control(server, restart)
            except Exception as exc:
                result.done.emit(restart, str(exc))
            else:
                result.done.emit(restart, "")
        threading.Thread(target=work, name="room-control", daemon=False).start()

    sub.addAction("Restart Server…", lambda: request(True))
    # A server that this app started stops with Quit anyway: one way out is enough.
    if not owned:
        sub.addAction("Stop Server and Quit…", lambda: request(False))
