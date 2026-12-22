"""Shared harness: a real run.py on spare ports with temporary data and HOME, plus headless Chrome over CDP.

Never touches the user's room, data or desktop key. Use as a context manager:

    with LiveRoom() as room:
        room.js("1 + 1")
"""
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[2]


given = set()


def free_port():
    """Below the range from which the system gives other programs theirs, so nobody takes it between this look and the start."""
    while True:
        port = random.SystemRandom().randrange(20000, 32000)
        with socket.socket() as s:
            if port not in given and s.connect_ex(("127.0.0.1", port)):
                given.add(port)
                return port


class LiveRoom:
    def __init__(self, width=1280, height=800):
        self.width, self.height = width, height
        self.seq = 0

    # --- HTTP API (as an agent) ---
    def post(self, path, body, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        with urlopen(Request(self.base + path, json.dumps(body).encode(), headers), timeout=10) as r:
            return json.load(r)

    def register(self, base="claude"):
        reg = self.post("/api/register", {"base": base})
        self.post(f"/api/heartbeat/{reg['name']}", {"active": False}, reg["token"])
        return reg["name"], reg["token"]

    # --- CDP ---
    def call(self, method, **params):
        self.seq += 1
        self.ws.send(json.dumps(dict(id=self.seq, method=method, params=params)))
        while True:
            r = json.loads(self.ws.recv(timeout=30))
            if r.get("id") == self.seq:
                if "error" in r:
                    raise RuntimeError(f"{method}: {r['error']}")
                return r["result"]
            self.events.append(r)

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise AssertionError(r["exceptionDetails"].get("exception", {}).get("description") or r)
        return r["result"].get("value")

    def wait(self, expr, what, tries=200):
        for _ in range(tries):
            if self.js(expr):
                return
            time.sleep(.05)
        seen = self.js("[...document.querySelectorAll('dialog[open], .toast')].map(e => e.innerText).join(' | ').slice(0, 500)")
        # What the page was waiting for: requests without an answer, refused ones, and the state of its connection.
        net = self.js("""JSON.stringify({ws: typeof ws === 'undefined' ? null : ws?.readyState, host: window.Shared?.canHost(), now: Math.round(performance.now()), hidden: document.hidden,
            asked: performance.getEntriesByType('resource').filter(e => e.initiatorType === 'fetch').slice(-14).map(e => `${e.name.split('/').slice(3).join('/').slice(0, 50)} ${Math.round(e.startTime)}+${Math.round(e.duration)} ${e.responseStatus}`)})""")
        raise AssertionError(f"{what}: {expr}" + (f" [on the page: {seen!r}]" if seen else "") + f" {net}")

    def resize(self, width, height):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1,
                  mobile=width < 600)

    def keep_coverage(self):
        """With WD_JSCOV=folder: which parts of the page's scripts ran (see js_coverage.py)."""
        folder = os.environ.get("WD_JSCOV")
        if folder and getattr(self, "ws", None):
            try:
                found = self.call("Profiler.takePreciseCoverage")["result"]
            except RuntimeError:
                return  # a second page that was attached by the test itself
            found = [s for s in found if "/static/" in s["url"]]
            if found:
                handle, path = tempfile.mkstemp(".json", dir=folder)
                with os.fdopen(handle, "w") as out:
                    json.dump(found, out)

    def open_page(self):
        self.keep_coverage()
        self.call("Page.navigate", url=self.base + "/")
        self.wait("typeof ws !== 'undefined' && ws && ws.readyState === 1 && !!document.querySelector('#input')",
                  "page connected")

    def __enter__(self):
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if not chrome:
            raise SystemExit("Install Chrome or Chromium to run this test")
        self._tmp = tempfile.TemporaryDirectory()
        self._profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Chrome may still be writing
        tmp = Path(self._tmp.name)
        (tmp / "data").mkdir()
        home = tmp / "home"
        home.mkdir()
        self.home, self.tmp = home, tmp
        self.chrome = None
        try:
            key = self._start_server()
            self.chrome = subprocess.Popen([chrome, "--headless", "--mute-audio", "--remote-debugging-port=0",
                                            f"--user-data-dir={self._profile.name}", "--no-first-run",
                                            "--js-flags=--expose-gc", "about:blank"], stderr=subprocess.DEVNULL)
            port_file = Path(self._profile.name) / "DevToolsActivePort"
            for _ in range(100):
                if port_file.exists():
                    break
                time.sleep(.1)
            dport = int(port_file.read_text().splitlines()[0])
            with urlopen(f"http://127.0.0.1:{dport}/json/list", timeout=5) as r:
                page = next(t for t in json.load(r) if t["type"] == "page")
            self.ws = connect(page["webSocketDebuggerUrl"], max_size=None, ping_interval=None)
            self.events = []
            self.call("Page.enable")
            self.call("Network.enable")
            if os.environ.get("WD_JSCOV"):
                self.call("Profiler.enable")
                self.call("Profiler.startPreciseCoverage", callCount=True, detailed=True)
            self.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
            self.resize(self.width, self.height)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        self.server_err = tmp / "server.err"
        return self

    def _start_server(self, port=None):
        home, tmp = self.home, self.tmp
        port, http_port, sse_port = port or free_port(), free_port(), free_port()
        self.base = f"http://127.0.0.1:{port}"
        self.mcp_url = f"http://127.0.0.1:{http_port}/mcp"
        env = dict(os.environ, WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off", HOME=str(home))
        self.server = subprocess.Popen(
            [sys.executable, "run.py", "--port", str(port), "--mcp-http-port", str(http_port),
             "--mcp-sse-port", str(sse_port), "--data-dir", str(tmp / "data"), "--upload-dir", str(tmp / "uploads")],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=open(tmp / "server.err", "w"))
        # The bare root deliberately returns 403. Check readiness with
        # the temporary room's own key instead of waiting all 150 retries.
        key_file = home / ".local" / "state" / "wingsdesk" / f"desktop-{port}.key"
        for _ in range(150):
            try:
                key = key_file.read_text().strip()
                req = Request(self.base + "/", headers={"x-wingsdesk-desktop": key})
                with urlopen(req, timeout=1) as response:
                    response.read()
                break
            except OSError:
                if self.server.poll() is not None:
                    raise RuntimeError("server exited: " + (tmp / "server.err").read_text()[-2000:])
                time.sleep(.2)
        else:
            raise TimeoutError("Temporary desktop server did not become ready")
        return key

    def restart_server(self, between=None, same_address=False):
        """Fresh process and origin, same temporary data and home. `between` runs while it is stopped.
        `same_address`: as in the app, where the page keeps what it saved in the browser."""
        self.call("Page.navigate", url="about:blank")
        self.server.terminate()
        self.server.wait(timeout=10)
        if between:
            between()
        key = self._start_server(int(self.base.rsplit(":", 1)[1]) if same_address else None)
        self.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})

    def __exit__(self, *exc):
        try:
            if getattr(self, "ws", None):
                try:
                    self.keep_coverage()
                except Exception:
                    pass  # the browser is already gone
                self.ws.close()
        except Exception:
            pass
        if self.chrome:
            self.chrome.terminate()
            try:
                self.chrome.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.chrome.kill()
        self.server.terminate()
        try:
            self.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.server.kill()
        self._profile.cleanup()
        self._tmp.cleanup()


