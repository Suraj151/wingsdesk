"""Native-only, on-demand snapshots of this room's managed terminal panes."""
from concurrent.futures import Future
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

from wingsdesk.server.config import desktop_tools
from wingsdesk.desktop.agents import control_path, in_window, live_instances

_ID = "#{pid} #{session_id} #{pane_id} #{pane_pid} #{pane_current_command} #{pane_dead} #{pane_in_mode}"
_SECRET = re.compile(
    r"(?i)password|passwd|secret|api[ _-]?key|authorization|bearer|credential|cookie|"
    r"private key|(?:access|refresh|session)[ _-]?token|token\s*['\"]?\s*[:=]|"
    r"\b(?:sk-|gh[pousr]_|xox[baprs]-|AKIA)|[a-z0-9_+/=-]{32,}|"
    r"https?://\S*[@?#]|\S+@\S+\.\w+")
_guard = threading.Lock()
_next = 0.


def masked(raw):
    # Do not pass partial secrets to the redactor or let an oversized pane
    # monopolize Python's regex engine.
    if len(raw) > 256 * 1024:
        return "[Snapshot too large. Reduce the terminal size and refresh.]"
    lines = raw.decode("utf-8", "replace").splitlines()
    if any("PRIVATE KEY" in line.upper() for line in lines):
        return "[Private key material hidden]"
    safe = []
    for line in lines[-500:]:
        if len(line) > 1024:
            safe.append("[Long line hidden]")
            continue
        line = "".join(c for c in line if c.isprintable())
        safe.append("[Sensitive line hidden]" if _SECRET.search(line) else line)
    return "\n".join(safe)[-24000:]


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


