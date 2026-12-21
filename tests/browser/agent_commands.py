"""Private commands stay local on desktop and mobile."""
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


        wait('!!window.AgentCommands && !!window.AgentsPanel')
        js('window.calls=[]; window.pywebview={api:{request_compact:n=>calls.push(n)}}; window.sent=[]')
        def send(text):
            js("document.getElementById('input').value=" + json.dumps(text) + ";sendMessage()")
        send('/status @agent01')
        wait("document.querySelector('.local-card')?.innerText.includes('Agent 1')")
        send('/usage @all')
        wait("document.querySelectorAll('[data-kind=usage] tr').length===51")
        assert js("""(() => {
            const update = a => document.dispatchEvent(new CustomEvent('agents-overview', {detail: a}));
            const body = document.querySelector('[data-kind=usage] .local-card-body');
            const rows = [{name:'agent01', context_left:50}];
            update(rows);
            const table = body.querySelector('table');
            update([{...rows[0], tool:'ignored'}]);
            if (!table || table !== body.querySelector('table')) return false;
            update([{name:'agent01', context_left:20}]);
            if (body.querySelector('td').textContent !== '80%') return false;
            update([]);
            return !body.querySelector('table') && body.textContent.includes('Waiting');
        })()""")
        for command in ['/compact @all', '/compact @a @b', '/compact @a extra', '/status']:
            send(command)
            assert js("document.getElementById('input').value") == command
        assert js("calls.length") == 0
        send('/compact @agent01')
        assert js('calls') == ['agent01']
        assert js("sent.filter(m=>m.text).length") == 0
        assert js('testErrors') == [], js('testErrors')
        print('Commands passed', width)



if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
