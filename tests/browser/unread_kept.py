"""Unread counts are still right after a reload, a restart, an absence, in two windows, and when messages or names change."""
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


with LiveRoom() as maya, LiveRoom() as ben:
    for page in (maya, ben):
        page.open_page()
        settled(page)
        page.wait("Shared.canHost() && Shared.canJoin()", "team channels")
    maya.js("ws.send(JSON.stringify({type: 'update_settings', data: {username: 'maya'}}))")
    maya.wait("username === 'maya'", "name")
    name, token = maya.register()
    for channel in ("plans", "launch"):
        maya.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{channel}'}}))")
        maya.wait(f"channelList.includes('{channel}')", channel)
    answer = lambda text, channel="plans": maya.post("/api/send", dict(text=text, channel=channel), token)
    id_of = lambda text: maya.js(f"[...undrawnMessages.values()].flat().find(m => m.text === '{text}')?.id ?? Number(messageRows().find(e => e.dataset.rawText === '{text}')?.dataset.id)")

    # --- The first start with this version: what is there already counts as read ---
    for n in range(5):
        answer(f"old {n}")
    is_count(maya, "plans", 5, "five messages came while another channel was open")
    maya.js("addEventListener('pagehide', () => localStorage.removeItem('wingsdesk.read'))")
    opened(maya)
    check("the update makes nothing unread", count(maya, "plans") == 0, count(maya, "plans"))

    # --- A private channel ---
    answer("one"); answer("two"); answer("three")
    is_count(maya, "plans", 3, "three new ones")
    opened(maya)
    is_count(maya, "plans", 3, "still three after a reload")
    maya.js(f"ws.send(JSON.stringify({{type: 'delete', ids: [{id_of('two')}]}}))")
    is_count(maya, "plans", 2, "a deleted message is no news")
    opened(maya)
    is_count(maya, "plans", 2, "also after a reload")
    maya.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'plans', new_name: 'ideas'}))")
    is_count(maya, "ideas", 2, "a renamed channel keeps its count")
    reopened(maya)
    is_count(maya, "ideas", 2, "also after a restart")

    # --- A deleted channel takes its count and its mark along, and a new one of the same name begins at nothing ---
    maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'short'}))")
    maya.wait("channelList.includes('short')", "short")
    answer("a first one", "short"); answer("a second one", "short")
    is_count(maya, "short", 2, "two in a channel that is deleted next")
    maya.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'short'}))")
    maya.wait("!channelList.includes('short')", "deleted")
    soon(maya, "!('short' in JSON.parse(localStorage.getItem('wingsdesk.read')).at)", "nothing of it is kept")
    maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'short'}))")
    maya.wait("channelList.includes('short')", "short again")
    answer("a new one", "short")
    is_count(maya, "short", 1, "a new channel of that name counts from the start")
    opened(maya)
    is_count(maya, "short", 1, "also after a reload")
    maya.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'short'}))")
    maya.wait("!channelList.includes('short')", "deleted again")
    time.sleep(1.2)

    # --- Messages don't write to the disk one by one ---
    maya.js("window.__writes = 0; const set = Storage.prototype.setItem; Storage.prototype.setItem = function (key, value) { if (key === 'wingsdesk.read') __writes++; return set.call(this, key, value); }; 0")
    for n in range(12):
        answer(f"quick {n}", "ideas")
    is_count(maya, "ideas", 14, "twelve more in a channel that isn't open")
    time.sleep(1.2)
    check("they write nothing", maya.js("__writes") == 0, maya.js("__writes"))
    go(maya, "ideas"); go(maya, "general"); time.sleep(1.2)
    maya.js("__writes = 0")
    began = time.time()
    for n in range(12):
        answer(f"seen {n}", "general")
    maya.wait("messageRows().some(e => e.dataset.rawText === 'seen 11')", "twelve in the open channel")
    time.sleep(1.2)
    check("twelve in the open one write once a second at most", 1 <= maya.js("__writes") <= time.time() - began + 1, maya.js("__writes"))
    answer("again one", "ideas"); answer("again two", "ideas")
    is_count(maya, "ideas", 2, "the count goes on from there")

    # --- An import brings old messages with new numbers, and a cleared channel has nothing to read ---
    maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'notes'}))")
    maya.wait("channelList.includes('notes')", "notes")
    answer("a note", "notes")
    is_count(maya, "notes", 1, "one in notes")
    maya.js("ws.send(JSON.stringify({type: 'message', text: '/clear', sender: username, channel: 'notes'}))")
    is_count(maya, "notes", 0, "cleared, nothing is left to read")
    maya.js("handleServerEvent({type: 'reload'})")
    time.sleep(1)
    opened(maya)
    check("after an import everything counts as read", count(maya, "ideas") == 0, count(maya, "ideas"))
    answer("new after the import", "ideas"); answer("and another", "ideas")
    is_count(maya, "ideas", 2, "and what comes then counts")

    # --- Two windows of one person ---
    second = maya.js("""new Promise(done => { const f = document.createElement('iframe'); f.id = 'second'; f.style.cssText = 'position:fixed;inset:0;width:1200px;height:700px;opacity:0;pointer-events:none';
        f.onload = () => done(true); f.src = location.href; document.body.append(f); })""")
    other = "document.querySelector('#second').contentWindow"
    maya.wait(f"{other}.eval(\"typeof historyLoading !== 'undefined' && !historyLoading\")", "the second window", 400)
    in_other = lambda channel: f"Number({other}.document.querySelector('.channel-sidebar-row[data-channel=\"{channel}\"] .channel-sidebar-row-unread')?.textContent || 0)"
    soon(maya, f"{in_other('ideas')} === 2", "the second window counts the same")
    maya.js(f"{other}.switchChannel('ideas')")
    is_count(maya, "ideas", 0, "read in the second window, it is read in the first")
    maya.js(f"{other}.switchChannel('general')")
    answer("four", "ideas")
    is_count(maya, "ideas", 1, "a new one counts in the first")
    soon(maya, f"{in_other('ideas')} === 1", "and in the second")
    go(maya, "ideas")
    soon(maya, f"{in_other('ideas')} === 0", "read in the first, it is read in the second")
    maya.js("document.querySelector('#second').remove()")
    opened(maya)
    check("what was read stays read", count(maya, "ideas") == 0 and maya.js("activeChannel") == "ideas")

    # --- A page over the chat: what came under it was not seen ---
    go(maya, "general"); go(maya, "ideas")
    maya.js("localStorage.setItem('wingsdesk-page-beside', '0')")
    opened(maya)
    click(maya, "#settings-toggle")
    answer("five", "ideas")
    is_count(maya, "ideas", 1, "a message under an open page counts")
    maya.js("switchChannel('general')")
    is_count(maya, "ideas", 1, "leaving the channel without a look at it keeps the count")
    opened(maya)
    is_count(maya, "ideas", 1, "also after a reload")
    go(maya, "ideas"); go(maya, "general")
    opened(maya)
    check("opened once, it is read for good", count(maya, "ideas") == 0, count(maya, "ideas"))

    # --- A team channel ---
    go(maya, "launch")
    code = invite("launch")
    send(maya, "welcome", "launch")
    key_ = joins(ben, code)
    ben.wait("messageRows().some(e => e.dataset.rawText === 'welcome')", "the first message", 400)
    go(ben, "general")
    check("nothing is unread after joining", count(ben, key_) == 0)
    send(maya, "while ben looks elsewhere", "launch")
    is_count(ben, key_, 1, "a message counts for the member")
    opened(ben)
    is_count(ben, key_, 1, "still after a reload")
    reopened(ben, lambda: (send(maya, "while ben was away", "launch"), send(maya, "and one more", "launch"), time.sleep(1)))
    is_count(ben, key_, 3, "what came during an absence counts too")
    gone = maya.js("Number(messageRows().find(e => e.dataset.rawText === 'and one more').dataset.id)")
    maya.js(f"ws.send(JSON.stringify({{type: 'delete', ids: [{gone}]}}))")
    is_count(ben, key_, 2, "a deleted one doesn't")
    go(ben, key_)
    ben.wait("messageRows().some(e => e.dataset.rawText === 'while ben was away')", "ben reads", 400)
    go(ben, "general")
    reopened(ben)
    time.sleep(2)
    check("read, it stays read after a restart", count(ben, key_) == 0, count(ben, key_))
    go(maya, "general")
    ben.js(f"switchChannel('{key_}'); document.querySelector('#input').focus()")
    write(ben, "from ben"); key(ben, "Enter")
    is_count(maya, "launch", 1, "the host counts the member's answer")
    reopened(maya)
    is_count(maya, "launch", 1, "and still does after a restart")

    # --- Team channels in which nothing was said yet, or whose messages could not be read before ---
    maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'quiet'}))")
    maya.wait("channelList.includes('quiet')", "quiet")
    quiet = joins(ben, invite("quiet"))
    time.sleep(1)
    go(ben, "general")
    ben.js(f"ReadMarks.forget('{quiet}')")  # as after a start at which maya's computer could not be reached
    send(maya, "the very first", "quiet")
    is_count(ben, quiet, 1, "the first message of a quiet channel counts")
    ben.js(f"ReadMarks.forget('{quiet}')")
    opened(ben)
    check("without a mark, what is there at the start counts as read", count(ben, quiet) == 0, count(ben, quiet))
finish("unread_kept")
