"""Shared harness: a real run.py on spare ports with temporary data and HOME, plus headless Chrome over CDP.

Never touches the user's room, data or desktop key. Use as a context manager:

    with LiveRoom() as room:
        room.js("1 + 1")
"""
import fcntl
import json
import os
import random
import secrets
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
# Two test runs at once could both find a port free before either server bound it (monkey_pages: two runs took 19300).
# A run also locks the port: flock on one file per port, the same folder for every run whatever its TMPDIR. The lock
# goes with the run, also when it dies.
PORT_LOCKS = Path(os.environ.get("WD_PORT_LOCKS", "/tmp/wingsdesk-test-ports"))
_locks = []


def claim_port(port):
    """True if the port is free and now this run's: nobody listens on it and no other test run has claimed it."""
    if port in given:
        return False
    PORT_LOCKS.mkdir(exist_ok=True)
    lock = open(PORT_LOCKS / str(port), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return False
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            lock.close()
            return False
    given.add(port)
    _locks.append(lock)
    return True


# A closed group on the network for this test and every server it starts (see tests/__init__.py): no real WingsDesk
# nearby is ever found or invited.
os.environ.setdefault("WINGSDESK_NEARBY_GROUP", "test-" + secrets.token_hex(6))
# And no door to the network: see tests/loopback/sitecustomize.py.
LOOPBACK = str(ROOT / "tests" / "loopback")
os.environ["PYTHONPATH"] = os.pathsep.join([LOOPBACK, *(p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and p != LOOPBACK)])


def free_port():
    """Below the range from which the system gives other programs theirs, so nobody takes it between this look and the start."""
    while True:
        port = random.SystemRandom().randrange(20000, 32000)
        if claim_port(port):
            return port


def register_agent(home, port, body):
    """Sign exactly the bytes sent, using only the throwaway server's key."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from wingsdesk.server import gate
    key = gate.key_path(port, home).read_text(encoding="ascii").strip()
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json",
               "X-WingsDesk-Registration": gate.registration_proof(key, data)}
    request = Request(f"http://127.0.0.1:{port}/api/register", data, headers)
    with urlopen(request, timeout=10) as response:
        return json.load(response)


class LiveRoom:
    def __init__(self, width=1280, height=800, *, desktop_picture=False):
        self.desktop_picture = desktop_picture
        self.width, self.height = width, height
        self.seq = 0

    # --- HTTP API (as an agent) ---
    def post(self, path, body, token=None):
        if path == "/api/register" and token is None:
            return register_agent(self.home, int(self.base.rsplit(":", 1)[1]), body)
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
            if r.get("method") == "Page.javascriptDialogOpening":
                # A native dialog ("Leave site?" before a reload with unsaved text, alert, confirm) stops the page and every
                # input sent to it until somebody answers: answered as a person who goes on would, and kept in the events.
                p = r.get("params", {})
                print(f"native dialog {p.get('type')}: {p.get('message', '')[:120]!r}, answered OK", flush=True)
                self.ws.send(json.dumps(dict(id=-self.seq, method="Page.handleJavaScriptDialog", params={"accept": True})))
            self.events.append(r)

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise AssertionError(r["exceptionDetails"].get("exception", {}).get("description") or r)
        return r["result"].get("value")

    # The page is between two documents (a reload or a link): what is waited for is not there yet.
    BETWEEN = ("Inspected target navigated or closed", "Execution context was destroyed", "Cannot find context with specified id")

    def reload(self):
        """Load the page again and wait for the new one: location.reload() only asks for it, and a check made just after
        it may still read the old page, or the new one half built."""
        self.js("window.__beforeReload = true; location.reload()")
        self.wait("!window.__beforeReload && document.readyState === 'complete' && typeof historyLoading !== 'undefined' && !historyLoading", "the page loaded again", 600)

    def wait(self, expr, what, tries=200):
        for _ in range(tries):
            try:
                if self.js(expr):
                    return
            except (RuntimeError, AssertionError) as error:
                if not any(b in str(error) for b in self.BETWEEN):
                    raise
            time.sleep(.05)
        seen = self.js("[...document.querySelectorAll('dialog[open], .toast')].map(e => e.innerText).join(' | ').slice(0, 500)")
        # What the page was waiting for: requests without an answer, refused ones, and the state of its connection.
        net = self.js("""JSON.stringify({ws: typeof ws === 'undefined' ? null : ws?.readyState, host: window.Shared?.canHost(), now: Math.round(performance.now()), hidden: document.hidden,
            asked: performance.getEntriesByType('resource').filter(e => e.initiatorType === 'fetch').slice(-14).map(e => `${e.name.split('/').slice(3).join('/').slice(0, 50)} ${Math.round(e.startTime)}+${Math.round(e.duration)} ${e.responseStatus}`)})""")
        if '"ws":1' not in net and getattr(self, "server", None):
            # The page lost its connection: was it the server (exit code, last lines of its log) or the page?
            err = getattr(self, "server_err", None)
            tail = err.read_text(errors="replace")[-1500:] if err and err.exists() else ""
            net += f" server={'running' if self.server.poll() is None else 'exited ' + str(self.server.returncode)} log: {tail!r}"
            net += " ws events: " + json.dumps([e.get("method") for e in self.events if "webSocket" in str(e.get("method")) and "Frame" not in str(e.get("method"))][-6:])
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
        if self.desktop_picture and not self.js("matchMedia('(hover:hover)').matches && matchMedia('(pointer:fine)').matches"):
            raise RuntimeError("Chrome did not provide a desktop pointer for pictures")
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
            # Headless Chrome has no pointer. Only desktop documentation needs a mouse.
            media = (["--blink-settings=primaryHoverType=2,availableHoverTypes=2,"
                      "primaryPointerType=4,availablePointerTypes=4"] if self.desktop_picture else [])
            self.chrome = subprocess.Popen([chrome, "--headless", *media, "--mute-audio", "--remote-debugging-port=0",
                                            f"--user-data-dir={self._profile.name}", "--no-first-run",
                                            "--js-flags=--expose-gc", "about:blank"], stderr=subprocess.DEVNULL)
            port_file = Path(self._profile.name) / "DevToolsActivePort"
            # Chrome writes the file in two steps: the port and then its path. Read it only once both lines are there.
            for _ in range(300):
                if port_file.exists() and len(port_file.read_text().splitlines()) >= 2:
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
        if getattr(self, "server", None):  # absent when the server never started: keep that error, not this one
            self.server.terminate()
            try:
                self.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.server.kill()
        self._profile.cleanup()
        self._tmp.cleanup()


# --- The window of a workspace (static/workspace-window.js), used like a person uses it ---

WINDOW = "document.querySelector('.workspace-window')"
OPENED = f"[...({WINDOW}?.querySelectorAll('.workspace-file') || [])].find(f => f.checkVisibility({{visibilityProperty: true}}))"  # several are open, one is seen


COVERED = "document.getElementById('app-main').matches('.page-open:not(.beside)')"  # a page over the whole width hides the chat


def reach(page, within):
    """Brings the place of a button into view when it is out of sight, as a person would before pressing it. A page over
    the whole width covers the chat with the requests under its messages: its Back button says that something waits, and
    the person goes back. The Workspaces side page is opened from the top bar."""
    where = page.js(f"(e => !e || e.checkVisibility({{visibilityProperty: true}}) ? '' : e.closest('#changes-panel') ? 'workspaces' : e.closest('#app-main > :not(aside)') ? 'chat' : '')({within})")
    if where == "chat" and page.js(COVERED):
        back = "[...document.querySelectorAll('.page-back')].find(b => b.checkVisibility({visibilityProperty: true}))"
        page.wait(f"/request waits|you have an answer/.test({back}?.textContent)", "the Back button tells that something waits in the chat")
        page.js(f"{back}.click()")
        page.wait(f"!({COVERED})", "the chat is shown again")
    elif where == "workspaces" and page.js("document.getElementById('changes-panel').classList.contains('hidden')"):
        page.js("document.querySelector('#changes-toggle').click()")
        page.wait("!document.getElementById('changes-panel').classList.contains('hidden')", "the Workspaces page is open")


EDITOR = "(async () => { const {EditorView} = await import('/static/vendor/codemirror.js?v=3'); const c = (%s)?.querySelector('.workspace-place .cm-content'), v = c && EditorView.findFromDOM(c); %s })()"


def files_ready(page, least=3, tries=400):
    page.wait(f"{WINDOW}?.querySelectorAll('[aria-label=Files] [role=treeitem]').length >= {least}", "the files", tries)


def find_files(page, words, part="Files"):
    """What the tree lists for these words, {path: status}. Afterwards the words are taken out again."""
    page.js(f"(() => {{ const i = {WINDOW}.querySelector('.wt-find'); i.value = {json.dumps(words)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    got = page.js(f"Object.fromEntries([...{WINDOW}.querySelectorAll('[role=tree][aria-label=\"{part}\"] [role=treeitem]')].map(e => [e.dataset.path, e.dataset.status || '']))")
    page.js(f"(() => {{ const i = {WINDOW}.querySelector('.wt-find'); i.value = ''; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    return got


class Held:
    """Requests whose address matches stay unanswered until release(): one slow address on a real server (CDP Fetch), for
    clicks that come before an answer, as on a slow computer just after a reload. Use: with Held(page, "*/api/x?*") as h:"""

    def __init__(self, page, *patterns):
        self.page, self.patterns, self.done = page, patterns, set()

    def __enter__(self):
        self.page.call("Fetch.enable", patterns=[{"urlPattern": p, "requestStage": "Request"} for p in self.patterns])
        return self

    def waiting(self):
        """The ids of the requests held now."""
        self.page.call("Runtime.evaluate", expression="0")  # takes in the events that came meanwhile
        return [e["params"]["requestId"] for e in self.page.events if e.get("method") == "Fetch.requestPaused"
                and e["params"]["requestId"] not in self.done]

    def release(self):
        for request in self.waiting():
            self.done.add(request)
            try:
                self.page.call("Fetch.continueRequest", requestId=request)
            except RuntimeError:  # its page went away meanwhile
                pass
        self.page.call("Fetch.disable")

    def __exit__(self, *exc):
        self.release()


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
