"""The list of background workers on an agent's card in Agents. Run python tests/browser/background_workers.py [picture folder]

A private loopback fixture (tests/browser/overview.py) serves the page; no live WingsDesk, agent or chat is needed.
Checks at 1280 and 360 px: what each row says for Claude, Codex and a program without a list, the details beside the
list (under the row when narrow), 30 workers with scrolling, steady rows and kept focus, scrolling and selected text
over the polls, missing fields, odd names, a worker that ends or leaves, and a refused or slow read."""
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from websockets.sync.client import connect  # noqa: E402
import overview  # noqa: E402

LONG = "Compare every page of the recipe site on a phone, a tablet and a wide screen and note each difference " * 2
ODD = "<img src=x onerror=window.bad=1> \u201cquotes\u201d & 日本語 🍲"


def claude_workers():
    now = int(time.time())
    kids = [
        dict(id="a49fe55aaaaaaaaaa", name="general-purpose a49fe55", kind="general-purpose", title="Recipe pages: check the phone layout",
             model="claude-opus-5-6", state="tool", activity="tool:command", doing="Run the layout tests", updated=now - 3,
             started=now - 2520, tools=1335, tokens=314200),
        dict(id="a0b47e3aaaaaaaaaa", name="general-purpose a0b47e3", kind="general-purpose", title="Search box: build and test",
             model="claude-sonnet-5", state="working", activity="thinking", updated=now - 9, started=now - 2700, tools=1, tokens=900),
        dict(id="a1ae5e0aaaaaaaaaa", name="Explore a1ae5e0", kind="Explore", title="Find old photo links", model="haiku", state="waiting",
             said="The link check is running over 412 pages.", reported=False, updated=now - 14, started=now - 7500, tools=44, tokens=61000),
        dict(id="ad0341baaaaaaaaaa", name="general-purpose ad0341b", kind="general-purpose", title=LONG.strip(), state="tool",
             activity="tool:edit", model="claude-opus-5-6", updated=now - 20, started=now - 8000, tools=7, tokens=52000),
        dict(id="aed7c4baaaaaaaaaa", name="general-purpose aed7c4b", kind="general-purpose", title=ODD, state="working", activity="thinking",
             model="claude-opus-5-6", updated=now - 21, started=now - 8100, tools=7, tokens=52000),
        dict(name="agent", state="unknown", updated=now - 4000),
        dict(id="a511e27aaaaaaaaaa", name="Explore a511e27", kind="Explore", title="Weigh the flour", state="unknown", updated=now - 4000, started=now - 7600),
        dict(id="ac0ff1eaaaaaaaaaa", name="general-purpose ac0ff1e", kind="general-purpose", title="Compare two ovens",
             model="claude-opus-5-6", state="stopped", said="The first oven is done.", reported=False, updated=now - 90000,
             started=now - 93600, tools=5, tokens=9000),
        dict(id="a448477aaaaaaaaaa", name="general-purpose a448477", kind="general-purpose", title="Write the cooking time in minutes",
             model="claude-opus-5-6", state="idle", said="All 6 tests pass.", reported=True, updated=now - 600, started=now - 1500, tools=88, tokens=120000)]
    return kids + [dict(id=f"b{i:06}aaaaaaaaaa", name=f"general-purpose b{i:06}", kind="general-purpose", title=f"Check recipe {i}",
                        model="claude-opus-5-6", state="working", activity="tool:read", updated=now - 30 - i, started=now - 9000 - i,
                        tools=i, tokens=1000 * i) for i in range(23)]


def codex_workers():
    now = int(time.time())
    return [dict(id="01a29eee-9dd4-7d43-8026-dddc5205429d", name="/root/seenfiles", title="seenfiles", model="gpt-6.3", state="tool",
                 activity="tool:command", updated=now - 4, started=now - 65, tokens=203829)]


