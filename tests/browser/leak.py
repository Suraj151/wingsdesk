"""Memory and stress suite for the page, on a throwaway server (live_harness, muted Chrome).

Measures after a forced GC (CDP HeapProfiler.collectGarbage + Performance.getMetrics):
JS heap, DOM nodes, event listeners, and detached elements (HTMLElement instances alive in the heap but not in
the document: Runtime.queryObjects count minus the live DOM count). Each scenario takes a sample after a warm-up
round and after N more rounds; growth per round must stay under a small threshold.

Scenarios:
 1. open/close cycles of every panel and dialog
 2. channel switching
 3. message burst with code blocks: rendered rows must plateau (history window). Every row stays in the document
    by design, so the document itself is compared with a fresh load of the same messages: more would be a leak
 4. loaded machine: 4x CPU throttle during a burst; long tasks and keystroke latency
 5. network chaos: offline/online flips; socket recovers, no duplicate messages, listeners stable
 6. memory-pressure notification: page survives and keeps working
Usage: ../../.tools/desktop-qt/bin/python leak.py [rounds]
"""
import json
import sys
import time

from live_harness import LiveRoom

ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 100
TOGGLES = [
    ("jobs", "toggleJobsPanel()", "toggleJobsPanel()"),
    ("rules", "toggleRulesPanel()", "toggleRulesPanel()"),
    ("pins", "togglePinsPanel()", "togglePinsPanel()"),
    ("changes", "Changes.toggle(true)", "Changes.toggle(false)"),
    ("members", "document.querySelector('#members-btn').click()", "document.querySelector('#members-dialog').close()"),
    ("agents", "document.querySelector('#overview-toggle').click()", "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); document.querySelector('#agent-overview')?.close?.()"),
    ("approvals", "document.querySelector('#approvals-toggle').click()", "document.querySelector('#approvals-dialog')?.close?.()"),
    ("settings", "toggleSettings()", "toggleSettings()"),
    ("help", "typeof toggleHelp === 'function' && toggleHelp()", "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"),
]
results = []


def sample(room):
    room.call("HeapProfiler.collectGarbage")
    room.call("HeapProfiler.collectGarbage")
    m = {x["name"]: x["value"] for x in room.call("Performance.getMetrics")["metrics"]}
    proto = room.call("Runtime.evaluate", expression="HTMLElement.prototype")["result"]["objectId"]
    objs = room.call("Runtime.queryObjects", prototypeObjectId=proto)["objects"]["objectId"]
    n_heap = room.call("Runtime.callFunctionOn", objectId=objs, functionDeclaration="function () { return this.length; }",
                       returnByValue=True)["result"]["value"]
    room.call("Runtime.releaseObject", objectId=objs)
    room.call("Runtime.releaseObject", objectId=proto)
    n_dom = room.js("document.getElementsByTagName('*').length")
    return {"heap_mb": round(m["JSHeapUsedSize"] / 1e6, 2), "nodes": int(m["Nodes"]),
            "listeners": int(m.get("JSEventListeners", 0)), "detached": max(0, n_heap - n_dom)}


_net = {"seen": 0, "pending": set(), "held": set(), "last": 0.0}


