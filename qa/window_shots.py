"""Pictures of the real desktop window and its dialogs in every theme, on a screen of its own. Uses no live room.

Run on an X server without a desktop on it, such as Xvnc:
    DISPLAY=:77 .tools/desktop-qt/bin/python qa/window_shots.py FOLDER
It also checks the top bar: what is empty moves the window, what is not does not.
"""
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
REAL_HOME = os.environ["HOME"]  # the tools in .tools look there
os.environ.update(HOME=tempfile.mkdtemp(), WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off", QT_QPA_PLATFORM="xcb")
from wingsdesk.desktop import main as desktop, ui as desktop_ui  # noqa: E402

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
original, result = desktop_ui.build, []


def on_gui(fn):
    """Run fn on the GUI thread and return its answer."""
    from qtpy import QtCore, QtWidgets
    done, box = threading.Event(), {}

    def call():
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc
        done.set()
    QtCore.QTimer.singleShot(0, QtWidgets.QApplication.instance(), call)
    assert done.wait(15), "the GUI thread is stuck"
    if "error" in box:
        raise box["error"]
    return box.get("value")


def terminals(ui, js, on_gui, shot):
    """The page asks for a terminal, the app's window opens it, and the keys of this screen reach it."""
    import subprocess
    from qtpy import QtCore, QtTest
    from wingsdesk.desktop import terminal, terminal_window
    tmux = ["env", "HOME=" + REAL_HOME, "tmux", "-S", str(OUT / "tmux")]
    run = lambda *args: subprocess.run([*tmux, *args], capture_output=True, text=True).stdout
    run("new-session", "-d", "-x", "100", "-y", "30", "-s", "claude", "env PS1='$ ' sh")
    item = terminal.Target("claude", "claude", "a" * 32, b"n", b"1 $1 %1 1")
    terminal_window.targets = lambda folder: [item]
    terminal_window.attach_command = lambda folder, target: [*tmux, "attach-session", "-t", "claude"]
    try:
        assert js("window.AgentsPanel.answer('claude'); 1") == 1
        for _ in range(80):
            time.sleep(.1)
            if run("list-clients"):
                break
        assert run("list-clients"), "no terminal was opened"
        window = ui._terminals
        time.sleep(1)
        keys = on_gui(lambda: window.views[item].focusProxy())
        on_gui(lambda: (QtTest.QTest.keyClicks(keys, "echo answer-$((40+2))"), QtTest.QTest.keyClick(keys, QtCore.Qt.Key.Key_Return)))
        time.sleep(1)
        assert "answer-42" in run("capture-pane", "-p", "-t", "claude")
        shot("terminals")
        on_gui(window.close)
        time.sleep(.7)
        assert not run("list-clients") and run("list-sessions"), "closing leaves the agent running"
    finally:
        run("kill-server")


def exercise(ui):
    from qtpy import QtCore, QtTest, QtWidgets
    try:
        Qt = QtCore.Qt
        native = ui.window.native
        for _ in range(200):
            time.sleep(.1)
            if getattr(ui, "theme", None) and ui.window.evaluate_js("typeof ws !== 'undefined' && ws && ws.readyState === 1"):
                break
        js = ui.window.evaluate_js
        time.sleep(3.5)
        js("localStorage.setItem('help_seen','1'); document.querySelectorAll('dialog[open]').forEach(d => d.close()); 0")
        js("window.closeHelp?.(); document.querySelectorAll('dialog[open]').forEach(d => d.close()); 0")
        theme = ui.theme

        def shot(name):
            time.sleep(.5)
            on_gui(lambda: QtWidgets.QApplication.primaryScreen().grabWindow(0).save(str(OUT / f"{name}.png")))

        def press(x, y, double=False):
            """As the mouse would, on whatever lies there. Returns whether the window was asked to move or resize."""
            moved = []
            handle = native.windowHandle()
            theme.toggle = lambda: moved.append("toggle")
            real = type(handle).startSystemMove
            theme.move = lambda: moved.append("move")

            def go():
                target = theme.target
                point = QtCore.QPoint(x, y)
                (QtTest.QTest.mouseDClick if double else QtTest.QTest.mousePress)(target, Qt.MouseButton.LeftButton, pos=point)
            on_gui(go)
            time.sleep(.4)
            on_gui(lambda: QtTest.QTest.mouseRelease(theme.target, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(x, y)))
            del theme.toggle, theme.move
            return moved

        on_gui(lambda: native.resize(1280, 780))
        time.sleep(1)
        box = js("(() => { const r = s => { const b = document.querySelector(s).getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom].map(Math.round); };"
                 "return {search: r('#local-search-toggle'), settings: r('#settings-toggle'), logo: r('.header-logo'), head: r('header'), w: innerWidth}; })()")
        bar = on_gui(lambda: (theme.bar.geometry().getRect(), theme.controls.geometry().getRect()))
        print("page", box, "native", bar)
        m = theme.margin
        assert box["settings"][2] <= bar[1][0] - m, "the window buttons cover a page button"
        assert bar[0][0] - m >= box["logo"][2], "the menus cover the logo"
        assert bar[0][0] + bar[0][2] - m < box["search"][0], "the menus cover the search"
        gap = box["search"][2] + 30
        assert press(gap, 20) == ["move"], "an empty part of the bar moves the window"
        assert press(gap, 20, True) == ["move", "toggle"] or press(gap, 20, True)[-1:] == ["toggle"], "a double click maximizes"
        assert press((box["search"][0] + box["search"][2]) // 2, 20) == [], "the search is not a handle"
        js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); 0")
        assert press(400, 300) == [], "the chat is not a handle"
        for name in ("default", "light", "nord", "dimmed", "solarized", "midnight"):
            js(f"document.documentElement.dataset.theme = '{name}'; window.pywebview.api.appearance_changed(); 0")
            time.sleep(.6)
            now = on_gui(lambda: (theme.bar.geometry().getRect(), theme.controls.geometry().getRect()))
            assert now == bar, f"the menus or window buttons moved in the {name} theme: {now}"
            from wingsdesk.desktop.accounts import show_accounts
            made = []
            on_gui(lambda: QtCore.QTimer.singleShot(0, lambda: show_accounts(native)))
            time.sleep(1.5)
            shot(f"accounts-{name}")
            on_gui(lambda: [w.close() for w in QtWidgets.QApplication.topLevelWidgets() if isinstance(w, QtWidgets.QDialog) and w.isVisible()])
        js("document.documentElement.dataset.theme = 'default'; window.pywebview.api.appearance_changed(); 0")
        terminals(ui, js, on_gui, shot)
        on_gui(lambda: QtCore.QTimer.singleShot(0, ui.confirm_quit))
        time.sleep(1)
        shot("question")
        box = on_gui(lambda: next(w for w in QtWidgets.QApplication.topLevelWidgets() if isinstance(w, QtWidgets.QMessageBox) and w.isVisible()))
        rects = on_gui(lambda: [b.geometry().translated(b.parentWidget().mapTo(box, QtCore.QPoint())) for b in box.buttons()])
        assert len(rects) == 2 and all(box.rect().contains(q) and q.top() > 36 for q in rects) and not rects[0].intersects(rects[1]), rects
        on_gui(lambda: [w.reject() for w in QtWidgets.QApplication.topLevelWidgets() if isinstance(w, QtWidgets.QDialog) and w.isVisible()])
        on_gui(lambda: native.resize(720, 600))
        shot("narrow")
        on_gui(lambda: native.resize(1280, 780))
        on_gui(lambda: (native.webview.setZoomFactor(1.5), theme.layout_frame()))
        shot("zoom-150")
        on_gui(lambda: (native.resize(720, 600), theme.layout_frame()))
        shot("zoom-150-narrow")
        on_gui(lambda: native.resize(1280, 780))
        on_gui(lambda: (native.webview.setZoomFactor(1), theme.layout_frame(), ui.workspace_menu.popup(native.mapToGlobal(QtCore.QPoint(50, 46)))))
        shot("menu")
        on_gui(lambda: ui.workspace_menu.close())
        result.append("ok")
    except Exception:
        traceback.print_exc()
    finally:
        ui.quitting = True
        ui.window.destroy()


def build(*args):
    ui = original(*args)
    start = ui.start

    def ready():
        start()
        threading.Thread(target=exercise, args=(ui,), daemon=True).start()
    ui.start = ready
    return ui


if __name__ == "__main__":
    desktop_ui.build = build
    with tempfile.TemporaryDirectory() as tmp:
        sockets = [socket.socket() for _ in range(3)]
        for s in sockets:
            s.bind(("127.0.0.1", 0))
        web, http, sse = [str(s.getsockname()[1]) for s in sockets]
        for s in sockets:
            s.close()
        os.environ.update(WINGSDESK_DATA_DIR=tmp, WINGSDESK_PORT=web, WINGSDESK_MCP_HTTP_PORT=http,
                          WINGSDESK_MCP_SSE_PORT=sse, WINGSDESK_UPLOAD_DIR=str(Path(tmp) / "uploads"))
        desktop.launch(desktop.Server(desktop.load_config(ROOT)))
        print("PASS window" if result else "FAILED", flush=True)
        os._exit(0 if result else 1)
