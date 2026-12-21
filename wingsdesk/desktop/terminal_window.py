"""WingsDesk > Terminals: the agents' real terminals in a window of the app, one tab each.

Each tab runs its own tmux client, so closing it leaves the agent running. The terminal is drawn by xterm.js in a page
of its own: no network, no links, nothing shared with the chat page, which can only ask to open this window.
"""
import base64
import fcntl
import os
from pathlib import Path
import pty
import secrets
import signal
import struct
import subprocess
import termios
import threading
import time

from qtpy import QtCore, QtGui, QtWidgets as W
from qtpy.QtWebChannel import QWebChannel
from qtpy.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from qtpy.QtWebEngineWidgets import QWebEngineView

from wingsdesk.desktop.agents import live_instances
from wingsdesk.desktop.terminal import Ended, Target, attach_command, ended, forget_ended, open_outside, targets
from wingsdesk.desktop.theme import KEYS, Dialog, Look, MessageBox

STATIC = Path(__file__).resolve().parents[2] / "static"
AHEAD = 512 * 1024  # bytes sent to the page that it has not drawn yet


def page_source():
    read = lambda name: (STATIC / name).read_text("utf-8")
    channel = QtCore.QFile(":/qtwebchannel/qwebchannel.js")
    channel.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
    scripts = [bytes(channel.readAll()).decode(), read("vendor/xterm/xterm.js"), read("vendor/xterm/addon-fit.js"),
               read("terminal.js")]
    nonce = secrets.token_hex(16)
    return ("<!doctype html><meta charset=utf-8>"
            "<meta http-equiv=Content-Security-Policy content=\"default-src 'none'; style-src 'unsafe-inline'; "
            f"script-src 'nonce-{nonce}'\"><style>{read('vendor/xterm/xterm.css')}"
            "html,body{height:100%;margin:0;overflow:hidden}#screen{position:absolute;inset:6px 4px 2px 8px}</style>"
            "<body><div id=screen></div>"
            + "".join(f"<script nonce={nonce}>{s}</script>" for s in scripts))


class Page(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, main):
        return kind == self.NavigationType.NavigationTypeTyped  # only setHtml

    def createWindow(self, kind):
        return None


class Host(QtCore.QObject):
    """What the terminal's page may call, and the signals it draws."""
    output, look, paste, focus = QtCore.Signal(str), QtCore.Signal("QVariantList"), QtCore.Signal(str), QtCore.Signal()

    def __init__(self, terminal):
        super().__init__(terminal)
        self.terminal = terminal

    @QtCore.Slot(int, int)
    def ready(self, columns, rows):
        self.terminal.start(columns, rows)

    @QtCore.Slot(int, int)
    def resize(self, columns, rows):
        self.terminal.resized(columns, rows)

    @QtCore.Slot(str)
    def input(self, text):
        self.terminal.send(text.encode("utf-8", "ignore"))

    @QtCore.Slot(int)
    def shown(self, count):
        self.terminal.drawn(count)

    @QtCore.Slot(str)
    def copy(self, text):
        if text:
            W.QApplication.clipboard().setText(text)

    @QtCore.Slot()
    def ask_paste(self):
        self.paste.emit(W.QApplication.clipboard().text())

    @QtCore.Slot(str)
    def menu(self, selected):
        menu = W.QMenu(self.terminal)
        copy = menu.addAction("Copy\tCtrl+Shift+C", lambda: self.copy(selected))
        copy.setEnabled(bool(selected))
        menu.addAction("Paste\tCtrl+Shift+V", self.ask_paste)
        menu.popup(QtGui.QCursor.pos())


