"""Private Accounts window: sign-in status, sign-in and confirmed sign-out for Claude and Codex.

Native desktop only. Never exposed through the webview JS API, chat, MCP or a log: account names
appear in this window and nowhere else. Every action runs the provider's own CLI command, so this
app never sees a password, code or token. Sign-in opens in a terminal because the CLI may ask for a
code there after the browser step.

Status is the login stored on this computer now. A running session can still use the login it
started with, so nothing here claims which account a running session uses.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

PROVIDERS = {
    "claude": dict(label="Claude", status=("auth", "status", "--json"), login=("auth", "login"),
                   logout=("auth", "logout")),
    "codex": dict(label="Codex", status=("login", "status"), login=("login",), logout=("logout",)),
}
TIMEOUT = 20
_CLOSE = '"$@"; rc=$?; echo; read -rp "Press Enter to close this window. " _; exit $rc'


def command(provider, action):
    """Fixed argument list for one known provider and action, or ValueError."""
    if provider not in PROVIDERS or action not in ("status", "login", "logout"):
        raise ValueError("Unknown account action")
    from wingsdesk.server.config import desktop_tools
    path = desktop_tools().get(provider) or shutil.which(provider)
    if not path:
        raise ValueError(f"{PROVIDERS[provider]['label']} is not installed.")
    return [path, *PROVIDERS[provider][action]]


def _clean(value):
    """One short printable line. Provider text is shown as plain text only."""
    text = "".join(c for c in value if c.isprintable()) if isinstance(value, str) else ""
    return text.strip()[:120]


def parse_status(provider, code, out):
    """{state: in | out | unknown, account, detail}. Unrecognized output is unknown, never echoed."""
    unknown = dict(state="unknown", account="", detail="Could not read the sign-in status.")
    if provider == "claude":
        try:
            data = json.loads(out)
        except ValueError:
            return unknown
        if not isinstance(data, dict) or not isinstance(data.get("loggedIn"), bool):
            return unknown
        if not data["loggedIn"]:
            return dict(state="out", account="", detail="")
        plan = _clean(data.get("subscriptionType"))
        detail = f"{plan.capitalize()} plan" if plan else ""
        return dict(state="in", account=_clean(data.get("email")), detail=detail)
    # Codex reports the sign-in method, not the account. An API key line includes part of the key.
    if re.search(r"(?im)^\s*not logged in\b", out):
        return dict(state="out", account="", detail="")
    if code == 0 and re.search(r"(?im)^\s*logged in using chatgpt\b", out):
        return dict(state="in", account="", detail="ChatGPT account. Codex does not report which one.")
    if code == 0 and re.search(r"(?im)^\s*logged in using an api key\b", out):
        return dict(state="in", account="", detail="API key")
    return unknown


def _run(args):
    # Codex writes its status to stderr. No input: a CLI that asks a question fails instead of waiting.
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=TIMEOUT, creationflags=flags)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def read_status(provider):
    try:
        code, out, err = _run(command(provider, "status"))
    except ValueError as exc:
        return dict(state="missing", account="", detail=str(exc))
    except (OSError, subprocess.SubprocessError):
        return dict(state="unknown", account="", detail="Could not read the sign-in status.")
    return parse_status(provider, code, out if provider == "claude" else out + "\n" + err)


def sign_out(provider):
    """True only when the provider then reports signed out."""
    try:
        _run(command(provider, "logout"))
    except (ValueError, OSError, subprocess.SubprocessError):
        return False
    return read_status(provider)["state"] == "out"


def login_terminal(provider):
    """(args, creationflags) that open the provider's own sign-in in a terminal."""
    cmd = command(provider, "login")
    if os.name == "nt":
        return cmd, subprocess.CREATE_NEW_CONSOLE
    if sys.platform == "darwin":
        script = ('on run argv\ntell application "Terminal"\nactivate\n'
                  'do script (item 1 of argv)\nend tell\nend run')
        return ["osascript", "-e", script, shlex.join(cmd)], 0
    hold = ["bash", "-c", _CLOSE, "accounts", *cmd]
    for program, flag in (("gnome-terminal", "--"), ("konsole", "-e"),
                          ("xterm", "-e"), ("x-terminal-emulator", "-e")):
        if shutil.which(program):
            return [program, flag, *hold], 0
    raise ValueError(f"Open a terminal and run {shlex.join(cmd)}")


def sign_in(provider):
    args, flags = login_terminal(provider)
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, start_new_session=os.name != "nt")


def login_file(provider):
    """Where the provider's CLI keeps its login on this computer (its contents are never read)."""
    home = Path.home()
    if provider == "claude":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / ".credentials.json"
    return Path(os.environ.get("CODEX_HOME") or home / ".codex") / "auth.json"


