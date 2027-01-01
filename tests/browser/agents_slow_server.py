"""Agents opened while the server is slow: what only shows is in use at once, what acts on an agent waits for a fresh reading.

The last reading paints the page. Until the next one is there, a click on a worker, a colour, the profile or the name
counts, and the page scrolls. Permissions, terminal, approval, model and next-launch settings are locked: an older reading
may be about a session that has ended.
Run: ../../.tools/desktop-qt/bin/python agents_slow_server.py
"""
import json
import time

from live_harness import LiveRoom
from page_tools import check, finish, ready, soon

READING = """window.reading = n => { const now = Date.now() / 1000, base = {state: 'question', updated: now, registered_at: n, approval: 'Run the tests ' + n + '?',
        choices: ['default', 'auto-review'], models: ['opus'], context_left: 60, profile: {kind: 'codex', model: 'm', first_seen: 1, channels: ['general'], errors_per_100: {mean: 0, n: 3}}};
    const kids = [1, 2, 3].map(i => ({id: 'w' + i, name: 'worker ' + i, title: 'Check page ' + i, state: 'thinking', started: now - 60 * i, updated: now}));
    return {agents: ['codex', 'claude'].map(name => ({...base, name, label: name, provider: name, children: kids}))}; };
  window.held = null; window.slow = false; window.asked = []; window.turn = 1;
  window.pywebview = {api: new Proxy({}, {get: (t, k) => k === 'then' ? undefined : k === 'status' ? async () => ({}) : async (...a) => { asked.push(k); return 'cancelled'; }})};
  const real = window.fetch; window.fetch = async (u, o) => {
    const path = String(u), json = d => new Response(JSON.stringify(d), {headers: {'Content-Type': 'application/json'}});
    if (path.startsWith('/api/overview/worker')) return json({task: 'Look at the page', said: 'All fine.', reported: true});
    if (path !== '/api/overview') return real(u, o);
    if (slow) await new Promise((ok, no) => { held = ok; o?.signal?.addEventListener('abort', () => no(o.signal.reason)); });
    return json(reading(turn)); }; 0"""
CARD = "document.querySelector('#overview-list .ov-agent')"
ACTS = ".ov-actions button, .ov-settings select, .ov-settings button, .ov-alert button"

with LiveRoom(1280, 900) as room:
    js = room.js

    def press(selector, times=1):
        """A real press at the middle of the first one in sight; what is hit there, by whom, is the browser's answer."""
        x, y = js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); e.scrollIntoView({{block: 'center'}}); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
        for kind in ("mousePressed", "mouseReleased"):
            room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=times)

    def free(selector):
        return js(f"[...document.querySelectorAll('#overview-list')].flatMap(l => [...l.querySelectorAll({json.dumps(selector)})]).filter(e => !e.closest('[inert]')).map(e => e.className || e.textContent)")

    ready(room)
    js(READING)
    js("AgentsPanel.focus('codex')")
    soon(room, f"{CARD}?.querySelectorAll('.ov-worker').length === 3", "a first reading")
    soon(room, "!document.querySelector('#overview-list [inert]')", "all of it in use")
    acts = js(f"[...document.querySelectorAll('#overview-list')].flatMap(l => [...l.querySelectorAll({json.dumps(ACTS)})]).length")
    check("the card has controls that act on the agent", acts >= 4, acts)

    for width in (1280, 375):
        room.resize(width, 800)
        js("document.querySelector('#agent-overview').close(); slow = false; turn++; asked.length = 0")
        time.sleep(.2)
        js("slow = true; held = null; AgentsPanel.focus('codex')")
        soon(room, "!!held", f"{width}: the server takes its time")
        check(f"{width}: whatever acts on the agent is locked", free(ACTS) == [], free(ACTS))
        for selector in (".ov-actions button", ".ov-alert button"):
            if js(f"!!document.querySelector('#overview-list {selector}')"):
                press(f"#overview-list {selector}")
        js(f"document.querySelectorAll('#overview-list').forEach(l => l.querySelectorAll({json.dumps(ACTS)}).forEach(e => e.focus()))")
        check(f"{width}: a press or the keyboard does not reach it", js("asked.length") == 0 and not js(f"document.activeElement.matches({json.dumps(ACTS)})"), js("asked"))
        js("document.querySelector('.ov-workers').open = true")
        press("#overview-list .ov-worker")
        soon(room, "document.querySelector('.ov-worker-details')?.textContent.includes('All fine.')", f"{width}: a worker's details open at once")
        press("#overview-list .color-swatch:nth-of-type(3)")
        soon(room, "document.querySelector('#overview-list .color-swatch:nth-of-type(3)').matches('[aria-pressed=true], [aria-checked=true], .active, .selected')", f"{width}: a colour is chosen at once")
        press("#overview-list .ov-profile summary")
        check(f"{width}: the profile opens at once", js("document.querySelector('#overview-list .ov-profile').open"))
        press("#overview-list .ov-look-name")
        check(f"{width}: the name can be typed at once", js("document.activeElement.matches('.ov-look-name')"))
        room.call("Input.insertText", text="x")
        typed = js("document.querySelector('.ov-look-name').value")
        js("slow = false; held()")
        time.sleep(.3)
        check(f"{width}: the answer takes nothing that is being typed, and the old controls stay locked", js("document.querySelector('.ov-look-name').value") == typed and free(ACTS) == [], free(ACTS))
        js("document.activeElement.blur(); AgentsPanel.refresh(true)")
        soon(room, "!document.querySelector('#overview-list [inert]')", f"{width}: then everything is in use")
        check(f"{width}: with the controls of the new reading", f"Run the tests {js('turn')}?" in js(f"{CARD}.textContent"), js(f"{CARD}.textContent")[:300])
        check(f"{width}: the worker and the profile are still open", js("!!document.querySelector('.ov-worker-details') && document.querySelector('#overview-list .ov-profile').open"))
        js("document.querySelector('.ov-worker-close').click(); document.querySelector('#overview-list .ov-profile').open = false")
        press("#overview-list .ov-permissions")
        soon(room, "asked.includes('request_permissions')", f"{width}: and a press reaches the agent")
    # The server does not answer at all: nothing of the old reading can be used.
    js("document.querySelector('#agent-overview').close(); slow = true; held = null; AgentsPanel.focus('codex')")
    soon(room, "!!held", "no answer")
    soon(room, "document.querySelector('#agent-overview').innerText.includes('Could not refresh. Trying again…')", "after the time limit it says that the reading failed", 200)
    check("the old card stays, and nothing in it acts on the agent", js("!!document.querySelector('#overview-list .ov-agent')") and free(ACTS) == [], free(ACTS))
    check("no page errors", js("window.__errors || []") == [], js("window.__errors"))
finish("agents_slow_server")
