"""What a person does at the page: real mouse and key events, a second window, and server answers that fail.

A wrong result is printed and remembered, so one run shows every fault; finish() ends the test with it.
"""
import json
import sys
import threading
import time

from websockets.sync.client import connect

failed = []
KEYS = {"Enter": 13, "Escape": 27, "Tab": 9, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, " ": 32}


def check(name, ok, detail=""):
    print(("ok: " if ok else "FAIL: ") + name + ("" if ok else f" ({detail})"), flush=True)
    if not ok:
        failed.append(name)


def finish(name):
    if failed:
        sys.exit(f"{name}: {len(failed)} failed: " + "; ".join(failed))
    print(f"{name}: all passed")


def soon(page, expr, what, seconds=5):
    """check() for something that takes a moment."""
    end = time.time() + seconds
    while time.time() < end:
        if page.js(expr):
            return check(what, True)
        time.sleep(.05)
    check(what, False, expr)


def ready(page, path=""):
    """Open the page as somebody who has seen the guide."""
    page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
    page.open_page()
    settled(page)


def settled(page):
    page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")


def one(selector, text=None):
    """The visible element for a selector, or the one among them that says `text`."""
    pick = f"&& e.textContent.trim() === {json.dumps(text)}" if text is not None else ""
    return f"[...document.querySelectorAll({json.dumps(selector)})].find(e => e.checkVisibility({{visibilityProperty: true}}) {pick})"


def place(page, selector, text=None, at=.5):
    """Where its middle is. Waits, as a person does, until it has stopped moving and nothing lies over it."""
    found, still = None, 0
    for _ in range(50):
        now = _place(page, selector, text, at)
        still, found = still + 1 if now == found and not isinstance(now, str) else 0, now
        if still == 2:
            return found
        time.sleep(.035)
    raise AssertionError(f"{selector} {text or ''}: {found}")


def _place(page, selector, text, at):
    return page.js(f"""(() => {{ const e = {one(selector, text)}; if (!e) return 'not there';
        const chat = document.querySelector('#timeline'), from = chat?.scrollTop;
                e.scrollIntoView({{block: 'nearest', inline: 'nearest', behavior: 'instant'}});
                if (chat?.scrollTop < from) chat.dispatchEvent(new WheelEvent('wheel', {{deltaY: -1}}));  // a person would turn the wheel
        const r = e.getBoundingClientRect(), x = r.left + r.width * {at}, y = r.top + r.height / 2, top = document.elementFromPoint(x, y);
        return top && e.contains(top) ? [x, y] : 'covered by ' + (top ? top.outerHTML.slice(0, 120) : 'nothing, it is off the screen');
    }})()""")


def mouse(page, kind, x, y, button="left", count=1):
    page.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, clickCount=count,
              buttons=1 if button == "left" and kind != "mouseReleased" else 0)


def hover(page, selector, text=None):
    x, y = place(page, selector, text)
    mouse(page, "mouseMoved", x, y, "none")
    return x, y


def click(page, selector, text=None, count=1, at=.5):
    x, y = place(page, selector, text, at)
    mouse(page, "mouseMoved", x, y, "none")
    for n in range(1, count + 1):
        mouse(page, "mousePressed", x, y, count=n)
        mouse(page, "mouseReleased", x, y, count=n)


def drag(page, start, end, steps=8):
    mouse(page, "mouseMoved", *start, "none")
    mouse(page, "mousePressed", *start)
    for n in range(1, steps + 1):
        mouse(page, "mouseMoved", *(a + (b - a) * n / steps for a, b in zip(start, end)))
    mouse(page, "mouseReleased", *end)


def key(page, name, modifiers=0):
    code = KEYS.get(name) or ord(name.upper())
    text = {"Enter": "\r"}.get(name, name if len(name) == 1 and not modifiers else "")
    page.call("Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", key=name, windowsVirtualKeyCode=code,
              modifiers=modifiers, **({"text": text} if text else {}))
    page.call("Input.dispatchKeyEvent", type="keyUp", key=name, windowsVirtualKeyCode=code, modifiers=modifiers)


def write(page, text, over=False):
    """Type into the box that has the focus; `over` replaces what is in it."""
    if over:
        page.js("document.activeElement.select()")
        if not text:
            page.call("Input.dispatchKeyEvent", type="keyDown", key="Backspace", windowsVirtualKeyCode=8)
            return page.call("Input.dispatchKeyEvent", type="keyUp", key="Backspace", windowsVirtualKeyCode=8)
    page.call("Input.insertText", text=text)


