"""Desktop window, tray and notifications for WingsDesk (pywebview + Qt).

desktop.py (the launcher) owns the server lifecycle and calls:

    ui = desktop_ui.build(webview.create_window, server_url, data_dir)
    webview.start(ui.start)        # ui.start runs in pywebview's worker thread
    ...                            # a second launch calls ui.show()
    ui.stop()                      # on exit

This module owns: the window, close-to-tray, the quit confirmation, the tray icon
(pending count and agent states) and desktop notifications.

Security model
- Stop requests require native confirmation. Command approvals stay in
  the paired owner panel (the polkit Pair flow), because an agent can launch this
  program too, so running in-process is not a trust boundary.
- The JavaScript API answers only while the window shows the server's own origin.
  It exposes agent names, states, model ids and counts. It never returns command
  text, paths, tokens or approval details. The only program it starts is the update of WingsDesk itself,
  which asks in a native window of its own.
- The session token is read from the local server page and used only for
  /api/overview on 127.0.0.1. It is never written to disk or logged.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

POLL_SECONDS = 3.0
TITLE = "WingsDesk"
_TOKEN = re.compile(r'__SESSION_TOKEN__\s*=\s*"([0-9a-f]{16,128})"')
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_ALERTS = {"limited": "Usage limit reached", "signin": "Sign-in needed",
           "billing": "Billing problem", "failed": "Stopped with an error", "context_full": "Context full",
           "question": "Terminal question"}
_STATES = set(_ALERTS) | {"working", "active", "tool", "busy", "idle", "approval", "offline", "unknown", "thinking", "waiting"}


# Only the text label (Qt names it "qt_msgbox_label"); the icon label keeps its own size.
DIALOG_STYLE = "QMessageBox QLabel#qt_msgbox_label { min-width: 480px; }"


def widen_dialogs(app) -> None:
    """Give every message box room for its text, and every window the app's colours (once per QApplication)."""
    if app is None:
        return
    sheet = app.styleSheet() or ""
    if DIALOG_STYLE not in sheet:
        app.setStyleSheet((sheet + "\n" + DIALOG_STYLE).strip())
    from qtpy import QtWidgets
    if isinstance(app, QtWidgets.QApplication):
        from wingsdesk.desktop.theme import Look
        Look.of(app)


def desktop_headers(port):
    """Only for the local chat root. Re-read after server restarts."""
    if not isinstance(port, int) or not 0 < port < 65536:
        return {}
    path = Path.home() / ".local/state/wingsdesk" / f"desktop-{port}.key"
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        value = path.read_bytes().strip()
    except OSError:
        return {}
    if not re.fullmatch(b"[a-f0-9]{64}", value):
        return {}
    return {"X-WingsDesk-Desktop": value.decode("ascii")}


def origin(url: str) -> tuple[str, str, int | None]:
    p = urllib.parse.urlsplit(url or "")
    return (p.scheme, (p.hostname or "").lower(), p.port)


def is_local_http(url: str) -> bool:
    scheme, host, _ = origin(url)
    return scheme == "http" and host in ("127.0.0.1", "localhost", "::1")


@dataclass
class Agent:
    name: str
    label: str
    state: str
    model: str = ""
    model_choice: bool = False
    account_choice: bool = False
    permission_mode: str | None = None
    asks: str = ""  # what its terminal asks, in our own words: "asks whether it may trust this folder."

    prompt_open: bool = False
    model_limited: bool = False

    def line(self) -> str:
        model = f" ({self.model})" if self.model else ""
        state = "model choice needed" if self.model_choice else _ALERTS.get(self.state, self.state)
        return f"{self.label}{model}: {state}"


@dataclass
class Snapshot:
    agents: list[Agent] = field(default_factory=list)
    ok: bool = False
    report_summary: tuple[float, int] | None = None
    ready_jobs: frozenset = frozenset()  # (job number, time of the report)

    @property
    def waiting(self) -> list[Agent]:
        return [a for a in self.agents if a.state == "approval"]

    @property
    def active(self) -> list[Agent]:
        return [a for a in self.agents if a.state not in ("offline", "idle", "unknown", *_ALERTS)]


def permission_mode(row):
    """Only mark an exact match from reported session data. A launch preset is not a live reading."""
    value = row.get("permissions")
    if not isinstance(value, str):
        return None
    if row.get("provider") == "codex":
        return {"workspace-write · on-request": "ask",
                "workspace-write · on-request · Automatic review": "auto",
                "danger-full-access · never": "full", "read-only · on-request": "read"}.get(value)
    if row.get("provider") == "claude":
        return {"default": "manual", "manual": "manual", "acceptEdits": "acceptEdits",
                "plan": "plan", "auto": "auto", "bypassPermissions": "bypassPermissions"}.get(value)
    return None


