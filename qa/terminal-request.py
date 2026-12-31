"""Run from the checkout with Chrome and websockets. Browser peers use an echo fixture, no OS shell."""
import base64
import http.server
import json
import random
import subprocess
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from websockets.sync.client import connect


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/qa/terminal-request.html?legacy':
            html = Path('qa/terminal-request.html').read_text()
            html = html.replace('/static/terminal-pair.js', '/legacy.js').replace(
                'let destroy = mount();',
                """if (!owner) corner.append(TerminalPair.button('team',{id:'w',name:'project'},{member:'owner',name:'Sam'}));""")
            return self.fixture(html.encode(), 'text/html')
        if self.path == '/legacy.js':
            return self.fixture(subprocess.check_output(
                ['git', 'show', '83479ecc7570cfabe9bacdde1411727966c789af:static/terminal-pair.js']), 'text/javascript')
        if not (self.path == '/qa/terminal-request.html' or self.path.startswith('/static/')) or '..' in self.path:
            return self.send_error(404)
        super().do_GET()

    def fixture(self, data, mime):
        self.send_response(200)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def call(ws, name, **args):
    ws.send(json.dumps(dict(id=1, method=name, params=args)))
    while True:
        msg = json.loads(ws.recv(timeout=8))
        if 'id' in msg:
            return msg['result']


def js(ws, expr):
    return call(ws, 'Runtime.evaluate', expression=expr, returnByValue=True)['result'].get('value')


def wait(ws, expr):
    for _ in range(240):
        if js(ws, expr):
            return
        time.sleep(.05)
    raise AssertionError((expr, js(ws, '[document.body.innerText,errors,sent]')))


def memory(ws):
    call(ws, 'HeapProfiler.collectGarbage')
    return {**call(ws, 'Memory.getDOMCounters'), 'heap': call(ws, 'Runtime.getHeapUsage')['usedSize']}


def shortcut(ws):
    for event in ('rawKeyDown', 'keyUp'):
        call(ws, 'Input.dispatchKeyEvent', type=event, code='Backquote', key='`', modifiers=2)


