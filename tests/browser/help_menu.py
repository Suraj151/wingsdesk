"""Run with the desktop Python and Chrome. Synthetic fixture only, no live server.

Help menu: opens from the header button and by keyboard; About shows version details; Check for updates shows
up to date / update available (revision -> latest, steps with copyable commands) / unknown (steps still shown);
the strip at the bottom appears for an available update, dismisses per version, and comes back for a newer one.
"""
import base64
import json
import os
from pathlib import Path
import time
import overview


def picture(call, name):
    """Kept only if WD_SHOTS names a folder."""
    if folder := os.environ.get("WD_SHOTS"):
        data = call('Page.captureScreenshot', format='png')['data']
        (Path(folder) / f"{name}.png").write_bytes(base64.b64decode(data))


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
        raise AssertionError((expr, js("window.testErrors"), js("document.querySelector('#about-dialog')?.innerText")))

    visible = "(s => { const e = document.querySelector(s); return !!e && e.getClientRects().length > 0; })"
    call("Page.enable")
    call('Page.addScriptToEvaluateOnNewDocument', source="""
        window.testErrors = []; window.addEventListener("error", e => testErrors.push(e.message));
        window.WebSocket = class {
            static OPEN = 1;
            constructor() { window.testWS = this; this.readyState = 1; window.sent = []; }
            send(d) { sent.push(JSON.parse(d)); }
        };
        window.deliver = e => testWS.onmessage({data: JSON.stringify(e)});
        const base = {current: '0.6.0', install: 'git', revision: '3132fda', branch: 'dev', python: '3.12.3',
                      repo: 'example/wingsdesk', url: 'https://example.invalid/wingsdesk',
                      steps: ['Quit WingsDesk.', 'In the install folder run `git pull --ff-only`.', 'Start WingsDesk again.']};
        window.fakeUpdate = Object.assign({}, base, {state: 'current', latest: '3132fda', available: false, checked_at: 1766050000});
        const realFetch = window.fetch.bind(window);
        const ok = body => Promise.resolve(new Response(JSON.stringify(body), {status: 200, headers: {'Content-Type': 'application/json'}}));
        window.fetchCount = 0;
        const schedule = window.setTimeout.bind(window);
        const now = Date.now;
        window.elapsed = 0;
        Date.now = () => now() + elapsed;
        window.setTimeout = (fn, delay, ...args) => {
            if (fn?.name !== 'checkWhenDue') return schedule(fn, delay, ...args);
            window.tickUpdate = fn;
            window.nextUpdate = delay;
        };
        window.fetch = (u, o) => {
            u = String(u);
            if (u.includes('/api/app-info')) return ok(base);
            if (u.includes('/api/version_check')) { fetchCount++; return window.fakeOffline ? Promise.reject(new TypeError('offline')) : ok(window.fakeUpdate); }
            return realFetch(u, o);
        };
    """)
    for width, height in ((1280, 800), (375, 740)):
        call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=width < 600)
        call('Page.navigate', url=url + '/')
        wait("!!window.testWS?.onmessage && !!window.HelpMenu && !!document.querySelector('#help-menu')")
        assert js("document.title") == "WingsDesk"
        # The 24 px logo and the page icon use the 48 px picture (sharp at 2x); the 512 px one stays for the window and shortcuts.
        assert js("document.querySelector('.header-logo').getAttribute('src').split('?')[0]") == "/static/wingsdesk-48.png"
        assert js("document.querySelector('link[rel=icon]').getAttribute('href').split('?')[0]") == "/static/wingsdesk-48.png"
        js("deliver({type:'settings',data:{title:'Custom room',subtitle:'Lab'}})")
        assert js("document.title") == "Custom room - Lab"
        js("localStorage.removeItem('wingsdesk-dismissed-update')")
        js("deliver({type:'settings',data:{username:'tester'}}); deliver({type:'history',messages:[]}); deliver({type:'history_complete'})")
        assert not js("!!document.querySelector('#update-pill')"), "old update pill should be gone"

        assert js("nextUpdate > 0 && nextUpdate <= 4000 && fetchCount === 0")
        js("elapsed += 4000; tickUpdate()")
        wait("fetchCount === 1 && nextUpdate === 3600000")
        js("elapsed += 3599000; window.dispatchEvent(new Event('focus'))")
        assert js("fetchCount === 1")

        # Menu opens from the header button, closes with Escape, arrow keys move.
        js("document.querySelector('#help-btn').click()")
        assert js(visible + "('#help-menu')")
        assert js("document.querySelector('#help-btn').getAttribute('aria-expanded')") == 'true'
        labels = js("[...document.querySelectorAll('#help-menu [role=menuitem]')].map(b => b.textContent)")
        assert labels == ['Guide', 'Keyboard shortcuts', 'Check for updates…', 'About WingsDesk'], labels
        js("document.querySelector('#help-menu').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))")
        assert js("document.activeElement.textContent") == 'Keyboard shortcuts'
        js("document.querySelector('#help-menu').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        assert not js(visible + "('#help-menu')")

        # About.
        js("document.querySelector('#help-btn').click(); [...document.querySelectorAll('#help-menu [role=menuitem]')].pop().click()")
        wait("document.querySelector('#about-dialog').open && !!document.querySelector('#about-dialog .help-dl')")
        about = js("document.querySelector('#about-dialog').innerText")
        for part in ('0.6.0', '3132fda', 'dev', 'Git clone', '3.12.3'):
            assert part in about, (part, about)
        assert js("document.querySelector('#about-dialog .help-link').href").startswith('https://')
        js("document.querySelector('#about-dialog .help-close').click()")

        # Up to date.
        js("HelpMenu.openUpdate(true)")
        wait("!!document.querySelector('#update-dialog .help-state')")
        assert js("document.querySelector('#update-dialog .help-state').classList.contains('current')")
        assert "up to date" in js("document.querySelector('#update-dialog .help-state').textContent")
        js("document.querySelector('#update-dialog').close()")
        assert js("document.querySelector('#update-notice').hidden")

        # Update available: revision -> latest, steps with copyable commands, and the notice.
        js("fakeUpdate = Object.assign({}, fakeUpdate, {state: 'update_available', available: true, latest: '9abc123', notes: 'Faster startup.'})")
        js("HelpMenu.openUpdate(true)")
        wait("!!document.querySelector('#update-dialog .help-state.available')")
        assert js("document.querySelector('#update-dialog .help-state').textContent").startswith('Update available: 3132fda → 9abc123')
        assert js("document.querySelector('#update-dialog .help-steps code').textContent") == 'git pull --ff-only'
        assert 'Faster startup.' in js("document.querySelector('#update-dialog').innerText")
        js("document.querySelector('#update-dialog').close()")
        assert not js("document.querySelector('#update-notice').hidden")
        assert '9abc123' in js("document.querySelector('#update-notice').innerText")
        assert js("""(() => { const r = document.querySelector('#update-notice').getBoundingClientRect();
            return r.right <= innerWidth && r.bottom <= innerHeight && r.left >= 0 && document.querySelector('#app-body').getBoundingClientRect().bottom <= r.top + 1; })()"""), width  # it covers nothing
        js("document.querySelector('.update-notice-how').click()")
        assert js("document.querySelector('#update-dialog').open")
        js("document.querySelector('#update-dialog').close()")

        # Update now: only in the app's own window and only for an installed app. Everywhere else the steps stay as text.
        js("window.pywebview = {api: {update_now: async () => { window.started = (window.started || 0) + 1; return window.answer; }}}")
        for install in ('git', 'zip'):
            js(f"fakeUpdate = Object.assign({{}}, fakeUpdate, {{install: '{install}'}}); HelpMenu.openUpdate(true)")
            wait("!!document.querySelector('#update-dialog .help-steps') && !document.querySelector('#update-dialog .update-now')")
        js("fakeUpdate = Object.assign({}, fakeUpdate, {install: 'app'}); window.api = pywebview; delete window.pywebview; HelpMenu.openUpdate(true)")
        wait("!!document.querySelector('#update-dialog .help-steps')")
        assert not js("!!document.querySelector('#update-dialog .update-now')"), "a browser can't update"
        js("window.pywebview = api")
        for theme in ('dark', 'light'):
            js(f"document.documentElement.dataset.theme = '{theme}'")
            for answer, said in (('', 'asks you there before'), ('running', 'already running'), ('unsaved', 'Save it'), ('failed', 'terminal command below')):
                js(f"window.answer = '{answer}'; HelpMenu.openUpdate(true)")
                wait("!!document.querySelector('#update-dialog .update-now:not(:disabled)')")
                assert not js("document.querySelector('#update-dialog details').open")
                before = js("window.started || 0")
                js("document.querySelector('.update-now').click(); document.querySelector('.update-now')?.click()")
                wait(f"document.querySelector('#update-dialog').innerText.includes({json.dumps(said)})")
                assert js("window.started") == before + 1, "two clicks start one update"
            for wide in ((360, 740), (width, height)):
                call('Emulation.setDeviceMetricsOverride', width=wide[0], height=wide[1], deviceScaleFactor=1, mobile=wide[0] < 600)
                assert js("""(() => { const d = document.querySelector('#update-dialog'), r = d.getBoundingClientRect(), b = document.querySelector('.update-now').getBoundingClientRect();
                    return d.scrollWidth <= d.clientWidth + 1 && b.left >= r.left && b.right <= r.right && b.height >= 32; })()"""), wide
                picture(call, f"update-{theme}-{wide[0]}")
        # The result of an update shows itself once, without taking the keyboard, and leaves the message box free.
        js("""document.querySelector('#update-dialog').close();
              pywebview.api.update_result = async () => ({ok: true, text: 'Updated to WingsDesk 0.7.0 (9abc123def).\\n\\nStopped: @claude.'});
              dispatchEvent(new Event('pywebviewready'))""")
        wait("!!document.querySelector('.update-result.ok')")
        assert js("""(() => { const r = document.querySelector('.update-result').getBoundingClientRect(), i = document.querySelector('#input').getBoundingClientRect(), n = document.querySelector('#update-notice').getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight + 1 && r.top >= i.bottom && (!n.width || r.top >= n.bottom - 1) && document.querySelector('#app-body').getBoundingClientRect().height > 200 && !document.querySelector('.update-result').contains(document.activeElement); })()""")
        picture(call, f"result-{width}")
        js("document.querySelector('.update-result .update-notice-close').click()")
        assert not js("!!document.querySelector('.update-result')")
        js("delete window.pywebview; delete document.documentElement.dataset.theme; fakeUpdate = Object.assign({}, fakeUpdate, {install: 'git'})")

        # Dismissed per version; a newer update notifies again.
        js("document.querySelector('.update-notice-close').click()")
        assert js("document.querySelector('#update-notice').hidden")
        js("elapsed += 3600000; tickUpdate()")
        js("new Promise(r => setTimeout(r, 50))")
        assert js("document.querySelector('#update-notice').hidden")
        js("fakeUpdate = Object.assign({}, fakeUpdate, {latest: 'def4567'})")
        js("""window.beforeWake = fetchCount;
            const input = document.querySelector('#input');
            input.focus(); input.value = 'unfinished'; input.setSelectionRange(2, 5);
            Object.defineProperty(document, 'hidden', {configurable:true, value:true});
            document.dispatchEvent(new Event('visibilitychange'));
            elapsed += 7200000;
            delete document.hidden;
            document.dispatchEvent(new Event('visibilitychange'));
            window.dispatchEvent(new Event('focus')); tickUpdate();""")
        wait("!document.querySelector('#update-notice').hidden")

        assert js("fetchCount === beforeWake + 1")
        assert js("document.activeElement === document.querySelector('#input') && document.activeElement.selectionStart === 2 && document.activeElement.selectionEnd === 5 && document.activeElement.value === 'unfinished'")

        # Offline: never claims up to date, still shows manual steps and the project link.
        js("fakeOffline = true")
        js("HelpMenu.openUpdate(true)")
        wait("!!document.querySelector('#update-dialog .help-state.unknown')")
        assert 'up to date' not in js("document.querySelector('#update-dialog').innerText").lower()
        js("fakeOffline = false")
        js("document.querySelector('#update-dialog').close()")
        js("fakeUpdate = Object.assign({}, fakeUpdate, {state: 'unknown', available: false, error: 'GitHub unreachable'})")
        js("HelpMenu.openUpdate(true)")
        wait("!!document.querySelector('#update-dialog .help-state.unknown')")
        text = js("document.querySelector('#update-dialog').innerText")
        assert 'up to date' not in text.lower(), text
        assert 'GitHub unreachable' in text and js("document.querySelectorAll('#update-dialog .help-steps li').length") == 3, text
        assert js("document.querySelector('#update-dialog .help-link').textContent") == 'Project page'
        js("document.querySelector('#update-dialog').close()")
        js("fakeUpdate = Object.assign({}, fakeUpdate, {state: 'current', available: false, latest: '3132fda', error: null})")

        # Dialog fits the viewport.
        js("HelpMenu.openAbout()")
        wait("!!document.querySelector('#about-dialog .help-dl')")
        assert js("""(() => { const r = document.querySelector('#about-dialog').getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth + .5 && r.top >= 0 && r.bottom <= innerHeight + .5; })()"""), width
        js("document.querySelector('#about-dialog').close()")
        assert js("window.testErrors") == [], js("window.testErrors")
        print(f"Help menu passed at {width}px", flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
