"""Native command palette. Actions navigate or fill a draft, never submit one."""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit


class Action(NamedTuple):
    label: str
    control: str
    text: str = ""


ACTIONS = (
    Action("Agent overview", "overview-toggle"),
    Action("Changes and Git status", "changes-toggle"),
    Action("Approvals", "approvals-toggle"),
    Action("Open the session launcher", "session-new"),
    Action("Show or hide jobs", "jobs-toggle"),
    Action("Show or hide pinned tasks", "pins-toggle"),
    Action("Show or hide room rules", "rules-toggle"),
    Action("Schedule a message", "schedule-btn"),
    Action("Focus message composer", "input"),
    Action("Draft a code review request", "input",
           "Review the current changes. Report regressions and missing tests with file and line references. "),
    Action("Draft a test request", "input",
           "Verify the changes on the integration branch. Report the commands, failures, skips and any untested paths. "),
    Action("Draft a handoff", "input",
           "Summarize the goal, changes, test results, remaining blockers and who owns the next step. "),
    Action("Open settings", "settings-toggle"),
    Action("Open help", "help-btn"),
)


def search(query):
    terms = query.casefold().split()
    return [a for a in ACTIONS if all(term in a.label.casefold() for term in terms)]


def commands(snapshot, query):
    """Build choices for current registrations only. No transcript or account data."""
    terms = query.casefold().split()
    rows = []
    for agent in snapshot.agents:
        if agent.state == "offline":
            continue
        for verb in ("status", "usage", "compact", "switch", "stop", "permissions"):
            label = f"/{verb} @{agent.name}"
            if all(term in label.casefold() for term in terms):
                rows.append(label)
    return rows


def command_script(label, server_url):
    import re
    match = re.fullmatch(r"/(status|usage|compact|switch|stop|permissions) @([A-Za-z0-9_.-]{1,64})", label)
    if not match:
        raise ValueError("Unknown agent command")
    url = urlsplit(server_url)
    target = json.dumps(match[2])
    call = ("window.AgentsPanel?.focus(" + target + ")" if match[1] == "permissions"
            else "window.AgentCommands?.handle(" + json.dumps(label) + ")")
    return ("if(location.origin===" + json.dumps(f"{url.scheme}://{url.netloc}") +
            " && location.pathname==='/' && !document.querySelector('dialog[open]')){" + call + "}")


def script(action, server_url):
    if action not in ACTIONS:
        raise ValueError("Unknown quick action")
    url = urlsplit(server_url)
    origin = f"{url.scheme}://{url.netloc}"
    # Check origin and route in the same execution as the action. A draft may
    # already contain text or a selected range, so append instead of replacing.
    return """(() => {
        if (location.origin !== %s || location.pathname !== '/') return false;
        const el = document.getElementById(%s);
        if (!el || el.disabled || document.querySelector('dialog[open]')) return false;
        if (el.id !== 'input') { el.click(); return true; }
        const draft = %s;
        el.focus();
        if (draft) {
            if (el.value && !/\\s$/.test(el.value)) el.value += ' ';
            el.value += draft;
            el.setSelectionRange(el.value.length, el.value.length);
            el.dispatchEvent(new Event('input', {bubbles: true}));
        }
        return true;
    })()""" % (json.dumps(origin), json.dumps(action.control), json.dumps(action.text))


def save_download(request, server_url, choose):
    """Only handle room-generated file blobs, always with a user-selected destination."""
    url = urlsplit(server_url)
    if not request.url().toString().startswith("blob:" + url.scheme + "://" + url.netloc + "/"):
        request.cancel()
        return
    name = request.suggestedFileName().replace("\\", "/").split("/")[-1]
    if not name or name.startswith(".") or ":" in name or any(ord(c) < 32 for c in name):
        name = "Attachment"
    selected = choose(name)
    if not selected:
        request.cancel()
        return
    dest = Path(selected)
    request.setDownloadDirectory(str(dest.parent))
    request.setDownloadFileName(dest.name)
    request.accept()