class Fixture(overview.Fixture):
    claude = staticmethod(claude_workers)
    slow = 0
    refuse = False
    asked = []

    def answer(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        now = int(time.time())
        if url.path == "/api/overview/worker":
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            Fixture.asked.append(q)
            if not self.headers.get("X-Session-Token"):
                return self.answer({}, 403)
            time.sleep(Fixture.slow)
            if Fixture.refuse:
                return self.answer({"error": "Not found"}, 404)
            if q["agent"] == "codex":
                return self.answer(dict(task="", task_hidden=True, said="Both checks pass.", reported=True))
            return self.answer(dict(task="Check each recipe page.\n" + "\n".join(f"{i}. Open page {i} <b>now</b>" for i in range(120)),
                                    task_cut=True, said="Page 14 is too wide. I am fixing it.", said_cut=False, reported=False))
        if url.path != "/api/overview":
            return super().do_GET()
        same = dict(state="working", updated=now, permissions="auto", preset="default", choices=["default", "plan"], tokens=46000, capacity=200000)
        self.answer({"agents": [
            dict(same, name="claude", provider="claude", label="Claude", model="claude-opus-5-6", children=Fixture.claude()),
            dict(same, name="codex", provider="codex", label="Codex", model="gpt-6.3", choices=["default", "auto-review"], children=codex_workers()),
            dict(same, name="gemini", provider="gemini", label="Gemini", model="", workers_unread=True),
            dict(name="qwen", label="Qwen", state="active", workers_unread=True)]})


def exercise(ws, url, pictures):
    seq = 0

    def call(method, **params):
        nonlocal seq
        seq += 1
        ws.send(json.dumps(dict(id=seq, method=method, params=params)))
        while True:
            reply = json.loads(ws.recv(timeout=15))
            if reply.get("id") == seq:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def js(expr):
        response = call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in response:
            raise AssertionError(response)
        return response["result"].get("value")

    def wait(expr):
        for _ in range(200):
            if js(expr):
                return
            time.sleep(.05)
        raise AssertionError(expr)

    def poll():
        js("window.AgentsPanel.refresh(true)")

    def picture(name):
        if pictures:
            (pictures / name).write_bytes(base64.b64decode(call("Page.captureScreenshot", format="png")["data"]))

    def press(selector):
        """A real click at the middle of the element, so anything lying over it is found."""
        x, y = js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); e.scrollIntoView({{block: 'nearest'}}); "
                  "const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        for kind in ("mousePressed", "mouseReleased"):
            call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    tree = "document.querySelector('.ov-agent .ov-workers')"
    details = "document.querySelector('.ov-worker-details')"

    def show(agent):
        js(f"window.AgentsPanel.focus({json.dumps(agent)})")
        wait(f"{tree}?.dataset.agent === {json.dumps(agent)}")
        js(f"{tree}.open = true")

    def row(key):
        return "[...document.querySelectorAll('.ov-worker')].find(r => r.dataset.worker === %s)" % json.dumps(key)

    def words(key):
        return js(f"[...{row(key)}.children].map(c => c.hidden ? '' : c.textContent)")

    def field(name):
        return js(f"[...{details}.querySelectorAll('.ov-field')].find(f => f.dataset.field === {json.dumps(name)})?.querySelector('dd').textContent")

    for width, height in ((1280, 800), (360, 740)):
        Fixture.claude, Fixture.slow, Fixture.refuse, Fixture.asked = staticmethod(claude_workers), 0, False, []
        call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 500)
        call("Page.navigate", url=f"{url}/?desktop=1&width={width}")
        wait("!!document.querySelector('#overview-toggle') && !!window.AgentsPanel && document.readyState === 'complete'")
        show("claude")
        wait("document.querySelectorAll('.ov-worker').length === 32")
        assert js(f"{tree}.querySelector('summary').textContent") == "Background agents · 27 active / 32 seen"
        assert not Fixture.asked, "no task text is read before a row is opened"

        # What the rows say.
        title, state, now, facts = words("a49fe55aaaaaaaaaa")
        assert title == "Recipe pages: check the phone layout" and state.startswith("Using a tool · ") and state.endswith("s ago"), (title, state)
        assert now == "Running a command · Run the layout tests", now
        assert facts == "Opus 5.6 · running for 42m · 1,335 tool uses · 314k tokens in context · a49fe55", facts
        assert words("a0b47e3aaaaaaaaaa")[2:] == ["Thinking…", "Sonnet 5 · running for 45m · 1 tool use · 900 tokens in context · a0b47e3"]
        assert words("a1ae5e0aaaaaaaaaa")[2:] == ["Last message: The link check is running over 412 pages.",
                                                  "Haiku · running for 2h 5m · 44 tool uses · 61k tokens in context · a1ae5e0"]
        # One that was cut off yesterday stands with the finished ones and its hours no longer grow.
        assert words("ac0ff1eaaaaaaaaaa")[1:] == ["Stopped before it finished · 25h ago", "Last message: The first oven is done.",
                                                  "Opus 5.6 · ran for 1h 0m · 5 tool uses · 9k tokens in context · ac0ff1e"], words("ac0ff1eaaaaaaaaaa")
        assert words("a448477aaaaaaaaaa")[2:] == ["Reported: All 6 tests pass.", "Opus 5.6 · ran for 15m · 88 tool uses · 120k tokens in context · a448477"]
        assert words("agent") == ["agent", "No recent signal · 1h ago", "", "model not reported"], words("agent")
        assert "ran for 1h 0m" in words("a511e27aaaaaaaaaa")[-1], words("a511e27aaaaaaaaaa")  # no signal: its hours stand still
        assert words("aed7c4baaaaaaaaaa")[0] == ODD and js("window.bad === undefined && !document.querySelector('.ov-worker img')")
        # The same words as the note in the channel, from the same function.
        assert js("Activity.label('tool:command') === 'Running a command' && Activity.label('thinking') === 'Thinking…'")
        # Unfinished first, then the newest start; the finished one is last.
        order = "[...document.querySelectorAll('.ov-worker')].map(r => r.dataset.worker)"
        first = js(order)
        assert first[0] == "a49fe55aaaaaaaaaa" and first[-2:] == ["a448477aaaaaaaaaa", "ac0ff1eaaaaaaaaaa"], first
        fits = ("[...document.querySelectorAll('.ov-worker, .ov-worker-details, .ov-worker-details .ov-field')].filter(e => { const r = e.getBoundingClientRect(); "
                "return r.left < 0 || r.right > innerWidth + 1 || e.scrollWidth > e.clientWidth + 1; }).map(e => e.className)")
        assert js(fits) == [] and js("document.documentElement.scrollWidth <= innerWidth"), js(fits)
        js(f"{tree}.scrollIntoView()")
        picture(f"workers-{width}.png")

        # A click opens the details beside the list, or under the row on a narrow window.
        press(".ov-worker")
        wait(f"!!{details}")
        wait(f"{details}.textContent.includes('Page 14 is too wide')")
        assert Fixture.asked[0] == {"agent": "claude", "worker": "a49fe55aaaaaaaaaa"}, Fixture.asked
        place = js(f"(() => {{ const d = {details}.getBoundingClientRect(), r = {row(first[0])}.getBoundingClientRect(), "
                   f"n = {row(first[1])}.getBoundingClientRect(); return [d.left >= r.right, d.top >= r.bottom, n.top >= d.bottom]; }})()")
        assert place[0] if width > 1000 else place == [False, True, True], place
        assert js(fits) == [], js(fits)
        assert js(f"(t => t.scrollWidth <= t.clientWidth)({row('a1ae5e0aaaaaaaaaa')}.firstChild)"), "a short name is cut beside the details"
        assert field("Model") == "Opus 5.6" and field("Tool uses") == "1,335" and field("Run time").startswith("Running for 42m"), field("Run time")
        assert field("Doing now") == "Running a command · Run the layout tests"
        assert field("Last report") == "No report yet. Its last message:\n\nPage 14 is too wide. I am fixing it."
        assert field("Task").startswith("Check each recipe page.\n0. Open page 0 <b>now</b>") and field("Task").endswith("The rest is not shown.")
        assert js(f"!{details}.querySelector('b') && [...{details}.querySelectorAll('.ov-field')].every(f => getComputedStyle(f).borderTopStyle === 'solid')")
        assert js(f"{row(first[0])}.getAttribute('aria-expanded')") == "true"
        js(f"{tree}.scrollIntoView()")
        picture(f"worker-details-{width}.png")

        # Over the polls: the same elements, focus, scrolling and selected text; rows do not change places.
        scroller = details if width > 1000 else f"{details}.querySelector('[data-field=Task] dd')"
        js(f"window.kept = {details}; window.keptRow = {row(first[3])}; keptRow.focus({{preventScroll: true}}); {scroller}.scrollTop = 60; "
           f"getSelection().selectAllChildren({details}.querySelector('strong')); window.body = document.querySelector('#agent-overview .tool-body'); body.scrollTop = 300; window.at = body.scrollTop")
        chosen = js("getSelection().toString()")
        for _ in range(3):
            poll()
            time.sleep(.3)
        assert js(f"kept === {details} && document.activeElement === keptRow"), "the details or the focus were drawn anew"
        assert js(f"{scroller}.scrollTop") == 60 and js("body.scrollTop === at") and js("getSelection().toString()") == chosen != ""
        assert js(order) == first
        js("getSelection().removeAllRanges()")

        # The end of 30 rows can be reached, and on a wide window the details stay in view there.
        js(f"{row(first[-1])}.scrollIntoView({{block: 'end'}})")
        assert js(f"(r => r.top >= 0 && r.bottom <= innerHeight + 1)({row(first[-1])}.getBoundingClientRect())")
        if width > 1000:
            assert js(f"(r => r.top >= 0 && r.top < innerHeight / 2 && r.bottom <= innerHeight)({details}.getBoundingClientRect())"), "details left the view"

        # Another row replaces the details; × and a second click close them; the keyboard does the same.
        js(f"{row('agent')}.click()")
        assert js("document.querySelectorAll('.ov-worker-details').length") == 1
        assert [field(f) for f in ("Model", "Started", "Tool uses", "Task")] == ["Not reported"] * 3 + ["Could not be read."]
        press(".ov-worker-close")
        wait(f"!{details}")
        assert js("document.activeElement.dataset.worker") == "agent"
        call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
        call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        wait(f"!!{details}")
        js(f"{row('agent')}.click()")
        wait(f"!{details}")

        # The open worker ends: the row says so and its report is read again. Then it leaves the list.
        js(f"{row('a0b47e3aaaaaaaaaa')}.click()")
        wait(f"{details}?.textContent.includes('Page 14')")
        asked = len(Fixture.asked)

        def ended():
            kids = claude_workers()
            kids[1].update(state="idle", said="Search works.", reported=True)
            kids[1].pop("activity")
            return kids
        Fixture.claude = staticmethod(ended)
        poll()
        wait(f"{row('a0b47e3aaaaaaaaaa')}.textContent.includes('Reported: Search works.')")
        wait(f"{details}.textContent.includes('Ready')")
        for _ in range(100):
            if len(Fixture.asked) > asked:
                break
            time.sleep(.05)
        assert len(Fixture.asked) > asked, "the report is read again"
        Fixture.claude = staticmethod(lambda: [k for k in claude_workers() if k.get("id") != "a0b47e3aaaaaaaaaa"])
        poll()
        wait("document.querySelectorAll('.ov-worker').length === 31")
        assert not js(f"!!{details}")

        # A slow and a refused read say so; opening again tries again.
        Fixture.slow, Fixture.refuse = .6, True
        js(f"{row('b000001aaaaaaaaaa')}.click()")
        assert field("Task") == "Reading…"
        wait(f"{details}.textContent.includes('Could not be read.')")
        Fixture.slow, Fixture.refuse = 0, False
        js(f"{row('b000001aaaaaaaaaa')}.click(); {row('b000001aaaaaaaaaa')}.click()")
        wait(f"{details}.textContent.includes('Page 14')")

        Fixture.claude = staticmethod(lambda: [])
        poll()
        wait(f"{tree}.textContent.includes('Claude has no background agents in this session.')")
        assert js(f"{tree}.querySelector('summary').textContent") == "Background agents · 0 active / 0 seen"

        # Codex uses the same rows; its task is encrypted. Gemini and Qwen say plainly that nothing is known.
        show("codex")
        key = codex_workers()[0]["id"]
        assert words(key)[0] == "seenfiles" and words(key)[2:] == ["Running a command", "gpt-6.3 · running for 1m · 204k tokens in context · 205429d"], words(key)
        press(".ov-worker")
        wait(f"{details}?.textContent.includes('Both checks pass.')")
        assert field("Task") == "Codex keeps the task encrypted, so it cannot be shown." and field("Tool uses") == "Not reported"
        for name, label in (("gemini", "Gemini"), ("qwen", "Qwen")):
            show(name)
            assert js(f"{tree}.querySelector('summary').textContent") == "Background agents · not reported"
            assert f"WingsDesk cannot see background agents of {label}." in js(f"{tree}.textContent")
            assert js("document.querySelectorAll('.ov-worker').length") == 0
        print(f"Background workers passed at {width}x{height}", flush=True)


def main():
    pictures = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise SystemExit("Install Chrome or Chromium to run this test")
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server, tempfile.TemporaryDirectory() as profile:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen([chrome, "--headless", "--mute-audio", "--remote-debugging-port=0",
                                 f"--user-data-dir={profile}", "--disable-background-networking",
                                 "--no-first-run", "about:blank"], stderr=subprocess.DEVNULL)
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            for _ in range(300):
                if port_file.exists() and len(port_file.read_text().splitlines()) >= 2:
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Chrome exited before DevTools was ready")
                time.sleep(.1)
            port = int(port_file.read_text().splitlines()[0])
            with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                page = next(t for t in json.load(response) if t["type"] == "page")
            with connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
                exercise(ws, f"http://127.0.0.1:{server.server_port}", pictures)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    main()
