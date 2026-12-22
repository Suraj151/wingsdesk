"""What Quit does with the agents this app started (owner idea #1094, design in QUIT-STOPS-AGENTS.md).

- X only hides the window (ui.py). Quit is the decision point and runs this flow on its own thread.
- Sessions "launched by this app" are registry instances that have this app's stop control file.
- Each session is checked with quit_activity.check_activity (Codex's busy check). Anything but "idle" counts as busy.
- All idle, nothing unsaved, no team hosted: each exact session is checked again right before it is stopped, then the
  app quits without a question.
- Otherwise one dialog: Stop agents and quit / Keep running in background / Cancel (Cancel is the default and Esc).
- A stop that fails keeps the choice open and names the agent: Try again / Keep running in background / Cancel.
- A session that turns busy or appears during an automatic stop brings the dialog back.

The dialog itself is drawn by the caller (`ask`), so the decisions here are tested without a window.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from wingsdesk.desktop import quit_activity

STOP, KEEP, CANCEL, RETRY, QUIT = "stop", "keep", "cancel", "retry", "quit"
STATES = ("idle", "busy", "unknown")
UNSAVED = "Text in the open workspace is not saved yet and would be lost."
HOSTING = "This computer hosts a team room: quitting disconnects your teammates."


@dataclass(frozen=True)
class Check:
    name: str
    token: str
    state: str
    reason: str


@dataclass
class Result:
    stopped: list = field(default_factory=list)
    failed: list = field(default_factory=list)    # (Check, reason)
    changed: list = field(default_factory=list)   # Check that is no longer idle, or new during quit


@dataclass(frozen=True)
class Dialog:
    text: str
    details: tuple
    buttons: tuple   # (key, label); the first is the destructive one
    default: str = CANCEL


def app_sessions(directory):
    """(name, token) of every live session this app started: only those have a stop control file."""
    from wingsdesk.desktop.agents import control_path, live_instances
    out = []
    for name, row in sorted(live_instances(directory).items()):
        ready = control_path(directory, row["token"])
        if ready.is_file() and not ready.is_symlink():
            out.append((name, row["token"]))
    return out


def stop_session(directory, name, token):
    """'' when the stop was requested, else a short reason. Never asks: the person already chose."""
    from wingsdesk.desktop.agents import request_stop
    return request_stop(directory, name, token, lambda: True)


def still_live(directory, name, token):
    from wingsdesk.desktop.agents import live_instances
    return live_instances(directory).get(name, {}).get("token") == token


class QuitFlow:
    def __init__(self, directory, client, *, activity=quit_activity, sessions=app_sessions, stop=stop_session,
                 live=still_live, wait=10.0, sleep=time.sleep, clock=time.monotonic):
        self.directory, self.client, self.activity = directory, client, activity
        self.sessions, self.stop, self.live = sessions, stop, live
        self.wait, self.sleep, self.clock = wait, sleep, clock

    def snapshot(self):
        try:
            snap = self.activity.room_snapshot(self.client)
        except Exception:
            return None
        return snap if isinstance(snap, dict) else None

    def check(self, name, token, snap):
        if snap is None:
            return Check(name, token, "unknown", "room status could not be read")
        try:
            state, reason = self.activity.check_activity(self.directory, name, token, snap)
        except Exception:
            return Check(name, token, "unknown", "status check failed")
        state = state if state in STATES else "unknown"
        reason = " ".join(str(reason or "").split())[:160] or ("idle" if state == "idle" else "status unknown")
        return Check(name, token, state, reason)

    def assess(self):
        """Fresh checks of every session this app started, and whether a team room is hosted here."""
        snap = self.snapshot()
        hosting = bool(snap and snap.get("hosting"))
        try:
            sessions = self.sessions(self.directory)
        except Exception:
            sessions = []
        return [self.check(n, t, snap) for n, t in sessions], hosting

    def _gone(self, name, token):
        deadline = self.clock() + self.wait
        while True:
            try:
                if not self.live(self.directory, name, token):
                    return True
            except Exception:
                pass
            if self.clock() >= deadline:
                return False
            self.sleep(0.25)

    def stop_all(self, checks, *, force):
        """Stop each exact session after a fresh check right before it. `force`: the person chose to stop busy
        agents too, so only the session's identity must still match. Sessions that appear meanwhile are reported."""
        result = Result()
        for c in checks:
            if not self.live(self.directory, c.name, c.token):
                result.stopped.append(c)   # already ended by itself
                continue
            now = self.check(c.name, c.token, self.snapshot())
            if not force and now.state != "idle":
                result.changed.append(now)
                continue
            error = self.stop(self.directory, c.name, c.token)
            if error:
                result.failed.append((now, error))
            elif not self._gone(c.name, c.token):
                result.failed.append((now, f"it did not stop within {self.wait:g} seconds"))
            else:
                result.stopped.append(c)
        known = {(c.name, c.token) for c in checks}
        try:
            fresh = [s for s in self.sessions(self.directory) if s not in known]
        except Exception:
            fresh = []
        result.changed += [Check(n, t, "busy", "started while quitting") for n, t in fresh]
        return result