def parse_overview(payload) -> Snapshot:
    """Keep only display data and a recognized permission mode."""
    rows = payload.get("agents") if isinstance(payload, dict) else payload
    agents = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name", ""))
        if not _NAME.fullmatch(name):
            continue
        label = str(row.get("label") or name)[:64]
        state = str(row.get("state") or "unknown")
        state = state if state in _STATES else "unknown"
        model = str(row.get("model") or "")
        model = model if re.fullmatch(r"[A-Za-z0-9._:\-\[\]]{1,80}", model) else ""
        asks = row.get("asks") if state in ("question", "signin") and isinstance(row.get("asks"), str) else ""
        agents.append(Agent(name, label, state, model, row.get("model_choice") is True,
                            row.get("account_choice") is True, permission_mode(row), asks[:160], bool(row.get("approval") or row.get("asks")),
                            bool(row.get("limit_model")) and not row.get("busy")))
    ready = payload.get("ready_jobs") if isinstance(payload, dict) else None
    jobs = frozenset(tuple(r) for r in ready if isinstance(r, list) and len(r) == 2
                     and all(type(v) in (int, float) for v in r)) if isinstance(ready, list) else frozenset()
    summary = payload.get("report_summary") if isinstance(payload, dict) else None
    if (isinstance(summary, list) and len(summary) == 2 and type(summary[0]) in (int, float)
            and 0 <= summary[0] < 1e12 and type(summary[1]) is int and summary[1] >= 0):
        return Snapshot(agents, ok=True, report_summary=tuple(summary))
    return Snapshot(agents, ok=True, ready_jobs=jobs)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could forward the session token elsewhere: never follow one."""

    def redirect_request(self, *args, **kwargs):
        return None


_SAFE_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class OverviewClient:
    """Reads /api/overview from the local server with the page's session token.
    No proxies (environment proxy settings are ignored) and no redirects."""

    def __init__(self, server_url: str, opener=None):
        if not is_local_http(server_url):
            raise ValueError("Desktop UI only connects to a local http server")
        s, h, p = origin(server_url)
        self.base = f"{s}://{'[' + h + ']' if ':' in h else h}:{p}" if p else f"{s}://{h}"
        self._open = opener or _SAFE_OPENER.open
        self._token: str | None = None
        self.report_cursor = None

    def _get(self, path: str, headers=None) -> bytes:
        if path == "/" and self.base.startswith("http://127.0.0.1:"):
            headers = desktop_headers(origin(self.base)[2])
        req = urllib.request.Request(self.base + path, headers=headers or {})
        with self._open(req, timeout=3) as resp:
            return resp.read(4 * 1024 * 1024)

    def _refresh_token(self) -> None:
        m = _TOKEN.search(self._get("/").decode("utf-8", "replace"))
        self._token = m[1] if m else None

    def snapshot(self) -> Snapshot:
        for attempt in (0, 1):
            try:
                if not self._token:
                    self._refresh_token()
                if not self._token:
                    return Snapshot()
                cursor = self.report_cursor
                body = self._get("/api/overview", {
                    "X-Session-Token": self._token,
                    "X-WingsDesk-Reports": "baseline" if cursor is None else str(cursor),
                })
                return parse_overview(json.loads(body))
            except urllib.error.HTTPError as e:
                if e.code == 403 and attempt == 0:  # server restarted: new token
                    self._token = None
                    continue
                return Snapshot()
            except (OSError, ValueError):
                return Snapshot()
        return Snapshot()


class Notifier:
    """Decides which changes deserve a notification. Pure logic, easy to test."""

    def __init__(self):
        self.enabled = True
        self.quiet = False
        self.target = None
        self.terminal_target = None
        self._seen: set[tuple[str, str, str]] = set()
        self.report_cursor = None
        self._jobs = None  # unknown until the first answer: what was ready before is in the list, not announced again

    def changes(self, snap: Snapshot) -> list[str]:
        if not snap.ok:
            return []
        # The next question of the same agent is news too: first the folder, then the hooks.
        now = {(a.name, "account" if a.account_choice else "choice" if a.model_choice else a.state, a.asks) for a in snap.agents
               if a.state == "approval" or a.state in _ALERTS}
        fresh = now - self._seen
        self._seen = now
        if snap.report_summary is not None:
            latest, count = snap.report_summary
            jobs = count if self.report_cursor is not None and latest > self.report_cursor else 0
            self.report_cursor = latest
        else:
            # Compatibility with a previous server until the next restart.
            jobs = len(snap.ready_jobs - self._jobs) if self._jobs is not None else 0
            self._jobs = (self._jobs or frozenset()) | snap.ready_jobs
        if not self.enabled or self.quiet:
            return []
        by = {a.name: a for a in snap.agents}
        if fresh or jobs:
            self.terminal_target = None
        job_text = "A job is ready to check." if jobs == 1 else f"{jobs} jobs are ready to check."
        if jobs and not fresh:
            self.target = None
            return [job_text + " Open Jobs."]
        # Keep the agent as the click destination when jobs arrive too.
        suffix = " " + job_text if jobs else ""
        # Qt provides one click target for the whole tray, so simultaneous
        # banners could open the wrong agent. Show a single overview instead.
        if len(fresh) > 1:
            self.target = min(fresh)[0]
            return [f"{len(fresh)} agents need attention. Open Agents to review." + suffix]
        messages = []
        for name, kind, asks in sorted(fresh):
            self.target = name
            label = by[name].label
            if kind == "question" or asks:
                self.terminal_target = name
                messages.append(f"{label} {asks or 'needs your answer.'} Open the terminal.")
            elif kind in _ALERTS:
                messages.append(f"{label} · {_ALERTS[kind]}. Check the terminal.")
            elif kind == "account":
                messages.append(f"{label} needs an account choice. Open Agents to review.")
            elif kind == "choice":
                messages.append(f"{label} needs a model choice. Open its terminal.")
            else:
                messages.append(f"{label} is waiting for your approval in its terminal.")
        return [message + suffix for message in messages]


def workspace_name() -> str:
    """The folder of an additional window; empty for the main one."""
    return Path(os.environ.get("WINGSDESK_WORKSPACE", "")).name


def app_title() -> str:
    name = workspace_name()
    return f"{name} – {TITLE}" if name else TITLE


def tray_icon(path: Path, name: str):
    """The app icon. An additional window adds its folder's first letter, so two icons can be told apart."""
    from qtpy import QtCore, QtGui
    icon = QtGui.QIcon(str(path))
    letter = next((c for c in name if c.isalnum()), "")
    if not letter:
        return icon
    picture = icon.pixmap(64, 64)
    if picture.isNull():
        return icon
    side = picture.deviceIndependentSize().width()
    paint = QtGui.QPainter(picture)
    paint.setRenderHint(QtGui.QPainter.Antialiasing)
    circle = QtCore.QRectF(side * .38, side * .38, side * .6, side * .6)
    paint.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), side * .04))
    paint.setBrush(QtGui.QColor("#b45309"))
    paint.drawEllipse(circle)
    font = QtGui.QFont(paint.font())
    font.setBold(True)
    font.setPixelSize(round(side * .42))
    paint.setFont(font)
    paint.drawText(circle, QtCore.Qt.AlignCenter, letter.upper())
    paint.end()
    return QtGui.QIcon(picture)


