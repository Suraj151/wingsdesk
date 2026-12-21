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
    for live in (False,True):
        if live:
            js("window.previousPage = true")
            call("Page.reload",ignoreCache=True)
        else:
            call('Page.navigate',url=url+'/?desktop=1')
        wait("!window.previousPage && !!window.testWS?.onmessage")
        js("""
            window.message = id => ({id,channel:'general',type:'chat',sender:'test',
                timestamp:1700000000,time:'12:00',text:'word '.repeat(10 + id % 80)});
            window.partial = false;
            new MutationObserver(() => {
                const first = document.querySelector('#message-1');
                if (first && first.offsetHeight && !document.querySelector('#message-1126'))
                    window.partial = true;
            }).observe(document.querySelector('#messages'),{childList:true});
            deliver({type:'history',messages:Array.from({length:1126},(_,i)=>message(i+1))});
        """)
        if live:
            js("deliver({type:'message',data:message(1127)})")
            assert js("document.querySelector('#message-1127').offsetHeight > 0")
        js("deliver({type:'history_complete'})")
        wait("!!document.querySelector('#message-1126') && gap() <= 2")
        time.sleep(.5)
        assert not js('window.partial')
        assert js("gap() <= 2"), js("gap()")
        assert js("document.querySelector('#messages > .message:last-child').dataset.id") == ('1127' if live else '1126')
        js("document.querySelector('#messages > .message:last-child').style.paddingBottom='220px'")
        time.sleep(.3)
        assert js("gap() <= 2"), js("gap()")
        js("const t=document.querySelector('#timeline'); t.dispatchEvent(new WheelEvent('wheel',{deltaY:-100})); t.scrollTo({top:0,behavior:'instant'})")
        time.sleep(.3)
        assert js("gap()>1000")
        print('PASS', 'reload with live arrival' if live else 'first open',flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