def login_stamp(provider):
    """(mtime, size, inode) of the login file, or None without one. One stat(), no reading."""
    try:
        st = login_file(provider).stat()
        return st.st_mtime_ns, st.st_size, st.st_ino
    except OSError:
        return None


class LoginWatch:
    """Notice a login changed anywhere on this computer (VS Code, a terminal, this app).

    Call check() every few seconds from a worker thread. It normally costs one stat() per provider:
    only when a login file's metadata changes does it ask the CLI who is signed in. File contents
    are never read. Returns [(provider, kind)], kind being switched, signed_in or signed_out, with
    no account names. Routine token refreshes touch the same files and report nothing.

    Codex does not report its account, so changing between two ChatGPT accounts cannot be told from
    a token refresh: only signing in, signing out or changing the method is reported for Codex.
    Without a login file (macOS keeps Claude's in the keychain) that provider is not watched.
    """
    RETRIES = 5

    def __init__(self):
        self.seen = {p: self._stamp(p) for p in PROVIDERS}
        self.known = {p: self._identity(p) if self.seen[p] else None for p in PROVIDERS}
        self.tries = dict.fromkeys(PROVIDERS, 0)

    @staticmethod
    def _file(provider):
        return login_file(provider)

    @staticmethod
    def _stamp(provider):
        return login_stamp(provider)

    @staticmethod
    def _identity(provider):
        """(state, digest) for comparison only, or None when the status is not clear."""
        try:
            code, out, err = _run(command(provider, "status"))
        except (ValueError, OSError, subprocess.SubprocessError):
            return None
        status = parse_status(provider, code, out if provider == "claude" else out + "\n" + err)
        if status["state"] not in ("in", "out"):
            return None
        who = status["detail"]
        if provider == "claude":
            data = json.loads(out)
            # A plan change is not an account change. Without a name there is nothing to compare.
            if status["state"] == "in" and not data.get("email"):
                return None
            who = json.dumps([data.get("email"), data.get("orgId")])
        return status["state"], hashlib.sha256(who.encode()).hexdigest() if status["state"] == "in" else ""

    def check(self):
        changes = []
        for provider in PROVIDERS:
            stamp = self._stamp(provider)
            if stamp == self.seen[provider]:
                continue
            now = self._identity(provider)
            if now is None and self.tries[provider] < self.RETRIES:
                self.tries[provider] += 1      # mid-write or a slow CLI: look again next time
                continue
            self.tries[provider] = 0
            self.seen[provider] = stamp
            before = self.known[provider]
            if now is None:
                continue
            self.known[provider] = now
            if before is None or now == before:
                continue
            changes.append((provider, "signed_out" if now[0] == "out" else
                            "signed_in" if before[0] == "out" else "switched"))
        return changes


def change_message(provider, kind):
    """Notification text. Never includes an account name."""
    label = PROVIDERS[provider]["label"]
    head = {"switched": f"{label} account changed on this computer.",
            "signed_in": f"{label} is signed in on this computer.",
            "signed_out": f"{label} was signed out on this computer."}[kind]
    tail = {"switched": " Running sessions may ask which account to use. Open Accounts to review.",
            "signed_in": "", "signed_out": " Its agents may stop responding until you sign in."}[kind]
    return head + tail


