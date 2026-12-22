"""Run with the desktop Python and Chrome. Synthetic fixture only, no live server.

Opens the Settings dialog, switches categories, searches, expands a "?" note,
checks custom room values survive, and checks the 375 px layout.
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
        r = call('Runtime.evaluate', expression=expr, returnByValue=True)
        assert 'exceptionDetails' not in r, r
        return r['result'].get('value')

    def wait(expr):
        for _ in range(160):
            if js(expr):
                return
            time.sleep(.05)
        raise AssertionError((expr, js("window.testErrors")))

    def key(k, code, vk, mods=0, text=None):
        extra = dict(text=text) if text else {}
        call('Input.dispatchKeyEvent', type='keyDown' if text else 'rawKeyDown', key=k, code=code,
             windowsVirtualKeyCode=vk, modifiers=mods, **extra)
        call('Input.dispatchKeyEvent', type='keyUp', key=k, code=code, windowsVirtualKeyCode=vk, modifiers=mods)

    def find(q):
        js("(s => { s.value = %s; s.dispatchEvent(new Event('input')); })(document.querySelector('#settings-search'))" % json.dumps(q))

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
    """)
    for width, height in ((1280, 800), (375, 740)):
        call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=2, mobile=width < 600)
        call('Page.navigate', url=url + '/')
        wait("!!window.testWS?.onmessage && !!window.SettingsDialog && !!document.querySelector('#settings-dialog')")
        js("deliver({type:'settings',data:{username:'tester',font:'serif',history_limit:300,rules_refresh_interval:15,max_agent_hops:7}})")
        js("deliver({type:'agents',providers:{gemini:{label:'Gemini',installed:false}},data:{claude:{label:'Claude',color:'#da7756'},codex:{label:'Codex',color:'#10a37f'}}})")
        js("deliver({type:'history',messages:[]}); deliver({type:'history_complete'})")
        assert js("document.querySelector('#settings-bar').hidden")

        # Gear opens the dialog on General, with the moved controls.
        js("document.querySelector('#settings-toggle').click()")
        wait("document.querySelector('#settings-dialog').open")
        assert js("document.activeElement.id") == 'settings-search'
        assert js(visible + "('#setting-username')")
        assert js("document.querySelector('#setting-username').value") == 'tester'
        assert not js(visible + "('#appearance-theme')")

        # Every moved control keeps its original value and belongs to just one panel.
        for category, controls in (("agents", ["setting-hops", "setting-default-recipients"]),
                                   ("rules", ["setting-rules-refresh"])):
            tab = "sd-tab-" + category
            assert js(f"document.getElementById('{tab}') !== null"), tab
            js(f"document.getElementById('{tab}').click(); document.getElementById('{tab}').focus()")
            for control in controls:
                assert js(f"document.querySelectorAll('#{control}').length") == 1, control
                assert js(f"document.querySelector('#sd-panel-{category} #{control}') !== null"), control
            assert js(visible + f"('#{controls[0]}')")
            key('Home', 'Home', 36)
            assert js("document.activeElement.id") == 'sd-tab-general'
            assert not js(visible + f"('#{controls[0]}')")
        find('remind agents')
        assert js(visible + "('#setting-rules-refresh')")
        assert not js(visible + "('#setting-hops')")
        assert js("document.querySelector('#setting-rules-refresh').value") == '15'
        find('')

        # Switch categories by click and by arrow keys.
        js("document.querySelector('#sd-tab-appearance').click()")
        assert js(visible + "('#appearance-theme')") and not js(visible + "('#setting-username')")
        js("document.querySelector('#sd-tab-appearance').focus()")
        key('ArrowDown', 'ArrowDown', 40)
        assert js("document.activeElement.id") == 'sd-tab-sounds'
        assert js(visible + "('#sound-default')")
        assert js(visible + "('#sound-gemini')")
        assert js("document.querySelector('#sd-panel-agents').textContent.includes('Gemini · not installed')")
        assert js("!agentConfig.gemini")
        if width == 1280:
            js("const g=document.querySelector('#sound-gemini'); g.value='none'; g.dispatchEvent(new Event('change'))")
        assert js("document.querySelector('#sound-gemini').value") == 'none'
        js("deliver({type:'agents',data:{gemini:{label:'Gemini'}}})")
        wait("document.querySelectorAll('#sound-gemini').length === 1")
        assert js("document.querySelector('#sound-gemini').value") == 'none'
        assert js("document.querySelector('#sd-tab-sounds').getAttribute('aria-selected')") == 'true'

        # Search filters across categories.
        find('in a row')
        assert js(visible + "('#setting-hops')")
        assert not js(visible + "('#sound-default')")
        find('sound')
        assert js(visible + "('#sound-default')") and not js(visible + "('#setting-hops')")
        find('zzzz')
        assert js(visible + "('.sd-empty')")
        find('')

        # "?" expands an accessible paragraph, by keyboard.
        js("document.querySelector('#sd-tab-general').click()")
        js("document.querySelector('#sd-panel-general .sd-help-btn').focus()")
        assert js("document.querySelector('#sd-panel-general .sd-help').hidden")
        key('Enter', 'Enter', 13, text='\r')
        assert js("document.querySelector('#sd-panel-general .sd-help-btn').getAttribute('aria-expanded')") == 'true'
        assert not js("document.querySelector('#sd-panel-general .sd-help').hidden")

        # Changing Name must not reset custom room values.
        js("""(n => { n.focus(); n.value = 'renamed'; n.dispatchEvent(new Event('input')); n.blur(); })(
              document.querySelector('#setting-username'))""")
        sent = js("sent.filter(m => m.type === 'update_settings').pop().data")
        assert sent['username'] == 'renamed', sent
        assert sent['history_limit'] == 300 and sent['rules_refresh_interval'] == 15 and sent['font'] == 'serif', sent
        assert sent['max_agent_hops'] == 7, sent

        # Fits the viewport; categories stack on top when narrow.
        assert js("""(() => { const d = document.querySelector('#settings-dialog'), r = d.getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth + 0.5 && r.top >= 0 && r.bottom <= innerHeight + 0.5 &&
                   d.scrollWidth <= d.clientWidth; })()"""), width
        stacked = js("""document.querySelector('.sd-nav').getBoundingClientRect().bottom <=
                        document.querySelector('.sd-main').getBoundingClientRect().top + 1""")
        assert stacked == (width < 620), (width, stacked)

        # Escape closes, Ctrl+, reopens.
        js("document.querySelector('#settings-search').focus()")
        key('Escape', 'Escape', 27)
        wait("!document.querySelector('#settings-dialog').open")
        key(',', 'Comma', 188, 2)
        wait("document.querySelector('#settings-dialog').open")
        js("SettingsDialog.close()")
        # Rule activation must work without dragging, including on a narrow screen.
        status = lambda name, kind='rule', action='edit': js("bookStatus = '%s'; deliver({type:'%s'%s,data:%s})" % (
            name, kind, "" if kind == 'rules' else ",action:'%s'" % action,
            ("[%s]" if kind == 'rules' else "%s") % ("{id:42,text:'Review changes',status:'%s'}" % name)))
        requested = lambda **want: wait("JSON.stringify(ruleRequests.at(-1)) === " + json.dumps(json.dumps(want, separators=(',', ':'))))
        first = lambda text: wait("document.querySelector('.rule-controls button')?.textContent === '%s'" % text)
        js("window.bookStatus = 'draft'")
        js("""window.ruleRequests = [];
            const pageFetch = window.fetch;
            window.fetch = async (url, opts) => {
                if (url === '/api/rules/book') return Response.json({rules:[{id:42,text:'Review changes',status:bookStatus,all:true,channels:[],teams:[]}],team_rules:[],offline:[]});
                if (!String(url).startsWith('/api/rules') || opts?.method !== 'POST') return pageFetch(url, opts);
                ruleRequests.push(url === '/api/rules' ? JSON.parse(opts.body) : {path: url, ...JSON.parse(opts.body)});
                return Response.json({});
            }""")
        status('draft', 'rules')
        js("document.querySelector('#settings-toggle').click()")
        wait("document.querySelector('#settings-dialog').open")
        js("document.querySelector('#sd-tab-rules').click()")
        assert js(visible + "('#sd-panel-rules .sd-btn')")
        js("document.querySelector('#sd-panel-rules .sd-btn').click()")
        wait("!document.querySelector('#settings-dialog').open")
        wait("!document.querySelector('#rules-panel').classList.contains('hidden')")
        wait("document.querySelector('.rule-controls button')?.getClientRects().length > 0")
        assert js("document.querySelector('.rules-remind-btn').disabled")
        first('Activate')
        js("document.querySelector('.rule-controls button').click()")
        requested(action='activate', id=42)
        assert not js("!!document.querySelector('.rule-edit-area')")
        js("document.querySelector('.rule-controls button:nth-child(2)').click()")
        requested(path='/api/rules/book/42/remove', forever=False)
        status('active', action='activate')
        first('Move to drafts')
        assert not js("document.querySelector('.rules-remind-btn').disabled")
        assert js("document.querySelector('#rules-counter').textContent") == '1 active'
        js("document.querySelector('.rule-controls button').click()")
        requested(action='draft', id=42)
        js("document.querySelector('.rule-controls button:nth-child(2)').click()")
        requested(path='/api/rules/book/42/remove', forever=False)
        status('archived', action='deactivate')
        first('Reactivate')
        js("document.querySelector('.rules-group-header.archived').click()")
        wait("document.querySelector('.rule-controls button').getBoundingClientRect().height > 0")
        js("document.querySelector('.rule-controls button').click()")
        requested(action='activate', id=42)
        js("document.querySelector('.rule-controls button:nth-child(2)').click()")
        requested(action='draft', id=42)
        status('draft')
        first('Activate')
        assert js("Array.from(document.querySelectorAll('.rule-controls')).every(r=>r.scrollWidth<=r.clientWidth)")
        # Job status buttons should persist all six moves without opening the thread.
        js("document.querySelector('#rules-toggle').click()")
        js("""window.jobRequests = [];
            const originalFetch = window.fetch;
            window.fetch = async (url, opts) => {
                if (url !== '/api/jobs/77' || opts?.method !== 'PATCH') return originalFetch(url, opts);
                const {status} = JSON.parse(opts.body);
                jobRequests.push(status);
                return window.failMove ? new Response('', {status:409})
                    : Response.json({id:77,status,updated_at:jobRequests.length,sort_order:1});
            };
            deliver({type:'jobs',data:[{id:77,status:'open',title:'Test job',messages:[]}]});
            document.querySelector('#jobs-toggle').click()""")
        for status in ('done', 'archived', 'open', 'archived', 'done', 'open'):
            button = f".job-controls button[data-status={status}]"
            wait(visible + "('" + button + "')")
            assert js("document.querySelector('.job-controls').scrollWidth <= document.querySelector('.job-controls').clientWidth")
            js(f"document.querySelector('{button}').click()")
            wait(f"!!document.querySelector('.job-status-dot.{status}')")
            assert js("jobRequests.at(-1)") == status
            assert js("document.querySelector('#jobs-conversation-view').classList.contains('hidden')")
        js("window.failMove=true; document.querySelector('.job-controls button[data-status]').click()")
        wait("!!document.querySelector('.toast--error')")
        assert js("!!document.querySelector('.job-status-dot.open')")
        assert not js("window.testErrors.length"), js("window.testErrors")
        print(f"Settings dialog passed at {width}x{height}", flush=True)

    # Desktop mode adds the Desktop app category.
    call('Emulation.setDeviceMetricsOverride', width=1280, height=800, deviceScaleFactor=1, mobile=False)
    call('Page.navigate', url=url + '/?desktop=1')
    wait("!!window.SettingsDialog && !!document.querySelector('#settings-dialog')")
    js("SettingsDialog.open('desktop')")
    assert js(visible + "('#sd-panel-desktop')")
    assert js("!document.querySelector('#sd-tab-desktop').hidden")
    print("Settings dialog desktop category passed", flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
