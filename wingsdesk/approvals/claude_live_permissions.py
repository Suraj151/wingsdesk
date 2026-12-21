"""Change a running Claude Code session's permission mode without restarting it.

Claude Code cycles its permission mode with Shift+Tab and prints the current mode in its
status line (checked on 2.1.351: manual -> accept edits -> plan -> auto -> manual). This module
only presses Shift+Tab in the verified, owned tmux pane and reads that label back after each
press. It never types text, never presses Enter and never acts while a Claude menu or approval
prompt is open, so it cannot answer a prompt. It also waits until Claude is idle: reaching a
mode passes through the modes between, briefly, and nothing may run under those.

Owner-only: call it from the native desktop UI after the owner chose a mode in choose().
Never from chat, MCP or an agent request. Fails closed.

Full access (bypassPermissions) is only part of the cycle when the session was launched with
--allow-dangerously-skip-permissions and the owner accepted Claude's own startup warning. It
cannot be granted live otherwise; apply_mode then returns "unavailable".
"""
import re
import subprocess
import time

MODES = (
    ("manual", "Ask before edits", "Claude asks before editing files and running commands."),
    ("acceptEdits", "Accept edits", "Claude can edit workspace files and asks before running commands."),
    ("plan", "Plan mode", "Claude can plan and read files without making edits."),
    ("auto", "Auto", "Claude reviews routine actions automatically and asks about risky ones."),
    ("bypassPermissions", "Full access",
     "No permission checks. Only if this session was started with Full access allowed."),
)
MODE_IDS = tuple(m[0] for m in MODES)

# Status-line text for each mode, newest Claude Code wording.
_LABELS = (
    ("manual", "manual mode on"),
    ("acceptEdits", "accept edits on"),
    ("plan", "plan mode on"),
    ("auto", "auto mode on"),
    ("bypassPermissions", "bypass permissions on"),
)
_MENU = re.compile(r"(?i)enter to (select|confirm)|do you want to|esc to cancel|❯\s*\d+\.\s")
_WORKING = re.compile(r"(?i)esc to interrupt")
_MAX_PRESSES = 6          # one full cycle (5 modes) plus one
_WAIT = 1.5               # seconds to wait for the label to change after a press


def _tmux(*args):
    return subprocess.run(["tmux", *args], capture_output=True, check=True,
                          timeout=.75).stdout.decode("utf-8", "replace")


def _tail(screen, n):
    """The last n non-blank lines: capture-pane pads the screen with empty rows."""
    return "\n".join([line for line in screen.splitlines() if line.strip()][-n:])


def current_mode(screen):
    """The mode named in the status line (bottom of the screen), or None."""
    tail = _tail(screen, 8)
    found = None
    at = -1
    for mode, label in _LABELS:
        i = tail.rfind(label)
        if i > at:
            found, at = mode, i
    return found


def _blocked(screen):
    """True while a menu, dialog or approval prompt is open (Shift+Tab could change it), or while
    Claude is working. Reaching a mode can pass through others for about a second each; with Claude
    idle, nothing runs under those in-between modes."""
    from wingsdesk.approvals.requests import parse_prompt
    tail = _tail(screen, 25)
    return bool(parse_prompt("claude", screen) or _MENU.search(tail) or _WORKING.search(tail))


def apply_mode(identity, mode, confirmed=False):
    """Returns sent | busy | unavailable | unconfirmed | confirm."""
    if mode not in MODE_IDS:
        return "unavailable"
    from wingsdesk.agents.claude_command import is_claude_command
    from wingsdesk.agents.wrapper_unix import _owned_pane
    pane = _owned_pane(identity)
    if not pane:
        return "unavailable"

    def screen():
        if _owned_pane(identity) != pane:
            return None
        info = _tmux("display-message", "-p", "-t", pane,
                     "#{pane_in_mode} #{pane_dead} #{pane_current_command}").split()
        if len(info) != 3 or info[:2] != ["0", "0"] or not is_claude_command(info[2], int(identity.split()[3])):
            return None
        return _tmux("capture-pane", "-p", "-t", pane)

    try:
        first = screen()
        if first is None:
            return "unavailable"
        if _blocked(first):
            return "busy"
        start = current_mode(first)
        if start is None:
            return "unavailable"
        if start == mode:
            return "sent"
        if mode == "bypassPermissions" and not confirmed:
            return "confirm"
        seen = start
        for _ in range(_MAX_PRESSES):
            _tmux("send-keys", "-t", pane, "BTab")
            deadline = time.monotonic() + _WAIT
            now = seen
            while time.monotonic() < deadline:
                time.sleep(.1)
                text = screen()
                if text is None:
                    return "unconfirmed"
                if _blocked(text):
                    return "unconfirmed"
                now = current_mode(text)
                if now and now != seen:
                    break
            if not now or now == seen:
                return "unconfirmed"
            seen = now
            if seen == mode:
                return "sent"
            if seen == start:
                # A full cycle without the target: this session does not offer it.
                return "unavailable"
        return "unconfirmed"
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unconfirmed"


def choose(parent, name, current=None):
    """Native chooser. Returns a mode ID or None on Cancel."""
    from qtpy import QtWidgets
    from wingsdesk.desktop.theme import Choice, Dialog

    dialog = Dialog(parent)
    dialog.setWindowTitle(f"Permissions for @{name} (this session)")
    layout = QtWidgets.QVBoxLayout(dialog)
    dialog.setMinimumWidth(540)
    intro = QtWidgets.QLabel(
        "Changes the running session only. Next launch settings stay as they are. "
        "Full access is unavailable for live changes in this app.")
    intro.setWordWrap(True)
    layout.addWidget(intro)
    group = QtWidgets.QButtonGroup(dialog)
    buttons = {}
    for mode, title, detail in MODES:
        if mode == "bypassPermissions":
            detail = "Unavailable for live changes. Choose this at launch if permitted."
        button = Choice(title, detail, current == mode)
        if mode == "bypassPermissions":
            button.setEnabled(False)
            button.unsetCursor()
        group.addButton(button)
        buttons[button] = mode
        layout.addWidget(button)
    box = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    ok = box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
    ok.setText("Apply")
    ok.setEnabled(False)
    group.buttonClicked.connect(lambda b: ok.setEnabled(buttons[b] != current))
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    if group.checkedButton():
        group.checkedButton().setFocus()
    if dialog.exec() != Dialog.DialogCode.Accepted:
        return None
    checked = group.checkedButton()
    return buttons.get(checked) if checked else None
