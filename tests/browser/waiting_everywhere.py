"""Waiting for the app: the person always sees that something is on its way, and can't do a thing twice.

A host with a shared channel, and a joined channel whose host has gone away (a usual day). The Rules page and Approve
must not wait for the computer that is away (that its rules come back with it: tests/test_channel_work.py). With a slow server
(requests held back here): the list says it is loading, a thin bar shows after 300 ms, the pressed button is busy and
takes no second click, after 10 s the person may cancel; a name whose deleted channel is still being removed is waited for; the same rule approved twice is approved, and announced, once.
Quick answers and the page's own polls show no bar. The layer is in core.js (window.fetch): other pages are tried too.
Run: ../../.tools/desktop-qt/bin/python waiting_everywhere.py
"""
from contextlib import closing
import sqlite3
import time

from websockets.sync.client import connect

from live_harness import LiveRoom
from panel_tools import Desk, Agent, check
import json


def fill(desk, selector, value):
    desk.js(f"""(() => {{ const input = document.querySelector({json.dumps(selector)});
        input.value = {json.dumps(value)}; input.dispatchEvent(new Event('input', {{bubbles:true}})); }})()""")

HOLD = """(ms, part) => { window.__net.rule = (m, p) => p.includes(part) ? new Promise(r => setTimeout(r, ms)) : null; 1 }"""
BAR = "!document.getElementById('app-progress')?.hidden"
BARS = """window.__bars = 0; new MutationObserver(() => { const b = document.getElementById('app-progress');
    if (b && !b.hidden && !b.dataset.counted) { b.dataset.counted = 1; __bars++; } if (b?.hidden) delete b.dataset.counted; })
    .observe(document.body, {subtree: true, childList: true, attributes: true, attributeFilter: ['hidden']}); 1"""
PENDING = "document.querySelector('.rules-group-header.pending')?.textContent.match(/\\((\\d+)\\)/)?.[1]"


def hold(d, ms, part):
    d.js(f"({HOLD})({ms}, {part!r})")


def free(d):
    d.js("window.__net.rule = null; 1")


def closed(d):
    if d.sees("#rules-panel"):
        d.click("#rules-toggle")
    d.wait("document.getElementById('rules-panel').classList.contains('hidden')", "Rules closed")