def show_accounts(parent):
    """Modal window. Reads status on open, on Refresh, on return from a sign-in and whenever a login file changes.

    Like the VS Code Accounts menu it follows a sign-in made anywhere (its own terminal, another terminal, VS Code)
    by itself. While open it costs one stat() per provider a second; the CLI is asked only after a change.
    """
    from qtpy import QtCore, QtGui, QtWidgets
    from wingsdesk.desktop.theme import Dialog, MessageBox
    plain = QtCore.Qt.TextFormat.PlainText

    class StatusLabel(QtWidgets.QLabel):
        # Keep the original accessible plain text. Qt's ordinary word wrap
        # gives long email addresses a minimum width wider than small screens.
        flags = (QtCore.Qt.TextFlag.TextWordWrap | QtCore.Qt.TextFlag.TextWrapAnywhere
                 | QtCore.Qt.TextFlag.TextDontClip)

        def minimumSizeHint(self):
            return QtCore.QSize(1, self.fontMetrics().height())

        def heightForWidth(self, width):
            return self.fontMetrics().boundingRect(0, 0, max(1, width), 0,
                                                    self.flags, self.text()).height() + 2

        def paintEvent(self, event):
            painter = QtGui.QPainter(self)
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(self.rect(), self.flags, self.text())
            painter.end()

    class Accounts(Dialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle("Accounts")
            self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="accounts")
            self.jobs = {}
            self.signing_in = set()
            self.shown, self.before = {}, {}
            self.rows = {}
            layout = QtWidgets.QVBoxLayout(self)
            self.scroll = QtWidgets.QScrollArea()
            self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            self.scroll.setWidgetResizable(True)
            self.body = QtWidgets.QWidget()
            self.content = QtWidgets.QVBoxLayout(self.body)
            self.content.setContentsMargins(0, 0, 0, 0)
            self.content.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
            self.scroll.setWidget(self.body)
            layout.addWidget(self.scroll)
            intro = QtWidgets.QLabel(
                "These are the logins stored on this computer. Other apps that use the same login, such as "
                "VS Code, can be affected too. A running session may keep its earlier account until it "
                "restarts or asks you.")
            intro.setWordWrap(True)
            self.content.addWidget(intro)
            for provider, info in PROVIDERS.items():
                box = QtWidgets.QGroupBox(info["label"])
                row = QtWidgets.QVBoxLayout(box)
                text = StatusLabel()
                text.setTextFormat(plain)
                text.setWordWrap(True)
                text.setAccessibleName(info["label"] + " status")
                enter = QtWidgets.QPushButton("Sign in…")
                leave = QtWidgets.QPushButton("Sign out…")
                for b in (enter, leave):
                    b.setAutoDefault(False)
                enter.setObjectName(provider + "-login")
                leave.setObjectName(provider + "-logout")
                enter.clicked.connect(lambda _=False, p=provider: self.login(p))
                leave.clicked.connect(lambda _=False, p=provider: self.logout(p))
                row.addWidget(text)
                actions = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight)
                actions.addWidget(enter)
                actions.addWidget(leave)
                row.addLayout(actions)
                self.content.addWidget(box)
                self.rows[provider] = (text, enter, leave)
            buttons = QtWidgets.QDialogButtonBox()
            refresh = buttons.addButton("Refresh", buttons.ButtonRole.ActionRole)
            refresh.setAutoDefault(False)
            refresh.clicked.connect(self.refresh)
            close = buttons.addButton(buttons.StandardButton.Close)
            close.setDefault(True)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)
            self.timer = QtCore.QTimer(self)
            self.timer.setInterval(100)
            self.timer.timeout.connect(self.collect)
            self.finished.connect(self.stop)
            self.reflow = QtCore.QTimer(self)
            self.reflow.setSingleShot(True)
            self.reflow.timeout.connect(self.fit_content)
            # Follow login changes made elsewhere. A changed file is read once it has stayed the same for a tick,
            # so a CLI still writing it is not caught halfway.
            self.stamps = {p: login_stamp(p) for p in PROVIDERS}
            self.changed = set()
            self.watch = QtCore.QTimer(self)
            self.watch.setInterval(1000)
            self.watch.timeout.connect(self.follow)
            self.watch.start()
            self.refresh()
            available = self.screen().availableGeometry()
            self.resize(min(available.width() * 9 // 10, self.fontMetrics().averageCharWidth() * 80),
                        min(available.height() * 8 // 10, self.fontMetrics().height() * 24))

        def fit_content(self, grow=False):
            style = self.style()
            bar = style.pixelMetric(QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent)
            width = self.scroll.width() - bar
            intro = self.content.itemAt(0).widget()
            intro.setMinimumHeight(intro.heightForWidth(max(1, width)))
            for label, enter, leave in self.rows.values():
                row = label.parentWidget().layout()
                actions = row.itemAt(1).layout()
                margins = row.contentsMargins() + label.parentWidget().contentsMargins()
                label.setMinimumHeight(label.heightForWidth(width - margins.left() - margins.right()))
                needed = enter.sizeHint().width() + leave.sizeHint().width() + actions.spacing()
                narrow = width - margins.left() - margins.right() < needed
                direction = actions.Direction.TopToBottom if narrow else actions.Direction.LeftToRight
                if actions.direction() != direction:
                    actions.setDirection(direction)
                row.invalidate()
                label.parentWidget().setMinimumHeight(
                    margins.top() + margins.bottom() + label.minimumHeight() + row.spacing()
                    + actions.minimumSize().height())
            self.content.invalidate()
            height = self.content.totalHeightForWidth(max(1, width))
            height = max(height, self.content.minimumSize().height())
            self.body.setMinimumHeight(height)
            if not grow:
                return
            chrome = self.height() - self.scroll.height()
            limit = self.screen().availableGeometry().height() * 8 // 10
            if self.height() < min(height + chrome, limit):
                self.resize(self.width(), min(height + chrome, limit))

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if hasattr(self, "reflow"):
                self.reflow.start(0)

        def start(self, provider, fn, note):
            if provider in self.jobs:
                return
            text, enter, leave = self.rows[provider]
            text.setText(note)
            enter.setEnabled(False)
            leave.setEnabled(False)
            self.jobs[provider] = self.pool.submit(fn)
            self.timer.start()

        def follow(self):
            for provider in PROVIDERS:
                stamp = login_stamp(provider)
                if stamp != self.stamps[provider]:
                    self.stamps[provider] = stamp
                    self.changed.add(provider)
                elif provider in self.changed and provider not in self.jobs:
                    self.changed.discard(provider)
                    self.start(provider, lambda p=provider: (read_status(p), ""), "Checking…")

        def refresh(self):
            for provider in PROVIDERS:
                self.start(provider, lambda p=provider: (read_status(p), ""), "Checking…")

        def collect(self):
            for provider, job in list(self.jobs.items()):
                if job.done():
                    del self.jobs[provider]
                    try:
                        status, note = job.result()
                    except Exception:
                        status, note = dict(state="unknown", account="",
                                            detail="Could not read the sign-in status."), ""
                    self.show_status(provider, status, note)
            if not self.jobs:
                self.timer.stop()

        def show_status(self, provider, status, note=""):
            text, enter, leave = self.rows[provider]
            state = status["state"]
            head = {"in": "Signed in", "out": "Signed out", "missing": "Not installed"}.get(state, "Status unknown")
            if status["account"]:
                head += " as " + status["account"]
            text.setText("\n".join(line for line in (head, status["detail"], note) if line))
            # Waiting for a sign-in ends when the window shows another login than before it, wherever it was read.
            if provider in self.signing_in and (state, status["account"]) != self.before.get(provider):
                self.signing_in.discard(provider)
            self.shown[provider] = state, status["account"]
            enter.setText("Switch account…" if state == "in" else "Sign in…")
            enter.setEnabled(state != "missing")
            leave.setEnabled(state == "in")
            self.fit_content(grow=True)

        def confirm(self, title, question, detail, action):
            box = MessageBox(self)
            box.setTextFormat(plain)
            box.setIcon(box.Icon.Warning)
            box.setWindowTitle(title)
            box.setText(question)
            box.setInformativeText(detail)
            yes = box.addButton(action, box.ButtonRole.AcceptRole)
            box.setDefaultButton(box.addButton(box.StandardButton.Cancel))
            box.exec()
            return box.clickedButton() is yes

        def login(self, provider):
            label = PROVIDERS[provider]["label"]
            if self.rows[provider][2].isEnabled() and not self.confirm(
                    f"Switch {label} account", f"Sign in to {label} with another account?",
                    f"This replaces the {label} login on this computer, including for other apps that use it. "
                    "Finish the sign-in in the terminal and browser that open.", "Continue to sign-in"):
                return
            try:
                sign_in(provider)
            except (ValueError, OSError) as exc:
                MessageBox.warning(self, "Sign in", str(exc) if isinstance(exc, ValueError)
                                              else "Could not open a terminal.")
                return
            self.signing_in.add(provider)
            self.before[provider] = self.shown.get(provider)
            # Without a login file (macOS keeps Claude's in the keychain) there is nothing to follow while away:
            # the window reads again each time it is shown, and Refresh stays there.
            keychain = sys.platform == "darwin" and login_stamp(provider) is None
            self.rows[provider][0].setText(
                "Finish signing in in the terminal and browser, then come back here or choose Refresh."
                if keychain else
                "Finish signing in in the terminal and browser. This window shows the new account by itself.")

            self.fit_content(grow=True)

        def logout(self, provider):
            label = PROVIDERS[provider]["label"]
            if not self.confirm(f"Sign out of {label}", f"Sign out of {label} on this computer?",
                                f"{label} agents cannot work until you sign in again. Other apps that use this "
                                "login are signed out too. Your chats and files stay.", "Sign out"):
                return

            def work():
                done = sign_out(provider)
                return read_status(provider), "" if done else "Sign-out could not be confirmed."
            self.start(provider, work, "Signing out…")

        def changeEvent(self, event):
            super().changeEvent(event)
            if event.type() == QtCore.QEvent.Type.FontChange and hasattr(self, "reflow"):
                self.reflow.start(0)
            if (event.type() == QtCore.QEvent.Type.ActivationChange and self.isActiveWindow()
                    and getattr(self, "signing_in", None)):
                # Coming back can happen before the sign-in has finished (the terminal or browser opening takes
                # the focus and gives it back). Read again, and keep following the login file until it changes.
                for provider in list(self.signing_in):
                    self.start(provider, lambda p=provider: (read_status(p), ""), "Checking…")

        def stop(self):
            self.timer.stop()
            self.watch.stop()
            self.pool.shutdown(wait=False, cancel_futures=True)

    dialog = Accounts()
    dialog.exec()
    dialog.deleteLater()