def install_access(page, server_url, guest=False):
    """Attach credentials in Qt only. They never enter a URL or the JS bridge."""
    from qtpy.QtWebEngineCore import QWebEngineUrlRequestInterceptor
    from wingsdesk.desktop.ui import desktop_headers
    from wingsdesk.approvals.claude_permission_hook import KEY
    import hmac
    room = urlsplit(server_url)
    owner = "127.0.0.1:8312"
    panel_paths = {"/", "/assets/owner.js", "/assets/owner.css", "/pair-mode",
                   "/pair-desktop", "/pending", "/decide", "/depart"}

    class Access(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url = info.requestUrl()
            if url.scheme() != "http" or url.host() != "127.0.0.1" or url.userInfo():
                return
            if (url.authority() == room.netloc and url.path() == "/" and
                    info.resourceType() == info.ResourceType.ResourceTypeMainFrame):
                for name, value in desktop_headers(room.port).items():
                    info.setHttpHeader(name.encode(), value.encode())
            elif (not guest and room.netloc == "127.0.0.1:8300" and url.authority() == owner
                  and url.path() in panel_paths and info.firstPartyUrl().authority() == room.netloc
                  and info.firstPartyUrl().scheme() == "http"):
                try:
                    if KEY.is_symlink() or not KEY.is_file():
                        return
                    key = KEY.read_bytes()
                except OSError:
                    return
                if len(key) == 32:
                    proof = hmac.digest(key, b"WingsDesk desktop owner v1", "sha256").hex()
                    info.setHttpHeader(b"X-WingsDesk-Owner-App", proof.encode())

    access = Access(page)
    page.setUrlRequestInterceptor(access)
    return access


def allow_copying(page, server_url):
    """Lets the chat put pictures on the clipboard ("Copy image"). Only while the window shows the chat page itself:
    an uploaded file has the same address up to its path.

    The window library refuses every clipboard request of a page. This Qt setting answers writing before it is asked;
    reading the clipboard is a separate setting (JavascriptCanPaste), stays off, and is still refused."""
    from qtpy.QtWebEngineCore import QWebEngineSettings
    from wingsdesk.desktop.ui import origin

    def apply(url):
        page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,
                                     origin(url.toString()) == origin(server_url) and url.path() == "/")
    page.urlChanged.connect(apply)
    apply(page.url())


