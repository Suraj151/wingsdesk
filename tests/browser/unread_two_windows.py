"""Two windows read the same channel: what one has read stays read, also when the other one saves an older mark later."""
import json
import time

from live_harness import LiveRoom
from page_tools import *

ROW = "document.querySelector('.channel-sidebar-row[data-channel=\"%s\"]')"
SEEN_BY_THE_PERSON = "localStorage.setItem('help_seen', '1')"


def count(page, channel):
    return page.js(f"Number({ROW % channel}?.querySelector('.channel-sidebar-row-unread')?.textContent || 0)")


def is_count(page, channel, wanted, what):
    soon(page, f"!!{ROW % channel} && Number({ROW % channel}.querySelector('.channel-sidebar-row-unread')?.textContent || 0) === {wanted}", what, 15)


def opened(page):
    time.sleep(.4)  # what was read is written down a moment later
    page.open_page()
    settled(page)
    page.wait("Shared.canHost() && Shared.canJoin()", "team channels")
    time.sleep(1)


def reopened(page, between=None):
    time.sleep(.4)
    page.restart_server(between, same_address=True)
    opened(page)


def send(page, text, channel):
    page.js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: username, channel: '{channel}'}}))")


def go(page, channel):
    page.js(f"switchChannel('{channel}')")


def invite(name):
    return api(maya, f"/api/sharing/{name}/invites", {"uses": 1, "agents": []})["invite"]


def joins(ben, code):
    ben.js("document.querySelector('#channel-sidebar-add').click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    ben.wait("!!document.querySelector('#join-dialog input')", "Join")
    click(ben, "#join-dialog input"); write(ben, code)
    ben.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "whose channel", 400)
    click(ben, "#join-dialog .shared-card ~ label input"); write(ben, "ben", True)
    click(ben, "#join-dialog .primary")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    return ben.js("activeChannel")


with LiveRoom() as p:
    opened(p)
    _,tok=p.register()
    p.js("ws.send(JSON.stringify({type:'channel_create', name:'plans'}))")
    p.wait("channelList.includes('plans')","created")
    go(p,'general')
    time.sleep(1.3)
    second = p.js("""new Promise(done => { const f = document.createElement('iframe'); f.id = 'second'; f.style.cssText = 'position:fixed;inset:0;width:1200px;height:700px;opacity:0;pointer-events:none';
        f.onload = () => done(true); f.src = location.href; document.body.append(f); })""")
    other = "document.querySelector('#second').contentWindow"
    p.wait(f"{other}.eval(\"typeof historyLoading !== 'undefined' && !historyLoading\")", "the second window", 400)
    p.js("window.f=document.querySelector('#second').contentWindow;1")
    time.sleep(1.2)
    for i in range(2):
        m=p.post('/api/send',dict(text=str(i),channel='plans'),tok)
        p.wait(f"channelUnread.plans===1","count")
        if i==0: go(p,'plans');go(p,'general')
        else: break
    print('newest', m['id'])
    p.wait("f.channelUnread.plans===2","both delivered")
    p.js("f.switchChannel('plans');f.switchChannel('general');document.getElementById('second').remove();1")
    p.wait("channelUnread.plans===0","other window cleared unread")
    time.sleep(1.4)
    print('saved',p.js("JSON.parse(localStorage.getItem('wingsdesk.read')).at.plans"))
    opened(p)
    print('unread after reload',count(p,'plans'))
    assert count(p,'plans')==0
