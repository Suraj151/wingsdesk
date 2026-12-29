"""Run from the checkout with Chrome and websockets. Browser peers use an echo fixture, no OS shell."""
import base64
import http.server
import json
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from websockets.sync.client import connect


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if not (self.path == '/qa/terminal-request.html' or self.path.startswith('/static/')) or '..' in self.path:
            return self.send_error(404)
        super().do_GET()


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


def click(ws, selector):
    wait(ws, f'document.querySelector("{selector}") !== null')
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
        def page(role):
            url = f'http://127.0.0.1:{server.server_port}/qa/terminal-request.html%23{role}'
            req = urllib.request.Request('http://127.0.0.1:'+port.read_text().splitlines()[0]+'/json/new?'+url,method='PUT')
            ws = connect(json.load(urllib.request.urlopen(req))['webSocketDebuggerUrl'])
            wait(ws,'typeof TerminalPair !== "undefined" && document.readyState==="complete"')
            return ws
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
            wait(host,'sent.some(m=>m.type==="resize")')
            for peer in (host, guest):
                wait(peer,'document.querySelector("dialog").textContent.includes("7 minutes")')
            call(guest,'Input.insertText',text='hello')
            wait(host,'sent.some(m=>m.type==="input") && sent.some(m=>m.type==="ack")')
            click(host,'dialog .review-plain')
            wait(guest,'!document.querySelector("dialog")')
            assert js(host,'shell.readyState===3')
            print('PASS: decline, approve, resize, input, output, acknowledge, revoke')
    finally:
        chrome.terminate()
        chrome.wait(timeout=8)
        server.shutdown()
