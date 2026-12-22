"""Start an agent without a terminal window, and bring its terminal up only if it needs the owner.

What it says on the way is kept in a private log and shown if it can't start. An agent that doesn't come to its input
line soon has a question, for example to sign in or to trust the folder: then the app's Terminals window opens on it.
"""
import os
from pathlib import Path
import subprocess
import time

from qtpy import QtCore

from wingsdesk.desktop.agents import ROOT, live_instances
from wingsdesk.desktop.terminal import targets

READY = 12    # seconds after its terminal is there
SLOW = 60     # nothing at all was seen by then: the owner is told, and it goes on


def waits_for_input(provider, screen):
    """Is the agent at its input line, with no menu or question in front?"""
    from wingsdesk.approvals import requests, terminal_asks
    return requests.visible_request(provider, screen) in (None, requests.LIMIT_NOTICE) and terminal_asks.ready(provider, screen)


def asks(provider, screen):
    from wingsdesk.approvals import requests
    return requests.visible_request(provider, screen) not in (None, requests.LIMIT_NOTICE)


def screen_of(directory, target):
    from wingsdesk.desktop.terminal import attach_command
    command = attach_command(directory, target)  # verifies whose terminal it is
    tmux, socket, pane = command[0], command[3], target.identity.split()[2].decode("ascii")
    return subprocess.run([tmux, "-S", socket, "capture-pane", "-p", "-t", pane], capture_output=True, timeout=2,
                          check=True).stdout.decode("utf-8", "replace")


def _log(path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    return os.open(path, flags, 0o600)


class BackgroundStart(QtCore.QObject):
    def __init__(self, ui, provider, command):
        super().__init__()
        self.ui, self.provider, self.seen = ui, provider, None
        self.told = self.asked = False
        self.before = set(live_instances(ui.data_dir))
        self.log = Path(ui.data_dir) / f"{provider}-start.log"
        out = _log(self.log)
        try:
            self.process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True,
                                            env=dict(os.environ, TERM="xterm-256color", COLORTERM="truecolor"))
        finally:
            os.close(out)
        self.began = time.monotonic()
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.look)
        self.timer.start(700)

    def finish(self):
        self.timer.stop()
        self.ui.starting.discard(self)

    def look(self):
        if self.ui.quitting:
            return self.finish()
        if self.process.poll() is not None:
            self.finish()
            return self.failed()
        new = next((t for t in targets(self.ui.data_dir) if t.provider == self.provider and t.name not in self.before), None)
        now = time.monotonic()
        if new is None:
            if now - self.began > SLOW and not self.told:
                self.told = True
                self.tell(f"{self.provider.capitalize()} is taking longer than usual to start.",
                          "WingsDesk keeps waiting. Its terminal opens by itself if it needs you.", wait=False)
            return
        if not self.seen:   # it has a terminal again: what an earlier one said last is of no use now
            from wingsdesk.desktop.terminal import forget_ended
            try:
                forget_ended(self.ui.data_dir, self.provider)
            except OSError:
                pass
        self.seen = self.seen or now
        try:
            screen = screen_of(self.ui.data_dir, new)
        except (OSError, ValueError, subprocess.SubprocessError):
            screen = ""
        before, self.asked = self.asked, asks(self.provider, screen)
        if waits_for_input(self.provider, screen):
            self.finish()
        elif before and self.asked or now - self.seen > READY:  # seen twice: not a screen that only passes by
            self.finish()
            self.ui.stop_bridge.terminal.emit(new.name)

    def failed(self):
        self.tell(f"{self.provider.capitalize()} could not stay running.", "Try again, or choose Help → Repair WingsDesk.")

    def tell(self, title, hint, wait=True):
        from wingsdesk.desktop.theme import MessageBox
        try:
            said = [line.strip() for line in self.log.read_text("utf-8", "replace").splitlines() if line.strip()]
        except OSError:
            said = []
        box = MessageBox(self.ui.window.native)
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setWindowTitle("Agent unavailable" if wait else "Still starting")
        box.setText(title)
        box.setInformativeText(("It said:\n\n" + "\n".join(said[-8:])[-1200:] + "\n\n" if said else "It said nothing so far. ") + hint)
        if not wait:
            self.box = box
            box.setModal(False)
            box.show()
            return
        start = getattr(self.ui, "start_agent", None)
        again = box.addButton("Start again…", MessageBox.ButtonRole.AcceptRole) if start else None
        box.addButton(MessageBox.StandardButton.Close)
        box.exec()
        if again and box.clickedButton() is again:
            start(self.provider)


def start_background(ui, provider, command):
    if not hasattr(ui, "starting"):
        ui.starting = set()
    ui.starting.add(BackgroundStart(ui, provider, command))
