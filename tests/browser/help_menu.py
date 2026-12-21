"""Run with the desktop Python and Chrome. Synthetic fixture only, no live server.

Help menu: opens from the header button and by keyboard; About shows version details; Check for updates shows
up to date / update available (revision -> latest, steps with copyable commands) / unknown (steps still shown);
the bottom-right notice appears for an available update, dismisses per version, and comes back for a newer one.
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
        assert js("document.querySelector('.header-logo').getAttribute('src')") == "/static/wingsdesk.png"
        assert js("document.querySelector('link[rel=icon]').getAttribute('href')") == "/static/wingsdesk.ico"
        js("deliver({type:'settings',data:{title:'Custom room',subtitle:'Lab'}})")
        assert js("document.title") == "Custom room - Lab"
        js("localStorage.removeItem('wingsdesk-dismissed-update')")
        js("deliver({type:'settings',data:{username:'tester'}}); deliver({type:'history',messages:[]}); deliver({type:'history_complete'})")
        assert not js("!!document.querySelector('#update-pill')"), "old update pill should be gone"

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
            return r.right <= innerWidth && r.bottom <= innerHeight && r.right > innerWidth - 40 && r.left >= 0; })()"""), width
        js("document.querySelector('.update-notice-how').click()")
        assert js("document.querySelector('#update-dialog').open")
        js("document.querySelector('#update-dialog').close()")

        # Dismissed per version; a newer update notifies again.
        js("document.querySelector('.update-notice-close').click()")
        assert js("document.querySelector('#update-notice').hidden")
        js("HelpMenu.backgroundCheck()")
        js("new Promise(r => setTimeout(r, 50))")
        assert js("document.querySelector('#update-notice').hidden")
        js("fakeUpdate = Object.assign({}, fakeUpdate, {latest: 'def4567'})")
        js("HelpMenu.backgroundCheck()")
        wait("!document.querySelector('#update-notice').hidden")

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
