"""The Update now button: the steps of update_flow in a small window of their own.

WingsDesk has to close to be replaced, so this is a separate program that outlives it: it asks, shows what happens while no
WingsDesk window is open, opens the new version and hands it the result. On Windows the files of the app's own Python can't
be replaced while it runs. There the same steps run in a console window, with the Python that the app was installed with.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from wingsdesk import paths
from wingsdesk.desktop import APP_ID, install_app as ia

ROOT = Path(__file__).resolve().parents[2]
RESULT = ".desktop/update-result.json"  # what the new version tells the owner, once
LOG = ".desktop/update.log"


def start(ui):
    """Called by the owner's own window. "" if the update window opens, else the reason in one word."""
    home = paths.profile(ROOT)
    if not home:
        return "unavailable"
    if ia.held(home / "data", ia.UPDATE_LOCK) or getattr(ui, "updating", None) and ui.updating.poll() is None:
        return "running"
    command = [sys.executable, str(ROOT / "install_desktop.py"), "--download", "--window"]
    options = dict(start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        command = [sys._base_executable, *command[1:-1]]
        options = dict(creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        ui.updating = subprocess.Popen(command, cwd=home, **options)  # not in app/, which is moved
    except OSError:
        return "failed"
    return ""


def take_result(data):
    """{"ok", "text"} once after an update, else None."""
    file = Path(data) / RESULT
    try:
        result = json.loads(file.read_text("utf-8"))
        file.unlink()
        return {"ok": result["ok"] is True, "text": str(result["text"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main(home):
    from qtpy import QtCore, QtWidgets as W
    from wingsdesk.desktop import quit_flow, update_flow
    from wingsdesk.desktop.theme import Dialog, MessageBox  # noqa: F401 - loaded before the files are replaced
    from wingsdesk.desktop.ui import widen_dialogs

    app = W.QApplication([APP_ID])
    app.setApplicationDisplayName("WingsDesk")
    widen_dialogs(app)
    data = home / "data"
    (data / RESULT).unlink(missing_ok=True)

    class Window(Dialog):
        on_main = QtCore.Signal(object)

        def reject(self):
            if work.is_alive():
                hint.setText("The update is still working. This window can be closed when it has finished.")
            else:
                super().reject()

    window = Window()
    window.setWindowTitle("Update WingsDesk")
    window.setMinimumWidth(340)
    window.resize(520, 200)
    window.on_main.connect(lambda call: call(), QtCore.Qt.ConnectionType.QueuedConnection)
    layout = W.QVBoxLayout(window)
    layout.setContentsMargins(20, 18, 20, 16)
    layout.setSpacing(12)
    status, hint = W.QLabel("Starting …"), W.QLabel("Nothing is stopped or replaced before you agree.")
    for label in (status, hint):
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
    bar = W.QProgressBar()
    bar.setRange(0, 0)
    bar.setAccessibleName("The update is working")
    close = W.QPushButton("Close")
    close.clicked.connect(window.accept)
    close.hide()
    for widget in (status, bar, hint):
        layout.addWidget(widget)
    layout.addStretch()
    layout.addWidget(close, 0, QtCore.Qt.AlignmentFlag.AlignRight)

    log = (data / LOG).open("w", encoding="utf-8")

    def say(text):
        print(time.strftime("%H:%M:%S"), text, file=log, flush=True)
        window.on_main.emit(lambda: status.setText(text))

    def ask(dialog):
        answer, answered = [], threading.Event()

        def show():
            try:
                answer.append(quit_flow.show_dialog(window, dialog, "Update WingsDesk"))
            finally:
                answered.set()
        window.on_main.emit(show)
        answered.wait()
        print(time.strftime("%H:%M:%S"), dialog.text, *dialog.details, "->", *answer, sep="\n  ", file=log, flush=True)
        if answer == [update_flow.UPDATE]:
            window.on_main.emit(lambda: hint.setText("You don't have to do anything. WingsDesk closes for a moment and opens again by itself."))
        return answer[0] if answer else quit_flow.CANCEL

    def finish(app_folder, opened):
        os.environ["WINGSDESK_KEEP_CLOSED"] = "1"  # the result is written first, then it opens
        return ia.finish(app_folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT).returncode

    update = update_flow.Update(home, ask=ask, say=say, again="choose Update now again")

    def run():
        try:
            done = update.run(None, ia.newest, finish, lambda _: None)
        except Exception as exc:
            if not isinstance(exc, ia.InstallError):
                import traceback
                traceback.print_exc(file=log)
            update.failed, done = True, False
            update.tell(str(exc))
        if update.failed and update.closed:
            update.result.append(f"Details: {data / LOG}".replace(str(Path.home()), "~"))
        text = "\n\n".join(update.result)
        if update.closed:
            (data / RESULT).write_text(json.dumps({"ok": done, "text": text}), "utf-8")
            os.environ.pop("WINGSDESK_KEEP_CLOSED", None)
            update_flow.open_app(home / "app")
        window.on_main.emit(lambda: show_result(text))

    def show_result(text):
        bar.hide()
        status.setText(text)
        hint.setText("")
        close.show()
        close.setFocus()
        if update.closed:
            seen = QtCore.QTimer(window)
            seen.timeout.connect(lambda: (data / RESULT).exists() or window.accept())  # the app's own window has shown it
            seen.start(500)

    # stdout is nobody's here; what the shared steps print belongs to the log.
    sys.stdout = log
    work = threading.Thread(target=run, name="update")
    QtCore.QTimer.singleShot(0, work.start)
    window.exec()
    work.join()
    return int(update.failed)
