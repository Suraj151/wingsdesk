"""One private, local decision. Input comes from the permission hook over stdin."""
import json
import math
import sys
import time
from pathlib import Path
from PySide6 import QtCore, QtGui, QtWidgets

if __name__ == "__main__":
    # The permission hook starts this file with "python -I", which leaves out the app's own folder.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.desktop import APP_ID
from wingsdesk.desktop.theme import Dialog


def visible(text):
    # Make control characters and invisible direction overrides explicit.
    return "".join(c if c in "\n\t" or c.isprintable() else ascii(c)[1:-1] for c in text)


CHAT_ACTIONS = {"mcp__wingsdesk__chat_send": "send a chat message",
                "mcp__wingsdesk__chat_read": "read chat messages"}


def readable(detail, tool=None):
    try:
        request = json.loads(detail)
    except ValueError:
        return visible(detail)
    if not isinstance(request, dict) or not isinstance(request.get("tool_input"), dict):
        return visible(detail)
    fields = dict(request["tool_input"])
    parts = []
    if isinstance(request.get("cwd"), str):
        parts.append("Working folder\n" + visible(request["cwd"]))
    if tool in CHAT_ACTIONS:
        if not fields.get("channel") and not fields.get("job_id"):
            parts.append("Destination selected by WingsDesk")
        for key, label in (("channel", "Channel"), ("job_id", "Job"), ("sender", "Sender"),
                           ("reply_to", "Reply to"), ("image_path", "Image"), ("choices", "Choices"),
                           ("since_id", "After message"), ("limit", "Message limit"), ("message", "Message")):
            if key in fields:
                value = fields.pop(key)
                parts.append(label + "\n" + (visible(value) if isinstance(value, str) else json.dumps(value)))
    for name, title in (("description", "Description"), ("file_path", "File"),
                        ("command", "Command"), ("patch", "Changes"),
                        ("old_string", "Before"), ("new_string", "After"), ("content", "Content")):
        if isinstance(fields.get(name), str):
            parts.append(title + "\n" + visible(fields.pop(name)))
    if fields:
        parts.append("Other options\n" + json.dumps(fields, indent=2))
    extra = {k: v for k, v in request.items() if k != "tool_input" and
             not (k == "cwd" and isinstance(v, str))}
    if extra:
        parts.append("Request details\n" + json.dumps(extra, indent=2))
    return "\n\n".join(parts) or visible(detail)


def review(data):
    if data["deadline"] <= time.monotonic():
        return "deny"
    dialog = Dialog()
    dialog.setWindowTitle("WingsDesk · Private review")
    # This process has no Qt parent. The pairing dialog can otherwise retain focus.
    dialog.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
    screen = dialog.screen().availableGeometry()
    dialog.resize(min(980, int(screen.width() * .9)), min(720, int(screen.height() * .88)))
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    heading = QtWidgets.QLabel()
    heading.setObjectName("heading")
    heading.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    heading.setWordWrap(True)
    tool = data["tool"]
    action = {**CHAT_ACTIONS, "Bash": "run a command", "Edit": "edit a file", "Write": "write a file",
              "apply_patch": "apply changes"}.get(tool, "use " + visible(tool))
    heading.setText(data["provider"].title() + " wants to " + action)
    layout.addWidget(heading)
    warning = QtWidgets.QLabel("Private review · This window may show sensitive information. Check the full request before allowing it.")
    warning.setWordWrap(True)
    layout.addWidget(warning)
    tools = QtWidgets.QHBoxLayout()
    layout.addLayout(tools)
    countdown = QtWidgets.QLabel()
    countdown.setObjectName("clock")
    tools.addWidget(countdown)
    tools.addStretch()
    wrap = QtWidgets.QCheckBox("Wrap lines")
    wrap.setChecked(True)
    raw = QtWidgets.QCheckBox("Original JSON")
    tools.addWidget(wrap)
    tools.addWidget(raw)
    body = QtWidgets.QPlainTextEdit()
    body.setReadOnly(True)
    font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
    font.setPointSize(11)
    body.setFont(font)
    body.setAccessibleName("Full private request")
    formatted = readable(data["detail"], tool)
    body.setPlainText(formatted)
    raw.toggled.connect(lambda on: body.setPlainText(data["detail"] if on else formatted))
    mode = QtWidgets.QPlainTextEdit.LineWrapMode
    wrap.toggled.connect(lambda on: body.setLineWrapMode(mode.WidgetWidth if on else mode.NoWrap))
    layout.addWidget(body, 1)
    buttons = QtWidgets.QHBoxLayout()
    layout.addLayout(buttons)
    hint = QtWidgets.QLabel("Closing this window denies the request.")
    hint.setWordWrap(True)
    buttons.addWidget(hint, 1)
    outcomes = {10: "deny", 11: "defer", 12: "allow"}
    for code, name in [(10, "Deny"), (11, "Use terminal"), (12, "Allow once")]:
        button = QtWidgets.QPushButton(name)
        button.setObjectName(outcomes[code])
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(lambda checked=False, code=code: dialog.done(code))
        buttons.addWidget(button)
    timer = QtCore.QTimer(dialog)

    def update():
        remaining = max(0, math.ceil(data["deadline"] - time.monotonic()))
        countdown.setText(f"{remaining // 60}:{remaining % 60:02d} remaining")
        if not remaining:
            dialog.reject()

    timer.timeout.connect(update)
    timer.start(250)
    update()
    body.setFocus()
    def bring_forward():
        dialog.raise_()
        dialog.activateWindow()
        QtWidgets.QApplication.alert(dialog, 5000)

    QtCore.QTimer.singleShot(0, bring_forward)
    result = dialog.exec()
    return outcomes.get(result, "deny") if time.monotonic() < data["deadline"] else "deny"


if __name__ == "__main__":
    payload = json.load(sys.stdin)
    app = QtWidgets.QApplication([APP_ID])
    print(review(payload))
