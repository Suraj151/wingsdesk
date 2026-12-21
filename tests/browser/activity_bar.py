"""Run with the desktop Python and Chrome. Synthetic fixture only, no live server.

Feeds the agent activity bar a snapshot and deltas for 50 agents across channels and checks that:
only this channel's agents (plus anyone waiting on the user) show; waiting agents come first, then the agents
the user just mentioned; the bar stays to a few chips plus "+N more", whose list opens on demand; idle removes;
switching channel re-filters; the 375 px layout fits; and a burst of 50 x 20 deltas renders in a few frames.
"""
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
        r = call('Runtime.evaluate', expression=expr, returnByValue=True, awaitPromise=True)
        assert 'exceptionDetails' not in r, r
        return r['result'].get('value')

    def wait(expr):
        for _ in range(160):
            if js(expr):
                return
            time.sleep(.05)
        raise AssertionError((expr, js("window.testErrors")))

    frame = "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
    call("Page.enable")
    call('Page.addScriptToEvaluateOnNewDocument', source="""
        window.testErrors = []; window.addEventListener("error", e => testErrors.push(e.message));
        window.WebSocket = class {
            static OPEN = 1;
            constructor() { window.testWS = this; this.readyState = 1; window.sent = []; }
            send(d) { sent.push(JSON.parse(d)); }
        };
        window.deliver = e => testWS.onmessage({data: JSON.stringify(e)});
        // 50 synthetic agents for the quick-settings picker.
        const realFetch = window.fetch.bind(window);
        window.fetch = (u, o) => String(u).includes('/api/overview')
            ? Promise.resolve(new Response(JSON.stringify({agents: Array.from({length: 50}, (_, i) => ({
                name: 'agent' + String(i).padStart(2, '0'), label: 'Agent ' + i,
                provider: i % 3 ? 'claude' : 'codex', state: i === 37 ? 'limited' : i % 2 ? 'working' : 'idle',
                permissions: 'Workspace edits', updated: Math.floor(Date.now() / 1000), children: []}))}),
                {status: 200, headers: {'Content-Type': 'application/json'}}))
            : realFetch(u, o);
    """)
    for width, height in ((1280, 800), (375, 740)):
        call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=width < 600)
        call('Page.navigate', url=url + '/')
        wait("!!window.testWS?.onmessage && !!window.Activity && !!document.querySelector('#activity-bar')")
        js("deliver({type:'settings',data:{username:'tester'}})")
        js("deliver({type:'history',messages:[]}); deliver({type:'history_complete'})")
        assert js("document.querySelector('#activity-bar').hidden")

        now = int(time.time())
        snap = {f"agent{i:02d}": {"channel": "general" if i < 40 else "other",
                                  "activity": ["thinking", "tool:command", "tool:read", "queued"][i % 4],
                                  "since": now - i} for i in range(50)}
        snap["agent45"] = {"channel": "other", "activity": "waiting:approval", "since": now - 5}
        js(f"deliver({{type:'activity',snapshot:true,data:{json.dumps(snap)}}})")
        js(frame)
        assert not js("document.querySelector('#activity-bar').hidden")
        chips = js("[...document.querySelectorAll('#activity-bar .activity-row .activity-chip')].map(c => c.dataset.agent)")
        max_chips = 2 if width < 600 else 4
        assert len(chips) == max_chips - 1, chips
        # 40 general agents + the one waiting in another channel; the waiting one comes first.
        assert chips[0] == 'agent45', chips
        assert js("document.querySelector('.activity-more').textContent") == f"+{41 - len(chips)} more ▸"
        assert '41 agents active' in js("document.querySelector('.activity-summary').textContent")
        assert '1 need you' in js("document.querySelector('.activity-summary').textContent")
        assert not js("!!document.querySelector('.activity-list')")

        # Mentioned agents are shown first (after waiting ones).
        js("Activity.noteMentions('@agent39 please check')")
        js(frame)
        chips = js("[...document.querySelectorAll('#activity-bar .activity-row .activity-chip')].map(c => c.dataset.agent)")
        assert chips[:2] == ['agent45', 'agent39'] or (width < 600 and chips == ['agent45']), chips

        # "+N more" opens the full list on demand and closes again.
        js("document.querySelector('.activity-more').click()")
        js(frame)
        assert js("document.querySelectorAll('.activity-list .activity-chip').length") == 41
        js("document.querySelector('.activity-more').click()")
        js(frame)
        assert not js("!!document.querySelector('.activity-list')")

        # Labels are fixed text; unknown values fall back without echoing them.
        js("deliver({type:'activity',data:{agent00:{channel:'general',activity:'tool:<b>x</b>',since:%d}}})" % now)
        js(frame)
        js("document.querySelector('.activity-more').click()")
        js(frame)
        assert js("[...document.querySelectorAll('.activity-list .activity-chip')].find(c => c.dataset.agent === 'agent00').querySelector('.activity-what').textContent") == 'Using a tool'
        assert not js("!!document.querySelector('#activity-bar b')")

        # Idle removes; a burst of deltas renders without errors and within a few frames.
        js("deliver({type:'activity',data:{agent45:{channel:'other',activity:'idle',since:%d}}})" % now)
        burst = js("""(() => { const t0 = performance.now();
            for (let r = 0; r < 20; r++) { const d = {};
                for (let i = 0; i < 50; i++) d['agent' + String(i).padStart(2, '0')] =
                    {channel: i < 40 ? 'general' : 'other', activity: r %% 2 ? 'thinking' : 'tool:edit', since: %d};
                deliver({type: 'activity', data: d}); }
            return performance.now() - t0; })()""" % now)
        js(frame)
        assert burst < 250, burst
        assert not js("[...document.querySelectorAll('#activity-bar .activity-chip')].some(c => c.dataset.agent === 'agent45')")

        # Switching channel re-filters to that channel's agents.
        js("deliver({type:'channels',data:['general','other']})")
        js("window.activeChannel = 'other'; typeof _setActiveChannel === 'function' && _setActiveChannel('other'); Activity.render()")
        js(frame)
        assert js("[...document.querySelectorAll('.activity-list .activity-chip, .activity-row .activity-chip')].every(c => +c.dataset.agent.slice(5) >= 40)")

        # Fits the viewport width.
        assert js("""(() => { const b = document.querySelector('#activity-bar');
            return b.scrollWidth <= b.clientWidth + 1 && b.getBoundingClientRect().right <= innerWidth + .5; })()"""), width

        # Agents quick settings: one card, search, arrow keys, and a jump from an activity chip.
        js("document.querySelector('#overview-toggle').click()")
        wait("document.querySelectorAll('#ov-picklist .ov-pickitem').length === 50")
        assert js("document.querySelectorAll('#overview-list .ov-agent').length") == 1
        assert js("document.querySelector('#overview-list .ov-agent').dataset.agent") == 'agent37'  # needs the user
        js("(s => { s.value = 'codex agent 1'; s.dispatchEvent(new Event('input')); })(document.querySelector('#ov-search'))")
        names = js("[...document.querySelectorAll('#ov-picklist .ov-pickitem')].map(i => i.dataset.agent)")
        # Every word must match (substring): codex agents whose name contains a 1.
        assert names == [f"agent{i:02d}" for i in range(50) if i % 3 == 0 and '1' in f"{i:02d}"], names
        assert js("document.querySelector('#overview-list .ov-agent').dataset.agent") == names[0]
        js("document.querySelector('#ov-search').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))")
        assert js("document.querySelector('#overview-list .ov-agent').dataset.agent") == names[1]
        js("(s => { s.value = 'zzzz'; s.dispatchEvent(new Event('input')); })(document.querySelector('#ov-search'))")
        assert js("!!document.querySelector('#ov-picklist .ov-empty')")
        assert js("document.querySelectorAll('#overview-list .ov-agent').length") == 0
        js("document.querySelector('#overview-close').click()")
        js("deliver({type:'activity',data:{agent44:{channel:'other',activity:'tool:read',since:%d}}})" % now)
        js(frame)
        js("!document.querySelector('.activity-row .activity-chip[data-agent=agent44]') && !document.querySelector('.activity-list') && document.querySelector('.activity-more').click()")
        js(frame)
        js("document.querySelector('.activity-list .activity-chip[data-agent=agent44], .activity-row .activity-chip[data-agent=agent44]').click()")
        wait("document.querySelector('#agent-overview').open && document.querySelector('#overview-list .ov-agent')?.dataset.agent === 'agent44'")
        assert js("document.querySelector('#ov-search').value") == ''
        js("document.querySelector('#overview-close').click()")

        # Snapshot with nothing clears and hides the bar; no page errors.
        js("deliver({type:'activity',snapshot:true,data:{}})")
        js(frame)
        assert js("document.querySelector('#activity-bar').hidden")
        assert js("window.testErrors") == [], js("window.testErrors")
        print(f"Activity bar passed at {width}px (burst {burst:.0f} ms)", flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