def click(ws, selector):
    wait(ws, f'document.querySelector("{selector}") !== null')
    js(ws, f'document.querySelector("{selector}").scrollIntoView({{block:"center"}})')
    x, y = js(ws, f'(()=>{{const r=document.querySelector("{selector}").getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]}})()')
    for event in ['mousePressed','mouseReleased']:
        call(ws,'Input.dispatchMouseEvent',type=event,x=x,y=y,button='left',clickCount=1)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    chrome = subprocess.Popen(['google-chrome','--headless','--disable-gpu','--no-first-run','--remote-debugging-port=0',
                               '--user-data-dir='+profile,'about:blank'],stderr=subprocess.DEVNULL)
    try:
        port = Path(profile)/'DevToolsActivePort'
        for _ in range(100):
            if port.exists():
                break
            time.sleep(.05)
        @contextmanager
        def page(role, legacy=False):
            version = "?legacy" if legacy else ""
            url = f'http://127.0.0.1:{server.server_port}/qa/terminal-request.html{version}%23{role}'
            req = urllib.request.Request('http://127.0.0.1:'+port.read_text().splitlines()[0]+'/json/new?'+url,method='PUT')
            with connect(json.load(urllib.request.urlopen(req))['webSocketDebuggerUrl']) as ws:
                wait(ws,'typeof TerminalPair !== "undefined" && document.readyState==="complete"')
                try:
                    yield ws
                finally:
                    js(ws, 'room.close()')
        for old_host, old_guest in [(True, False), (False, True), (True, True), (False, False)]:
            with page('owner', old_host) as host, page('member', old_guest) as guest:
                click(guest, 'button')
                wait(host, '!!document.querySelector("dialog input")')
                assert js(host, '!window.shell')
                click(host, 'dialog .review-main')
                if old_host or old_guest:
                    wait(host, 'window.shell?.readyState===1')
                    js(host, """shell.onmessage({data:JSON.stringify({type:'output',data:'prompt> '})})""")
                if not old_guest:
                    wait(guest, '!!document.querySelector(".workspace-terminal-button")')
                    call(guest, 'Page.bringToFront')
                    if old_host:
                        time.sleep(.25)
                        shortcut(guest)
                    else:
                        click(guest, '.workspace-terminal-button')
                wait(host, 'sent.some(m=>m.type==="resize")')
                if not old_host and not old_guest:
                    js(host, """shell.onmessage({data:JSON.stringify({type:'output',data:'prompt> '})})""")
                wait(host, 'sent.some(m=>m.type==="ack" && m.size===8)')
                call(guest, 'Page.bringToFront')
                wait(guest, 'document.activeElement.matches("textarea")')
                call(guest, 'Input.insertText', text='echo')
                wait(host, 'sent.some(m=>m.type==="input" && m.data==="echo")')
                js(host, """shell.onmessage({data:JSON.stringify({type:'output',data:'x'.repeat(32768)})})""")
                wait(host, 'sent.filter(m=>m.type==="ack").reduce((n,m)=>n+m.size,0)===32780')
                if old_host and not old_guest:
                    click(guest, '.workspace-terminal-new')
                    wait(guest, 'errors.some(m=>m.includes("multiple terminal tabs"))')
                    assert js(guest, 'document.querySelectorAll(".workspace-terminal-tab").length===1')
                    click(guest, '.workspace-terminal-close')
                else:
                    call(host, 'Page.bringToFront')
                    click(host, 'dialog .review-plain' if old_host else '.terminal-revoke')
                wait(host, 'shell.readyState===3')
                wait(guest, '!document.querySelector("dialog,.workspace-terminal-button")')
                print('PASS legacy host/guest', old_host, old_guest, flush=True)
        with page('owner') as host, page('member') as guest:
            click(guest,'button')
            wait(host,'!!document.querySelector("dialog")')
            assert js(host,'!window.shell && TerminalPair.waits("team").length===1')
            assert js(host,'document.querySelector("dialog .review-main").textContent==="Allow session" && document.querySelector("dialog input").value==="15" && document.querySelector("dialog").textContent.includes("outside this folder")')
            wait(guest,'document.querySelector("dialog").textContent.includes("Only you can use it")')
            call(host,'Page.bringToFront')
            Path('/tmp/terminal-request.png').write_bytes(base64.b64decode(call(host,'Page.captureScreenshot')['data']))
            click(host,'dialog .review-plain')
            wait(guest,'!document.querySelector("dialog")')
            assert js(host,'!window.shell')
            click(guest,'button')
            wait(host,'!!document.querySelector("dialog input")')
            js(host,'document.querySelector("dialog input").value="0"')
            click(host,'dialog .review-main')
            assert js(host,'!window.shell && !!document.querySelector("dialog input")')
            js(host,'document.querySelector("dialog input").value="7"')
            click(host,'dialog .review-main')
            wait(host, 'document.querySelector(".terminal-revoke") && !document.querySelector("dialog")')
            wait(guest, 'document.querySelector(".workspace-terminal-button") && !document.querySelector("dialog")')
            call(guest, 'Page.bringToFront')
            assert js(guest, '!document.querySelector(".workspace-terminal-tab")')
            click(guest, '.workspace-terminal-button')
            wait(host, 'sent.some(m=>m.type==="resize")')
            wait(guest, 'document.activeElement.matches("textarea")')
            call(guest, 'Input.insertText', text='hello')
            wait(host, 'sent.some(m=>m.type==="input" && m.data==="hello") && sent.some(m=>m.type==="ack")')
            # UTF-16 surrogate pairs must survive each WebRTC chunk independently.
            call(guest, 'Input.insertText', text='x' * 8191 + '🚀end')
            wait(host, """sent.filter(m=>m.type==='input').map(m=>m.data).join('').endsWith('🚀end')""")
            assert js(host, "sent.filter(m=>m.type==='input').every(m=>m.data.isWellFormed())")
            wait(host, "sent.filter(m=>m.type==='ack').reduce((n,m)=>n+m.size,0)===8201")
            js(host, """shell.onmessage({data:JSON.stringify({type:'output',data:'y'.repeat(8191)+'🚀end'})})""")
            wait(host, "sent.filter(m=>m.type==='ack').slice(-2).map(m=>m.size).join(',')==='8191,5'")
            click(guest, '.workspace-terminal-new')
            wait(host, 'shells.length===2 && shells.every(s=>s.readyState===1)')
            wait(guest, 'document.querySelectorAll(".workspace-terminal-tab").length===2')
            click(guest, '.active .workspace-terminal-close')
            wait(host, 'shells[1].readyState===3 && shells[0].readyState===1')
            click(guest, '.workspace-terminal-close')
            wait(host, 'shells.every(s=>s.readyState===3)')
            shortcut(guest)
            wait(host, 'shells.length===3 && shell.readyState===1')
            shortcut(guest)
            wait(guest, 'document.querySelector(".workspace-terminal").hidden')
            shortcut(guest)
            wait(guest, '!document.querySelector(".workspace-terminal").hidden')
            assert js(guest, 'signals.filter(s=>s.step==="offer").length===2')
            assert js(host, 'shells.length===3 && shells.every(s=>s.url.includes(signals.find(m=>m.step==="answer").id))')
            rng = random.Random(42)
            count = 3
            for cycle in range(21):
                click(guest, '.workspace-terminal-close')
                wait(host, 'shells.every(s=>s.readyState===3)')
                wait(guest, '!main.querySelector(".workspace-terminal-screen, .xterm, .workspace-terminal-tab")')
                if cycle in (4, 20):
                    time.sleep(.25)
                    sample = memory(guest)
                    print('After', cycle, 'cycles', sample)
                    if cycle == 4:
                        baseline = sample
                    else:
                        assert sample['nodes'] < baseline['nodes'] + 300
                        assert sample['jsEventListeners'] < baseline['jsEventListeners'] + 100
                if rng.choice([True, False]):
                    shortcut(guest)
                else:
                    click(guest, '.workspace-terminal-button')
                count += 1
                wait(host, f'shells.length==={count} && shell.readyState===1')
                if rng.choice([True, False]):
                    click(guest, '.workspace-terminal-hide')
                    wait(guest, 'main.querySelector(".workspace-terminal").hidden')
                    shortcut(guest)
                    wait(guest, '!main.querySelector(".workspace-terminal").hidden')
            assert js(guest, 'signals.filter(s=>s.step==="offer").length===2')
            click(host, '.terminal-revoke')
            wait(host, 'shells.every(s=>s.readyState===3)')
            wait(guest, 'corner.textContent.includes("Ask for terminal access")')
            shortcut(guest)
            assert js(guest, '!document.querySelector(".workspace-terminal-tab")')
            click(guest, '.workspace-corner button')
            wait(host, '!!document.querySelector("dialog input")')
            js(host, 'document.querySelector("dialog input").value="1"')
            click(host, 'dialog .review-main')
            wait(guest, '!!document.querySelector(".workspace-terminal-button")')
            assert js(guest, '!document.querySelector(".workspace-terminal-tab")')
            click(guest, '.workspace-terminal-button')
            wait(host, f'shells.length==={count+1} && shell.readyState===1')
            wait(guest, 'document.activeElement.matches("textarea")')
            js(host, 'Date.now=()=>new Date().getTime()+61000')
            call(guest, 'Input.insertText', text='expired')
            wait(host, 'shell.readyState===3')
            wait(guest, 'corner.textContent.includes("Ask for terminal access")')
            assert js(host, '!sent.some(m=>m.data==="expired")')
            print('PASS: decline, approve, resize, input, output, acknowledge, tabs, shortcut, reopen, revoke, expire')
    finally:
        chrome.terminate()
        chrome.wait(timeout=8)
        server.shutdown()
