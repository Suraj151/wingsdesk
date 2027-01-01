"""A list whose next reading fails. The app is busy, or can't be reached: the last list stays, a quiet line says so, and it is
read again by itself. A clear no (no access any more, gone): the list goes at once. The same for every list that is read again.

Run: python failed_reads.py
"""
import json
import time

from live_harness import LiveRoom
from system_rooms import LIST, begin, card, ok, panel, workspace

# fail: {part of a path: status, or 0 for no connection}. Skills and reviews are made up here, everything else is real.
FETCH = """(() => { const real = fetch; window.__fail = {}; window.fetch = async (u, o) => {
    const path = String(u), get = (o?.method || 'GET') === 'GET', hit = get && Object.keys(__fail).find(p => path.startsWith(p));
    if (hit) { if (!__fail[hit]) throw new TypeError('Failed to fetch'); return new Response('{"detail": "no"}', {status: __fail[hit]}); }
    const say = x => new Response(JSON.stringify(x), {headers: {'Content-Type': 'application/json'}});
    if (get && path.startsWith('/api/skills?')) return say({skills: [{id: 1, uid: 'u1', name: 'tidy-up', description: 'd', body: 'b', status: 'active', channels: ['general']}]});
    if (get && path.startsWith('/api/reviews?')) return say({reviews: [{id: 'r1', title: 'The cart review', agent: 'claude', created: Date.now() / 1000, channel: activeChannel}]});
    return real(u, o); }; })()"""
STALE = "[...document.querySelectorAll('.list-stale')].filter(e => e.checkVisibility()).map(e => e.dataset.of).join()"

with LiveRoom() as maya, LiveRoom() as ben:
    begin(maya, {"ben": ben})
    workspace(maya, "shop")
    maya.js("closePages(); switchChannel('general')")
    maya.wait("activeChannel === 'general'", "the private channel")
    for page in (maya, ben):
        page.js(FETCH)

    def each(page, name, path, there, again, line, clear=(403, 404)):
        """`there`: the list is on the page. `again`: reads it. `line`: where the quiet line stands, or words that are on the page."""
        said = f"({STALE}).includes({json.dumps(line)})" if "-" in line else f"document.body.innerText.includes({json.dumps(line)})"
        page.js(again)
        page.wait(there, f"{name}: the list", 400)
        for status in (429, 503, 0):
            page.js(f"__fail = {{{json.dumps(path)}: {status}}}; {again}")
            page.wait(said, f"{name}, {status or 'no connection'}: the quiet line", 300)
            for _ in range(5):
                time.sleep(.2)
                ok(f"{name}, {status or 'no connection'}: the list stays", page.js(there))
            page.js("__fail = {}")
            page.wait(f"!({said}) && ({there})", f"{name}: read again by itself, the line goes", 1300)
        for status in clear:
            page.js(f"__fail = {{{json.dumps(path)}: {status}}}; {again}")
            page.wait(f"!({there})", f"{name}, {status}: a clear no empties it", 300)
            ok(f"{name}, {status}: no line about a failed reading", not page.js(said))
            page.js(f"__fail = {{}}; {again}")
            page.wait(there, f"{name}: back with the access", 400)

    panel(ben)
    each(ben, "workspace cards", "/api/workspace-use?", f"!!({card('shop')})?.innerText.includes('maya/shop')", "Workspaces.refresh(); 0", "workspace-list")
    ben.js("closePages()")
    each(maya, "skills", "/api/skills?", "document.querySelector('#side-skill').innerText.includes('tidy-up')", "Skills.load(); 0", "side-skill")
    panel(maya)
    each(maya, "workspaces of other channels", "/api/workspaces/elsewhere", f"!!{LIST}.innerText.includes('shop')", "Workspaces.refresh(); 0", "workspace-list")
    each(maya, "past reviews", "/api/reviews?", "document.querySelector('#review-list').checkVisibility() && document.querySelector('#review-list').innerText.includes('The cart review')", "Reviews.refresh(); 0", "review-list")
    maya.js("closePages(); pageButton('agents-page')")
    each(maya, "agents", "/api/overview", "!!document.querySelector('.ov-agent[data-agent]')", "0", "Could not refresh. Trying again…", clear=(410,))

    # The private window for approvals is a page of its own: its requests, and the words written in one.
    maya.js("""(async () => { const code = await (await fetch('/static/owner.js')).text();
        document.body.innerHTML = '<form hidden><label>x<input name="code"></label><button>Pair</button></form><div id="result" role="status"></div><main></main>';
        sessionStorage.setItem('owner', 'k'); window.__fail = {}; window.pending = [{id: 'r1', provider: 'claude', tool: 'Bash', deadline: Date.now() / 1000 + 900, detail: '{"cwd": "/work", "tool_name": "Bash", "tool_input": {"command": "make test"}}'}];
        window.fetch = async path => { const f = path === '/pending' ? __fail[path] : undefined; if (f === 0) throw new TypeError('Failed to fetch');
            return new Response(JSON.stringify(path === '/pending' ? pending : {desktop: true}), {status: f || 200, headers: {'Content-Type': 'application/json'}}); };
        new Function(code + '; init();')(); })()""")
    maya.wait("document.querySelectorAll('main section').length === 1", "an approval request", 200)
    maya.js("window.first = document.querySelector('main section'); first.querySelector('textarea').value = 'not now'")
    for status in (429, 503, 0):
        maya.js(f"__fail = {{'/pending': {status}}}")
        maya.wait("document.querySelector('#result').innerText.includes('Could not refresh. Trying again…')", f"approvals, {status}: the quiet line", 200)
        ok(f"approvals, {status or 'no connection'}: the request and the words in it stay", maya.js("first.isConnected && first.querySelector('textarea').value === 'not now'"))
        maya.js("__fail = {}")
        maya.wait("document.querySelector('#result').innerText.includes('awaiting your decision')", "read again by itself", 200)
        ok("approvals: still the same card", maya.js("first.isConnected && document.querySelectorAll('main section').length === 1"))
    maya.js("__fail = {'/pending': 403}")
    maya.wait("!document.querySelector('main section')", "approvals, 403: a clear no empties it", 200)
    ok("approvals, 403: it asks to pair again", maya.js("!document.querySelector('form').hidden"))
    print("Failed reads: passed")