def tooltip(snap: Snapshot) -> str:
    if not snap.ok:
        return f"{app_title()}: server not reachable"
    lines = [app_title() + (f" ({len(snap.waiting)} waiting)" if snap.waiting else "")]
    lines += [a.line() for a in snap.agents]
    return "\n".join(lines)


def window_title(snap: Snapshot) -> str:
    n = len(snap.waiting) if snap.ok else 0
    title = app_title()
    return f"{title} ({n} waiting)" if n else title


UNSAVED = "Text in the open workspace is not saved yet and would be lost."


def quit_message(snap: Snapshot, owns_server: bool = False, unsaved: bool = False) -> str:
    active = snap.active if snap.ok else []
    parts = ["Quit WingsDesk?"]
    if unsaved:
        parts.append(UNSAVED)
    if active:
        parts.append("Still active: " + ", ".join(a.line() for a in active) + ".")
    if owns_server:
        parts.append("The chat server will stop, so agents lose the chat until you reopen the app.")
    elif active:
        parts.append("Agents and the chat server keep running.")
    return " ".join(parts)


class DesktopApi:
    """Exposed to the page as window.pywebview.api. Origin checked. Stop requests require a native dialog."""

    def __init__(self, ui: "DesktopUi"):
        self._ui = ui
        self._model_lock = threading.Lock()
        self._model_pending = set()

    def _trusted(self) -> bool:
        win = self._ui.window
        try:
            current = win.get_current_url() if win else None
        except Exception:
            return False
        return bool(current) and origin(current) == origin(self._ui.server_url)

    def status(self):
        if not self._trusted():
            return None
        snap = self._ui.snapshot
        with self._model_lock:
            pending = self._model_pending.copy()
        names = []
        if pending:
            from wingsdesk.desktop.agents import live_instances
            names = [n for n, row in live_instances(self._ui.data_dir).items() if row["token"] in pending]
        return {"ok": snap.ok, "waiting": len(snap.waiting),
                **({"modelPending": names} if names else {}),
                "agents": [{"name": a.name, "label": a.label, "state": a.state, "model": a.model}
                           for a in snap.agents]}

    def appearance_changed(self):
        theme = getattr(self._ui, "theme", None)
        if theme and self._trusted():
            theme.changed.emit()

    def open_in_editor(self, name, path, line=1):
        if not self._trusted() or getattr(getattr(self._ui, "room_server", None), "guest", False):
            return "unavailable"
        from wingsdesk.desktop.editor import open_in_editor
        return open_in_editor(self._ui, name, path, line)

    def open_terminal(self, name):
        """Shows the agent's terminal. The page can't type in it: only the owner's keyboard reaches it."""
        bridge = getattr(self._ui, "stop_bridge", None)
        if (not self._trusted() or not isinstance(name, str) or not _NAME.fullmatch(name) or os.name == "nt"
                or bridge is None or getattr(getattr(self._ui, "room_server", None), "guest", False)):
            return False
        bridge.terminal.emit(name)
        return True

    def workspace_paths(self, tokens):
        """Resolve existing local links for display in the owner's desktop only."""
        if (not self._trusted() or getattr(getattr(self._ui, "room_server", None), "guest", False)
                or not isinstance(tokens, list) or not 0 < len(tokens) <= 200
                or not all(isinstance(t, str) and len(t) == 32 for t in tokens)):
            return {}
        from contextlib import closing
        from wingsdesk.server.workspaces import database
        with closing(database(self._ui.data_dir)) as db:
            marks = ",".join("?" for _ in tokens)
            return dict(db.execute(f"SELECT token, folder FROM links WHERE folder IS NOT NULL AND token IN ({marks})", tokens))

    def choose_workspace_folder(self):
        """Asks the owner for a project folder. Returns its name, its full path to show, and a token; the page cannot supply a path."""
        from concurrent.futures import Future, TimeoutError
        bridge = getattr(self._ui, "stop_bridge", None)
        if (not self._trusted() or bridge is None
                or getattr(getattr(self._ui, "room_server", None), "guest", False)):
            return None
        future = Future()
        bridge.changes_folder.emit(future)
        try:
            return future.result(timeout=600)
        except (OSError, TimeoutError):
            return None

    def start_agent_menu(self):
        """Opens the app's own "Start agent" menu at the mouse. The page can't choose or start an agent."""
        bridge = getattr(self._ui, "stop_bridge", None)
        if not self._trusted() or bridge is None or getattr(getattr(self._ui, "room_server", None), "guest", False):
            return False
        bridge.start_menu.emit()
        return True

    def review_account(self, name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            return "unavailable"
        from wingsdesk.agents.claude_account import review
        return review(self._ui, name, self._trusted)

    def request_model(self, name, model):
        """Native owner confirmation only. Pin the request to one wrapper generation."""
        from concurrent.futures import Future, TimeoutError
        from wingsdesk.agents.claude_launch import MODELS
        from wingsdesk.agents.live_model import readiness, command, matches
        from wingsdesk.desktop.agents import control_path, live_instances
        from wingsdesk.desktop.compact import submit
        ui = self._ui
        bridge = getattr(ui, "stop_bridge", None)
        if (os.name == "nt" or not self._trusted() or not isinstance(name, str)
                or not _NAME.fullmatch(name) or not command("claude", model) or model not in MODELS
                or not hasattr(bridge, "model") or getattr(getattr(ui, "room_server", None), "guest", False)):
            return "unavailable"
        row = live_instances(ui.data_dir).get(name, {})
        if row.get("base") != "claude":
            return "unavailable"
        token = row["token"]
        ticket = control_path(ui.data_dir, token).with_suffix(".sessions")
        marker = ticket.with_suffix(".model-ready")
        with self._model_lock:
            if token in self._model_pending:
                return "pending"
            self._model_pending.add(token)
        future = Future()
        try:
            if ticket.is_symlink() or marker.is_symlink() or not marker.is_file():
                return "legacy"
            nonce = ticket.read_text("ascii")
            if not re.fullmatch("[0-9a-f]{32}", nonce) or marker.read_text("ascii") != nonce:
                return "unavailable"
            bridge.model.emit(name, model, future)
            if not future.result(timeout=90):
                return "cancelled"
            deadline = time.monotonic() + 300
            sent = False
            while time.monotonic() < deadline:
                current = live_instances(ui.data_dir).get(name, {})
                if (ui._stop.is_set() or not self._trusted() or getattr(getattr(ui, "room_server", None), "guest", False)
                        or current.get("token") != token or current.get("base") != "claude"
                        or ticket.is_symlink() or ticket.read_text("ascii") != nonce
                        or any(ticket.with_suffix(ext).exists() for ext in (".switch", ".stop"))):
                    return "cancelled"
                snap = ui.snapshot
                agent = next((a for a in snap.agents if a.name == name), None)
                if not snap.ok or not agent:
                    return "unavailable"
                if matches(model, agent.model, MODELS):
                    if sent:
                        from wingsdesk.agents.launch_settings import remember_claude
                        remember_claude(ui.data_dir, model)
                    return "active"
                if sent:
                    time.sleep(.5)
                    continue
                # The trusted native owner click is the capability. No web-supplied identity.
                verdict, _ = readiness(dict(vars(agent), provider="claude", models=MODELS), model)
                if verdict == "refuse":
                    return "unavailable"
                if verdict == "send" and not agent.prompt_open:
                    result = submit(ui, name, token, ticket, nonce, model=model)
                    if result != "sent":
                        return result
                    sent = True
                    deadline = time.monotonic() + 20
                time.sleep(.5)
            return "unconfirmed" if sent else "expired"
        except (OSError, ValueError, TimeoutError):
            future.cancel()
            return "unavailable"
        finally:
            with self._model_lock:
                self._model_pending.discard(token)

    def request_compact(self, name):
        return self._terminal_action(name, False)

    def request_permissions(self, name):
        # The webview can request the chooser, never supply a permission mode.
        return self._terminal_action(name, True)

    def _terminal_action(self, name, permissions):
        from concurrent.futures import Future, TimeoutError
        from wingsdesk.desktop.agents import control_path, live_instances
        from wingsdesk.desktop.compact import idle, submit
        bridge = getattr(self._ui, "stop_bridge", None)
        if (not self._trusted() or not isinstance(name, str) or not _NAME.fullmatch(name)
                or os.name == "nt" or bridge is None or getattr(getattr(self._ui, "room_server", None), "guest", False)):
            return "unavailable"
        row = live_instances(self._ui.data_dir).get(name)
        if not row or row.get("base") not in ("codex", "claude"):
            return "unavailable"
        token = row["token"]
        if not idle(self._ui, name, token):
            return "busy"
        ticket = control_path(self._ui.data_dir, token).with_suffix(".sessions")
        try:
            if ticket.is_symlink() or not ticket.is_file():
                return "unavailable"
            if permissions and not ticket.with_suffix(".live-ready").is_file():
                return "legacy"
            nonce = ticket.read_text("ascii")
            future = Future()
            target = None
            if permissions and row["base"] == "codex":
                from wingsdesk.approvals.codex_live_permissions import full_target, confirm_full
                target = full_target(name)
            signal = bridge.permissions if permissions else bridge.compact
            signal.emit(name, token, future)
            choice = future.result(timeout=90)
            if not choice or not self._trusted():
                return "cancelled"
            if permissions and not isinstance(choice, str):
                return "unavailable"
            result = submit(self._ui, name, token, ticket, nonce, choice if permissions else None)
            if permissions and target and choice == "full" and result == "confirm":
                def still_current():
                    current = live_instances(self._ui.data_dir).get(name, {})
                    return (self._trusted() and current.get("token") == token and current.get("base") == "codex"
                            and not ticket.is_symlink() and ticket.read_text("ascii") == nonce
                            and not ticket.with_suffix(".switch").exists()
                            and not ticket.with_suffix(".stop").exists()
                            and full_target(name) == target)
                result = confirm_full(target, still_current)
            if permissions and result in ("sent", "confirm", "unconfirmed"):
                return {"status": result, "mode": choice}
            return result
        except (OSError, ValueError, TimeoutError):
            return "unavailable"

    def request_switch(self, name):
        return self._request_agent(name, switch=True)

    def update_now(self):
        """The owner's click on Update now. "" if the update window opens: it asks before it stops or replaces anything."""
        if not self._trusted() or getattr(getattr(self._ui, "room_server", None), "guest", False):
            return "unavailable"
        if self._ui.unsaved():
            return "unsaved"
        from wingsdesk.desktop import update_window
        return update_window.start(self._ui)

    def update_result(self):
        """What the update window has to say to the version that it opened. Only once."""
        if not self._trusted():
            return None
        from wingsdesk.desktop import update_window
        return update_window.take_result(self._ui.data_dir)

    def request_stop(self, name):
        return self._request_agent(name, switch=False)

    def _request_agent(self, name, *, switch):
        if not self._trusted() or not isinstance(name, str) or not _NAME.fullmatch(name):
            return False
        bridge = getattr(self._ui, "stop_bridge", None)
        if bridge is None or getattr(getattr(self._ui, "room_server", None), "guest", False):
            return False
        from wingsdesk.desktop.agents import live_instances
        row = live_instances(self._ui.data_dir).get(name)
        if not row:
            return False
        if switch:
            if row.get("base") not in ("codex", "claude"):
                return False
            bridge.switching.emit(name, row["token"])
        else:
            bridge.requested.emit(name, row["token"])
        return True

    def notifications(self, on=None):
        if not self._trusted():
            return None
        if isinstance(on, bool):
            self._ui.notifier.enabled = on
            tray = getattr(self._ui, "tray", None)
            if tray is not None and hasattr(tray, "sync_notifications"):
                tray.sync_notifications(on)
        return self._ui.notifier.enabled


class _Tray:
    """Qt system tray. All Qt calls are marshalled onto the Qt main thread."""

    def __init__(self, ui: "DesktopUi", icon_path: Path):
        from qtpy import QtCore, QtGui, QtWidgets
        self.QtWidgets = QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is None:
            raise RuntimeError("Qt application is not running")

        class Bridge(QtCore.QObject):
            call = QtCore.Signal(object)

            @QtCore.Slot(object)
            def run(self, fn):
                fn()

        self._bridge = Bridge()
        self._bridge.moveToThread(app.thread())
        # Receiver lives on the GUI thread, so emits from other threads are queued.
        self._bridge.call.connect(self._bridge.run)
        self.available = QtWidgets.QSystemTrayIcon.isSystemTrayAvailable()
        self._ui = ui
        self._icon_path = icon_path
        self._tray = None
        self._run(self._create)

    def _run(self, fn):
        self._bridge.call.emit(fn)

    def _create(self):
        from qtpy import QtWidgets
        if not self.available:
            return
        name = workspace_name()
        self._tray = QtWidgets.QSystemTrayIcon(tray_icon(self._icon_path, name))
        menu = QtWidgets.QMenu()
        menu.addAction(f"Show {name}" if name else "Show WingsDesk", self._ui.show)
        self._agents_sep = menu.addSeparator()
        self._agent_actions = []
        menu.addSeparator()
        self._notify = menu.addAction("Notifications")
        self._notify.setCheckable(True)
        self._notify.setChecked(self._ui.notifier.enabled)
        self._notify.toggled.connect(lambda on: setattr(self._ui.notifier, "enabled", on))
        menu.addAction(f"Quit {name}…" if name else "Quit WingsDesk…", self._ui.confirm_quit)
        self._menu = menu
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._activated)
        self._account_notice = False
        self._notice_target = None
        self._terminal_target = None
        self._tray.messageClicked.connect(self._clicked)
        self._tray.setToolTip(app_title())
        self._tray.show()

    def _clicked(self):
        self._ui.show()
        if self._account_notice:
            self._account_notice = False
            from wingsdesk.desktop.accounts import show_accounts
            show_accounts(self._ui.window.native)
        elif self._notice_target:
            name, self._notice_target = self._notice_target, None
            terminal, self._terminal_target = self._terminal_target, None
            if terminal == name and not any(a.name == name and (a.state == "question" or a.asks)
                                            for a in self._ui.snapshot.agents):
                return
            if not any(a.name == name for a in self._ui.snapshot.agents):
                return
            url = urllib.parse.urlsplit(self._ui.server_url)
            server = json.dumps(f"{url.scheme}://{url.netloc}")
            if terminal == name:
                self._ui.window.native.webview.page().runJavaScript(
                    f"if (location.origin === {server} && location.pathname === '/') "
                    f"window.AgentsPanel?.answer({json.dumps(name)})")
                return
            self._ui.window.native.webview.page().runJavaScript(
                f"if (location.origin === {server} && location.pathname === '/' && "
                f"!document.querySelector('dialog[open]')) window.AgentsPanel?.focus({json.dumps(name)})")

    def login_notice(self, text):
        def apply():
            if self._ui.quitting or not self._ui.notifier.enabled or self._ui.notifier.quiet:
                return
            if self._tray and self._tray.supportsMessages():
                self._notice_target = None
                self._account_notice = True
                self._tray.showMessage(TITLE, text, self.QtWidgets.QSystemTrayIcon.Information, 8000)
            else:
                from wingsdesk.desktop.theme import MessageBox
                MessageBox.information(self._ui.window.native, "Accounts", text)
        self._run(apply)

    def sync_notifications(self, on):
        """Keep the tray checkbox in step when Settings changes the same switch."""
        def apply():
            if self._tray and self._notify.isChecked() != on:
                self._notify.setChecked(on)
        self._run(apply)

    def _activated(self, reason):
        if reason in (self.QtWidgets.QSystemTrayIcon.Trigger, self.QtWidgets.QSystemTrayIcon.DoubleClick):
            self._ui.show()

    def update(self, snap: Snapshot, messages: list[str]):
        target = self._ui.notifier.target
        terminal = self._ui.notifier.terminal_target
        def apply():
            if not self._tray:
                return
            self._tray.setToolTip(tooltip(snap))
            lines = [a.line() for a in snap.agents] if snap.ok else []
            # Reuse existing actions; add or delete only the difference.
            while len(self._agent_actions) < len(lines):
                act = self.QtWidgets.QAction(self._menu) if hasattr(self.QtWidgets, "QAction") else None
                if act is None:
                    from qtpy import QtGui
                    act = QtGui.QAction(self._menu)
                act.setEnabled(False)
                self._menu.insertAction(self._agents_sep, act)
                self._agent_actions.append(act)
            while len(self._agent_actions) > len(lines):
                act = self._agent_actions.pop()
                self._menu.removeAction(act)
                act.deleteLater()
            for act, text in zip(self._agent_actions, lines):
                act.setText(text)
            if self._ui.notifier.quiet or not self._ui.notifier.enabled:
                return
            for text in messages:
                self._notice_target = target
                self._terminal_target = terminal
                self._account_notice = False
                self._tray.showMessage(TITLE, text, self.QtWidgets.QSystemTrayIcon.Information, 8000)
        self._run(apply)

    def hide(self):
        self._run(lambda: self._tray and self._tray.hide())


