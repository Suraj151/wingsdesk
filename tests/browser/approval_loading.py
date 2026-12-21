"""Run with the desktop Python and Chrome. Only synthetic messages are used."""
import json
import time
import overview


def exercise(ws, url):
    seq = 0
    def call(method, **params):
        nonlocal seq
        seq += 1
        ws.send(json.dumps(dict(id=seq,method=method,params=params)))
        while True:
            r = json.loads(ws.recv(timeout=15))
            if r.get('id') == seq:
                return r['result']

    def js(expr):
        r = call('Runtime.evaluate',expression=expr,returnByValue=True)
        assert 'exceptionDetails' not in r, r
        return r['result'].get('value')

    def wait(expr):
        for _ in range(160):
            if js(expr):
                return
            time.sleep(.05)
        raise AssertionError((expr, js("[location.pathname,document.readyState,typeof gap,typeof connectWebSocket,window.testErrors]")))

    call("Page.enable")
    call('Page.addScriptToEvaluateOnNewDocument', source="""
        window.testErrors = []; window.addEventListener("error",e=>testErrors.push(e.message));
        window.WebSocket = class {
            static OPEN = 1;
            constructor() { window.testWS = this; }
            send() {}
        };
        window.deliver = e => testWS.onmessage({data:JSON.stringify(e)});
        window.gap = () => {
            const t = document.querySelector('#timeline');
            return t.scrollHeight - t.clientHeight - t.scrollTop;
        };
    """)

    call('Page.navigate', url=url+'/?desktop=1')
    wait("!!window.testWS?.onmessage && !!document.querySelector('#approvals-toggle.ov-unpaired')")
    js("""deliver({type:'history',messages:Array.from({length:1300},(_,i)=>({
            id:i+1,channel:'general',type:'chat',sender:'test',timestamp:1700000000,time:'12:00',
            text:'word '.repeat(20+i%80)}))});
        deliver({type:'history_complete'})""")
    wait("!!document.querySelector('#message-1300') && gap() <= 2")
    js("""window.panel = document.querySelector('#ov-panel').contentWindow;
        panel.document.querySelector('form button').click()""")
    wait("panel.document.querySelector('#result').textContent.includes('Paired')")
    js("""const oldFetch = panel.fetch.bind(panel);
        panel.fetch = async (...args) => {
            if (args[0] === '/pending') await new Promise(r=>setTimeout(r,1400));
            return oldFetch(...args);
        };
        window.beginActivity('Short task')();
        window.doneTest = window.beginActivity('Loading fixture…');
    """)
    wait("document.querySelector('[role=status].toast')?.textContent === 'Loading fixture…'")
    js("doneTest()")
    assert not js("!!document.querySelector('[role=status].toast')")
    overview.Fixture.masked.set()
    assert js("""(() => {
        window.openTime = performance.now();
        document.querySelector('#approvals-toggle').click();
        requestAnimationFrame(()=>requestAnimationFrame(()=>window.paintMs=performance.now()-openTime));
        return document.querySelector('#approvals-dialog').open &&
            document.querySelector('#approval-progress').offsetHeight>0;
    })()""")
    wait("document.querySelector('#approval-progress').innerText.includes('Still checking')")
    wait("document.querySelector('#approval-progress').hidden && !!panel.document.querySelector('main button')")
    print('PASS 1300 rows, delayed owner response, two-frame time (ms)',js('paintMs'),flush=True)
    js("document.querySelector('#approvals-close').click()")
    wait("!document.querySelector('#approvals-dialog').open")
    js("document.querySelector('#approvals-toggle').click();document.querySelector('#approvals-close').click()")
    wait("document.querySelector('#approval-progress').hidden && !document.querySelector('#approvals-toggle').hasAttribute('aria-busy')")
    print('PASS close cancels feedback',flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
