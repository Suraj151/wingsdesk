"""Help → Repair WingsDesk…: go back to a restore point, start fresh, or copy a report. Also shown when the app can't open."""
import contextlib
import json
import logging
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import time

from wingsdesk import former_name, paths, restore

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("wingsdesk.desktop")
SAVE_AFTER = 30  # seconds of a working app before it counts as a good start


def place(data=None, root=ROOT, home=None):
    """Works without config.toml being readable."""
    home = Path(home or Path.home())
    where = paths.current(root)
    data = Path(data or os.environ.get("WINGSDESK_DATA_DIR") or where.data)
    if data.resolve() != where.data.resolve():
        return restore.Place(None, data, None, home)  # an extra window works in a project
    room = next((p for p in (where.data / "desktop-room", home / ".local/state/wingsdesk/room")
                 if p.is_dir() and not p.is_symlink()), None)
    return restore.Place(where.config, data, room, home, where.backups)


def when(path):
    stamp = path.name.removeprefix("before-")[:15]
    return time.strftime("%A, %d %B %Y, %H:%M", time.strptime(stamp, "%Y%m%d-%H%M%S"))


def keep_good_start(server, stop, where=None, wait=SAVE_AFTER):
    """Runs beside the window. A start counts as good once the chat has answered for a while."""
    from wingsdesk.desktop.main import is_chat
    if stop.wait(wait) or not is_chat(server.port, server.data):
        return None
    try:
        point = restore.save(where or place(server.data))
        log.info("Restore point saved" if point else "No restore point: a file can't be read")
        return point
    except Exception:
        log.exception("Could not save a restore point")


def report(where, error=""):
    """Plain text for a person who helps. No messages, settings' values, keys or user names."""
    def git(*args):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=3).stdout.strip()
        return ""
    version = ""
    with contextlib.suppress(OSError):
        version = (ROOT / "VERSION").read_text("utf-8").strip()
    broken = restore.broken(where)
    lines = [f"WingsDesk {version} {git('rev-parse', '--short=10', 'HEAD')}".strip(),
             f"{platform.system()} {platform.release()}, Python {platform.python_version()}",
             f"Problem: {error or 'none given'}", f"Files that can't be read: {', '.join(broken) or 'none'}",
             f"Restore points: {len(restore.points(where))}"]
    from wingsdesk.server.config import desktop_tools
    with contextlib.suppress(Exception):
        lines.append("Programs found: " + (", ".join(sorted(desktop_tools())) or "none"))
    with contextlib.suppress(OSError):
        lines += ["", "Last starts:", *(where.data / ".desktop/lifecycle.log").read_text("utf-8", "replace").splitlines()[-25:]]
    text = "\n".join(lines).replace(str(Path.home()), "~")
    user = Path.home().name
    return re.sub(rf"(?<![\w-]){re.escape(user)}(?![\w-])", "<user>", text) if len(user) > 2 else text


class Busy(Exception):
    pass


def run(where, work, server=None):
    """Do this while no server uses the data, then start our own server again, also after an error."""
    owned = server is not None and server.child is not None
    if owned:
        server.close()
    try:
        with former_name.only_server(where.data, 5 if owned else 1) as alone:
            if not alone:
                raise Busy("Another WingsDesk server is using this data. Close the other WingsDesk windows, "
                           "choose WingsDesk → Quit… and open the app again. Then repair it.")
            return work()
    finally:
        if owned:
            server.stopping = threading.Event()
            server.start()


def went_back(value):
    """Explain which reminders are missing even when the next startup is clean."""
    from wingsdesk import channel_name
    from wingsdesk.server.expectations import task_destination

    names, lost, folder = value
    if not names and not lost:
        return "Nothing had to change: the settings are the same as at that time."
    lines = ["Went back. Changed: " + ", ".join(names) + "."] if names else []
    for name in lost:
        path = folder / name
        if name == "data/expectations.json":
            lines.append("Local task reminders could not be recovered. Several channels may be affected.")
        elif name.startswith("data/task-ledgers/") and not name.endswith("-numbers.json"):
            where = "for an unidentified channel"
            try:
                channel, _, job = task_destination(path, json.loads(path.read_text("utf-8")))
                if channel_name.JOINABLE.fullmatch(channel):
                    where = f"for #{channel}" + (f" (job {job})" if job else "")
            except (ValueError, OSError, RecursionError):
                pass  # The file may be too damaged to identify its channel.
            lines.append(f"Task reminders {where} could not be recovered.")
        else:
            lines.append(f"No readable copy of {name} was available. WingsDesk starts without it.")
        lines.append(f"Original file kept at {path}")
    if names:
        lines.append(f"The files from before are in {folder}.")
    return "\n".join(lines)