class DesktopUi:
    def __init__(self, window_factory, server_url: str, data_dir: Path, *, client=None,
                 icon_path: Path | None = None, tray_factory=None):
        if not is_local_http(server_url):
            raise ValueError("server_url must be a local http URL")
        self.server_url = server_url
        self.data_dir = Path(data_dir)
        self.client = client or OverviewClient(server_url)
        self.notifier = Notifier()
        self.snapshot = Snapshot()
        self._last_title = None
        self._tray_snapshot = None
        self.quitting = False
        self.owns_server = False  # desktop.py sets True when it started the server
        self.tray = None
        self._tray_factory = tray_factory or _Tray
        self._icon = icon_path or Path(__file__).resolve().parents[2] / "static" / "wingsdesk.png"
        self._stop = threading.Event()
        self._asking = threading.Event()
        self._quit_flow = None   # tests put a quit_flow.QuitFlow here
        self._gui_bridge = None
        self._thread: threading.Thread | None = None
        self.api = DesktopApi(self)
        self.window = window_factory(window_title(self.snapshot), server_url, js_api=self.api,
                                     width=1280, height=860, min_size=(720, 520))
        self.window.events.closing += self._on_closing

    # -- lifecycle (called by desktop.py) --------------------------------------
    def start(self):
        """Runs in pywebview's worker thread once the GUI loop is up."""
        try:
            self.tray = self._tray_factory(self, self._icon)
        except Exception:
            self.tray = None  # No tray: closing the window then quits normally.
        self._thread = threading.Thread(target=self._poll, name="desktop-poll", daemon=True)
        self._thread.start()
        if hasattr(self, "room_server") and not getattr(self.room_server, "guest", False):
            threading.Thread(target=self._watch_accounts, name="desktop-accounts", daemon=True).start()

    def _watch_accounts(self):
        from wingsdesk.desktop.accounts import LoginWatch, change_message
        from wingsdesk.agents.account_change import remember
        watch = LoginWatch()

        def update():
            try:
                remember(self.data_dir, watch.known.get("claude"))
            except OSError:
                pass  # Retry on the next login event.

        update()
        while not self._stop.wait(5):
            changes = watch.check()
            if changes:
                update()
            if changes and self.tray and self.notifier.enabled and not self._stop.is_set():
                self.tray.login_notice("\n".join(change_message(*pair) for pair in changes))

    def show(self):
        try:
            self.window.show()
            # The window library's restore() also ends "maximized" and full screen, so the window would shrink.
            forward = getattr(self, "bring_forward", None)
            forward() if forward else self.window.restore()
        except Exception:
            pass

    def stop(self):
        self._stop.set()
        if self.tray:
            try:
                self.tray.hide()
            except Exception:
                pass

    def tray_available(self) -> bool:
        return bool(self.tray and getattr(self.tray, "available", False))

    # -- window behaviour ------------------------------------------------------
    def _on_closing(self):
        """Close hides to the tray. Only Quit (or no tray) really closes."""
        # No dialog here: this handler runs on the GUI thread, where a blocking
        # confirmation dialog could deadlock. Without a tray, closing quits at
        # once only when nothing is active; otherwise ask asynchronously.
        if getattr(self, "server_busy", False):
            return False
        if self.quitting:
            self.stop()
            return True
        if not self.tray_available():
            snap = self.snapshot
            self.confirm_quit(only_if_needed=snap.ok and not snap.active and not self.owns_server)
            return False
        self.window.hide()
        return False

    def unsaved(self) -> bool:
        """Whether the page has text that closing would lose. Not on the GUI thread: the answer comes there.
        A page that hangs never answers, so the question has its own thread and Quit waits for it only a second."""
        answer, came = [], threading.Event()

        def ask():
            try:
                answer.append(self.window.evaluate_js("window.WorkspaceWindow?.current()?.hasUnsaved?.() === true"))
            except Exception:
                pass
            came.set()
        threading.Thread(target=ask, name="desktop-unsaved", daemon=True).start()
        came.wait(1)
        return answer == [True]

    def _confirm(self) -> bool:
        try:
            return bool(self.window.create_confirmation_dialog(
                TITLE, quit_message(self.snapshot, self.owns_server, self.unsaved())))
        except Exception:
            return False  # Never quit on a dialog failure.

    def quit(self):
        """Close the app now, without asking (used after a confirmed Quit and by
        programmatic shutdown). Never routes through the close-to-tray logic."""
        self.quitting = True
        self.stop()
        try:
            self.window.destroy()
        except Exception:
            pass

    def confirm_quit(self, hosting_agreed=False, *, only_if_needed=False):
        """Ask, then quit. `only_if_needed`: without the question when no text would be lost.
        `hosting_agreed`: the owner has just said yes to disconnecting teammates, in the question of an update."""
        if getattr(self, "server_busy", False) or self._asking.is_set():   # one dialog at a time
            return
        self._asking.set()

        def ask():
            try:
                from wingsdesk.desktop import quit_flow
                flow = self._quit_flow or quit_flow.QuitFlow(self.data_dir, self.client)
                answer = quit_flow.decide(flow, self._ask_quit, unsaved=self.unsaved(), owns_server=self.owns_server,
                                          others=self._other_agents, hosting_agreed=hosting_agreed)
                if answer == quit_flow.QUIT:
                    self.quit()
                elif answer == quit_flow.KEEP:
                    self.keep_running()
            except Exception:
                pass  # Never quit on an error: the window stays as it is.
            finally:
                self._asking.clear()
        threading.Thread(target=ask, name="desktop-quit", daemon=True).start()

    def _other_agents(self, own):
        """Active agents this app did not start: Quit never stops them, but names them. Unknown status asks too."""
        snap = self.client.snapshot()
        if not snap.ok:
            return ["Agent status could not be read."]
        after = ", without the chat until you reopen the app" if self.owns_server else ""
        return [f"{a.line()} (not started by this app: it keeps running{after})" for a in snap.active
                if a.name not in own]

    def keep_running(self):
        """Hide the window; the process, the chat server and the agents go on. The tray, or opening the app again
        (main.Instance wakes this process), brings the window back without starting anything twice."""
        try:
            self.window.hide()
        except Exception:
            pass

    def _ask_quit(self, dialog):
        """Show a quit_flow.Dialog on the Qt main thread and wait for the answer (from the desktop-quit thread)."""
        self.show()
        from wingsdesk.desktop import quit_flow
        from qtpy import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is None:
            return quit_flow.CANCEL
        if self._gui_bridge is None:
            class Bridge(QtCore.QObject):
                call = QtCore.Signal(object)

                @QtCore.Slot(object)
                def run(self, fn):
                    fn()
            bridge = Bridge()
            bridge.moveToThread(app.thread())
            bridge.call.connect(bridge.run)
            self._gui_bridge = bridge
        answer, done = [], threading.Event()

        def run():
            try:
                answer.append(quit_flow.show_dialog(getattr(self.window, "native", None), dialog, TITLE))
            finally:
                done.set()
        self._gui_bridge.call.emit(run)
        while not done.wait(0.5):
            if self._stop.is_set():
                return quit_flow.CANCEL
        return answer[0] if answer else quit_flow.CANCEL

    # -- polling -----------------------------------------------------------------
    def tick(self) -> Snapshot:
        snap = self.client.snapshot()
        self.snapshot = snap
        messages = self.notifier.changes(snap)
        # Quit also reads snapshots. Only a delivered poll advances notifications.
        if isinstance(self.client, OverviewClient):
            self.client.report_cursor = self.notifier.report_cursor
        # Keep polling for every transition, but only queue changed work on Qt.
        title = window_title(snap)
        if title != self._last_title:
            try:
                self.window.set_title(title)
            except Exception:
                pass  # Retry on the next tick if the window was still starting.
            else:
                self._last_title = title
        if self.tray and self.tray.available and (messages or snap != self._tray_snapshot):
            self.tray.update(snap, messages)
            self._tray_snapshot = snap
        return snap

    def _poll(self):
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(POLL_SECONDS)


def build(window_factory, server_url: str, data_dir) -> DesktopUi:
    return DesktopUi(window_factory, server_url, Path(data_dir))