with LiveRoom() as room, LiveRoom() as other:
    d, r = Desk(room), Desk(other)
    d.open()
    r.open()
    claude = Agent(room, "claude")
    Agent(other, "codex")
    d.wait("Object.keys(agentConfig).length >= 1", "an agent")
    r.wait("!!agentConfig.codex", "his agent")
    r.share("far", "codex", me="maya")
    d.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    fill(d, "#join-dialog input", r.js("__copied"))
    d.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "the invitation", 400)
    fill(d, "#join-dialog .shared-card ~ label input", "zed")
    d.js("document.querySelector('#join-dialog .primary').click()")
    d.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    other.server.terminate()  # Rohit goes home
    other.server.wait(timeout=15)
    d.wait("Shared.keys().some(k => Shared.status(k) === 'offline')", "his computer is away", 1200)
    d.share("launch", claude.name)
    for i in range(4):
        claude.tool("chat_channel_work", channel="launch", kind="rule", action="add", text=f"Rule {i}")
    d.until(lambda: sum(x["status"] == "pending" for x in d.api("channel-work/launch")["rules"]) == 4, "four proposals")
    d.js(BARS)

    # 1. A computer that is away doesn't hold up the page, and quick answers show no bar (no flicker).
    for way in ("#rules-badge", "#rules-toggle"):
        began = time.time()
        d.click(way if d.sees(way) else "#rules-toggle")
        d.wait(f"{PENDING} === '4'", "the waiting rules", 600)
        took = time.time() - began
        check(f"Rules from {way} in {took:.2f} s, not after a search for the absent host", took < 1.5, took)
        d.wait("/Could not load team rules for/.test(document.getElementById('rule-warning').textContent)", "the channel that is away is named")
        closed(d)
    check("quick answers: no bar", d.js("__bars") == 0, d.js("__bars"))

    # 2. Idle with the page open: the page's own polls show no bar.
    d.click("#rules-toggle")
    time.sleep(30)
    check("30 s idle: no bar", d.js("__bars") == 0, d.js("__bars"))
    closed(d)

    # 3. Slow server: the list says it is loading, and the bar shows; then the rules, and the bar goes.
    d.js("drawnBook = ''; ruleRows = []; 1")
    hold(d, 3000, "/api/rules/book")
    d.click("#rules-toggle")
    d.wait("document.querySelector('#rules-list .rules-loading')?.textContent.includes('Loading rules')", "Loading rules…", 40)
    time.sleep(.5)
    check("a bar shows after 300 ms", d.js(BAR))
    d.wait(f"{PENDING} === '4'", "then the rules", 200)
    free(d)
    d.wait(f"!({BAR}) && !document.querySelector('.rules-loading')", "and the bar and the note go")

    # 4. Approve with a slow server: busy at once, a second click does nothing, one approval and one line in the channel.
    hold(d, 3000, "/channel-work/launch/rules")
    d.js("window.__net.calls.length = 0; 1")
    at = d.spot(("#rules-list button", "Approve"))
    d.click(("#rules-list button", "Approve"))
    time.sleep(.4)
    check("the pressed button is busy", d.js("[...document.querySelectorAll('#rules-list button')].some(b => b.textContent === 'Approve' && (b.getAttribute('aria-busy') === 'true' || b.disabled))"))
    check("the bar shows", d.js(BAR))
    d.mouse("mousePressed", *at, button="left", clickCount=1)  # the second click, as people do
    d.mouse("mouseReleased", *at, button="left", clickCount=1)
    d.wait(f"{PENDING} === '3'", "the rule moved to Active", 200)
    free(d)
    time.sleep(.5)
    posts = d.js("window.__net.calls.filter(c => c.startsWith('POST') && c.includes('/rules'))")
    check("one request for one approval", len(posts) == 1, posts)
    rid = [x for x in d.api("channel-work/launch")["rules"] if x["status"] == "active"][0]["id"]
    d.api("channel-work/launch/rules", "POST", {"action": "activate", "id": rid})  # the same approval again: another window, a retry
    time.sleep(1)
    said = d.js("[...document.querySelectorAll('#messages .message')].map(m => m.textContent).filter(t => /approved the rule/.test(t)).length")
    check("one line in the channel", said == 1, said)

    # 5. After 10 s: still working, and the person may cancel. Nothing stays busy afterwards.
    closed(d)
    hold(d, 25000, "/api/rules/book")
    began = time.time()
    d.click("#rules-toggle")
    d.wait("[...document.querySelectorAll('.app-still')].some(n => /Still working/.test(n.textContent))", "still working", 300)
    check("with Retry for a read, and Cancel", d.texts(".app-still button") == ["Retry", "Cancel"], d.texts(".app-still button"))
    d.click((".app-still button", "Cancel"))
    d.wait(f"!document.querySelector('.app-still') && !({BAR})", "cancelled: the note and the bar are gone", 100)
    free(d)
    time.sleep(max(0, 26 - (time.time() - began)))  # other reads held back here end too
    d.wait(f"!document.querySelector('.app-still') && !({BAR})", "nothing is left waiting", 200)

    # 6. Other pages: the same bar while they load, because every request goes through one place.
    for page, open_it in (("jobs", "#jobs-toggle"), ("workspaces", "#changes-toggle"), ("agents", "#overview-toggle")):
        d.js("document.querySelectorAll('#app-main > aside:not(.hidden) .page-close').forEach(b => b.click()); 1")
        time.sleep(.3)
        hold(d, 1500, "/api/")
        d.click(open_it)
        time.sleep(.7)
        seen = d.js(BAR)
        free(d)
        check(f"{page}: the bar while it loads", seen)
        d.wait(f"!({BAR})", f"{page}: and gone when it is there", 200)
    # 7. A name that is taken again while its deleted channel is still being removed (its database is busy): the form stays, busy;
    # after two seconds one sentence says why; then the new channel opens. The same for a rename. Refused: the form can be used again.
    BOX, NOTE = ".channel-inline-create", "[...document.querySelectorAll('.app-still')].map(n => n.textContent).join()"
    BUSY = f"document.querySelector('{BOX} .confirm-btn')?.getAttribute('aria-busy') === 'true'"

    def create(name):
        d.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[0].click()")
        fill(d, BOX + " input", name)
        d.click(BOX + " .confirm-btn")

    def rename(name):
        d.js("document.querySelector('.channel-sidebar-row[data-channel=other] button[title=Rename]').click()")
        fill(d, BOX + " input", name)
        d.click(BOX + " .confirm-btn")

    d.js("document.querySelectorAll('#app-main > aside:not(.hidden) .page-close').forEach(b => b.click()); 1")
    create("other")
    d.wait(f"activeChannel === 'other' && !document.querySelector('{BOX}')", "a new channel as ever")
    for ask, end in ((create, "made"), (rename, "refused"), (rename, "renamed")):
        create("again")
        d.wait("activeChannel === 'again'", "the channel")
        with (connect(room.base.replace("http", "ws") + "/ws", subprotocols=["wingsdesk", "session." + d.js("SESSION_TOKEN")], max_size=None) as other_page,
              closing(sqlite3.connect(room.tmp / "data" / "workspaces.sqlite3", isolation_level=None)) as db):
            db.execute("BEGIN IMMEDIATE")  # another part of the app writes there
            other_page.send(json.dumps(dict(type="channel_delete", name="again")))  # in a second window
            d.until(lambda: "again" not in json.loads((room.tmp / "data" / "settings.json").read_text())["channels"], "it is being deleted")
            d.js("channelList.splice(channelList.indexOf('again'), 1); renderChannelTabs(); 1")  # this page has the new list
            ask("again")
            time.sleep(.7)
            check(f"{end}: the button is busy, the bar shows, no words yet", d.js(BUSY) and d.js(BAR) and not d.js(NOTE), d.js(NOTE))
            check(f"{end}: nothing to press twice", d.js(f"document.querySelector('{BOX} input').readOnly && document.querySelector('{BOX} .cancel-btn').disabled"))
            d.wait(f"/old #again is still being cleared away/.test({NOTE})", "one sentence says why", 80)
            if end == "refused":
                d.js("handleServerEvent({type: 'error', channel: 'again', text: 'It can not be used yet.'}); 1")
                d.wait(f"!({BUSY}) && !({NOTE}) && !({BAR}) && !document.querySelector('{BOX} input').readOnly", "the form can be used again")
                check("with what was typed", d.js(f"document.querySelector('{BOX} input').value") == "again")
                d.click(BOX + " .cancel-btn")
            db.execute("ROLLBACK")
        if end == "made":
            d.wait("activeChannel === 'again'", "the new channel opens", 200)
        else:
            d.wait("channelList.includes('again') && !channelList.includes('other')", "the other channel has the name", 200)
        d.wait(f"!document.querySelector('{BOX}') && !({NOTE}) && !({BAR})", f"{end}: form, note and bar are gone")
        d.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'again'})); 1")
        d.wait("!channelList.includes('again')", "clean again")
        if end == "refused":
            create("other")
            d.wait("activeChannel === 'other'", "the other channel again")
    check("no error in the page", not d.js("__errors.length"), d.js("__errors"))
    claude.on = False
print("waiting everywhere ok")