def toasts(page):
    return page.js("[...document.querySelectorAll('.toast')].map(t => t.textContent)")


def says(page, text, what):
    soon(page, f"[...document.querySelectorAll('.toast')].some(t => t.textContent.includes({json.dumps(text)}))", what)


def api(page, path, body=None, method=None):
    """What the server has, asked with the page's own key."""
    return page.js(f"""fetch({json.dumps(path)}, {{method: {json.dumps(method or ('GET' if body is None else 'POST'))},
        headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
        body: {'undefined' if body is None else 'JSON.stringify(' + json.dumps(body) + ')'}}}).then(r => r.json())""")


def stored(room, name="settings.json"):
    return json.loads((room.tmp / "data" / name).read_text())


class OtherWindow:
    """A second window of the same person, as far as the server can tell."""

    def __init__(self, page):
        self.ws = connect(page.base.replace("http", "ws") + "/ws", subprotocols=["wingsdesk", "session." + page.js("SESSION_TOKEN")], max_size=None)
        threading.Thread(target=lambda: [0 for _ in self.ws], daemon=True).start()  # read what it is told, or the server waits

    def send(self, type, **fields):
        self.ws.send(json.dumps(dict(type=type, **fields)))

    def close(self):
        self.ws.close()


class Answer:
    """with Answer(page, '*/api/x', 500, {...}): the server's next answers on this address are these.
    Without a status the request never arrives; `hold` keeps it waiting until the block ends."""

    def __init__(self, page, url, status=None, body=None, hold=False):
        self.page, self.url, self.status, self.body, self.hold, self.seen = page, url, status, body, hold, []

    def __enter__(self):
        self.page.events = [e for e in self.page.events if e["method"] != "Fetch.requestPaused"]
        self.page.call("Fetch.enable", patterns=[{"urlPattern": self.url}])
        return self

    def serve(self, seconds=5):
        """Wait for one request and answer it."""
        import base64
        end = time.time() + seconds
        while time.time() < end:
            self.page.js("1")
            for e in self.page.events:
                if e["method"] == "Fetch.requestPaused":
                    self.page.events.remove(e)
                    self.seen.append(e["params"]["request"])
                    request = e["params"]["requestId"]
                    if self.hold:
                        return request
                    if self.status is None:
                        self.page.call("Fetch.failRequest", requestId=request, errorReason="ConnectionRefused")
                    else:
                        self.page.call("Fetch.fulfillRequest", requestId=request, responseCode=self.status,
                                       responseHeaders=[{"name": "Content-Type", "value": "application/json"}],
                                       body=base64.b64encode(json.dumps(self.body).encode()).decode())
                    return request
            time.sleep(.05)
        raise AssertionError("no request to " + self.url)

    def __exit__(self, *exc):
        self.page.call("Fetch.disable")


def picture(color):
    """A small PNG of one colour, as the bytes of a file."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    row = b"\0" + bytes(color) * 40
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 30, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * 30)) + chunk(b"IEND", b""))


def choose(page, button, *files):
    """Pick files in the window that opens after clicking `button`."""
    page.call("Page.setInterceptFileChooserDialog", enabled=True)
    page.events = [e for e in page.events if e["method"] != "Page.fileChooserOpened"]
    click(page, button)
    for _ in range(100):
        page.js("1")
        opened = [e for e in page.events if e["method"] == "Page.fileChooserOpened"]
        if opened:
            page.call("DOM.enable")
            page.call("DOM.setFileInputFiles", files=[str(f) for f in files], backendNodeId=opened[0]["params"]["backendNodeId"])
            return page.call("Page.setInterceptFileChooserDialog", enabled=False)
        time.sleep(.05)
    raise AssertionError("no file window")


def fits(page, selector, what):
    """Nothing of it is past the edge of the window."""
    bad = page.js(f"""(() => {{ const out = []; for (const e of document.querySelectorAll({json.dumps(selector)})) {{ if (!e.checkVisibility({{visibilityProperty: true}})) continue;
        const r = e.getBoundingClientRect(); if (r.left < -1 || r.top < -1 || r.right > innerWidth + 1 || r.bottom > innerHeight + 1)
            out.push([e.className || e.id, Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]); }}
        return out; }})()""")
    check(what, not bad, bad)
