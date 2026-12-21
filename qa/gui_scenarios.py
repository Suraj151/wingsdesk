"""Real pywebview + Qt scenarios for desktop_ui. Run one per process:

    QT_QPA_PLATFORM=offscreen .venv/bin/python qa/gui_scenarios.py basic

Prints `RESULT {json}` lines; exit code 0 means the scenario reached its end.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "qa"))
os.environ.setdefault("QT_API", "pyside6")

from wingsdesk.desktop.main import prepare_video_environment  # noqa: E402
prepare_video_environment(os.environ, sys.platform)
import webview  # noqa: E402
from wingsdesk.desktop import ui as du  # noqa: E402
from fake_server import FakeServer, free_port  # noqa: E402


def result(**kw):
    print("RESULT " + json.dumps(kw, default=str), flush=True)


def gui_call(fn, timeout=10):
    """Run fn on the Qt GUI thread and return its value; also returns latency."""
    from qtpy import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance()
    box, done = {}, threading.Event()

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # pragma: no cover
            box["e"] = e
        done.set()
    QtCore.QTimer.singleShot(0, app, run)
    if not done.wait(timeout):
        raise TimeoutError("GUI thread did not respond")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def wait_for(pred, timeout=20, step=0.1):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def api_ready(win):
    return win.evaluate_js("!!(window.pywebview && window.pywebview.api && "
                           "typeof window.pywebview.api.status === 'function')")


def call_api(win, expr, timeout=10):
    win.evaluate_js("window.__qa = undefined; Promise.resolve(" + expr + ").then("
                    "v => window.__qa = JSON.stringify(v === undefined ? null : v),"
                    "e => window.__qa = JSON.stringify({error: String(e)}))")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = win.evaluate_js("window.__qa === undefined ? '__pending__' : window.__qa")
        if v != "__pending__":
            return json.loads(v)
        time.sleep(0.1)
    raise TimeoutError(expr)


def force_tray():
    from qtpy import QtWidgets
    QtWidgets.QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)


APPLY_THREADS: set[str] = set()
TRAY_UPDATES = [0]
_orig_tooltip = du.tooltip


def _spy_tooltip(snap):  # tooltip() is only called inside _Tray.update.apply
    APPLY_THREADS.add(threading.current_thread().name)
    TRAY_UPDATES[0] += 1
    return _orig_tooltip(snap)


du.tooltip = _spy_tooltip


# ---------------------------------------------------------------- scenarios
def s_basic(ui, srv):
    w = ui.window
    assert wait_for(lambda: api_ready(w)), "api never ready"
    assert wait_for(lambda: ui.snapshot.ok), "never polled ok"
    time.sleep(0.5)
    result(url=w.get_current_url(),
           api_status=call_api(w, "window.pywebview.api.status()"),
           api_keys=w.evaluate_js("JSON.stringify(Object.keys(window.pywebview.api))") and
           json.loads(w.evaluate_js("JSON.stringify(Object.keys(window.pywebview.api))")),
           title=gui_call(lambda: w.native.windowTitle()) if hasattr(w, "native") and w.native else w.title,
           tray_available=ui.tray_available())
    ui.quit()


def answer_quit(*answers):
    """Exercise the native dialog, including the safe default, in the fake room."""
    from wingsdesk.desktop import quit_flow
    from qtpy import QtCore, QtWidgets
    show = quit_flow.show_dialog
    choices = iter(answers)

    def choose(parent, dialog, title):
        label = next(choices)

        def click():
            box = QtWidgets.QApplication.activeModalWidget()
            if box.defaultButton().text() != "Cancel":
                box.reject()
                return
            next(b for b in box.buttons() if b.text() == label).click()

        QtCore.QTimer.singleShot(0, click)
        return show(parent, dialog, title)

    quit_flow.show_dialog = choose


def s_no_tray_close(ui, srv):
    w = ui.window
    assert wait_for(lambda: api_ready(w))
    time.sleep(0.5)
    result(tray_available=ui.tray_available())
    answer_quit("Cancel", "Quit")
    gui_call(lambda: w.native.close())
    assert wait_for(lambda: not ui._asking.is_set())
    assert not ui.quitting and gui_call(lambda: w.native.isVisible())
    result(close_cancelled_first=True, visible_after_no=True)
    gui_call(lambda: w.native.close())


def s_tray_close(ui, srv):
    w = ui.window
    assert wait_for(lambda: api_ready(w))
    assert wait_for(lambda: ui.tray is not None and ui.tray._tray is not None), "tray not created"
    result(tray_available=ui.tray_available())
    gui_call(lambda: w.native.close())
    time.sleep(1.0)
    result(still_running_after_close=True, visible_after_close=gui_call(lambda: w.native.isVisible()))
    ui.show()
    time.sleep(0.5)
    result(visible_after_show=gui_call(lambda: w.native.isVisible()))
    answer_quit("Quit")
    ui.confirm_quit()


def s_tray_cycles(ui, srv):
    """Exercise native close-to-tray and restore with the fake server only."""
    from qtpy import QtCore, QtGui, QtWidgets
    w = ui.window
    assert wait_for(lambda: api_ready(w))
    assert wait_for(lambda: ui.tray_available() and gui_call(lambda: bool(ui.tray._menu.actions())))

    def counts():
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        widgets = QtWidgets.QApplication.allWidgets()
        return {"widgets": len(widgets),
                "actions": len(ui.tray._menu.findChildren(QtGui.QAction)),
                "windows": len(QtWidgets.QApplication.topLevelWidgets())}

    samples = []
    for cycle in range(1, 26):
        gui_call(lambda: w.native.close())
        assert wait_for(lambda: not gui_call(lambda: w.native.isVisible()), 3, 0.02)
        ui.show()
        assert wait_for(lambda: gui_call(lambda: w.native.isVisible()), 3, 0.02)
        if cycle % 5 == 0:
            assert api_ready(w)
            samples.append(gui_call(counts))
    result(cycles=cycle, retained=samples)
    ui.quit()


def s_foreign_origin(ui, srv):
    w = ui.window
    assert wait_for(lambda: api_ready(w))
    own = call_api(w, "window.pywebview.api.status()")
    other = FakeServer().start()
    w.load_url(other.url)
    assert wait_for(lambda: w.get_current_url().startswith(other.url) and api_ready(w)), "foreign api missing"
    result(own_ok=bool(own), foreign_url=w.get_current_url(),
           foreign_status=call_api(w, "window.pywebview.api.status()"),
           foreign_notifications=call_api(w, "window.pywebview.api.notifications(false)"),
           notifier_enabled_after=ui.notifier.enabled,
           foreign_keys=json.loads(w.evaluate_js("JSON.stringify(Object.keys(window.pywebview.api))")))
    ui.quit()


def s_soak(ui, srv):
    secs = int(os.environ.get("SOAK_SECONDS", "60"))
    w = ui.window
    assert wait_for(lambda: api_ready(w))
    assert wait_for(lambda: ui.tray is not None and ui.tray._tray is not None), "tray not created"
    states = ["idle", "working", "approval", "offline"]
    end = time.monotonic() + secs
    i = 0
    while time.monotonic() < end:
        srv.set_state(states[i % len(states)])
        if i % 3 == 0:
            srv.agents.append({"name": f"a{i % 7}", "label": f"A{i}", "state": "approval"})
            srv.agents = srv.agents[-5:]
        if i % 10 == 0:
            call_api(w, "window.pywebview.api.status()")
        i += 1
        time.sleep(0.25)
    from qtpy import QtGui
    n_children = gui_call(lambda: len(ui.tray._menu.findChildren(QtGui.QAction)))
    n_visible = gui_call(lambda: len(ui.tray._menu.actions()))
    result(tray_updates=TRAY_UPDATES[0], apply_threads=sorted(APPLY_THREADS), flips=i,
           menu_qaction_children=n_children, menu_visible_actions=n_visible)
    answer_quit("Quit")
    ui.confirm_quit()


def s_server_failures(ui, srv):
    w = ui.window
    time.sleep(2)
    r = {"ok_while_down": ui.snapshot.ok, "tooltip_down": du.tooltip(ui.snapshot)}
    srv.start()
    r["ok_after_up"] = wait_for(lambda: ui.snapshot.ok, 15)
    srv.restart()
    time.sleep(0.2)
    r["ok_after_restart"] = wait_for(lambda: ui.snapshot.ok, 15)
    srv.delay = 4
    lat = []
    end = time.monotonic() + 8
    while time.monotonic() < end:
        t = time.monotonic()
        gui_call(lambda: None)
        lat.append((time.monotonic() - t) * 1000)
        time.sleep(0.1)
    r["gui_max_latency_ms_slow"] = round(max(lat), 1)
    srv.delay = 0
    srv.stop()
    r["ok_after_death"] = not wait_for(lambda: not ui.snapshot.ok, 15)
    result(**r)
    ui.quit()


SCENARIOS = {k[2:]: v for k, v in globals().items() if k.startswith("s_")}


def main(name):
    du.POLL_SECONDS = 0.2 if name == "soak" else 0.5
    srv = FakeServer()
    if name != "server_failures":
        srv.start()
    srv.set_state("approval")
    if name in ("tray_close", "tray_cycles", "soak"):
        force_tray()
    data = tempfile.mkdtemp(prefix="acqa-")
    ui = du.build(webview.create_window, srv.url + "?desktop=1", data)

    def worker():
        try:
            SCENARIOS[name](ui, srv)
        except Exception:
            traceback.print_exc()
            sys.stdout.flush()
            os._exit(3)

    def ready():
        ui.start()
        threading.Thread(target=worker, name="qa-worker", daemon=True).start()

    webview.start(ready, gui="qt", private_mode=True)
    result(loop_exited=True)
    ui.stop()
    srv.stop()


if __name__ == "__main__":
    main(sys.argv[1])
