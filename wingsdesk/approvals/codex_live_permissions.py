"""Owner-selected live permissions for the verified Codex terminal only."""
import re
import subprocess
import time
import unicodedata

MODES = {
    "ask": "Ask for approval",
    "auto": "Approve for me",
    "full": "Full Access",
    "read": "Read Only",
}


def choose(parent, name, current=None):
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import Choice, Dialog
    dialog = Dialog(parent)
    dialog.setWindowTitle(f"Current session permissions · @{name}")
    layout = QtWidgets.QVBoxLayout(dialog)
    dialog.setMinimumWidth(540)
    layout.addWidget(QtWidgets.QLabel("Only this running Codex session changes. Next launch stays unchanged."))
    group = QtWidgets.QButtonGroup(dialog)
    buttons = {}
    for mode, detail in zip(MODES, (
        "Workspace edits and commands. Ask for network or outside access.",
        "Codex decides when to ask about potentially unsafe actions.",
        "Can edit files outside the workspace and use the network without approval.\n"
        "Only use with trusted inputs.",
        "Ask before editing files or accessing the network.",
    )):
        button = Choice(MODES[mode], detail, current == mode)
        buttons[button] = mode
        group.addButton(button)
        layout.addWidget(button)
        if mode == "full":
            risky = button
    warning = QtWidgets.QLabel(
        f"Allow @{name} to edit any accessible file and run commands with network access "
        "without asking? This includes tasks triggered by chat messages. Data may be lost or disclosed.")
    warning.setWordWrap(True)
    warning.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    acknowledge = QtWidgets.QCheckBox(f"I accept these risks for @{name} in this session only")
    for widget in (warning, acknowledge):
        widget.hide()
        risky.body.addWidget(widget)
    actions = QtWidgets.QDialogButtonBox()
    apply = actions.addButton("Request change", actions.ButtonRole.AcceptRole)
    apply.setEnabled(False)
    cancel = actions.addButton(actions.StandardButton.Cancel)
    cancel.setDefault(True)
    apply.setAutoDefault(False)

    def changed(button):
        full = buttons.get(button) == "full" and current != "full"
        acknowledge.setChecked(False)
        warning.setVisible(full)
        acknowledge.setVisible(full)
        apply.setText("Enable Full Access" if full else "Request change")
        apply.setEnabled(not full and buttons.get(button) != current)
        cancel.setDefault(True)
        dialog.adjustSize()

    group.buttonClicked.connect(changed)
    acknowledge.toggled.connect(apply.setEnabled)
    actions.accepted.connect(dialog.accept)
    actions.rejected.connect(dialog.reject)
    layout.addWidget(actions)
    if group.checkedButton():
        group.checkedButton().setFocus()
    if not dialog.exec():
        return None
    mode = buttons.get(group.checkedButton())
    if mode == "full" and not acknowledge.isChecked():
        return None
    return mode


_QUESTION = (
    "When Codex runs with full access, it can edit any file on your computer and run commands "
    "with network, without your approval. Exercise caution when enabling full access. This "
    "significantly increases the risk of data loss, leaks, or unexpected behavior. "
    "1. Yes, continue anyway Apply full access for this session "
    "2. Cancel Go back without enabling full access "
    "enter select · esc back").split()


def _cells(line):
    """One character per terminal column, so that a wide character does not shift what stands below it."""
    return "".join(c + " " * (unicodedata.east_asian_width(c) in "WF") for c in line if not unicodedata.combining(c))


def full_question(screen):
    """Which answer is selected in Codex's own "Enable full access?" box: "1", "2", "" for none, or None without the box.

    Codex draws the box over older text, and rests of it stay visible on both sides. So only what starts in the
    column of the title counts, and there every word of the question must follow in order."""
    lines = [_cells(line) for line in screen.splitlines()]
    top = next((n for n in reversed(range(len(lines))) if "Enable full access?" in lines[n]), None)
    if top is None:
        return None
    left = lines[top].rindex("Enable full access?")
    words, selected = list(_QUESTION), ""
    for n in range(top + 1, len(lines)):
        row = lines[n][left:]
        found = 0
        for word in row.split():
            if not words or word != words[0]:
                break
            if word in ("1.", "2.") and found == 0 and lines[n][max(0, left - 2):left] == "› ":
                selected = word[0]
            words.pop(0)
            found += 1
        # Rows between the paragraphs are empty, with old text only beyond the right edge of the box.
        if not found and row.strip() and len(row) - len(row.lstrip()) < 20:
            return None
        if not words:
            break
    if words:
        return None
    # Below stand at most Codex's own message box and its status lines. Anything later means an old picture of it.
    below = [line.strip() for line in lines[n + 1:] if line.strip(" ─━")]
    box = next((k for k, line in enumerate(below) if line.startswith("› ")), None)
    after = below if box is None else below[box + 1:]
    if (below and box is None) or len(after) > 5 or any(line.startswith(("•", "Working")) for line in after):
        return None
    return selected