class Terminal(QWebEngineView):
    ended = QtCore.Signal()

    def __init__(self, command, parent):
        super().__init__(parent)
        self.command, self.process, self.master = command, None, None
        self.waiting, self.unsent = 0, b""
        self.profile = profile = QWebEngineProfile()  # keeps nothing; must outlive its page
        page = Page(profile, self)
        page.destroyed.connect(profile.deleteLater)
        for name, on in (("JavascriptCanOpenWindows", False), ("LocalContentCanAccessRemoteUrls", False),
                         ("LocalContentCanAccessFileUrls", False), ("FocusOnNavigationEnabled", False)):
            page.settings().setAttribute(getattr(QWebEngineSettings.WebAttribute, name), on)
        self.setPage(page)
        self.host = Host(self)
        channel = QWebChannel(page)
        channel.registerObject("host", self.host)
        page.setWebChannel(channel)
        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.NoContextMenu)
        self.setHtml(page_source())

    def colors(self):
        c = dict(zip(KEYS, Look.of(W.QApplication.instance()).current))
        self.page().setBackgroundColor(QtGui.QColor(c["bg"]))
        self.host.look.emit([c["bg"], c["strong"], c["accent"], c["line"]])

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.StyleChange and hasattr(self, "host"):
            self.colors()

    def start(self, columns, rows):
        if self.process:
            return
        self.colors()
        self.master, slave = pty.openpty()
        os.set_blocking(self.master, False)
        self.resized(columns, rows)
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        try:
            self.process = subprocess.Popen(self.command, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                            env=dict(env, TERM="xterm-256color", COLORTERM="truecolor"))
        except OSError:
            self.stop()
            self.ended.emit()
            return
        finally:
            os.close(slave)
        self.reader = QtCore.QSocketNotifier(self.master, QtCore.QSocketNotifier.Type.Read, self)
        self.writer = QtCore.QSocketNotifier(self.master, QtCore.QSocketNotifier.Type.Write, self)
        self.writer.setEnabled(False)
        self.reader.activated.connect(self.read)
        self.writer.activated.connect(self.flush)

    def read(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.stop()
            self.ended.emit()
            return
        self.waiting += len(data)
        self.reader.setEnabled(self.waiting < AHEAD)
        self.host.output.emit(base64.b64encode(data).decode())

    def drawn(self, count):
        self.waiting -= count
        if self.master is not None:
            self.reader.setEnabled(self.waiting < AHEAD)

    def send(self, data):
        if self.process and self.master is not None:
            self.unsent += data
            self.flush()

    def flush(self):
        try:
            self.unsent = self.unsent[os.write(self.master, self.unsent):]
        except BlockingIOError:
            pass
        except OSError:
            self.unsent = b""
        self.writer.setEnabled(bool(self.unsent))

    def resized(self, columns, rows):
        if self.master is None or not (1 < columns < 1000 and 1 < rows < 1000):
            return
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGWINCH)  # it has no controlling terminal that would tell it

    def stop(self):
        """Ends our view of the terminal, not the agent."""
        if self.master is None:
            return
        for notifier in (getattr(self, "reader", None), getattr(self, "writer", None)):
            if notifier:
                notifier.setEnabled(False)
        os.close(self.master)
        self.master = None
        if self.process:
            self.process.terminate()
            threading.Thread(target=self.process.wait, daemon=True).start()


class Note(W.QWidget):
    """Instead of a terminal: what happened, perhaps the agent's last screen, and what helps."""

    def __init__(self, text, actions, screen=None):
        super().__init__()
        layout = W.QVBoxLayout(self)
        self.label = W.QLabel(text)
        self.label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        row = W.QHBoxLayout()
        row.addStretch()
        self.buttons = []
        for name, act in actions:
            button = W.QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(act)
            row.addWidget(button)
            self.buttons.append(button)
        row.addStretch()
        if screen is None:
            layout.addStretch()
        layout.addWidget(self.label)
        if screen is not None:
            said = W.QPlainTextEdit(screen or "It said nothing.")
            said.setReadOnly(True)
            said.setAccessibleName("What the agent said last")
            said.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
            said.moveCursor(QtGui.QTextCursor.MoveOperation.End)
            layout.addWidget(said, 1)
        layout.addLayout(row)
        if screen is None:
            layout.addStretch()


