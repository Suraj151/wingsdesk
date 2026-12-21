"""One-time Claude account-copy review. Keep account names off the web bridge."""
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
import os

from wingsdesk import paths
from wingsdesk.agents.claude_command import is_claude_command

NOTICE = "Claude needs an account choice. Review the session before continuing."
TITLE = "This session belongs to another account"
_EMAIL = r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+"
_MARK = r"[❯›>→➜]"
_MENU = re.compile(
    rf"Started as (?P<old>{_EMAIL}) Logged in as (?P<new>{_EMAIL}) "
    rf"(?P<exit>{_MARK} )?Exit Claude Code "
    rf"(?P<login>{_MARK} )?Change login "
    rf"(?P<copy>{_MARK} )?Copy to (?P=new) and continue "
    rf"(?P<always>{_MARK} )?Continue, and don['’]t ask again for (?P=old) (?:→|->) (?P=new) "
    r"enter to confirm [·•] esc to exit")


@dataclass(frozen=True, repr=False)
class Choice:
    old: str
    new: str
    index: int


def parse(screen):
    before, title, body = screen[-4000:].rpartition(TITLE)
    if not title or before.split("\n")[-1].strip():
        return None
    match = _MENU.fullmatch(" ".join(body.split()))
    if not match or match["old"] == match["new"]:
        return None
    selected = [i for i, label in enumerate(("exit", "login", "copy", "always")) if match[label]]
    if len(selected) != 1:
        return None
    return Choice(match["old"], match["new"], selected[0])


def visible(screen):
    tail = " ".join(screen[-3000:].split())
    return (TITLE in tail and "Change login" in tail and "Copy to " in tail
            and tail.endswith("esc to exit"))


class Target:
    def __init__(self, directory, name):
        from wingsdesk.desktop.agents import live_instances, control_path
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
            raise ValueError
        self.directory, self.name = Path(directory), name
        self.row = live_instances(directory).get(name, {})
        if self.row.get("base") != "claude" or self.row.get("state") != "active":
            raise ValueError
        self.ticket = control_path(directory, self.row["token"]).with_suffix(".sessions")
        self.nonce = self.ticket.read_bytes()
        if not self.nonce or self.ticket.is_symlink():
            raise ValueError
        self.marker = self.ticket.with_suffix(".pane")
        self.record = self.marker.read_bytes()
        nonce, _, owner = self.record.partition(b" ")
        if (self.marker.is_symlink() or nonce != self.nonce
                or not re.fullmatch(rb"\d+ \$\d+ %\d+ \d+", owner)):
            raise ValueError
        self.pane = owner.split()[2].decode("ascii")
        self.identity = owner.decode("ascii")
        self.binary = shutil.which("tmux") or str(paths.ROOT / ".tools/bin/tmux")
        self.env = os.environ.copy()
        try:
            if self.identify() == self.identity:
                return
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        self.env.pop("TMUX", None)
        self.env.pop("TMUX_PANE", None)
        self.env["TMUX_TMPDIR"] = str(self.directory.resolve() / "tmux-claude")
        if self.identify() != self.identity:
            raise ValueError

    def run(self, *args):
        return subprocess.run([self.binary, *args], env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=True, timeout=1).stdout.decode("utf8", "replace").strip()

    def identify(self):
        identity = self.run("display-message", "-p", "-t", self.pane,
                            "#{pid} #{session_id} #{pane_id} #{pane_pid} #{pane_current_command} #{pane_dead} #{pane_in_mode}")
        match = re.fullmatch(r"(\d+ \$\d+ %\d+ (\d+)) (\S+) 0 0", identity)
        if not match or not is_claude_command(match[3], int(match[2])):
            raise ValueError
        return match[1]

    def read(self):
        from wingsdesk.desktop.agents import live_instances
        if (self.marker.is_symlink() or self.marker.read_bytes() != self.record
                or self.ticket.is_symlink() or self.ticket.read_bytes() != self.nonce
                or any(self.ticket.with_suffix(s).exists() for s in (".stop", ".switch"))
                or live_instances(self.directory).get(self.name) != self.row
                or self.identify() != self.identity):
            raise ValueError
        return parse(self.run("capture-pane", "-p", "-J", "-t", self.pane))

    def key(self, key):
        self.run("send-keys", "-t", self.pane, key)


def copy_once(target, initial, trusted):
    """Navigate only the validated menu. Never confirm the persistent choice."""
    expected = initial
    while trusted() and target.read() == expected:
        if expected.index == 2:
            if trusted() and target.read() == expected:
                target.key("Enter")
                return "sent"
            break
        direction = 1 if expected.index < 2 else -1
        target.key("Down" if direction == 1 else "Up")
        following = Choice(expected.old, expected.new, expected.index + direction)
        for _ in range(10):
            time.sleep(.05)
            current = target.read()
            if current != expected:
                break
        if current != following:
            break
        expected = following
    return "changed"


def confirm(parent, name, choice):
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import MessageBox
    box = MessageBox(parent)
    box.setWindowTitle("Claude account changed")
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    box.setText(f"Copy @{name}’s conversation to the signed-in account?")
    box.setInformativeText(f"Started as    {choice.old}\nSigned in as    {choice.new}\n\n"
        "The new account will receive the conversation, which may include private code and messages. "
        "This applies only to this prompt. To change login or exit, use the terminal.")
    copy = box.addButton("Copy and continue once", box.ButtonRole.AcceptRole)
    cancel = box.addButton("Leave in terminal", box.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is copy


def review(ui, name, trusted):
    from concurrent.futures import Future
    try:
        bridge = getattr(ui, "stop_bridge", None)
        if not bridge or getattr(getattr(ui, "room_server", None), "guest", False) or not trusted():
            return "unavailable"
        target = Target(ui.data_dir, name)
        choice = target.read()
        if not choice:
            return "unavailable"
        future = Future()
        bridge.account.emit(name, choice, future)
        if not future.result(timeout=120):
            return "cancelled"
        return copy_once(target, choice, trusted)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unavailable"


def active_prompt(directory, name):
    from wingsdesk.desktop.agents import live_instances, control_path
    row = live_instances(directory).get(name, {})
    if row.get("base") != "claude":
        return None
    path = control_path(directory, row["token"]).with_suffix(".pane")
    if not path.exists():
        return None
    try:
        target = Target(directory, name)
        return target.run("capture-pane", "-p", "-J", "-t", target.pane)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
