"""Run python tests/browser/overview.py with Chrome and websockets >= 11.

The browser gets a fresh profile and a private loopback fixture. No live
WingsDesk server, agent credentials or chat messages are needed.
"""
import json
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from websockets.sync.client import connect

STATIC = Path(__file__).resolve().parents[2] / "static"


class Fixture(SimpleHTTPRequestHandler):
    expired = threading.Event()
    browser_pending = threading.Event()
    masked = threading.Event()
    block = None
    activity = "working"
    children = None  # None: the default single Probe worker
    pending = threading.Event()
    claude = threading.Event()
    rotated = threading.Event()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Content-Security-Policy",
                         "default-src 'self' 'unsafe-inline' data:; connect-src 'self'; frame-src 'self'")
        super().end_headers()

    def do_POST(self):
        if self.path == "/api/overview/preset":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"result":"unpaired"}')
            return
        if self.path not in ("/pair-desktop", "/pair"):
            return self.send_error(404)
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        expected = {"pair": True} if self.path == "/pair-desktop" else {"code": "synthetic"}
        if payload != expected:
            return self.send_error(403)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"owner":"synthetic"}')

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/static/overview.js", "/assets/owner.js"):
            body = (STATIC / Path(path).name).read_text()
            body = body.replace("http://127.0.0.1:8312", "http://" + self.headers["Host"])
            body = body.replace("http://127.0.0.1:8300", "http://" + self.headers["Host"])
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.end_headers()
            self.wfile.write(body.encode())
            return
        if path == "/ready":
            self.send_response(204)
            self.end_headers()
            return
        if path == "/" and self.headers.get("Sec-Fetch-Dest") == "iframe":
            self.path = "/owner.html"
            return super().do_GET()
        if path in ("/owner.html", "/assets/owner.js", "/assets/owner.css"):
            self.path = path.replace("/assets/", "/")
            return super().do_GET()
        if path.startswith("/static/"):
            self.path = path[len("/static"):]
            return super().do_GET()
        if path == "/pair-mode":
            mode = "owner.html?code" not in self.headers.get("Referer", "")
            body, mime = json.dumps({"desktop":mode, "reason":Fixture.block, "seconds":5, "waiting":int(self.masked.is_set() and self.headers.get("X-Pair-Standby")=="1")}).encode(), "application/json"
        elif path == "/pending" and self.headers.get("X-Owner") == "synthetic":
            if self.expired.is_set():
                return self.send_error(403)
            records = []
            if self.masked.is_set():
                records.append(dict(id="masked", review=True, provider="codex", tool="Bash", deadline=time.time()+300,
                    detail=json.dumps({"cwd":"/fixture","tool_input":{"command":"echo [masked]"}})))
            elif self.browser_pending.is_set():
                records.append(dict(id="fixture", provider="codex", tool="Bash", deadline=time.time()+90,
                    detail=json.dumps({"cwd":"/fixture","tool_input":{"command":"date"}})))
            body, mime = json.dumps(records).encode(), "application/json"
        elif path == "/":
            # Stub the external Markdown dependency and skip the welcome tour.
            html = (STATIC / "index.html").read_text(encoding="utf8")
            stub = """<script>
                localStorage.setItem('help_seen', '1');
                window.overviewPreview = true;
                window.__SESSION_TOKEN__="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
                // Never probe the real owner panel, even on a developer machine.
                const fixtureFetch = window.fetch.bind(window);
                window.fetch = (resource, options) => {
                    const url = new URL(resource.url || resource, location.href);
                    if (url.origin !== location.origin)
                        return Promise.reject(new TypeError('Fixture only'));
                    return fixtureFetch(resource, options);
                };
                window.marked = {setOptions() {}, parse: s => s};
            </script>"""
            body = html.replace("<head>", "<head>" + stub).encode()
            if self.rotated.is_set():
                body = body.replace(b"a"*64, b"b"*64)
            mime = "text/html"
        elif path == "/api/overview":
            if self.rotated.is_set() and self.headers.get("X-Session-Token") != "b"*64:
                return self.send_error(403)
            now = int(time.time())
            agent = dict(name="codex", provider="codex", label="Codex", state=Fixture.activity, updated=now,
                         model="gpt-6", tokens=100, capacity=1000, weekly_left=60,
                         permissions=getattr(Fixture, "permissions", "read-only"), permission_turn=getattr(Fixture, "turn", "first"), preset="default",
                         choices=["default", "workspace-write", "auto-review", "read-only"],
                         children=Fixture.children if Fixture.children is not None else [dict(name="Probe", state="tool", updated=now)])
            if self.pending.is_set():
                agent.update(state="approval", approval="Synthetic fixture prompt")
            if Fixture.activity == "model_choice":
                agent.update(state="approval", model_choice=True, approval="Choose a model in the Codex terminal.")
            agents = [agent]
            if self.claude.is_set():
                agents.append(dict(name="claude",provider="claude",state="approval",account_choice=True,approval="Claude test approval"))
            body = json.dumps({"agents": agents}).encode()
            mime = "application/json"
        elif path.startswith("/api/"):
            body, mime = b"[]", "application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def exercise(ws, url):
    seq = 0

    def call(method, **params):
        nonlocal seq
        seq += 1
        ws.send(json.dumps(dict(id=seq, method=method, params=params)))
        while True:
            reply = json.loads(ws.recv(timeout=10))
            if reply.get("id") == seq:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def evaluate(expr):
        response = call("Runtime.evaluate", expression=expr, returnByValue=True)
        if "exceptionDetails" in response:
            raise AssertionError(response)
        return response["result"].get("value")

    def wait_for(expr):
        for _ in range(150):
            if evaluate(expr):
                return
            time.sleep(.05)
        raise AssertionError(expr)

    call("Network.enable")
    call("Network.setBlockedURLs", urls=["*://*:8312/*"])
    Fixture.block = "request"
    call("Page.navigate", url=f"{url}/owner.html?blocked")
    for reason, phrase in [("request", "paired window"), ("prompt", "already open"), ("cooldown", "5 s")]:
        Fixture.block = reason
        wait_for(f"document.querySelector('form button')?.disabled && document.querySelector('#result').textContent.includes('{phrase}')")
    Fixture.block = None
    wait_for("document.querySelector('#result').textContent.includes('Ready to pair') && !document.querySelector('form button').disabled")
    assert evaluate("!sessionStorage.getItem('owner')")
    print("Pairing blocks clear without automatic authentication", flush=True)
    for mode in ("desktop", "code"):
        call("Page.navigate", url=f"{url}/owner.html?{mode}")
        wait_for(f"location.search === '?{mode}' && document.querySelector('form')?.hidden === false")
        if mode == "desktop":
            assert evaluate("!document.querySelector('input')")
        else:
            evaluate("document.querySelector('input').value = 'synthetic'")
        evaluate("document.querySelector('form button').click()")
        wait_for("document.querySelector('form').hidden && document.querySelector('#result').textContent.includes('Paired')")
        assert evaluate("document.querySelector('#result').textContent.includes('No agent has asked')")
        assert evaluate("document.querySelector('#result').textContent.includes('No requests to answer here')")
        evaluate("sessionStorage.clear()")
        print("Synthetic pairing passed", mode)
    def click(selector):
        x, y = evaluate(f"(() => {{const r=document.querySelector('{selector}').getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]}})()")
        for kind in ("mousePressed", "mouseReleased"):
            call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    for width, height in [(1280, 800), (375, 812)]:
        call("Emulation.setDeviceMetricsOverride", width=width, height=height,
             deviceScaleFactor=1, mobile=width < 500)
        call("Page.navigate", url=f"{url}/?desktop=1&width={width}")
        wait_for("!!document.querySelector('#approvals-toggle.ov-unpaired')")
        # A clean start: no window and no bar asks for pairing, also after coming back to the window.
        evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        time.sleep(.2)
        assert evaluate("!document.querySelector('dialog[open], #ov-pair, #pair-welcome') && !sessionStorage.getItem('owner')")
        assert evaluate("getComputedStyle(document.querySelector('#approvals-toggle'), '::after').width === '8px'")
        Fixture.masked.set()
        wait_for("document.querySelector('#approvals-toggle.ov-pending')?.textContent === 'Approvals (1)'")
        assert evaluate("!document.querySelector('dialog[open]')")
        click('#approvals-toggle')
        wait_for("document.querySelector('#approvals-dialog').open")
        frameDoc = "document.querySelector('#ov-panel').contentDocument"
        wait_for(frameDoc + ".querySelector('#result').innerText.includes('1 waiting')")
        assert evaluate("(() => {const a = document.querySelector('#pair-about'); return a.offsetHeight > 0 && a.innerText.includes('It is optional') && a.scrollWidth <= a.clientWidth && !document.querySelector('#paired-help').offsetHeight})()")
        assert evaluate("!" + frameDoc + ".querySelector('main button')")
        # Exercise the actual frame and owner page. A scripted click alone also works off screen.
        for w, h in [(1521, 867), (1024, 600), (760, 900), (375, 740), (width, height)]:
            call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=w < 500)
            wait_for("""(() => {
                const frame = document.querySelector('#ov-panel'), doc = frame.contentDocument;
                const pair = doc.querySelector('form button');
                pair.scrollIntoView({block:'center', behavior:'instant'});
                const f = frame.getBoundingClientRect(), r = pair.getBoundingClientRect();
                const x = r.left + r.width / 2, y = r.top + r.height / 2;
                return f.left + r.left >= -1 && f.left + r.right <= innerWidth + 1 &&
                    pair.contains(doc.elementFromPoint(x, y)) &&
                    document.elementFromPoint(f.left + x, f.top + y) === frame;
            })()""")
        evaluate(frameDoc + ".querySelector('form button').click()")
        wait_for(frameDoc + ".querySelector('main').innerText.includes('Review privately')")
        wait_for("document.querySelector('#pair-about').hidden && !document.querySelector('#paired-help').hidden && !document.querySelector('#approvals-toggle.ov-unpaired')")
        assert evaluate("!" + frameDoc + ".querySelector('main').innerText.includes('Run once')")
        # Render synthetic cards without submitting decisions or changing the queue.
        assert evaluate("""(() => {
            const frame = document.querySelector('#ov-panel').contentWindow;
            const card = (tool, input) => frame.show({tool, provider:'codex', deadline:Date.now()/1000+30,
                detail:JSON.stringify({tool_input:input})});
            const send = card('mcp__wingsdesk__chat_send', {channel:'general', reply_to:42,
                message:'<img>\\nsecond', image_path:'/fixture', extra:true});
            const read = card('mcp__wingsdesk__chat_read', {limit:10});
            const masked = card('mcp__wingsdesk__chat_send', {message:'[masked]'});
            const text = send.querySelector('pre').textContent;
            return text.includes('Channel: general') && text.includes('Reply to: 42')
                && text.includes('Image: /fixture') && text.includes('<img>\\nsecond')
                && text.includes('true') && !text.includes('tool_input') && !send.querySelector('img')
                && send.querySelector('details').textContent.includes('tool_input')
                && send.textContent.includes('Send once') && !masked.textContent.includes('Send once')
                && read.textContent.includes('Read once') && read.textContent.includes('Message limit: 10');
        })()""")
        assert evaluate("""(() => {
            const frame = document.querySelector('#ov-panel').contentWindow;
            frame.privateHandoff('Codex');
            const notice = frame.document.getElementById('private-handoff');
            const ok = notice.textContent.includes('agent terminal') && !notice.textContent.includes('[masked]');
            notice.querySelector('button').click();
            return ok && !notice.isConnected;
        })()""")
        Fixture.masked.clear()
        wait_for("document.querySelector('#approvals-toggle').textContent === 'Approvals'")
        evaluate("document.querySelector('#approvals-close').click(); sessionStorage.clear()")
        print("Held request appears only after pairing", width, flush=True)
        call("Page.navigate", url=f"{url}/?desktop=1&again={width}")
        wait_for("!!document.querySelector('#approvals-toggle.ov-unpaired')")
        click('#approvals-toggle')
        wait_for("document.querySelector('#pair-about').offsetHeight > 0")
        evaluate(frameDoc + ".querySelector('form button').click()")
        wait_for("document.querySelector('#pair-about').hidden && sessionStorage.getItem('owner') === 'synthetic'")
        call("Page.navigate", url=f"{url}/?desktop=1&paired={width}")
        wait_for(f"location.search.endsWith('paired={width}') && document.querySelector('#paired-help')?.hidden === false")
        assert evaluate("!document.querySelector('#approvals-toggle.ov-unpaired')")
        Fixture.expired.set()
        wait_for("!!document.querySelector('#approvals-toggle.ov-unpaired')")
        assert evaluate("!document.querySelector('dialog[open]')")
        Fixture.expired.clear()
        evaluate("sessionStorage.clear()")
        print("Clean start, pairing, reload and expiry passed", width, flush=True)
        call("Page.navigate", url=f"{url}/?width={width}")
        for _ in range(100):
            if evaluate(f"location.search === '?width={width}' && document.readyState === 'complete'"):
                break
            time.sleep(.05)
        else:
            raise AssertionError("Fixture did not finish loading")
        # Replay the shipped script in a fresh frame without waiting a minute.
        assert evaluate("typeof window.gc === 'undefined'")
        assert evaluate("Array.from(document.scripts).some(s => s.src.includes('/static/desktop.js?v='))")
        script = json.dumps((STATIC / "desktop.js").read_text(encoding="utf8"))
        assert evaluate("""(() => {
            const results = [];
            for (const exposed of [false, true]) {
                const frame = document.createElement('iframe');
                document.body.append(frame);
                try {
                    const w = frame.contentWindow;
                    let calls = 0, timer, idle;
                    if (exposed) w.gc = () => calls++;
                    w.setInterval = (fn, ms) => { if (ms === 60000) timer = fn; };
                    w.requestIdleCallback = fn => { idle = fn; };
                    const tag = w.document.createElement("script");
                    tag.textContent = """ + script + """;
                    w.document.head.append(tag);
                    if (!w.WingsDeskAppearance) throw Error("desktop.js failed to load");
                    if (timer) timer();
                    if (calls) throw Error('GC ran before idle');
                    if (idle) idle();
                    results.push([!!timer, !!idle, calls]);
                } finally { frame.remove(); }
            }
            return results;
        })()""") == [[False, False, 0], [True, True, 1]]
        print("Browser without GC and simulated desktop idle GC passed", width)
        assert evaluate("""(() => {
            const b = document.querySelector('#overview-toggle');
            const r = b.getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth && r.width > 0 &&
                b.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
        })()"""), f"Overview button inaccessible at {width}px"
        wait_for("!!document.querySelector('#approvals-toggle.ov-unpaired')")
        evaluate("document.querySelector('#ov-panel').contentDocument.querySelector('form button').click()")
        wait_for("!document.querySelector('#paired-help').hidden")
        Fixture.expired.set()
        wait_for("!!document.querySelector('#approvals-toggle.ov-unpaired')")
        Fixture.expired.clear()
        print("Pairing and expiry passed", width)
        evaluate("window.pywebview={api:{request_permissions:async name=>{window.permTarget=name;return {status:'sent',mode:'ask'}},request_switch:async name=>{window.switchTarget=name;return true}}}")
        # Hold an earlier poll. Opening must request a new snapshot, even before the first one completes.
        evaluate("""window.normalFetch = fetch;
            window.fetch = (url, opts) => {
                if (url !== '/api/overview') return normalFetch(url, opts);
                window.fetch = normalFetch;
                return new Promise(resolve => window.releaseOld = () => resolve(new Response(JSON.stringify({
                    agents: [{name:'codex', provider:'codex', permissions:'danger-full-access', state:'idle'}]
                }))));
            };
            window.AgentsPanel.refresh(true);
            document.querySelector('#overview-toggle').click()""")
        wait_for("document.querySelector('.ov-permission-value')?.textContent === 'read-only'")
        evaluate("window.releaseOld()")
        time.sleep(.1)
        assert evaluate("document.querySelector('.ov-permission-value')?.textContent === 'read-only'")
        for _ in range(100):
            text = evaluate("document.querySelector('#agent-overview')?.innerText") or ""
            if "gpt-6" in text:
                break
            time.sleep(.05)
        wait_for("!!document.querySelector('.ov-permissions')")
        evaluate("document.querySelector('.ov-permissions').click()")
        assert not evaluate("window.permTarget")
        x,y = evaluate("(() => {const b=document.querySelector('.ov-permissions'); b.scrollIntoView({block:'center'}); const r=b.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
        for kind in ("mousePressed", "mouseReleased"):
            call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        wait_for("window.permTarget === 'codex'")
        assert evaluate("document.querySelector('.ov-permissions').textContent") == "Change permissions…"
        wait_for("document.querySelector('.ov-permission-value').textContent === 'Ask for approval · Checking on next message'")
        evaluate("window.AgentsPanel.refresh()")
        wait_for("document.querySelector('.ov-permission-value').textContent.includes('Checking on next message')")
        Fixture.turn = str(width)
        wait_for("document.querySelector('.ov-permission-value').textContent === 'read-only'")
        def choose(status, mode, expected):
            evaluate(f"window.permTarget=null; window.pywebview.api.request_permissions=async name=>{{window.permTarget=name;return {{status:'{status}',mode:'{mode}'}}}}")
            x, y = evaluate("(() => {const b=document.querySelector('.ov-permissions'); b.scrollIntoView({block:'center'}); const r=b.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
            for kind in ("mousePressed", "mouseReleased"):
                call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
            wait_for(f"window.permTarget === 'codex' && document.querySelector('.ov-permission-value').textContent === '{expected}'")
        choose("unconfirmed", "full", "Full Access · Checking on next message")
        hint = "document.querySelector('.ov-live-result:not([hidden])')?.textContent || ''"
        assert evaluate(hint) == "Check the terminal before retrying."
        evaluate("document.querySelector('#ov-picklist button').click()")
        wait_for("document.querySelector('.ov-permission-value').textContent.includes('Checking on next message')")
        assert evaluate(hint) == "Check the terminal before retrying."
        Fixture.permissions = "danger-full-access · never"
        Fixture.turn = f"full-{width}"
        evaluate("window.AgentsPanel.refresh(true)")
        wait_for("document.querySelector('.ov-permission-value').textContent === 'Full Access'")
        assert not evaluate(hint)
        choose("confirm", "full", "Full Access · Check terminal confirmation")
        choose("unconfirmed", "full", "Full Access")
        assert not evaluate(hint)
        choose("sent", "ask", "Ask for approval · Checking on next message")
        assert not evaluate(hint)
        Fixture.permissions = "read-only"
        Fixture.turn = f"read-{width}"
        evaluate("window.AgentsPanel.refresh(true)")
        wait_for("document.querySelector('.ov-permission-value').textContent === 'read-only'")
        wait_for("!!document.querySelector('.ov-switch')")
        evaluate("document.querySelector('.ov-switch').click()")
        assert not evaluate("window.switchTarget")
        x,y = evaluate("(() => {const b=document.querySelector('.ov-switch'); b.scrollIntoView({block:'center'}); const r=b.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
        for kind in ("mousePressed", "mouseReleased"):
            call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        wait_for("window.switchTarget === 'codex'")
        evaluate("document.querySelector('#overview-list summary').click()")
        text = evaluate("document.querySelector('#agent-overview').innerText")
        for expected in ("Default permissions for new sessions", "Codex", "gpt-6", "Probe", "Week used", "40%", "Context used", "10%", "read-only"):
            assert expected.lower() in text.lower(), (width, expected, text)
        bounds = evaluate("""(() => {
            const d = document.querySelector('#agent-overview');
            const r = d.getBoundingClientRect();
            return [innerWidth, r.left, r.right, r.top, r.bottom, d.scrollWidth, d.clientWidth];
        })()""")
        viewport, left, right, top, bottom, scroll, client = bounds
        assert viewport == width and 0 <= left < right <= width, bounds
        assert 0 <= top < bottom <= height and scroll <= client, bounds
        evaluate("document.querySelector('#overview-close').click()")
        assert not evaluate("document.querySelector('#agent-overview').open")
        assert evaluate("!document.querySelector('#agent-overview #ov-panel') && document.querySelector('#approvals-dialog #ov-panel').src.startsWith(location.origin)")
        assert evaluate("document.querySelector('.ov-row strong').textContent === 'Codex (gpt-6)'")
        # Worker count: unfinished workers (active + waiting) from one list, finished ones never counted.
        def kids(**counts):
            return [dict(name=f"{state} {i}", state=state, updated=int(time.time()))
                    for state, n in counts.items() for i in range(n)]
        row = "document.querySelector('.ov-row[data-agent=codex]')"
        for case, expected, tip in [
                (kids(tool=12, working=8, waiting=24, idle=5, unknown=2), "44 workers (20 active)", "20 active, 24 waiting"),
                (kids(waiting=44, idle=3), "44 workers (none active)", "0 active, 44 waiting"),
                (kids(waiting=1), "1 worker (none active)", "0 active, 1 waiting"),
                (kids(working=1), "1 worker", "1 active, 0 waiting"),
                (kids(working=30, tool=15, active=2), "47 workers", "47 active, 0 waiting"),
                (kids(idle=20), None, None),
                ([], None, None)]:
            Fixture.children = case
            evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            if expected:
                wait_for(f"{row}.querySelector('span').textContent.split(' · ').includes({json.dumps(expected)})")
                assert tip in evaluate(f"{row}.title"), (expected, evaluate(f"{row}.title"))
            else:
                wait_for(f"!/worker/.test({row}.textContent)")
                assert "Workers:" not in evaluate(f"{row}.title")
        Fixture.children = kids(tool=20, waiting=24)
        evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        wait_for(f"{row}.textContent.includes('44 workers (20 active)')")
        for narrow in (720, 360):  # narrowest desktop window (ui.py min_size) and a small phone
            call("Emulation.setDeviceMetricsOverride", width=narrow, height=height, deviceScaleFactor=1, mobile=narrow < 500)
            wait_for(f"innerWidth === {narrow}")
            fit = evaluate(f"""(() => {{
                const r = {row}, s = r.querySelector('strong').getBoundingClientRect(), t = r.querySelector('span').getBoundingClientRect();
                const b = r.getBoundingClientRect();
                return [b.left >= 0 && b.right <= innerWidth, t.left >= s.right - 0.5, t.right <= b.right + 0.5, s.left >= b.left - 0.5,
                        document.documentElement.scrollWidth <= innerWidth];
            }})()""")
            assert all(fit), (narrow, fit)
        call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 500)
        wait_for(f"innerWidth === {width}")
        Fixture.children = None
        evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        wait_for(f"{row}.textContent.includes('1 worker')")
        evaluate("document.querySelector('#overview-toggle').click()")
        wait_for("!!document.querySelector('.ov-save')")
        evaluate("(() => {const s=document.querySelector('select[name=preset]');s.value='workspace-write';s.dispatchEvent(new Event('change'))})()")
        assert "You review requests" in evaluate("document.querySelector('.ov-policy').textContent")
        evaluate("(() => {const s=document.querySelector('select[name=preset]');s.value='auto-review';s.dispatchEvent(new Event('change'))})()")
        assert "approve or deny" in evaluate("document.querySelector('.ov-policy').textContent")
        evaluate("(() => {const s=document.querySelector('select[name=preset]');s.value='read-only';s.dispatchEvent(new Event('change'))})()")
        wait_for("document.querySelector('.ov-save').textContent === 'Pair to review changes'")
        assert evaluate("document.querySelector('.ov-policy').textContent.includes('request approval for writes')")
        x, y = evaluate("(() => {const b=document.querySelector('.ov-save'); b.scrollIntoView({block:'center'}); const r=b.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
        for kind in ("mousePressed", "mouseReleased"):
            call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        wait_for("document.querySelector('.ov-save').textContent === 'Review changes'")
        assert evaluate("document.querySelector('select[name=preset]').value === 'read-only'")
        evaluate("document.querySelector('.ov-save').click()")
        wait_for("document.querySelector('.ov-settings').textContent.includes('No confirmation received')")
        assert evaluate("!document.querySelector('#paired-help').hidden")
        evaluate("document.querySelector('#approvals-dialog').close(); document.querySelector('#overview-close').click()")
        print("Live model, retained selection and deferral without re-pairing passed", width)
        title = evaluate("document.title")
        evaluate("document.documentElement.classList.add('desktop')")
        evaluate("(() => {const draft = document.querySelector('#input'); draft.value = 'still typing'; draft.focus(); draft.setSelectionRange(3, 3)})()")
        Fixture.masked.set()
        wait_for("document.querySelector('#approvals-toggle.ov-pending')?.textContent === 'Approvals (1)'")
        quiet = "document.activeElement === document.querySelector('#input') && document.activeElement.value === 'still typing' && document.activeElement.selectionStart === 3 && !document.querySelector('#approvals-dialog').open"
        assert evaluate(quiet), "Incoming approval interrupted typing"
        evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        time.sleep(.2)
        assert evaluate(quiet), "Restoring the desktop interrupted typing"
        evaluate("document.querySelector('#approvals-toggle').click()")
        wait_for("document.querySelector('#approvals-dialog').open")
        evaluate("document.documentElement.classList.remove('desktop')")
        print("Manual approval preserves draft and caret", width, flush=True)
        panel = "document.querySelector('#ov-panel').contentDocument.querySelector('main')"
        wait_for(panel + "?.innerText.includes('Some details are hidden')")
        assert evaluate("Array.from(" + panel + ".querySelectorAll('button'), b => b.textContent).join('|')") == 'Deny|Use terminal|Review privately'
        evaluate("document.querySelector('#ov-panel').contentDocument.querySelector('main button').focus()")
        assert evaluate("document.activeElement.id === 'ov-panel'")
        for kind in ("keyDown", "keyUp"):
            call("Input.dispatchKeyEvent", type=kind, key="Escape", code="Escape", windowsVirtualKeyCode=27)
        wait_for("!document.querySelector('#approvals-dialog').open")
        assert evaluate("document.querySelector('#approvals-toggle').classList.contains('ov-pending')")
        Fixture.masked.clear()
        Fixture.browser_pending.set()
        wait_for(panel + "?.textContent.includes('Run once')")
        wait_for("document.querySelector('#approvals-toggle.ov-pending')?.textContent === 'Approvals (1)'")
        assert not evaluate("document.querySelector('#agent-overview').open")
        evaluate("document.querySelector('#approvals-toggle').click()")
        wait_for("document.querySelector('#approvals-dialog').open && !document.querySelector('#agent-overview').open && document.querySelector('#ov-panel').contentDocument.querySelector('main strong')?.textContent.includes('run this command')")
        evaluate("document.querySelector('#approvals-close').click()")
        evaluate("document.querySelector('#agent-status').innerHTML = '<div class=\"status-pill available\" id=\"status-codex\"><span class=\"status-dot\"></span></div>'")
        evaluate("""(() => {
            window.pywebview = {api:{request_stop: async name => { window.stopTarget = name; return true; }}};
            showPillPopover(document.querySelector('#status-codex'),
                {name:'codex-2', label:'Second', mode:'rename', color:'#888'});
            document.querySelector('.pill-stop-agent').click();
            delete window.pywebview;
        })()""")
        assert evaluate("window.stopTarget === 'codex-2' && !document.querySelector('.pill-popover')")
        def check_activity(state, label):
            Fixture.activity = state
            evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            wait_for(f"document.querySelector('#status-codex')?.title.includes('{label}')")
            evaluate("updateStatus({codex: {available: true, busy: true}})")
            assert evaluate("""(() => {
                const p = document.querySelector('#status-codex');
                const row = document.querySelector('.ov-row[data-agent=codex]');
                return !p.querySelector('.pill-state') && getComputedStyle(p.querySelector('.status-dot')).backgroundColor ===
                    getComputedStyle(row, '::before').backgroundColor &&
                    p.classList.contains('working') === ['working','tool','active'].includes(row.dataset.state);
            })()"""), state
        check_activity('working', 'Working')
        assert evaluate("""(() => {
            const pill = document.querySelector('#status-codex');
            const msg = document.createElement('div');
            msg.className = 'message';
            msg.innerHTML = '<span class="msg-sender">codex</span><button class="bubble-role"></button>';
            document.querySelector('#messages').append(msg);
            const status = {codex:{available:true, busy:true, role:'builder'}};
            updateStatus(status);
            const button = msg.querySelector('button');
            const text = button.firstChild;
            updateStatus(status);
            const unchanged = text === button.firstChild && button.textContent === 'builder';
            updateStatus({codex:{available:true, busy:true, role:'reviewer'}});
            msg.remove();
            const root = document.documentElement;
            const desktop = root.classList.contains('desktop');
            root.classList.add('desktop');
            const iterations = getComputedStyle(pill, '::after').animationIterationCount;
            root.classList.toggle('desktop', desktop);
            return unchanged && button.textContent === 'reviewer' && iterations === '1';
        })()""")
        check_activity('idle', 'Ready')
        check_activity('tool', 'Using a tool')
        check_activity('offline', 'Offline')
        check_activity('unknown', 'No signal')
        for state, label in [('limited', 'Usage limit reached'), ('signin', 'Sign-in needed'),
                             ('question', 'Answer in terminal'), ('failed', 'Stopped with an error')]:
            Fixture.activity = state
            evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            wait_for(f"document.querySelector('.ov-row[data-agent=codex]').textContent.includes('{label}')")
            assert evaluate("document.querySelector('#status-codex').classList.contains('ov-problem')")
        evaluate("window.pywebview={api:{open_terminal:async name=>{window.answerTarget=name;return true}}}")
        Fixture.activity = 'question'
        evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        wait_for("document.querySelector('#status-codex .ov-answer')?.textContent === 'Needs your answer'")
        wait_for("!!document.querySelector('#terminal-questions button')")
        evaluate("updateUnreadNotice({codex:{available:true, unread:{seconds:90,id:4}}})")
        assert evaluate("document.querySelector('#unread-notice').textContent === ''")
        click('#terminal-questions button')
        wait_for("window.answerTarget === 'codex'")
        evaluate("window.answerTarget = null")
        # The top-bar tags are gone at every width: the agent's own window has Open terminal.
        evaluate("window.AgentsPanel.focus('codex')")
        wait_for("!!document.querySelector('#overview-list .ov-agent[data-agent=codex] button[aria-label^=Open]')")
        evaluate("document.querySelector('#overview-list .ov-agent[data-agent=codex] button[aria-label^=Open]').click()")
        evaluate("document.querySelector('#agent-overview').close()")
        wait_for("window.answerTarget === 'codex'")
        evaluate("delete window.pywebview")
        check_activity('idle', 'Ready')
        assert evaluate("!document.querySelector('#status-codex .ov-answer')")
        assert evaluate("document.querySelector('#terminal-questions').hidden")
        evaluate("updateUnreadNotice({})")
        Fixture.activity = "model_choice"
        evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        wait_for("document.querySelector('.ov-row[data-agent=codex]').textContent.includes('Choose model in terminal')")
        assert evaluate("document.querySelector('#ov-terminal-list').textContent.includes('Choose a model')")
        assert evaluate("Array.from(document.querySelectorAll('.toast')).some(t=>t.textContent.includes('model choice'))")
        check_activity('working', 'Working')
        assert not evaluate("document.querySelector('#ov-terminal-list').textContent.includes('Choose a model')")
        print("Header and activity strip agree", width, flush=True)
        Fixture.pending.set()
        wait_for("document.querySelector('#approvals-toggle').textContent === 'Approvals (2)'")
        assert evaluate("getComputedStyle(document.querySelector('#status-codex .status-dot')).backgroundColor === 'rgb(255, 204, 97)' || document.querySelector('#status-codex').classList.contains('ov-terminal')")
        assert evaluate("getComputedStyle(document.querySelector('.ov-row[data-state=approval]')).color === 'rgb(255, 204, 97)'")
        Fixture.browser_pending.clear()
        wait_for("document.querySelector('#approvals-toggle').textContent === 'Approvals (1)'")
        assert not evaluate("document.querySelector('#agent-overview').open")
        assert evaluate("document.title") == title
        evaluate("document.querySelector('#approvals-dialog').close(); document.querySelector('#overview-toggle').click()")
        wait_for("document.querySelector('#overview-list .ov-alert')?.innerText.includes('Synthetic fixture prompt')")
        assert evaluate("document.querySelector('#ov-terminal-list').innerText.includes('Synthetic fixture prompt')"), "terminal request missing from Approvals"

        assert evaluate("""(() => {
            const d = document.querySelector('#agent-overview');
            const r = d.getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
                d.scrollWidth <= d.clientWidth;
        })()"""), f"Prompt overflows at {width}px"
        assert evaluate("document.querySelector('#ov-terminal-list').textContent.includes('WingsDesk → Terminals')")
        evaluate("window.answerTarget=null;window.pywebview={api:{open_terminal:async name=>{window.answerTarget=name;return true}}};AgentsPanel.refresh(true)")
        wait_for("!!document.querySelector('#ov-terminal-list button')")
        evaluate("document.querySelector('#ov-terminal-list button').click()")
        wait_for("window.answerTarget==='codex'")
        Fixture.rotated.set()
        evaluate("window.pywebview={api:{review_account:async name=>{window.reviewTarget=name;return 'cancelled'}}}")
        Fixture.claude.set()
        wait_for("document.querySelector('#approvals-toggle').textContent === 'Approvals (2)'")
        evaluate("document.querySelector('#overview-close').click()")
        Fixture.pending.clear()
        wait_for("document.querySelector('#approvals-toggle').textContent === 'Approvals (1)'")
        assert not evaluate("document.querySelector('#agent-overview').open")
        evaluate("document.querySelector('#overview-toggle').click()")
        wait_for("document.querySelector('#overview-list .ov-alert')?.textContent.includes('Claude test approval')")
        evaluate("document.querySelector('#overview-list .ov-account-review').click()")
        wait_for("window.reviewTarget === 'claude' && document.querySelector('#overview-list').innerText.includes('Left in terminal')")
        assert evaluate("!!document.querySelector('#ov-terminal-list .ov-account-review')")
        # Both surfaces share one native review even across a forced refresh.
        evaluate("""window.reviews=0; window.pywebview.api.review_account=()=>{
            window.reviews++; return new Promise(resolve=>window.finishReview=resolve)
        }; document.querySelector('#ov-terminal-list .ov-account-review').click();
        AgentsPanel.refresh(true)""")
        wait_for("!!window.finishReview && document.querySelectorAll('.ov-account-review:disabled').length===2")
        evaluate("document.querySelector('#overview-list .ov-account-review').click()")
        assert evaluate("window.reviews") == 1
        evaluate("window.finishReview('sent')")
        wait_for("document.querySelector('#overview-list').innerText.includes('Choice sent')")
        assert evaluate("document.querySelectorAll('.ov-account-review:disabled').length") == 2
        evaluate("delete window.pywebview")
        # Only the selected agent's card is rendered: the header opens on the agent needing attention (Claude);
        # pick the agent with settings to keep its dropdown focused while readings change.
        assert evaluate("document.querySelectorAll('#overview-list .ov-agent').length") == 1
        evaluate("document.querySelector('#ov-picklist .ov-pickitem:not([data-agent=claude])').click()")
        wait_for("!!document.querySelector('#overview-list select')")
        evaluate("document.querySelector('#overview-list select').focus()")
        Fixture.claude.clear()
        Fixture.rotated.clear()
        wait_for("""!document.querySelector('#overview-toggle.ov-pending') &&
                    !document.querySelector('#overview-list .ov-alert') &&
                    document.querySelector('#overview-toggle').textContent === 'Agents'""")
        assert evaluate("!document.querySelector('#status-codex.ov-terminal')")
        assert evaluate("document.activeElement.tagName") == "SELECT"
        assert evaluate("document.title") == title
        assert evaluate("document.querySelector('#ov-panel').src.startsWith(location.origin)")
        evaluate("document.querySelector('#overview-close').click()")
        print(f"Quiet badge, manual review and clear passed at {width}x{height}")
        evaluate("sessionStorage.clear()")
        # Unsent text survives a reload, and the welcome never opens over it.
        call("Page.navigate", url=f"{url}/?desktop=1&draft={width}")
        wait_for(f"location.search.endsWith('draft={width}') && !!document.querySelector('#approvals-toggle.ov-unpaired')")
        assert evaluate("document.querySelector('#input').value === 'still typing' && !document.querySelector('dialog[open]')")
        evaluate("document.querySelector('#input').value = ''; sessionStorage.clear()")
        print(f"Overview passed at {width}x{height}, dialog width {client}px")


def main():
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise SystemExit("Install Chrome or Chromium to run this smoke test")
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server, tempfile.TemporaryDirectory() as profile:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen([chrome, "--headless", "--mute-audio", "--remote-debugging-port=0",
                                 f"--user-data-dir={profile}", "--disable-background-networking",
                                 "--no-first-run", "about:blank"], stderr=subprocess.DEVNULL)
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            # Chrome writes the file in two steps: the port and then its path. Read it only once both lines are there.
            for _ in range(300):
                if port_file.exists() and len(port_file.read_text().splitlines()) >= 2:
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Chrome exited before DevTools was ready")
                time.sleep(.1)
            port = int(port_file.read_text().splitlines()[0])
            with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                page = next(t for t in json.load(response) if t["type"] == "page")
            with connect(page["webSocketDebuggerUrl"]) as ws:
                exercise(ws, f"http://127.0.0.1:{server.server_port}")
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    main()