def connect(directory, selected, scrolled=False):
    """Finds the verified pane. Returns tmux, the pane, `run` for tmux commands and `matches`: is it still that pane?
    `scrolled`: also while somebody reads back in the terminal."""
    tmux = desktop_tools().get("tmux") or shutil.which("tmux")
    if not tmux or selected != target(directory, selected.name):
        raise ValueError
    pane = selected.identity.split()[2].decode("ascii")
    expected = selected.identity + b" " + selected.provider.encode() + b" 0 "
    env = os.environ.copy()

    def run(*args):
        return subprocess.run([tmux, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=env, timeout=1, check=True).stdout

    def matches():
        found = run("display-message", "-p", "-t", pane, _ID).strip()
        return found == expected + b"0" or scrolled and found == expected + b"1"

    try:
        found = matches()
    except (OSError, subprocess.SubprocessError):
        found = False
    if not found:
        env.pop("TMUX", None)
        env.pop("TMUX_PANE", None)
        env["TMUX_TMPDIR"] = str(Path(directory).resolve() / ("tmux-" + selected.provider))
        if not matches():
            raise ValueError
    return tmux, pane, run, matches


def capture(directory, selected):
    _, pane, run, matches = connect(directory, selected)
    raw = run("capture-pane", "-p", "-J", "-t", pane)
    if not matches() or selected != target(directory, selected.name):
        raise ValueError
    return masked(raw)


def open_terminal(directory, selected):
    """Shows the agent's real terminal in a window, next to one that may be open already. Closing it leaves the agent running."""
    tmux, pane, run, matches = connect(directory, selected, scrolled=True)
    # The terminal program may not pass our environment on, so name the socket.
    socket = run("display-message", "-p", "-t", pane, "#{socket_path}").decode().strip()
    if not Path(socket).is_absolute() or not matches() or selected != target(directory, selected.name):
        raise ValueError
    session = selected.identity.split()[1].decode("ascii")
    cmd, flags = in_window(["env", "-u", "TMUX", "-u", "TMUX_PANE", str(tmux), "-S", socket, "attach-session", "-t", session])
    subprocess.Popen(cmd, creationflags=flags, start_new_session=os.name != "nt", stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def snapshot(directory, selected):
    global _next
    if not _guard.acquire(False):
        return "A snapshot is in progress."
    try:
        if time.monotonic() < _next:
            return "Wait a second before refreshing."
        _next = time.monotonic() + 1
        return capture(directory, selected)
    finally:
        _guard.release()


def show_peek(ui, parent):
    from qtpy import QtCore, QtGui, QtWidgets as W
    from wingsdesk.desktop.theme import Dialog
    from wingsdesk.desktop.compact import idle, submit
    if getattr(getattr(ui, "room_server", None), "guest", False):
        return None
    previous = getattr(ui, "_peek_dialog", None)
    if previous is not None:
        previous.raise_()
        previous.activateWindow()
        return previous
    dialog = ui._peek_dialog = Dialog(parent)
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle("Terminal preview")
    area = dialog.screen().availableGeometry()
    dialog.resize(min(760, int(area.width() * .9)), min(460, int(area.height() * .85)))
    layout = W.QVBoxLayout(dialog)
    notice = W.QLabel("This is a picture of the terminal. To type or answer a question, choose Open terminal. "
                      "Common secrets are hidden here, other private text may be visible.")
    notice.setWordWrap(True)
    layout.addWidget(notice)
    picker = W.QComboBox()
    picker.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    layout.addWidget(picker)
    screen = W.QPlainTextEdit()
    screen.setReadOnly(True)
    screen.setLineWrapMode(W.QPlainTextEdit.LineWrapMode.NoWrap)
    screen.setUndoRedoEnabled(False)
    screen.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.NoTextInteraction)
    screen.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.NoContextMenu)
    screen.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
    layout.addWidget(screen)
    bar = W.QHBoxLayout()
    layout.addLayout(bar)
    live, refresh, compact, stop, close = [W.QPushButton(t) for t in ("Open terminal", "Refresh", "Compact…", "Stop…", "Close")]
    for button in (live, refresh, compact, stop, close):
        button.setAutoDefault(False)
        bar.addWidget(button)
    close.setDefault(True)
    close.clicked.connect(dialog.reject)
    bridge = getattr(ui, "stop_bridge", None)
    directory = ui.data_dir
    def discover():
        rows = live_instances(directory)
        available = []
        for name in sorted(rows):
            try:
                available.append(target(directory, name, rows))
            except (ValueError, OSError):
                continue
        return available

    timer = QtCore.QTimer(dialog)
    result = None

    def ready(can_compact=False):
        selected = picker.currentData()
        picker.setEnabled(True)
        refresh.setEnabled(bool(selected))
        live.setEnabled(bool(selected))
        compact.setEnabled(bool(selected and bridge and can_compact))
        stop.setEnabled(bool(selected and bridge))

    def finish():
        nonlocal result
        if result is not None and result.done():
            timer.stop()
            value, can_compact = result.result()
            result = None
            if isinstance(value, list):
                picker.blockSignals(True)
                for item in value:
                    picker.addItem("@" + item.name, item)
                picker.blockSignals(False)
                update()
                return
            screen.setPlainText(value)
            screen.verticalScrollBar().setValue(screen.verticalScrollBar().maximum())
            ready(can_compact)

    def start(operation):
        nonlocal result
        if result is not None:
            return
        for widget in (picker, live, refresh, stop, compact):
            widget.setEnabled(False)
        screen.setPlainText("Working…")
        result = Future()
        selected = picker.currentData()

        def work(future):
            try:
                value = operation()
                can_compact = bool(selected and bridge and idle(ui, selected.name, selected.token))
                future.set_result((value, can_compact))
            except Exception:
                future.set_result(("Unavailable. Reopen Terminal preview to check connected agents.", False))

        threading.Thread(target=work, args=(result,), daemon=True).start()
        timer.start(60)

    def update():
        selected = picker.currentData()
        if selected:
            start(lambda: snapshot(directory, selected))
        else:
            screen.setPlainText("No verified terminals. Start a managed Codex or Claude session.")
            ready()

    def action(is_compact):
        selected = picker.currentData()
        try:
            if selected != target(directory, selected.name):
                raise ValueError
        except (OSError, ValueError):
            screen.setPlainText("Session changed. Reopen Terminal preview.")
            return
        if not is_compact:
            bridge.requested.emit(selected.name, selected.token)
            return
        confirmation = Future()
        bridge.compact.emit(selected.name, selected.token, confirmation)
        if confirmation.done() and confirmation.result():
            ticket = control_path(directory, selected.token).with_suffix(".sessions")
            start(lambda: "Compact request: " + submit(ui, selected.name, selected.token, ticket,
                                                       selected.nonce.decode("ascii")))

    def show_live():
        selected = picker.currentData()
        try:
            open_terminal(directory, selected)
        except (OSError, ValueError, subprocess.SubprocessError):
            screen.setPlainText("The terminal could not be opened. Reopen Terminal preview and try again.")
            return
        dialog.accept()

    def clear():
        timer.stop()
        screen.clear()
        ui._peek_dialog = None

    timer.timeout.connect(finish)
    refresh.clicked.connect(update)
    live.clicked.connect(show_live)
    picker.currentIndexChanged.connect(update)
    compact.clicked.connect(lambda: action(True))
    stop.clicked.connect(lambda: action(False))
    dialog.finished.connect(clear)
    dialog.show()
    start(discover)
    return dialog