def agent_dialog(checks, *, hosting=False, unsaved=False, owns_server=False, others=()):
    busy = [c for c in checks if c.state != "idle"]
    lines = []
    if unsaved:
        lines.append(UNSAVED)
    if busy:
        lines += [f"@{c.name}: {c.reason}" for c in busy]
    lines += list(others)
    if hosting:
        lines.append(HOSTING)
    if owns_server and checks:
        lines.append("The chat server stops too.")
    if busy:
        text = "These agents may still be working. Stop them and quit?"
    elif checks:
        text = "Stop the agents and quit WingsDesk?"
    else:
        text = "Quit WingsDesk?"
    stop = "Stop agents and quit" if checks else "Quit"
    return Dialog(text, tuple(lines), ((STOP, stop), (KEEP, "Keep running in background"), (CANCEL, "Cancel")))


def failed_dialog(failed):
    names = ", ".join("@" + c.name for c, _ in failed)
    return Dialog(f"Could not stop {names}.", tuple(f"@{c.name}: {why}" for c, why in failed),
                  ((RETRY, "Try again"), (KEEP, "Keep running in background"), (CANCEL, "Cancel")))


def decide(flow, ask, *, unsaved=False, owns_server=False, others=lambda names: (), rounds=20, hosting_agreed=False):
    """Returns QUIT (all chosen sessions stopped), KEEP or CANCEL. `ask(Dialog)` returns a button key; anything
    unexpected (a closed dialog, an error) counts as Cancel. `others(names)`: lines about agents this app did not
    start (they are never stopped here); any line makes Quit ask."""
    def choose(dialog):
        try:
            answer = ask(dialog)
        except Exception:
            return CANCEL
        return answer if answer in {k for k, _ in dialog.buttons} else CANCEL

    def outside(checks):
        try:
            return tuple(others({c.name for c in checks}))
        except Exception:
            return ("Agent status could not be read.",)

    checks, hosting = flow.assess()
    extra = outside(checks)
    force, ask_first = False, unsaved or hosting and not hosting_agreed or bool(extra)
    for _ in range(rounds):
        if not force and (ask_first or any(c.state != "idle" for c in checks)):
            answer = choose(agent_dialog(checks, hosting=hosting, unsaved=unsaved, owns_server=owns_server,
                                         others=extra))
            if answer != STOP:
                return answer
            force = True
        result = flow.stop_all(checks, force=force)
        if result.failed:
            answer = choose(failed_dialog(result.failed))
            if answer != RETRY:
                return answer
            checks = [c for c, _ in result.failed]
            if result.changed:   # new sessions also need a decision
                checks += result.changed
                force = False
            continue
        if result.changed:
            checks, hosting = flow.assess()
            extra = outside(checks)
            force, ask_first = False, unsaved or hosting and not hosting_agreed or bool(extra)
            continue
        return QUIT
    return CANCEL


def show_dialog(parent, dialog, title="WingsDesk"):
    """Draw a Dialog in the app's own style on the Qt main thread. Esc and closing mean Cancel, the default."""
    from qtpy import QtCore
    from wingsdesk.desktop.theme import MessageBox
    box = MessageBox(parent)
    box.setWindowTitle(title)
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    box.setText(dialog.text)
    if dialog.details:
        box.setInformativeText("\n".join(dialog.details))
    roles = (box.ButtonRole.DestructiveRole, box.ButtonRole.ActionRole, box.ButtonRole.RejectRole)
    keys = {}
    for (key, label), role in zip(dialog.buttons, roles):
        keys[box.addButton(label, role)] = key
    default = next((b for b, k in keys.items() if k == dialog.default), None)
    if default is not None:
        box.setDefaultButton(default)
        box.setEscapeButton(default)
        default.setFocus()
    box.exec()
    return keys.get(box.clickedButton(), CANCEL)
