"""Copy image in the real desktop window: the app itself, with a temporary room and home, real mouse clicks and Qt's clipboard.

Run with the Python of the desktop packages (requirements-desktop.txt); nothing else is needed, not even a screen:

    env -i PATH=/usr/bin:/bin WINGSDESK_TEST_QT=1 .tools/desktop-qt/bin/python -B -m unittest tests.test_desktop_copy_image

The window gets a fixed environment of its own, so the shell this starts from makes no difference. Every step waits for
its condition; one that does not come in time ends the run with the name of the step.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
KEEP = ("PATH", "PYTHONPATH", "TMPDIR", "LD_LIBRARY_PATH", "SYSTEMROOT", "WINGSDESK_TEST_SLOWER")
# What somebody could upload: it tries to write when it is shown, and again on a click.
EVIL = """const say = t => { try { navigator.clipboard.writeText('stolen').then(() => { document.title = 'wrote ' + t; }, () => {}); } catch (e) {} };
    say('at once'); addEventListener('click', () => { say('on a click');
    addEventListener('copy', e => { e.clipboardData.setData('text/plain', 'stolen'); e.preventDefault(); }); document.execCommand('copy'); });"""
EVIL_HTML = f"<!DOCTYPE html><title>evil</title><body style='margin:0;height:100vh;background:#fcc'><script>{EVIL}</script>"
EVIL_SVG = f"<svg xmlns='http://www.w3.org/2000/svg' width='600' height='400'><rect width='600' height='400' fill='pink'/><script>{EVIL.replace('&', '&amp;').replace('=>', '=&gt;')}</script></svg>"


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
class CopyImage(unittest.TestCase):
    def test_only_the_app_itself_writes_to_the_clipboard(self):
        with tempfile.TemporaryDirectory() as home:
            env = {name: os.environ[name] for name in KEEP if name in os.environ}
            # The offscreen platform has a clipboard of its own, never the one of the person at this computer.
            env.update(HOME=home, USERPROFILE=home, LANG="C.UTF-8", QT_QPA_PLATFORM="offscreen", QT_API="pyside6", PYTHONUNBUFFERED="1",
                       WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off",
                       QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disk-cache-size=1", QT_QUICK_BACKEND="software", QT_OPENGL="software")
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
            try:
                p = subprocess.run([sys.executable, "-B", __file__, "window"], capture_output=True, text=True, timeout=400, env=env, cwd=ROOT)
            except subprocess.TimeoutExpired as late:
                self.fail(f"The window did not end. Its steps:\n{(late.stdout or b'').decode(errors='replace')[-3000:]}")
        steps = "\n".join(line for line in p.stdout.splitlines() if line.startswith(("STEP ", "FAILED ")))
        told = f"\n{steps}\n--- exit code {p.returncode}\n{p.stderr[-2500:]}"
        failed = [line for line in p.stdout.splitlines() if line.startswith("FAILED ")]
        self.assertFalse(failed, told)
        results = [line[7:] for line in p.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(results, "The window ended before its last step." + told)
        got = json.loads(results[-1])
        if os.environ.get("WINGSDESK_TEST_TELL"):
            print(json.dumps(got, indent=1))
        self.assertEqual(got["button"], ["Image copied", [40, 30, "#c80000"]], told)
        self.assertEqual(got["viewer"], ["Image copied", [60, 50, "#0000c8"]], told)
        self.assertRegex(got["read"], "^(no answer|NotAllowedError)", told)
        # The same script does write as a frame of the app's own making: so what follows is refused, not broken.
        self.assertEqual(got["frame of the app"], "stolen", told)
        for name in ("uploaded svg in a frame", "uploaded html in a frame",
                     "uploaded svg as the page", "uploaded html as the page", "other address as the page"):
            self.assertEqual(got[name], "untouched", (name, told))
        self.assertEqual(got["frames from a message"], 0, told)
        self.assertEqual(got["allowed on"], {"/": True, "/uploads/evil.svg": False, "/uploads/evil.html": False, "/uploads/red.png": False, "elsewhere": False}, told)


class Late(Exception):
    pass


def window():
    import http.server
    import socket
    import threading
    import time
    import traceback
    sys.path.insert(0, str(ROOT / "qa"))
    from wingsdesk.desktop import main as desktop, ui as desktop_ui
    from gui_scenarios import gui_call
    from wingsdesk.server.store import MessageStore
    original, got = desktop_ui.build, {}
    slower = float(os.environ.get("WINGSDESK_TEST_SLOWER", 1))

    class Elsewhere(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(EVIL_HTML.encode())

        def log_message(self, *args):
            pass

    def until(step, look, seconds=30, seen=lambda: ""):
        """Waits for the condition and names it. What `look` gave last is told when it never came true."""
        start, last = time.monotonic(), None
        while time.monotonic() - start < seconds * slower:
            try:
                last = look()
            except Exception as error:  # the page is between two documents
                last = repr(error)
            else:
                if last:
                    print(f"STEP {step}: {time.monotonic() - start:.1f} s", flush=True)
                    return last
            time.sleep(.05)
        try:
            more = seen()
        except Exception as error:
            more = repr(error)
        raise Late(f"{step}: not within {seconds * slower:.0f} s, last {last!r} {more}")

    def exercise(ui):
        try:
            from PySide6 import QtCore, QtTest, QtWidgets
            from PySide6.QtWebEngineCore import QWebEngineSettings
            w, js = ui.window, ui.window.evaluate_js
            until("the window is shown", lambda: gui_call(w.native.isVisible))
            page, clipboard = gui_call(w.native.webview.page), QtWidgets.QApplication.clipboard

            def mouse(at, press=False):
                at = QtCore.QPoint(round(at[0]), round(at[1]))

                def act():
                    # Qt draws a page in a widget of its own and makes a new one when the window goes from its first
                    # text to the chat or to another address. One kept from before is deleted under us, so it is
                    # asked for each time: the one that lies at this place.
                    view = w.native.webview.childAt(at)
                    assert view, "the web view has nothing to click on yet"
                    if press:
                        QtTest.QTest.mouseClick(view, QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier, at)
                    else:
                        QtTest.QTest.mouseMove(view, at)
                gui_call(act)

            def click(selector, over=None):
                """As a person: the mouse goes to the picture first (its button shows then), stays until the button is under it, presses."""
                js("window.landed = null; addEventListener('click', e => { landed = e.target; }, {capture: true, once: true}); true")
                target = f"document.querySelector({json.dumps(selector)})"
                middle = "(e => { if (!e) return null; const r = e.getBoundingClientRect(); return r.width ? [r.x + r.width / 2, r.y + r.height / 2] : null; })(%s)"
                under = f"(() => {{ const e = {target}, at = {middle % target}, top = at && document.elementFromPoint(...at); return top ? (e.contains(top) ? 'it' : top.outerHTML.slice(0, 120)) : 'nothing'; }})()"
                state = {}

                def reached():
                    if over:
                        mouse(js(middle % f"document.querySelector({json.dumps(over)})"))
                    at = js(middle % target)
                    mouse(at)
                    same, state["at"] = state.get("at") == at, at
                    return same and js(under) == "it"
                until(f"the mouse is on {selector}", reached, seen=lambda: f"under it: {js(under)}, at {state.get('at')}")
                mouse(state["at"], press=True)
                until(f"the click on {selector} arrives", lambda: js(f"!!landed && {target}?.contains(landed) || String(landed?.outerHTML || '').slice(0, 80)") is True, 10,
                      lambda: f"it landed on {js('String(landed?.outerHTML).slice(0, 120)')}")

            def held():
                image = clipboard().image()
                return [image.width(), image.height(), image.pixelColor(5, 5).name()] if not image.isNull() else None

            def copy(name, selector, over=None):
                gui_call(lambda: clipboard().setText("untouched"))
                js("document.querySelectorAll('.toast').forEach(t => t.remove()); true")
                click(selector, over)
                said = until(f"{name}: the app says what came of it", lambda: js("document.querySelector('.toast')?.textContent"))
                got[name] = [said, gui_call(held)]

            def written():
                return gui_call(lambda: clipboard().text() or "a picture")

            def reset():
                gui_call(lambda: clipboard().setText("untouched"))

            def after(answer="untouched", seconds=2):
                """What the clipboard holds once somebody wrote, or when nobody did for a while."""
                end = time.monotonic() + seconds * slower
                while time.monotonic() < end and written() == answer:
                    time.sleep(.05)
                return written()

            def frame(name, how, wrote=False):
                """The script gets the whole window as a frame of the chat, first without a click and then with two."""
                reset()
                js(f"""window.shown = false; document.getElementById('trial')?.remove(); (() => {{ const f = document.createElement('iframe'); f.id = 'trial';
                    f.style = 'position:fixed;inset:0;width:100vw;height:100vh;z-index:99999;border:0'; f.onload = () => {{ shown = true; }}; {how}; document.body.append(f); }})(); true""")
                until(f"{name}: the frame is loaded", lambda: js("shown"))
                until(f"{name}: the frame lies on top", lambda: js("document.elementFromPoint(200, 200)?.id") == "trial")
                until(f"{name}: a click goes into the frame", lambda: (mouse((200, 200), True), js("document.activeElement?.id") == "trial")[1], 10)
                mouse((200, 200), True)
                got[name] = after(seconds=10 if wrote else 2)
                js("document.getElementById('trial').remove(); true")

            def allowed():
                return gui_call(lambda: page.settings().testAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard))

            loads = []
            gui_call(lambda: page.loadFinished.connect(lambda ok: loads.append((page.url().toString(), ok))))

            def go(name, url):
                """The window itself is sent to the address. True when it shows it (a download leaves the page as it was)."""
                loads.clear()
                gui_call(lambda: page.setUrl(QtCore.QUrl(url)))
                until(f"{name}: the load ends", lambda: bool(loads))
                return gui_call(lambda: page.url().toString()) == url

            two = "[...document.querySelectorAll('.msg-attachments img')].filter(i => i.complete && i.naturalWidth).length === 2 && !historyLoading && document.fonts.status === 'loaded'"
            until("two pictures in the chat", lambda: js(two), 60, lambda: js("location.href + ' ' + document.body.innerText.slice(0, 200)"))
            until("the bridge is ready", lambda: js("typeof window.pywebview?.api?.status === 'function'"))
            got["allowed on"] = {"/": allowed()}
            copy("button", ".msg-picture:has(img[alt='red.png']) .picture-copy", over=".msg-attachments img[alt='red.png']")
            click(".msg-attachments img[alt='blue.png']")
            until("the viewer is open", lambda: js("!!document.querySelector('.modal-copy')?.checkVisibility()"))
            copy("viewer", ".modal-copy")
            js("closeImageModal(); true")

            js("window.said = ''; Promise.race([navigator.clipboard.readText().then(t => 'READ ' + t), new Promise(r => setTimeout(r, 2000, 'no answer'))]).then(t => { said = t; }, e => { said = String(e); }); true")
            got["read"] = until("reading the clipboard is answered or not", lambda: js("said"), 10)

            base, other = f"http://127.0.0.1:{ports[0]}", http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
            threading.Thread(target=other.serve_forever, daemon=True).start()
            away = f"http://127.0.0.1:{other.server_port}/"
            frame("frame of the app", f"f.srcdoc = {json.dumps(EVIL_HTML).replace('</', '<\\/')}", wrote=True)
            frame("uploaded svg in a frame", "f.src = '/uploads/evil.svg'")
            frame("uploaded html in a frame", "f.src = '/uploads/evil.html'")
            # A frame of anybody else's making would inherit the permission, so a message must not be able to make one.
            got["frames from a message"] = js("(() => { const d = document.createElement('div'); d.innerHTML = renderMarkdown('`a` <iframe src=\"/\"></iframe> `<iframe src=\"/\"></iframe>`\\n\\n<object data=\"/\"></object><embed src=\"/\">\\n\\n```\\n<iframe srcdoc=x>\\n```'); return d.querySelectorAll('iframe, object, embed, frame').length; })()")

            for name, url, short in (("uploaded svg as the page", base + "/uploads/evil.svg", "/uploads/evil.svg"),
                                     ("uploaded html as the page", base + "/uploads/evil.html", "/uploads/evil.html"),
                                     ("a picture as the page", base + "/uploads/red.png", "/uploads/red.png"),
                                     ("other address as the page", away, "elsewhere")):
                reset()
                assert go(name, url), f"{name}: the window shows {gui_call(lambda: page.url().toString())}"
                got["allowed on"][short] = allowed()
                for _ in range(2):
                    mouse((200, 200), True)
                got[name] = after()
            print("RESULT " + json.dumps(got), flush=True)
        except Late as late:
            print(f"FAILED step {late}".replace("\n", " "), flush=True)
        except Exception:
            print("FAILED " + traceback.format_exc().replace("\n", " | "), flush=True)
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

    desktop_ui.build = build
    with tempfile.TemporaryDirectory() as tmp:
        sockets = [socket.socket() for _ in range(3)]
        for s in sockets:
            s.bind(("127.0.0.1", 0))
        ports = [str(s.getsockname()[1]) for s in sockets]
        for s in sockets:
            s.close()
        uploads = Path(tmp) / "uploads"
        uploads.mkdir()
        os.environ.update(WINGSDESK_DATA_DIR=tmp, WINGSDESK_PORT=ports[0], WINGSDESK_MCP_HTTP_PORT=ports[1],
                          WINGSDESK_MCP_SSE_PORT=ports[2], WINGSDESK_UPLOAD_DIR=str(uploads))
        from PySide6 import QtGui
        shown = []
        for name, kind, size, colour in (("red.png", "png", (40, 30), "#c80000"), ("blue.png", "bmp", (60, 50), "#0000c8")):
            image = QtGui.QImage(*size, QtGui.QImage.Format.Format_RGB32)
            image.fill(QtGui.QColor(colour))
            assert image.save(str(uploads / f"{name[:-4]}.{kind}"))
            shown.append({"kind": "image", "name": name, "url": f"/uploads/{name[:-4]}.{kind}"})
        (uploads / "evil.svg").write_text(EVIL_SVG)
        (uploads / "evil.html").write_text(EVIL_HTML)
        server = desktop.Server(desktop.load_config(ROOT))
        assert server.data == Path(tmp).resolve() and server.port == int(ports[0])
        MessageStore(str(Path(tmp) / "wingsdesk_log.jsonl")).add("user", "two pictures", attachments=shown)
        print("STEP the app starts", flush=True)
        desktop.launch(server)


if __name__ == "__main__":
    window() if sys.argv[1:] == ["window"] else unittest.main()
