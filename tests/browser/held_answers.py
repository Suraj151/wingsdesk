"""Slow answers must not take the page's connections from a search (static/held.js, wingsdesk/server/respond_async.py).

A browser opens only 6 connections to WingsDesk. The worst realistic case: three workspace windows each waiting on
another member's app, a shared channel's search, a pending decision, the agent tools check, the overview and the version
check in Help, Settings and the update notice: 10 requests that wait for seconds. First as before (plain fetch): the
search waits unsent in the browser. Then with Held.fetch: the search must be sent within 200 ms and answer, and every
slow request must still get its own whole answer.
"""
import json
import subprocess
import sys
from pathlib import Path

from live_harness import LiveRoom

HERE = Path(__file__).resolve().parent
_popen = subprocess.Popen


def popen(args, *a, **k):
    if len(args) > 1 and args[1] == "run.py":
        args = [args[0], str(HERE / "held_server.py")] + list(args[2:])
    return _popen(args, *a, **k)


subprocess.Popen = popen

CASE = """(async (how) => {
    const token = window.SESSION_TOKEN;
    const get = how === 'held' ? Held.fetch : fetch;
    const headers = {'Content-Type': 'application/json', 'X-Session-Token': token};
    const slow = [];
    for (const name of ['live-1', 'live-2', 'live-3', 'access', 'shared-find', 'decision', 'agent-tools'])
        slow.push(get('/api/test-slow?' + how + '-' + name, {method: 'POST', cache: 'no-store', headers,
                       body: JSON.stringify({name, s: 4})}).then(async r => {
                           // ms from the end of the server's work to the page having the answer (one clock: same computer)
                           const got = await r.json();
                           return [r.status, got.echo, Math.round(performance.timeOrigin + performance.now() - got.done)];
                       }));
    for (const from of ['help', 'settings', 'notice'])
        slow.push(get('/api/version_check?' + how + '-' + from, {cache: 'no-store', headers})
                  .then(async r => [r.status, typeof (await r.json()).state, null]));
    await new Promise(r => setTimeout(r, 300));
    const url = '/api/find/all?' + how;
    const started = performance.now();
    let status;
    try {
        const r = await fetch(url, {method: 'POST', cache: 'no-store', headers, signal: AbortSignal.timeout(3000),
                                    body: JSON.stringify({text: 'nothing-like-this', case: false, word: false, regex: false, filters: {}})});
        status = r.status; await r.json();
    } catch (e) { status = e.name; }
    const took = Math.round(performance.now() - started);
    const entry = performance.getEntriesByName(location.origin + url).pop();
    const queued = entry ? Math.round(entry.requestStart - entry.startTime) : null;
    const answers = await Promise.all(slow);
    return JSON.stringify({status, took, queued, answers});
})"""

with LiveRoom() as room:
    room.open_page()
    room.wait("!!window.SESSION_TOKEN && !!window.Held && !!document.querySelector('#input')", "page")
    room.js("performance.setResourceTimingBufferSize(5000)")
    room.js("new Promise(r => setTimeout(r, 3000))")  # the first load's own requests are done
    before = json.loads(room.js(CASE + "('plain')"))
    print("plain fetch:", before["status"], "took", before["took"], "ms, queued", before["queued"], "ms")
    assert before["status"] == "TimeoutError" or before["queued"] > 1000, before  # the test sees the fault
    room.js("new Promise(r => setTimeout(r, 5000))")  # the plain requests are all answered
    after = json.loads(room.js(CASE + "('held')"))
    print("Held.fetch:", after["status"], "took", after["took"], "ms, queued", after["queued"], "ms")
    assert after["status"] == 200, after
    assert after["queued"] is not None and after["queued"] <= 200, after
    added = [a.pop() for a in after["answers"]]
    print("ms from the end of the server's work to the answer in the page:", added[:7])
    # Told on the page's websocket, not found by a later timed ask (those wait 50–1000 ms).
    assert max(added[:7]) < 60, added
    assert after["answers"] == [[200, n] for n in ['live-1', 'live-2', 'live-3', 'access', 'shared-find', 'decision',
                                                    'agent-tools']] + [[200, 'string']] * 3, after["answers"]
    print("resource entries:", room.js("performance.getEntriesByType('resource').length"))
    late = [e for e in json.loads(room.js("JSON.stringify(performance.getEntriesByType('resource')"
                                          ".filter(e => e.name.includes('/api/held/')).map(e => Math.round(e.duration)))"))]
    assert late and max(late) < 500, late  # every ask for an answer is short
    print(f"ok: search sent after {after['queued']} ms and answered in {after['took']} ms beside 10 slow requests;"
          f" {len(late)} asks for answers, longest {max(late)} ms")
    err = room.server_err.read_text()
    assert "Traceback" not in err, err[-2000:]
