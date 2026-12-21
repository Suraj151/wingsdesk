"""Drives WingsDesk > Terminals against a private tmux server: terminal_window.py FOLDER [PICTURES]"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qtpy import QtCore, QtTest, QtWidgets as W

from wingsdesk.desktop import terminal, terminal_window
from wingsdesk.desktop.theme import DARK, Look

FOLDER = Path(tempfile.mkdtemp(dir=sys.argv[1]))
SOCKET = str(FOLDER / "tmux")


def tmux(*args):
    return subprocess.run(["tmux", "-S", SOCKET, *args], capture_output=True, text=True).stdout


def main():
    app = W.QApplication(sys.argv[:1])
    look = Look(app, FOLDER / "theme")
    app._wingsdesk_look = look
    clip = app.clipboard()

    def wait(what, test, seconds=12):
        end = time.monotonic() + seconds
        while not test():
            assert time.monotonic() < end, what + "\n" + tmux("capture-pane", "-p", "-t", "one")
            app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 50)
            time.sleep(.01)

    def shot(name):
        if len(sys.argv) > 2:
            wait("time to draw", lambda until=time.monotonic() + .5: time.monotonic() > until)
            window.grab().save(str(Path(sys.argv[2]) / f"terminal-{name}.png"))

    for name in ("one", "two"):
        tmux("new-session", "-d", "-x", "80", "-y", "24", "-s", name, "env PS1='$ ' sh")
    agents = {n: terminal.Target(n, "claude", "a" * 32, n.encode(), b"1 $1 %1 1") for n in ("one", "two")}
    terminal_window.targets = lambda folder: list(agents.values())
    terminal_window.attach_command = lambda folder, item: ["tmux", "-S", SOCKET, "attach-session", "-t", item.name]
    ui = SimpleNamespace(data_dir=FOLDER, snapshot=SimpleNamespace(ok=False, agents=[]), stop_bridge=None)
    screen = lambda name="one": tmux("capture-pane", "-p", "-t", name)
    clients = lambda: len(tmux("list-clients").splitlines())

    gone, known = [], {}
    terminal_window.ended = lambda folder: list(gone)
    terminal_window.live_instances = lambda folder: known
    terminal_window.forget_ended = lambda folder, provider: gone.clear()

    window = terminal_window.show_terminals(ui, None, "one")
    assert terminal_window.show_terminals(ui, None, "one") is window
    wait("the first terminal is attached", lambda: clients() == 1)
    view = window.views[agents["one"]]
    wait("the page is drawn", lambda: view.waiting == 0 and view.focusProxy() is not None)
    keys = view.focusProxy()
    QtTest.QTest.keyClicks(keys, "echo hello-$((40+2))")
    QtTest.QTest.keyClick(keys, QtCore.Qt.Key.Key_Return)
    wait("typing reaches the agent", lambda: "hello-42" in screen())
    QtTest.QTest.keyClick(keys, QtCore.Qt.Key.Key_Escape)
    wait("Escape is the agent's", lambda until=time.monotonic() + .4: time.monotonic() > until)
    assert window.isVisible()
    QtTest.QTest.keyClick(keys, QtCore.Qt.Key.Key_U, QtCore.Qt.KeyboardModifier.ControlModifier)
    clip.setText("echo päste-Ω-$((1+1))")
    QtTest.QTest.keyClick(keys, QtCore.Qt.Key.Key_V, QtCore.Qt.KeyboardModifier.ControlModifier | QtCore.Qt.KeyboardModifier.ShiftModifier)
    wait("the paste arrives", lambda: "echo päste-Ω" in screen())
    assert "päste-Ω-2" not in screen(), "a paste is not sent by itself"
    QtTest.QTest.keyClick(keys, QtCore.Qt.Key.Key_Return)
    wait("then Enter sends it", lambda: "päste-Ω-2" in screen())
    width = lambda: int(tmux("display-message", "-p", "-t", "one", "#{window_width}") or 0)
    before = width()
    window.resize(window.width() - 300, window.height())
    wait("the terminal follows the window", lambda: 20 < width() < before - 20)
    tmux("send-keys", "-t", "one", "seq 200000", "Enter")
    wait("much output arrives", lambda: "200000" in screen() and view.waiting == 0, 30)
    shot("dark")
    look.use("#ffffff|#f5f5f7|#ffffff|#24242e|#d8d8e0|#7c3aed|#14141f|#ffffff|#c0c0cc|#b91c1c".split("|"))
    wait("the colours follow the theme", lambda: view.page().backgroundColor().name() == "#f5f5f7")
    tmux("send-keys", "-t", "one", "clear; printf '\\033[33myellow \\033[97mwhite \\033[32mgreen\\033[0m plain\\n'", "Enter")
    shot("light")
    window.tabs.setCurrentIndex(1)
    wait("the second one has a terminal too", lambda: clients() == 2)
    old = agents["two"]
    agents["two"] = terminal.Target("two", "claude", "b" * 32, b"new", b"1 $2 %2 1")
    wait("a restarted agent gets a new terminal", lambda: old not in window.views and agents["two"] in window.views)
    wait("it is attached", lambda: clients() == 2 and window.views[agents["two"]].process)
    tmux("detach-client", "-s", "two")
    wait("a closed terminal comes back by itself", lambda: clients() == 2 and getattr(window.stack.currentWidget(), "process", None))

    # A terminal that can't be shown: three tries, then the button. Never a dead end.
    works, tries = terminal_window.attach_command, []
    def broken(folder, item):
        tries.append(item.name)
        raise ValueError
    terminal_window.attach_command = broken
    tmux("detach-client", "-s", "two")
    said = lambda: window.stack.currentWidget().label.text() if isinstance(window.stack.currentWidget(), terminal_window.Note) else ""
    wait("it says so", lambda: "can't be shown" in said() and tries, 20)
    wait("it stops trying", lambda until=time.monotonic() + 6: time.monotonic() > until)
    assert len(tries) <= 3, tries
    shot("unavailable")
    terminal_window.attach_command = works
    window.stack.currentWidget().buttons[0].click()
    wait("Try again helps", lambda: clients() == 2)

    # An agent that isn't ready, isn't running, and one that crashed.
    started = []
    ui.start_agent = started.append
    ui.stop_bridge = SimpleNamespace(start_menu=SimpleNamespace(emit=lambda: started.append("menu")))
    terminal_window.idle = None
    known["three"] = {}
    terminal_window.show_terminals(ui, None, "three")
    assert "still starting" in said() and window.selected() is None and window.empty.buttons[0].isHidden(), said()
    known.clear()
    window.refresh()
    assert "@three is not running" in said() and not window.buttons[1].isEnabled(), "Stop… must not mean another agent"
    shot("not-running")
    window.empty.buttons[0].click()
    assert started == ["menu"]
    tmux("new-session", "-d", "-x", "80", "-y", "24", "-s", "three", "sh")
    agents["three"] = terminal.Target("three", "claude", "c" * 32, b"three", b"1 $3 %3 1")
    wait("its terminal opens as soon as it is there", lambda: window.selected() == agents["three"] and clients() == 3)
    terminal_window.show_terminals(ui, None, "four")
    window.tabs.tabBarClicked.emit(0)
    assert window.selected() == agents["one"], "a click on a tab leaves the notice"
    del agents["three"]
    gone.append(terminal.Ended("codex", "codex", int(time.time()), "Error: the file config.toml is damaged\nline 23"))
    terminal_window.show_terminals(ui, None, "codex")
    assert "closed twice" in said() and not window.buttons[1].isEnabled() and not window.buttons[2].isEnabled(), said()
    assert "config.toml" in window.stack.currentWidget().findChild(W.QPlainTextEdit).toPlainText()
    shot("crashed")
    window.stack.currentWidget().buttons[0].click()
    assert started == ["menu", "codex"]
    window.stack.currentWidget().buttons[1].click()
    assert "codex" not in [window.tabs.tabData(i).name for i in range(window.tabs.count())]
    ui.stop_bridge = None
    assert len(window.views) <= window.tabs.count(), "views of agents that left are gone"
    del agents["two"]
    wait("a stopped agent loses its tab", lambda: window.tabs.count() == 1)
    window.close()
    wait("closing detaches", lambda: clients() == 0)
    assert len(tmux("list-sessions").splitlines()) == 3, "the agents go on"
    assert ui._terminals is None
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    print("Terminal window passed", flush=True)


try:
    main()
finally:
    tmux("kill-server")
sys.stdout.flush()
os._exit(0 if sys.exc_info()[0] is None else 1)