def install(ui):
    """Called on the pywebview worker. All Qt objects are created on the GUI thread."""
    from qtpy import QtCore, QtGui, QtWidgets
    from wingsdesk.desktop.theme import Dialog, FileDialog, MessageBox

    def setup():
        from wingsdesk.desktop.ui import widen_dialogs
        widen_dialogs(QtWidgets.QApplication.instance())
        # The window library's own questions ("Quit WingsDesk?") look like ours.
        import webview.platforms.qt as platform
        platform.QMessageBox = MessageBox
        parent = ui.window.native

        class Front(QtCore.QObject):
            """Brings the window to the front as it is: maximized stays maximized. Can be called from every thread."""
            wanted = QtCore.Signal()

            @QtCore.Slot()
            def bring(self):
                parent.setWindowState(parent.windowState() & ~QtCore.Qt.WindowState.WindowMinimized)
                parent.raise_()
                parent.activateWindow()
        front = ui._front = Front(parent)
        front.wanted.connect(front.bring)
        ui.bring_forward = front.wanted.emit
        app = QtWidgets.QApplication.instance()
        app.setApplicationDisplayName("WingsDesk")
        app.setDesktopFileName("wingsdesk-desktop")
        if sys.platform == "linux" and app.platformName() == "xcb":
            from wingsdesk.desktop import cursor_x11
            cursor_x11.install(app)
        icon = QtGui.QIcon(str(Path(__file__).resolve().parents[2] / "static" / "wingsdesk.png"))
        if not icon.isNull():
            app.setWindowIcon(icon)
            parent.setWindowIcon(icon)
        from wingsdesk.desktop.workspaces import position_workspace
        try:
            position_workspace(parent)
        except Exception:  # only a nicety: the chat must open wherever the window is
            logging.getLogger("wingsdesk.desktop").exception("Could not position the window")
        page = parent.webview.page()
        ui.native_access = install_access(page, ui.server_url, getattr(ui.room_server, "guest", False))
        allow_copying(page, ui.server_url)
        page.setUrl(QtCore.QUrl(ui.server_url))
        from wingsdesk.desktop.agents import add_agents
        def choose_destination(name):
            folder = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.DownloadLocation)
            return FileDialog.getSaveFileName(parent, "Save file", str(Path(folder) / name))[0]
        parent.webview.page().profile().downloadRequested.connect(
            lambda req: save_download(req, ui.server_url, choose_destination))
        menu = parent.menuBar().addMenu("WingsDesk")
        dialog = Dialog(parent)
        dialog.setWindowTitle("Quick actions")
        dialog.setMinimumSize(460, 340)
        dialog.resize(520, 410)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)
        edit = QtWidgets.QLineEdit()
        edit.setPlaceholderText("Find an action…")
        edit.setAccessibleName("Find an action")
        edit.setClearButtonEnabled(True)
        results = QtWidgets.QListWidget()
        results.setAccessibleName("Matching actions")
        hint = QtWidgets.QLabel()
        layout.addWidget(edit)
        layout.addWidget(results)
        layout.addWidget(hint)
        native_actions = {}
        choices = []

        def refresh(text):
            results.clear()
            choices[:] = search(text)
            choices.extend(name for name in native_actions if all(
                word in name.casefold() for word in text.casefold().split()))
            choices.extend(commands(ui.snapshot, text))
            for action in choices:
                results.addItem(action.label if isinstance(action, Action) else action)
            results.setCurrentRow(0)
            hint.setText("↑ ↓  Navigate     Enter  Select     Esc  Close     •     Drafts stay unsent"
                         if results.count() else "No actions match. Try “review” or “jobs”.")

        def choose():
            row = results.currentRow()
            if row < 0 or not dialog.isVisible():
                return
            action = choices[row]
            dialog.accept()
            parent.webview.setFocus()
            if action in native_actions:
                native_actions[action]()
                return
            code = script(action, ui.server_url) if isinstance(action, Action) else command_script(action, ui.server_url)
            parent.webview.page().runJavaScript(code)

        def open_palette():
            edit.clear()
            refresh("")
            dialog.open()
            edit.setFocus()

        for key, step in (("Down", 1), ("Up", -1)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), edit)
            shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(lambda delta=step: results.setCurrentRow(
                (results.currentRow() + delta) % max(1, results.count())))
        edit.textChanged.connect(refresh)
        edit.returnPressed.connect(choose)
        results.itemClicked.connect(lambda _: choose())
        results.itemActivated.connect(lambda _: choose())
        action = QtGui.QAction("Quick actions…", parent)
        action.setShortcut(QtGui.QKeySequence("Ctrl+K"))
        action.triggered.connect(open_palette)
        menu.addAction(action)
        # Same as the gear button; script() refuses while any dialog is open, so this only opens.
        settings = QtGui.QAction("Settings…", parent)
        settings.setShortcut(QtGui.QKeySequence("Ctrl+,"))
        settings.triggered.connect(lambda: parent.webview.page().runJavaScript(
            script(next(a for a in ACTIONS if a.control == "settings-toggle"), ui.server_url)))
        menu.addAction(settings)
        quiet = menu.addAction("Do Not Disturb")
        quiet.setCheckable(True)
        def silence(on):
            ui.notifier.quiet = on
            page.setAudioMuted(on)
        quiet.toggled.connect(silence)
        native_actions["Toggle Do Not Disturb"] = quiet.trigger
        menu.addSeparator()
        from wingsdesk.desktop.rooms import add_controls
        if not getattr(getattr(ui, "room_server", None), "guest", False):
            add_agents(menu, ui)
            def accounts():
                from wingsdesk.desktop.accounts import show_accounts
                show_accounts(parent)
            menu.addAction("Accounts…", accounts)
            def terminals():
                ui.stop_bridge.terminal.emit("")
            if os.name != "nt":
                menu.addAction("Terminals…", terminals)
                native_actions["Terminals"] = terminals
            def workspaces():
                from wingsdesk.desktop.workspaces import show_workspaces
                show_workspaces(ui, parent)
            def tests():
                from wingsdesk.desktop.test_runs import show_tests
                show_tests(ui, parent)
            menu.addAction("New window…", workspaces)
            menu.addAction("Tests and runs…", tests)
            native_actions.update({"Accounts": accounts,
                                   "New window": workspaces, "Tests and runs": tests})
        def open_search():
            page.runJavaScript("if(location.origin===" + json.dumps(ui.server_url.split('/?', 1)[0].rstrip('/')) +
                               " && location.pathname==='/') window.LocalSearch?.open()")
        native_actions["Search channels and jobs"] = open_search
        add_controls(menu, ui)
        menu.addSeparator()
        menu.addAction("Quit WingsDesk…", ui.confirm_quit)
        ui.workspace_menu = menu
        # Preserve per-room scale without modifying the system display settings.
        prefs = QtCore.QSettings(str(ui.data_dir / ".desktop" / "window.ini"),
                                 QtCore.QSettings.Format.IniFormat)
        view = parent.menuBar().addMenu("View")
        def scale(percent):
            percent = min(200, max(70, percent))
            parent.webview.setZoomFactor(percent / 100)
            if getattr(getattr(ui, "theme", None), "grips", None):
                ui.theme.layout_frame()
            prefs.setValue("zoom", percent)
            reset.setText(f"Actual size  ({percent}%)")
        def change(step):
            scale(round(parent.webview.zoomFactor() * 100) + step)
        plus = view.addAction("Zoom in")
        plus.setShortcuts([QtGui.QKeySequence("Ctrl++"), QtGui.QKeySequence("Ctrl+=")])
        plus.triggered.connect(lambda: change(10))
        minus = view.addAction("Zoom out")
        minus.setShortcut(QtGui.QKeySequence("Ctrl+-"))
        minus.triggered.connect(lambda: change(-10))
        reset = view.addAction("Actual size")
        reset.setShortcut(QtGui.QKeySequence("Ctrl+0"))
        reset.triggered.connect(lambda: scale(100))
        view.addSeparator()
        reload_page = view.addAction("Reload page")
        # Picks up new chat styles and scripts without restarting the server.
        reload_page.setShortcuts([QtGui.QKeySequence("Ctrl+R"), QtGui.QKeySequence("F5")])
        reload_page.triggered.connect(lambda: parent.webview.page().triggerAction(
            parent.webview.page().WebAction.ReloadAndBypassCache))
        try:
            scale(int(prefs.value("zoom", 100)))
        except (ValueError, TypeError):
            scale(100)
        ui.view_menu = view
        # Help: the same items as the page's Help menu (help.js); the page refuses while a dialog is open.
        help_menu = parent.menuBar().addMenu("Help")
        def page_help(call):
            parent.webview.page().runJavaScript(
                "(() => { if (document.querySelector('dialog[open]') || !window.HelpMenu) return false; "
                + call + "; return true; })()")
        help_menu.addAction("Guide").triggered.connect(lambda: page_help("typeof toggleHelp === 'function' && toggleHelp()"))
        help_menu.addAction("Keyboard shortcuts").triggered.connect(lambda: page_help("window.SettingsDialog?.open('shortcuts')"))
        help_menu.addSeparator()
        help_menu.addAction("Check for updates…").triggered.connect(lambda: page_help("HelpMenu.openUpdate(true)"))
        help_menu.addAction("About WingsDesk").triggered.connect(lambda: page_help("HelpMenu.openAbout()"))
        server = getattr(ui, "room_server", None)
        if server is not None and not getattr(server, "guest", False):
            def repair(error=""):
                from wingsdesk.desktop import repair as tool
                if getattr(ui, "server_busy", False):
                    return
                ui.server_busy = True
                try:
                    tool.show(parent, tool.place(ui.data_dir), error, server, parent.webview.reload)
                finally:
                    ui.server_busy = False
            help_menu.addSeparator()
            help_menu.addAction("Repair WingsDesk…").triggered.connect(lambda: repair())
            native_actions["Repair WingsDesk"] = repair
            failed = []
            def loaded(ok):
                if ok:
                    failed.clear()
                elif not getattr(ui, "server_busy", False) and not ui.quitting:
                    failed.append(True)
                    if len(failed) == 1:  # perhaps the server is only restarting
                        QtCore.QTimer.singleShot(3000, parent.webview.reload)
                    elif len(failed) == 2:
                        repair("The chat page doesn't open.")
            page.loadFinished.connect(loaded)
        ui.help_menu = help_menu
        ui.quick_actions = dialog
        from wingsdesk.desktop.theme import Theme
        ui.theme = Theme(parent, dialog)

    QtCore.QTimer.singleShot(0, QtWidgets.QApplication.instance(), setup)