def settled(room, quiet=.3, limit=20):
    """Waits until the page has asked for nothing for `quiet` seconds and drawn two frames since. What a panel loads when
    it is first opened (the agents page: /api/overview) must be in before the first sample, or its rows, drawn once and
    kept, count as growth per round: seen once on the spare, agents +191 nodes over 20 rounds while busy."""
    end = time.time() + limit
    while True:
        room.js("1")  # brings in the CDP events that came meanwhile
        for e in room.events[_net["seen"]:]:
            m, p = e.get("method"), e.get("params", {})
            if m == "Network.requestWillBeSent" and p.get("type") not in ("EventSource", "WebSocket") and p["request"]["url"].startswith("http"):
                _net["pending"].add(p["requestId"]); _net["last"] = time.time()
            elif m in ("Network.loadingFinished", "Network.loadingFailed") and p.get("requestId") in _net["pending"]:
                _net["pending"].discard(p["requestId"]); _net["last"] = time.time()
            elif m == "Network.responseReceived":
                # A slow answer comes as 202 with an address (static/held.js), and the page asks there again a little later:
                # between the two nothing is open, but the answer is still to come.
                r = p.get("response", {})
                where = {k.lower(): v for k, v in (r.get("headers") or {}).items()}.get("location", "")
                if r.get("status") == 202:
                    # held.js never reads a 202's body, and Chrome then sends no loadingFinished for it: the headers are the end.
                    _net["pending"].discard(p.get("requestId")); _net["last"] = time.time()
                if r.get("status") == 202 and "/api/held/" in where:
                    _net["held"].add(where.rsplit("/", 1)[-1]); _net["last"] = time.time()
                elif "/api/held/" in r.get("url", "") and r.get("status") != 202:
                    _net["held"].discard(r["url"].split("?")[0].rsplit("/", 1)[-1]); _net["last"] = time.time()
        _net["seen"] = len(room.events)
        if not _net["pending"] and not _net["held"] and time.time() - _net["last"] >= quiet:
            room.js("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            return
        if time.time() > end:
            raise AssertionError(f"the page kept loading for {limit} s: {len(_net['pending'])} requests open, {len(_net['held'])} held answers to come")
        time.sleep(.05)


def check(name, a, b, rounds, limits):
    per = {k: (b[k] - a[k]) / rounds for k in a}
    bad = [f"{k} +{per[k]:.3f}/round (limit {limits[k]})" for k in limits if per[k] > limits[k]]
    results.append({"scenario": name, "before": a, "after": b, "per_round": {k: round(v, 3) for k, v in per.items()},
                    "ok": not bad})
    print(f"  {'ok  ' if not bad else 'LEAK'} {name}: {a} -> {b}" + ("  " + "; ".join(bad) if bad else ""), flush=True)


def errors(room):
    return room.js("window.__leakErrors.splice(0)")


def main():
    with LiveRoom() as room:
        room.call("Performance.enable")
        room.call("Page.addScriptToEvaluateOnNewDocument", source="""
            window.__leakErrors = [];
            localStorage.setItem('help_seen', '1');  // the first-run tour adds ~250 nodes once, 2.5 s after the first load
            addEventListener('error', e => __leakErrors.push(String(e.message)));
            addEventListener('unhandledrejection', e => __leakErrors.push(String(e.reason)));
            window.confirm = () => false; window.alert = () => {}; window.prompt = () => null;""")
        room.open_page()
        agents = [room.register("claude"), room.register("codex")]
        name, token = agents[0]
        for i in range(30):
            room.post("/api/send", {"sender": name, "text": f"seed {i}", "channel": "general"}, token)
        # Let the seed messages render before the first sample, so arrivals don't count as growth.
        room.wait("[...document.querySelectorAll('#messages .message')].filter(m => /seed \\d+/.test(m.textContent)).length >= 30", "seed rendered")
        time.sleep(.5)

        # 1. Open/close cycles per panel/dialog.
        print(f"leak suite: {ROUNDS} rounds", flush=True)
        for label, open_js, close_js in TOGGLES:
            def cycle():
                room.js(f"(() => {{ {open_js}; }})()")
                time.sleep(.01)
                room.js(f"(() => {{ {close_js}; }})()")
            for _ in range(5):
                cycle()
            settled(room)
            a = sample(room)
            for _ in range(ROUNDS):
                cycle()
            settled(room)
            b = sample(room)
            check(f"open/close {label}", a, b, ROUNDS, {"heap_mb": 0.01, "nodes": 2, "listeners": 0.5, "detached": 0.5})
            e = errors(room)
            assert not e, f"{label}: JS errors {e[:3]}"

        # 2. Channel switching (needs two channels; uses the API the page uses).
        chans = room.js("(window.channelList || window.channels || []).map ? (window.channelList || window.channels).map(c => c.name || c) : []") or []
        if len(chans) < 2:
            room.js("typeof ws !== 'undefined' && ws.send(JSON.stringify({type: 'channel_create', name: 'leak2'}))")
            time.sleep(.5)
        for _ in range(5):
            room.js("switchChannel('leak2'); switchChannel('general')")
        a = sample(room)
        for _ in range(ROUNDS):
            room.js("switchChannel('leak2'); switchChannel('general')")
        b = sample(room)
        check("channel switch", a, b, ROUNDS, {"heap_mb": 0.01, "nodes": 2, "listeners": 0.5, "detached": 0.5})

        # 3. Burst: nodes must plateau (history window), not grow with message count.
        def burst(n, tag):
            for i in range(n):
                room.post("/api/send", {"sender": name, "text": f"{tag} {i}\n```py\nprint({i})\n```", "channel": "general"}, token)
        burst(300, "warm")
        time.sleep(1)
        a = sample(room)
        burst(600, "burst")
        time.sleep(1.5)
        b = sample(room)
        check("burst 600 msgs", a, b, 600, {"heap_mb": 0.002, "detached": 0.2})
        rows = room.js("document.querySelectorAll('#messages > .message').length")
        total = room.js("document.querySelectorAll('#messages .message').length")
        room.open_page()
        room.wait("!historyLoading", "history drawn again")
        time.sleep(1)
        # The page that received them keeps every row, most of them parked. A fresh one draws the older rows when they are
        # scrolled to. So all are brought up there before the two are compared.
        room.js("(() => { while (revealOlderHistory(200)); })()")
        shown = room.js("document.querySelectorAll('#messages > .message').length")
        assert shown >= 900, f"only {shown} rows came back"
        room.js("scrollToBottom(true)")
        time.sleep(1)
        fresh = sample(room)
        extra = {k: round(b[k] / fresh[k] - 1, 3) for k in ("nodes", "listeners")}
        ok = rows <= 200 and max(extra.values()) < .02
        print(f"  {'ok  ' if ok else 'LEAK'} burst plateau: {rows} of {total} rows rendered (limit 200); "
              f"more than a fresh load of the same messages: {extra} (limit 0.02)", flush=True)
        results.append({"scenario": "burst plateau", "rendered": rows, "extra": extra, "ok": ok})
        # The next parts start from a normal page again, not from one with the whole history brought up.
        room.open_page()
        room.wait("!historyLoading", "a normal page again")

        # 4. Loaded machine: 4x CPU throttle during a burst; long tasks and keystroke latency.
        room.call("Emulation.setCPUThrottlingRate", rate=4)
        room.js("""window.__lt = 0; new PerformanceObserver(l => { for (const e of l.getEntries()) __lt = Math.max(__lt, e.duration); })
                   .observe({type: 'longtask', buffered: false});""")
        burst(150, "loaded")
        lat = []
        for i in range(20):
            t = room.js("""new Promise(res => { const i = document.querySelector('#input'); i.focus();
                           const t0 = performance.now(); i.value += 'x'; i.dispatchEvent(new Event('input', {bubbles: true}));
                           requestAnimationFrame(() => setTimeout(() => res(performance.now() - t0), 0)); })""")
            lat.append(t)
        room.call("Emulation.setCPUThrottlingRate", rate=1)
        room.js("document.querySelector('#input').value = ''")
        lat.sort()
        worst_task = room.js("__lt")
        p95 = lat[int(len(lat) * .95) - 1]
        print(f"  {'ok  ' if p95 < 100 else 'SLOW'} 4x CPU: keystroke p95 {p95:.0f} ms, longest task {worst_task:.0f} ms", flush=True)
        results.append({"scenario": "4x cpu", "keystroke_p95_ms": round(p95), "longest_task_ms": round(worst_task), "ok": p95 < 100})

        # 5. Network chaos: offline/online flips; socket recovers, no duplicates, listeners stable.
        flips = 20

        def flip(i, post):
            room.call("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=-1, uploadThroughput=-1)
            room.js("typeof ws !== 'undefined' && ws && ws.close()")
            time.sleep(.3)
            room.call("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
            if post:
                room.post("/api/send", {"sender": name, "text": f"chaos {i}", "channel": "general"}, token)
            room.wait("typeof ws !== 'undefined' && ws && ws.readyState === 1", f"reconnect {i}", tries=400)

        # Memory: reconnects alone (no new messages), so any growth is the reconnect path itself.
        flip(-1, False)
        time.sleep(1)
        a = sample(room)
        for i in range(flips):
            flip(i, False)
        time.sleep(2)
        b = sample(room)
        check("network chaos (reconnects)", a, b, flips, {"heap_mb": 0.05, "nodes": 5, "listeners": 0.5, "detached": 1})
        # Delivery: a message sent across each reconnect arrives exactly once.
        for i in range(flips):
            flip(i, True)
        time.sleep(2)
        texts = room.js("[...document.querySelectorAll('#messages .message')].map(m => m.textContent).filter(t => /chaos \\d+/.test(t)).map(t => t.match(/chaos \\d+/)[0])")
        dupes = sorted({t for t in texts if texts.count(t) > 1})
        missing = [f"chaos {i}" for i in range(flips) if f"chaos {i}" not in texts]
        ok = not dupes and not missing
        print(f"  {'ok  ' if ok else 'FAIL'} chaos delivery: {len(texts)} shown, duplicates {dupes[:5]}, missing {missing[:5]}", flush=True)
        results.append({"scenario": "chaos delivery", "duplicates": dupes, "missing": missing, "ok": ok})

        # 6. Memory pressure: page keeps working.
        room.call("Memory.simulatePressureNotification", level="critical")
        room.post("/api/send", {"sender": name, "text": "after pressure", "channel": "general"}, token)
        room.wait("[...document.querySelectorAll('#messages .message')].some(m => m.textContent.includes('after pressure'))", "after pressure")
        e = errors(room)
        results.append({"scenario": "memory pressure", "errors": e[:3], "ok": not e})
        print(f"  {'ok  ' if not e else 'FAIL'} memory pressure: {e[:3] or 'no errors'}", flush=True)

    bad = [r for r in results if not r["ok"]]
    print(json.dumps({"rounds": ROUNDS, "scenarios": len(results), "failed": [r["scenario"] for r in bad]}), flush=True)
    if bad:
        raise SystemExit(f"leak suite: {len(bad)} scenario(s) failed")
    print("Leak suite passed", flush=True)


if __name__ == "__main__":
    main()