class Terminals(Dialog):
    TRIES = 3  # by itself; then the button

    def __init__(self, ui, parent):
        super().__init__(parent)
        self.ui, self.views = ui, {}
        self.wanted, self.tries = "", {}
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Terminals")
        area = self.screen().availableGeometry()
        self.resize(min(1000, int(area.width() * .9)), min(640, int(area.height() * .85)))
        self.setMinimumSize(420, 260)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        self.tabs = W.QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setAccessibleName("Agents")
        layout.addWidget(self.tabs)
        bar = W.QHBoxLayout()
        note = W.QLabel("Agents keep running when you close this window.")
        note.setWordWrap(True)
        bar.addWidget(note, 1)
        self.buttons = []
        for text, tip, act in (("Compact…", "Shorten this agent's conversation", self.compact),
                               ("Stop…", "Stop this agent", self.stop_agent),
                               ("Own window", "Open it in the system's terminal program", self.outside)):
            button = W.QPushButton(text)
            button.setToolTip(tip)
            button.setAutoDefault(False)
            button.clicked.connect(act)
            bar.addWidget(button)
            self.buttons.append(button)
        self.stack = W.QStackedWidget()
        self.empty = Note("", [("Start agent…", self.start_agent)])
        self.stack.addWidget(self.empty)
        layout.addWidget(self.stack, 1)
        layout.addLayout(bar)
        self.tabs.currentChanged.connect(self.choose)
        self.tabs.tabBarClicked.connect(self.clicked)
        self.finished.connect(self.close_views)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1500)
        self.refresh()

    def selected(self):
        return self.tabs.tabData(self.tabs.currentIndex()) if self.tabs.count() and not self.wanted else None

    def clicked(self, index):
        if self.wanted and index >= 0:
            self.wanted = ""
            self.tabs.setCurrentIndex(index)
            self.choose()

    def refresh(self):
        """Follows agents that start, stop or restart. An unchanged one keeps its terminal."""
        now = {t.name: t for t in ended(self.ui.data_dir)}
        now.update((t.name, t) for t in targets(self.ui.data_dir))
        for i in reversed(range(self.tabs.count())):
            old = self.tabs.tabData(i)
            if now.get(old.name) != old:
                self.drop(old)
                if old.name in now:  # started again: the tab stays where it is
                    self.tabs.setTabData(i, now[old.name])
                else:
                    self.tabs.removeTab(i)
        shown = {self.tabs.tabData(i).name for i in range(self.tabs.count())}
        for name, item in now.items():
            if name not in shown:
                self.tabs.blockSignals(True)
                self.tabs.setTabData(self.tabs.addTab("@" + name), item)
                self.tabs.blockSignals(False)
        if self.wanted in now:
            self.select(self.wanted)
        item = self.selected()
        if not item:
            self.explain()
        elif item not in self.views:
            self.choose()
        elif (isinstance(self.views[item], Note) and isinstance(item, Target)
                and self.tries.get(item, (0, 0))[0] < self.TRIES):
            self.again(item)
        from wingsdesk.desktop.compact import idle
        compact, stop, outside = self.buttons
        bridge = getattr(self.ui, "stop_bridge", None)
        runs = isinstance(item, Target)
        compact.setEnabled(bool(runs and bridge and idle(self.ui, item.name, item.token)))
        stop.setEnabled(bool(runs and bridge))
        outside.setEnabled(runs)

    def explain(self):
        """No terminal to show: why, and what helps."""
        name = self.wanted
        known = name in live_instances(self.ui.data_dir)
        self.empty.label.setText(f"@{name} is still starting. Its terminal opens here as soon as it is ready." if known else
                                 f"@{name} is not running." if name else "No Claude or Codex is running here.")
        self.empty.buttons[0].setVisible(not known and bool(getattr(self.ui, "stop_bridge", None)))
        self.stack.setCurrentWidget(self.empty)

    def start_agent(self):
        self.ui.stop_bridge.start_menu.emit()

    def start_again(self, item):
        start = getattr(self.ui, "start_agent", None)
        if start:
            start(item.provider)

    def remove(self, item):
        try:
            forget_ended(self.ui.data_dir, item.provider)
        except OSError:
            pass
        self.refresh()

    def choose(self, *_):
        item = self.selected()
        if not item:
            return
        if isinstance(item, Ended):
            if item not in self.views:
                when = time.strftime("%H:%M", time.localtime(item.time))
                self.views[item] = Note(f"@{item.name} closed twice right after its start, the last time at {when}. This is what it said last:",
                                        [("Start again…", lambda: self.start_again(item)), ("Remove", lambda: self.remove(item))], item.screen)
                self.stack.addWidget(self.views[item])
        elif item not in self.views:
            count = self.tries.get(item, (0, 0))[0]
            self.tries[item] = count + 1, time.monotonic()
            try:
                view = Terminal(attach_command(self.ui.data_dir, item), self)
                view.ended.connect(lambda: self.lost(item))
            except (OSError, ValueError, subprocess.SubprocessError):
                view = self.message(item)
            self.views[item] = view
            self.stack.addWidget(view)
        self.stack.setCurrentWidget(self.views[item])
        self.focus_terminal()

    def message(self, item):
        return Note(f"The terminal of @{item.name} can't be shown at the moment. The agent may still be working.\n"
                    "If trying again doesn't help, stop it with Stop… and start it again.", [("Try again", lambda: self.by_hand(item))])

    def by_hand(self, item):
        self.tries.pop(item, None)
        self.again(item)

    def again(self, item):
        if item in self.views and item == self.selected():
            self.drop(item)
            self.choose()

    def lost(self, item):
        """Its view ended, for example because tmux was told to detach."""
        shown = self.selected() == item
        if time.monotonic() - self.tries.get(item, (0, 0))[1] > 10:  # it worked for a while: that is no series of failures
            self.tries.pop(item, None)
        self.drop(item)
        self.views[item] = self.message(item)
        self.stack.addWidget(self.views[item])
        if shown:
            self.stack.setCurrentWidget(self.views[item])

    def focus_terminal(self):
        view = self.stack.currentWidget()
        view.setFocus()
        if isinstance(view, Terminal):
            view.host.focus.emit()

    def show_agent(self, name):
        if name:
            self.wanted = name
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()
        self.focus_terminal()

    def select(self, name):
        self.wanted = ""
        for i in range(self.tabs.count()):
            if self.tabs.tabData(i).name == name:
                self.tabs.setCurrentIndex(i)
        self.choose()

    def drop(self, item):
        view = self.views.pop(item, None)
        if view:
            if isinstance(view, Terminal):
                view.stop()
            self.stack.removeWidget(view)
            view.deleteLater()

    def close_views(self):
        self.timer.stop()
        for item in list(self.views):
            self.drop(item)
        self.ui._terminals = None

    def keyPressEvent(self, event):
        # Escape belongs to the agent: it stops its turn or leaves its menus. The × closes this window.
        if event.key() != QtCore.Qt.Key.Key_Escape:
            super().keyPressEvent(event)

    def compact(self):
        item = self.selected()
        if item:  # asks first, then waits for the agent: not on this thread
            threading.Thread(target=self.ui.api.request_compact, args=(item.name,), daemon=True).start()

    def stop_agent(self):
        item = self.selected()
        if item:
            self.ui.stop_bridge.requested.emit(item.name, item.token)

    def outside(self):
        try:
            open_outside(self.ui.data_dir, self.selected())
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            MessageBox.information(self, "Terminal", "This terminal can't be opened in a window of its own.")


def show_terminals(ui, parent, name=""):
    if getattr(getattr(ui, "room_server", None), "guest", False):
        return None
    window = getattr(ui, "_terminals", None)
    if window is None:
        window = ui._terminals = Terminals(ui, parent)
    window.show_agent(name)
    return window
