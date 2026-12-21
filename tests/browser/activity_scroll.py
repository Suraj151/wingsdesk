"""Check pinned and scrolled chat when activity changes the viewport."""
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
    """)
    for width, height in ((1280, 800), (375, 740)):
        call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=width < 600)
        call('Page.navigate', url=url + '/?desktop=1')
        wait("!!window.testWS?.onmessage && !!window.Activity")
        js("""
            window.msg = id => ({id,channel:'general',type:'chat',sender:'tester',
                timestamp:1700000000,time:'12:00',text:'@claude @codex Please check the message below.'});
            window.t = document.querySelector('#timeline');
            window.gap = () => t.scrollHeight - t.scrollTop - t.clientHeight;
            window.bar = on => deliver({type:'activity',snapshot:true,data:on ?
                {claude:{channel:'general',activity:'thinking',since:Date.now()/1000},
                 codex:{channel:'general',activity:'thinking',since:Date.now()/1000}} : {}});
            deliver({type:'settings',data:{username:'tester'}});
            deliver({type:'history',messages:Array.from({length:60},(_,i)=>msg(i+1))});
            deliver({type:'history_complete'});
        """)
        wait("!!document.querySelector('#message-60') && gap() <= 2 && t.scrollTop > 0")
        time.sleep(.4)
        for i, delay in enumerate((0, 450)):
            js(f"deliver({{type:'message',data:msg({61+i})}}); setTimeout(()=>bar(true),{delay})")
            wait("!document.querySelector('#activity-bar').hidden")
            time.sleep(.45)
            diff = js("gap()")
            print(width, delay, "gap", diff, flush=True)
            assert diff <= 2, diff
            js("bar(false)")
            js(frame)
        js("t.scrollTo({top:t.scrollTop-550,behavior:'instant'})")
        js(frame)
        time.sleep(.5)
        top = js("t.scrollTop")
        js("bar(true); deliver({type:'message',data:msg(63)})")
        time.sleep(.45)
        assert abs(js("t.scrollTop")-top) <= 2
        assert not js("testErrors"), js("testErrors")
        js("window.testWS = null")


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
