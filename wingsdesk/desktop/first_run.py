"""Complete desktop setup before creating shortcuts or opening the chat window."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from wingsdesk.desktop import APP_ID, deps


TOOLS_MISSING = 3  # exit code: everything is fine, the tools are installed when WingsDesk is opened


def prepare(progress, confirm):
    progress("Checking installed tools…")
    found = deps.detect()
    missing = [name for name, path in found.items() if not path]
    if missing:
        if not confirm(missing):
            return False
        for name in missing:
            progress(f"Installing {name}…")
            found[name] = deps.install(name, progress)
    for name, path in found.items():
        if not path or not deps.works(Path(path), name):
            raise deps.DepError(f"{name} did not start. Retry setup to repair it.")
    tools = deps.TOOLS
    tools.mkdir(parents=True, exist_ok=True)
    tmp = tools / f"desktop-paths-{os.getpid()}.tmp"
    tmp.write_text(json.dumps(found), encoding="utf-8")
    tmp.replace(tools / "desktop-paths.json")
    progress("Claude, Codex and terminal tools are ready.")
    return True


APPROVAL_TEXT = (
    "Approve agent requests in this app?\n\n"
    "Claude and Codex ask before running commands or editing files. With this on, those requests "
    "appear in the app's Approvals window, and you pair it once with your system password. "
    "Without it, you answer each request in the agent's terminal.\n\n"
    "This installs local approval hooks for both agents in a dedicated room folder and a system "
    "authentication action. Ubuntu asks for your password now. You can turn it off later with "
    "desktop_setup.py --uninstall.")

CHAT_ACCESS_TEXT = ("Let agents read and post in this chat, and read workspaces they already have access to, "
                    "without asking each time. Changing or copying files in a workspace is not included.")


def offer_approvals(no_launch=False):
    """Offer in-app approvals only interactively, on a capable Linux desktop, once."""
    if no_launch or os.environ.get("WINGSDESK_UPDATING"):  # an update must not wait for a question that was answered before
        return False
    try:
        from wingsdesk.approvals import setup as desktop_setup
    except Exception:
        return False
    return desktop_setup.available() and not desktop_setup.MARKER.exists()


def main():
    if "--no-launch" in sys.argv:
        def later(names):
            print("Still missing:", ", ".join(names) + ". WingsDesk offers to install what is missing when you open it.")
            return False
        try:
            return 0 if prepare(print, later) else TOOLS_MISSING
        except deps.DepError as error:
            print(error, file=sys.stderr)
            return 1
    from PySide6.QtCore import QThread, Signal, Qt
    from PySide6.QtWidgets import (QApplication, QVBoxLayout, QLabel,
                                   QProgressBar, QPushButton, QCheckBox, QScrollArea, QWidget)
    from wingsdesk.desktop.theme import Dialog

    class Worker(QThread):
        message = Signal(str)

        def run(self):
            self.failed = ""
            self.missing = []
            def confirm(names):
                self.missing = names
                return self.approved
            try:
                self.ready = prepare(self.message.emit, confirm)
            except Exception as exc:
                self.failed = str(exc) or type(exc).__name__
                self.ready = False

    app = QApplication([APP_ID])
    from wingsdesk.desktop.ui import widen_dialogs
    widen_dialogs(app)
    worker = Worker()
    worker.approved = False

    class Setup(Dialog):
        def reject(self):
            if worker.isRunning() or enabler.isRunning():
                return
            if approvals["asked"]:
                # Tools are ready; closing the approvals question means "Not now", not "cancel setup".
                self.accept()
                return
            super().reject()

    dialog = Setup()
    dialog.setWindowTitle("WingsDesk")
    screen = dialog.screen().availableGeometry()
    width = min(720, int(screen.width() * .94))
    height = min(600, int(screen.height() * .88))
    dialog.resize(width, height)
    dialog.setMinimumSize(min(width, 360), min(height, 240))
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    outer.addWidget(scroll)
    body = QWidget()
    scroll.setWidget(body)
    layout = QVBoxLayout(body)
    layout.setContentsMargins(28, 24, 28, 24)
    layout.setSpacing(16)
    title = QLabel("Set up WingsDesk")
    title.setWordWrap(True)
    title.setStyleSheet("font-size: 21px; font-weight: 600")
    info = QLabel()
    info.setTextFormat(Qt.TextFormat.PlainText)
    info.setWordWrap(True)
    bar = QProgressBar()
    bar.setRange(0, 0)
    button = QPushButton("Install everything")
    button.setProperty("primary", True)
    button.setMinimumHeight(36)
    for widget in (title, info, bar, button):
        layout.addWidget(widget)
    worker.message.connect(info.setText)

    chat = QCheckBox("Allow chat access")
    chat.setAccessibleDescription(CHAT_ACCESS_TEXT)
    details = QLabel(CHAT_ACCESS_TEXT)
    details.setWordWrap(True)
    details.hide()
    chat.setChecked(True)
    chat.hide()
    layout.addWidget(chat)
    layout.addWidget(details)

    later = QPushButton("Not now")
    later.setMinimumHeight(36)
    later.hide()
    layout.addWidget(later)
    approvals = {"asked": False}

    class Enable(QThread):
        def run(self):
            self.error = ""
            try:
                from wingsdesk.approvals import setup as desktop_setup
                desktop_setup.enable(chat_access=self.chat_access)
            except BaseException as exc:  # includes a cancelled password dialog
                self.error = str(exc) or type(exc).__name__

    enabler = Enable()
    enabler.chat_access = False

    def ask_approvals():
        approvals["asked"] = True
        bar.hide()
        title.setText("Approvals")
        info.setText(APPROVAL_TEXT)
        button.setText("Turn on approvals")
        chat.show()
        details.show()
        button.show()
        later.show()

    def enabled():
        bar.hide()
        if enabler.error:
            info.setText("Approvals were not turned on: " + enabler.error +
                         "\n\nYou can answer requests in the agent terminals, or try again later "
                         "with desktop_setup.py.")
            button.hide()
            later.setText("Continue")
            later.show()
            return
        dialog.accept()

    enabler.finished.connect(enabled)
    later.clicked.connect(dialog.accept)

    def finished():
        if worker.ready:
            if not approvals["asked"] and offer_approvals():
                ask_approvals()
                return
            dialog.accept()
            return
        bar.hide()
        if worker.failed:
            info.setText(worker.failed)
            button.setText("Retry")
        else:
            info.setText("Install " + ", ".join(worker.missing) +
                         " for this account? Setup downloads these tools from their providers or system package manager. "
                         "Your agents may ask you to sign in when you start them.")
            button.setText("Install everything")
        button.show()

    def start():
        button.hide()
        bar.show()
        worker.start()

    def consent():
        if approvals["asked"]:
            # Explicit consent for in-app approvals; pkexec shows the system password dialog.
            button.hide()
            later.hide()
            bar.show()
            info.setText("Waiting for your system password…")
            enabler.chat_access = chat.isChecked()
            chat.hide()
            details.hide()
            enabler.start()
            return
        if not worker.failed:
            worker.approved = True
        start()

    worker.finished.connect(finished)
    button.clicked.connect(consent)
    start()
    result = dialog.exec()
    worker.wait()
    enabler.wait()
    return 0 if result else 2


if __name__ == "__main__":
    sys.exit(main())