# --- The window of a workspace (static/workspace-window.js), used like a person uses it ---

WINDOW = "document.querySelector('.workspace-window')"
OPENED = f"[...({WINDOW}?.querySelectorAll('.workspace-file') || [])].find(f => f.checkVisibility())"  # several are open, one is seen
EDITOR = "(async () => { const {EditorView} = await import('/static/vendor/codemirror.js?v=3'); const c = (%s)?.querySelector('.workspace-place .cm-content'), v = c && EditorView.findFromDOM(c); %s })()"


def files_ready(page, least=3, tries=400):
    page.wait(f"{WINDOW}?.querySelectorAll('[aria-label=Files] [role=treeitem]').length >= {least}", "the files", tries)


def find_files(page, words, part="Files"):
    """What the tree lists for these words, {path: status}. Afterwards the words are taken out again."""
    page.js(f"(() => {{ const i = {WINDOW}.querySelector('.wt-find'); i.value = {json.dumps(words)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    got = page.js(f"Object.fromEntries([...{WINDOW}.querySelectorAll('[role=tree][aria-label=\"{part}\"] [role=treeitem]')].map(e => [e.dataset.path, e.dataset.status || '']))")
    page.js(f"(() => {{ const i = {WINDOW}.querySelector('.wt-find'); i.value = ''; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    return got


def open_file(page, path, part="Files", twice=True, tries=400):
    """Finds the file in the tree and opens it: with two clicks it stays open, with one the next file takes its place."""
    row = f"[...({WINDOW}?.querySelectorAll('[role=tree][aria-label=\"{part}\"] [role=treeitem]') || [])].find(e => e.dataset.path === {json.dumps(path)})"
    find = f"{WINDOW}?.querySelector('.wt-find')"
    page.wait(f"!!{find}", "the window of the workspace", tries)
    page.js(f"(i => {{ i.value = {json.dumps(path)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({find})")
    page.wait(f"!!{row}", "the tree shows " + path, tries)
    page.js(f"{row}.dispatchEvent(new MouseEvent('click', {{bubbles: true, detail: {2 if twice else 1}}}))")
    page.js(f"(i => {{ i.value = ''; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({find})")
    page.wait(f"{OPENED}?.dataset.path === {json.dumps(path)} && !!{OPENED}.querySelector('.cm-content, .review-lines, .review-empty:not(:empty)') && !{OPENED}.innerText.includes('Loading…')",
              path + " is open", tries)


def file_text(page):
    """The text in the editor of the file that is seen, or None."""
    return page.js(EDITOR % (OPENED, "return v ? v.state.doc.toString() : null;"))


def file_locked(page):
    return page.js(EDITOR % (OPENED, "return v ? v.state.readOnly : null;"))


def wait_text(page, text, what, tries=400):
    for _ in range(tries):
        got = file_text(page)
        if got == text:
            return
        time.sleep(.05)
    raise AssertionError(f"{what}: {got!r} instead of {text!r}; " + str(page.js(f"{WINDOW}?.innerText")))


def type_text(page, text, whole=True):
    """Typed with the keyboard, over everything that is there or at the end."""
    page.js(EDITOR % (OPENED, f"v.focus(); v.dispatch({{selection: {{anchor: {'0' if whole else 'v.state.doc.length'}, head: v.state.doc.length}}}});"))
    if text:
        page.call("Input.insertText", text=text)
    else:
        for kind in ("keyDown", "keyUp"):
            page.call("Input.dispatchKeyEvent", type=kind, key="Delete", code="Delete", windowsVirtualKeyCode=46)
