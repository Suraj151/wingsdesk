"""Run the real desktop with temporary ports and room, no agent processes or decisions."""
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
os.environ.setdefault("QT_API", "pyside6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from wingsdesk.desktop import main as desktop
from wingsdesk.desktop import ui as desktop_ui
from gui_scenarios import gui_call, wait_for

started = time.monotonic()
original = desktop_ui.build
passed = threading.Event()


def exercise(ui):
    try:
        from qtpy import QtCore, QtWidgets, QtTest
        w = ui.window
        assert w.events.loaded.wait(25), "Webview did not load"
        assert wait_for(lambda: hasattr(ui, "quick_actions") and ui.snapshot.ok), "Not ready"
        assert w.evaluate_js("!!document.querySelector('#input')"), "Missing chat"
        print(f"Room ready in {time.monotonic()-started:.2f}s", flush=True)
        assert ui.owns_server
        # Simulate a terminal request in this disposable room only.
        from wingsdesk.desktop.actions import script, search
        w.evaluate_js("""(() => {
            window.originalFetch = window.fetch;
            window.fetch = (url, ...args) => url === '/api/overview'
                ? Promise.resolve(new Response(JSON.stringify({agents:[
                    {name:'alpha', label:'Alpha', provider:'alpha', state:'approval', approval:'Synthetic test prompt'}
                ]}))) : window.originalFetch(url, ...args);
        })()""")
        assert w.evaluate_js(script(search('approval')[0], ui.server_url))
        assert wait_for(lambda: w.evaluate_js("""(() => {
            const d = document.querySelector('#approvals-dialog');
            return d.open && !document.querySelector('#agent-overview').open &&
                !!d.querySelector('#ov-panel') && !d.querySelector('#overview-list, .ov-metrics, .ov-agent') &&
                d.innerText.includes('Synthetic test prompt') &&
                d.innerText.includes('Terminal response required') &&
                document.querySelector('#approvals-toggle').textContent.includes('(1)') &&
                document.querySelector('#overview-toggle').textContent === 'Agents';
        })()""")), "Approvals should show only pending requests"
        w.evaluate_js("document.getElementById('approvals-close').click()")
        # Time content availability separately from fetch latency. The fake
        # response is deliberately slower than the UI budget.
        w.evaluate_js("""(() => {
            const fetchNow = window.fetch;
            window.fetch = (...args) => args[0] === '/api/overview'
                ? new Promise(resolve => setTimeout(() => resolve(fetchNow(...args)), 1200))
                : fetchNow(...args);
        })()""")
        def time_open(name, content):
            w.evaluate_js("""(() => {
                const start = performance.now();
                window.dialogTime = null;
                document.getElementById('%s-toggle').click();
                function visible() {
                    if (!document.querySelector('%s')?.getClientRects().length) {
                        requestAnimationFrame(visible);
                        return;
                    }
                    requestAnimationFrame(() => { window.dialogTime = performance.now() - start; });
                }
                requestAnimationFrame(visible);
            })()""" % (name, content))
            assert wait_for(lambda: w.evaluate_js("window.dialogTime !== null"), timeout=5)
            elapsed = w.evaluate_js("window.dialogTime")
            print(f"{name} content after {elapsed:.1f} ms", flush=True)
            w.evaluate_js("document.getElementById('%s-close').click()" % name)
            return elapsed
        timings = []
        for _ in range(3):
            timings.append(time_open('overview', '#agent-overview[open] .ov-agent'))
            timings.append(time_open('approvals', '#approvals-dialog[open] .ov-term-item'))
        if not os.environ.get('WINGSDESK_TIMING_BASELINE'):
            assert max(timings) < 600, timings
        assert w.evaluate_js(script(search('agent')[0], ui.server_url))
        assert wait_for(lambda: w.evaluate_js("""(() => {
            const d = document.querySelector('#agent-overview');
            return d.open && !document.querySelector('#approvals-dialog').open &&
                !!d.querySelector('.ov-agent') && !d.querySelector('#ov-panel, #ov-terminal-list');
        })()""")), "Agent overview should have no owner frame"
        w.evaluate_js("document.getElementById('overview-close').click(); window.fetch = window.originalFetch")
        print("PASS separate approval and agent dialogs", flush=True)
        assert wait_for(lambda: w.evaluate_js("document.querySelectorAll('.decision-send').length === 2")), "Question cards missing"
        assert w.evaluate_js("""(() => {
            const c = document.querySelector('.decision-choices');
            c.querySelector('.decision-choice').click();
            return c.querySelector('.decision-send').disabled === false && !c.querySelector('.decision-resolved');
        })()""")
        assert w.evaluate_js("document.querySelector('.decision-send').click();true")
        assert wait_for(lambda: w.evaluate_js("!!document.querySelector('.decision-resolved')")), "Option not persisted"
        assert w.evaluate_js("""(() => {
            const c = document.querySelector('.decision-choices[data-decision]');
            c.querySelector('.decision-other-btn').click();
            const t = c.querySelector('textarea');
            const fetchNow = window.fetch;
            window.fetch = (url, opts) => String(url).endsWith('/resolve_decision')
                ? Promise.resolve(new Response(JSON.stringify({error:'choice is required'}), {status:400}))
                : fetchNow(url, opts);
            t.value = 'Review the tests first';
            t.dispatchEvent(new Event('input', {bubbles:true}));
            c.querySelector('.decision-send').click();
            return true;
        })()""")
        assert wait_for(lambda: w.evaluate_js("document.body.innerText.includes('restart for typed replies')"))
        w.evaluate_js("setTimeout(() => location.reload(), 50)")
        time.sleep(0.6)
        assert wait_for(lambda: w.evaluate_js("""(() => {
            const c = document.querySelector('.decision-choices[data-decision]');
            return c?.innerText.includes('Draft restored') && c.querySelector('textarea').value === 'Review the tests first';
        })()""")), "Draft missing after reload"
        assert w.evaluate_js("document.querySelectorAll('.decision-resolved').length === 1")
        w.evaluate_js("document.querySelector('.decision-choices[data-decision] .decision-send').click()")
        assert wait_for(lambda: w.evaluate_js("document.querySelectorAll('.decision-resolved').length === 2")), "Custom reply not persisted"
        def zoom():
            view = w.native.webview
            ui.view_menu.actions()[0].trigger()
            assert abs(view.zoomFactor()-1.1) < 0.001
            ui.view_menu.actions()[2].trigger()
            assert abs(view.zoomFactor()-1.0) < 0.001
        gui_call(zoom)
        def quiet_mode():
            actions = {a.text(): a for a in ui.workspace_menu.actions()}
            for title in ("New window…", "Accounts…", "Tests and runs…", *(("Terminals…",) if os.name != "nt" else ())):
                assert title in actions, title
            quiet = actions["Do Not Disturb"]
            quiet.trigger()
            assert ui.notifier.quiet and w.native.webview.page().isAudioMuted()
            quiet.trigger()
            assert not ui.notifier.quiet and not w.native.webview.page().isAudioMuted()
        gui_call(quiet_mode)
        assert ui.tray_available() is False
        assert w.evaluate_js("document.getElementById('input').value = 'Draft'; true")
        def open_action():
            QtTest.QTest.keyClick(w.native, QtCore.Qt.Key.Key_K, QtCore.Qt.KeyboardModifier.ControlModifier)
        before = time.monotonic()
        gui_call(open_action)
        assert wait_for(lambda: gui_call(ui.quick_actions.isVisible), timeout=5), "Ctrl+K failed"
        print(f"Quick actions opened within {(time.monotonic()-before)*1000:.0f}ms", flush=True)
        def choose():
            edit = ui.quick_actions.findChild(QtWidgets.QLineEdit)
            edit.setText("review")
            QtTest.QTest.keyClick(edit, QtCore.Qt.Key.Key_Return)
        gui_call(choose)
        assert wait_for(lambda: w.evaluate_js("document.getElementById('input').value.startsWith('Draft Review')"))
        # Test second-launch delivery on the running window.
        gui_call(w.native.hide)
        # Exercise launch()’s second-instance path. Instance alone only checks the lock.
        assert desktop.take_over(ui.data_dir / ".desktop") is None
        assert wait_for(lambda: gui_call(w.native.isVisible), timeout=8), "Second launch did not show the window"
        if os.environ.get("WINGSDESK_TEST_SCREENSHOT"):
            assert gui_call(lambda: w.native.grab().save(os.environ["WINGSDESK_TEST_SCREENSHOT"]))
        if os.environ.get("WINGSDESK_TEST_SERVER_MENU") == "1":
            from unittest.mock import patch
            assert ui.room_server.child and ui.room_server.port == int(web)
            box = QtWidgets.QMessageBox
            def select(label, answer):
                action = next(a for a in ui.server_menu.actions() if a.text().startswith(label))
                with patch.object(box, "question", return_value=answer) as question:
                    action.trigger()
                    assert question.called
            pid = ui.room_server.child.pid
            gui_call(lambda: select("Restart Server", box.StandardButton.Cancel))
            assert ui.room_server.child.pid == pid and not getattr(ui, "server_busy", False)
            w.events.loaded.clear()
            gui_call(lambda: select("Restart Server", box.StandardButton.Yes))
            assert wait_for(lambda: not ui.server_busy, timeout=40)
            assert ui.room_server.child.pid != pid and desktop.is_chat(int(web), Path(tmp))
            assert w.events.loaded.wait(20), "Room did not reload"
            assert w.evaluate_js("!!document.querySelector('#input') && typeof window.pywebview?.api?.status === 'function'")
            gui_call(lambda: select("Stop Server", box.StandardButton.Yes))
            assert wait_for(lambda: not desktop.listening(int(web)), timeout=20)
            print("PASS native Server menu cancel, restart and stop", flush=True)
        passed.set()
    except Exception:
        traceback.print_exc()
    finally:
        if not ui.quitting:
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
        os.environ.update(WINGSDESK_DATA_DIR=tmp, WINGSDESK_PORT=web,
                          WINGSDESK_MCP_HTTP_PORT=http, WINGSDESK_MCP_SSE_PORT=sse,
                          WINGSDESK_UPLOAD_DIR=str(Path(tmp) / "uploads"))
        server = desktop.Server(desktop.load_config(ROOT))
        assert server.data == Path(tmp).resolve() and server.port == int(web)
        from wingsdesk.server.store import MessageStore
        journal = Path(tmp) / "wingsdesk_log.jsonl"
        room = MessageStore(str(journal))
        room.add("user", "Please check the desktop build.")
        for who in ["alpha", "beta"]:
            room.add(who, "Which checks should I run?", "decision",
                     metadata={"choices": ["Regression tests", "Smoke test"], "resolved": False})
        desktop.launch(server)
        saved = MessageStore(str(journal))
        assert len([r for r in saved._messages if r.get("reply_to") in (1,2)]) == 2
        assert passed.is_set()
        assert not desktop.listening(int(web))
        print("PASS desktop room")