def show(parent, where, error="", server=None, done=None):
    """Returns True if something was repaired and the app should open again. `done` reloads a running app."""
    from qtpy import QtCore, QtGui, QtWidgets as W
    from wingsdesk.desktop.theme import Dialog, MessageBox
    dialog = Dialog(parent)
    dialog.setWindowTitle("Repair WingsDesk")
    dialog.setMinimumWidth(520)
    layout = W.QVBoxLayout(dialog)
    layout.setContentsMargins(20, 18, 20, 16)
    layout.setSpacing(12)
    outcome = []

    def text(words):
        label = W.QLabel(words)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    broken = restore.broken(where)
    if error:
        text(error)
    text(("These files can't be read: " + ", ".join(broken) + ".") if broken else "WingsDesk can read all of its own files.")
    text("Your project folders and files are never changed. What is replaced is put aside, not deleted.")
    ready, kept = restore.points(where), restore.set_aside(where)
    buttons = []

    class Result(QtCore.QObject):
        finished = QtCore.Signal(object, str)
    result = Result(dialog)

    def act(title, question, work, said):
        box = MessageBox
        if box.question(dialog, title, question, box.StandardButton.Yes | box.StandardButton.Cancel,
                        box.StandardButton.Cancel) != box.StandardButton.Yes:
            return
        for button in buttons:
            button.setEnabled(False)
        status.setText("Working…")
        outcome.append(said)

        def go():
            try:
                value, problem = run(where, work, server), ""
            except Exception as exc:
                log.exception("Repair failed")
                value, problem = None, str(exc) or type(exc).__name__
            result.finished.emit(value, problem)
        threading.Thread(target=go, name="repair", daemon=False).start()

    def finish(value, problem):
        said = outcome.pop()
        status.setText("")
        for button in buttons:
            button.setEnabled(True)
        if problem:
            MessageBox.warning(dialog, "Repair WingsDesk", problem)
            return
        MessageBox.information(dialog, "Repair WingsDesk", said(value) + (
            "" if done else " WingsDesk opens again now."))
        dialog.accept()
        if done:
            done()
    result.finished.connect(finish, QtCore.Qt.ConnectionType.QueuedConnection)

    def row(words, label, click, enabled=True, chooser=None):
        text(words)
        line = W.QHBoxLayout()
        if chooser is not None:
            line.addWidget(chooser, 1)
        button = W.QPushButton(label)
        button.setAutoDefault(False)
        button.setEnabled(enabled)
        button.clicked.connect(click)
        line.addWidget(button)
        if chooser is None:
            line.addStretch(1)
        layout.addLayout(line)
        if enabled:
            buttons.append(button)
        return button

    running = " Agents lose the chat for a moment." if server else ""
    choice = W.QComboBox()
    choice.setAccessibleName("Restore point")
    for point in ready:
        choice.addItem(when(point), point)
    if not ready:
        choice.addItem("No restore point yet")
        choice.setEnabled(False)

    row("Go back to settings that worked. Messages, jobs and rules stay as they are, unless their file is broken.", "Go back…",
        lambda: act("Go back?", f"Use the settings from {choice.currentText()}?{running}",
                    lambda p=choice.currentData(): restore.go_back(where, p), went_back), bool(ready), choice)
    row("Start fresh with an empty chat and no agent settings. You can undo this here.", "Start fresh…",
        lambda: act("Start fresh?", "Put all channels, messages, jobs, rules, links to workspaces and agent settings aside and "
                    f"begin empty?{running}", lambda: restore.start_fresh(where),
                    lambda folder: f"WingsDesk is empty now. Everything from before is in {folder}."
                    if folder else "There was nothing to put aside."))
    fresh = next((p for p in kept if any(p.glob("data/wingsdesk_log.jsonl"))), None)
    if fresh:
        row(f"Undo the fresh start of {when(fresh)}.", "Bring back…",
            lambda: act("Bring everything back?", f"Use the chat and settings from before the fresh start again? "
                        f"What was made since then is put aside.{running}", lambda: restore.undo_fresh(where, fresh),
                        lambda _: "Everything from before is back."))

    status = W.QLabel("")
    layout.addWidget(status)
    end = W.QHBoxLayout()
    layout.addLayout(end)

    def copy():
        W.QApplication.clipboard().setText(report(where, error))
        status.setText("Report copied. It has no messages and no keys.")

    def folder():
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(where.data)))
    for label, click in (("Copy report", copy), ("Open data folder", folder)):
        button = W.QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(click)
        end.addWidget(button)
    end.addStretch(1)
    close = W.QPushButton("Close")
    close.setDefault(True)
    close.clicked.connect(dialog.reject)
    end.addWidget(close)
    buttons.append(close)
    stay = dialog.reject
    dialog.reject = lambda: None if outcome else stay()  # not while it works
    return dialog.exec() == Dialog.DialogCode.Accepted


def open_again():
    """A new start with the same options: this process has already loaded the old state."""
    subprocess.Popen([sys.executable, *sys.orig_argv[1:]], cwd=os.getcwd(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
