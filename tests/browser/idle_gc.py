"""Run with the desktop Python and Chrome. The desktop page's periodic GC waits for idle time.

A full collection blocks the page (traced 0.9-4 s with a long chat on a loaded machine), so it
runs only when the window is hidden or has had no input for 30 s, and at most 5 minutes apart
otherwise. Clock, timers and gc() are faked; nothing here waits real minutes."""
import json
import time
import overview


def exercise(ws, url):
    seq = 0
    def call(method, **params):
        nonlocal seq
        seq += 1
        ws.send(json.dumps(dict(id=seq, method=method, params=params)))
        while True:
            r = json.loads(ws.recv(timeout=15))
            if r.get('id') == seq:
                return r['result']

    def js(expr):
        r = call('Runtime.evaluate', expression=expr, returnByValue=True)
        assert 'exceptionDetails' not in r, r
        return r['result'].get('value')

    call('Page.enable')
    call('Page.addScriptToEvaluateOnNewDocument', source="""
        window.__now = 1e12; Date.now = () => window.__now;
        window.__gcs = 0; window.gc = () => { window.__gcs++; };
        window.requestIdleCallback = fn => fn();
        window.__ticks = [];
        const si = window.setInterval;
        window.setInterval = function (fn, ms, ...a) { if (ms === 60000) window.__ticks.push(fn); return si.call(this, fn, ms, ...a); };
        window.__hidden = false;
        Object.defineProperty(document, 'hidden', { get: () => window.__hidden, configurable: true });
        window.tick = (secs) => { window.__now += secs * 1000; for (const f of window.__ticks) f(); return window.__gcs; };
    """)
    call('Page.navigate', url=url + '/?desktop=1')
    for _ in range(100):
        if js("document.readyState === 'complete' && window.__ticks.length > 0"):
            break
        time.sleep(.05)
    assert js("window.__ticks.length") == 1, js("window.__ticks.length")
    # No input yet: collect on the first tick, as before.
    assert js("tick(60)") == 1
    # Typing every minute: no collection while the user is active ...
    key = "window.dispatchEvent(new KeyboardEvent('keydown', {key: 'a'}))"
    for i in range(4):
        js("window.__now += 60000"); js(key)
        assert js("tick(0)") == 1, i
    # ... until 5 minutes have passed since the last one.
    js("window.__now += 60000"); js(key)
    assert js("tick(0)") == 1, 'collected in the middle of a word'
    js("window.__now += 1600"); time.sleep(1.8)
    assert js("window.__gcs") == 2
    print('PASS active typing defers GC, at most 5 minutes apart', flush=True)
    # 30 s without input: collect again.
    js(key)
    assert js("tick(29)") == 2
    assert js("tick(2)") == 3
    # Hidden window (tray): collect even right after input.
    js(key)
    js("window.__hidden = true")
    assert js("tick(1)") == 4
    js("window.__hidden = false")
    js("window.dispatchEvent(new PointerEvent('pointerdown'))")
    assert js("tick(10)") == 4
    print('PASS idle or hidden window collects', flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