def _full_warning(screen):
    """Accept only the known live Codex dialog, with the affirmative choice selected."""
    return full_question(screen) == "1"


def full_target(name):
    """Pin the named terminal before the native dialog. Never take pane IDs from the page."""
    from wingsdesk.agents.wrapper_unix import _OWNER_FORMAT, _owned_pane
    try:
        owner = subprocess.check_output(
            ["tmux", "display-message", "-p", "-t", "=agentchattr-" + name + ":", _OWNER_FORMAT],
            stderr=subprocess.DEVNULL, timeout=1).strip()
        return owner if _owned_pane(owner) else None
    except (OSError, subprocess.SubprocessError):
        return None


def confirm_full(identity, still_current):
    """Desktop process only. No file request or web API can invoke this action directly."""
    from wingsdesk.agents.wrapper_unix import _owned_pane
    def screen():
        if not still_current() or _owned_pane(identity) != pane:
            return ""
        state = subprocess.check_output(["tmux", "display-message", "-p", "-t", pane,
                                         "#{pane_current_command} #{pane_in_mode} #{pane_dead}"], timeout=.75)
        if state.strip() != b"codex 0 0":
            return ""
        return subprocess.check_output(["tmux", "capture-pane", "-p", "-t", pane],
                                       timeout=.75).decode("utf8", "replace")
    try:
        pane = _owned_pane(identity)
        if not pane or not _full_warning(screen()):
            return "confirm"
        time.sleep(.08)
        if not _full_warning(screen()):
            return "unconfirmed"
        # Select only the explicit numbered action. Never press Enter on a default.
        subprocess.run(["tmux", "send-keys", "-t", pane, "-l", "1"], check=True, timeout=.75)
        for _ in range(12):
            time.sleep(.08)
            tail = screen()[-1200:]
            if not menu_open(tail) and "Permission selection requested: Full Access" in tail:
                return "sent"
        return "unconfirmed"
    except (OSError, subprocess.SubprocessError):
        return "unconfirmed"


def menu_open(screen):
    tail = screen[-2400:]
    return bool(re.search(r"(?m)^[ \t]*(?:Enable full access\?|Update Model Permissions)[ \t]*$", tail)
                or re.search(r"(?m)(?:^|  |› )1\. +Yes, continue anyway.*Apply full access", tail))


def selection(screen, mode):
    if mode not in MODES or not screen.rstrip().endswith("esc back"):
        return None
    _, title, menu = screen[-2400:].rpartition("Update Model Permissions")
    if not title or "Enable full access?" in menu:
        return None
    rows = re.findall(r"(?m)^[ \t›>]*([1-9])\. +([^\n]+)", menu)
    if len(rows) != len(MODES) or len(set(n for n, _ in rows)) != len(rows):
        return None
    keys = {}
    for number, text in rows:
        for key, label in MODES.items():
            if text == label or text.startswith((label + "  ", label + " (current)")):
                keys[key] = number
    return keys.get(mode) if keys.keys() == MODES.keys() else None


def apply_mode(identity, mode):
    from wingsdesk.desktop.compact import send_slash
    from wingsdesk.agents.wrapper_unix import _owned_pane
    if mode not in MODES:
        return "unavailable"
    pane = _owned_pane(identity)
    if not pane:
        return "unavailable"
    result = send_slash(identity, "codex", "/permissions")
    if result != "sent":
        return result

    def screen():
        if _owned_pane(identity) != pane:
            return ""
        state = subprocess.check_output(["tmux", "display-message", "-p", "-t", pane,
                                         "#{pane_current_command} #{pane_in_mode} #{pane_dead}"], timeout=.75)
        if state.strip() != b"codex 0 0":
            return ""
        return subprocess.check_output(["tmux", "capture-pane", "-p", "-t", pane],
                                       timeout=.75).decode("utf8", "replace")

    for _ in range(12):
        time.sleep(.08)
        key = selection(screen(), mode)
        if key:
            if selection(screen(), mode) != key:
                return "unconfirmed"
            # A digit selects the option. Never accept a subsequent CLI warning.
            subprocess.run(["tmux", "send-keys", "-t", pane, "-l", key], check=True, timeout=.75)
            for _ in range(12):
                time.sleep(.08)
                now = screen()
                tail = now[-1600:]
                if "Enable full access?" in tail or mode == "full" and _full_warning(now):
                    return "confirm"
                if "Update Model Permissions" not in tail and "Permission selection requested: " + MODES[mode] in tail:
                    return "sent"
            break
    return "unconfirmed"
