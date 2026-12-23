"""All channels: 300+ channels as cards, drawn page-wise; search, sort, open, rename, delete with its question; private and team.

Selectors other tests can use: .channel-card[data-channel], buttons [data-action="open|rename|delete|leave"] (and save/cancel while renaming),
.channel-card-members (team channels), #channel-all-btn (top bar).
"""
import json
import time

from layout_matrix import AUDIT, theme
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

COUNT = 320
CARDS = "document.querySelectorAll('#all-channels-page .channel-card').length"
NAMES = "[...document.querySelectorAll('#all-channels-page .channel-card')].map(c => c.dataset.channel)"


with LiveRoom(1280, 800) as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    claude = Agent(room, "claude")
    wait("!!agentConfig.claude", "agent online")
    d.share("launch", "claude")
    d.go("general")
    js(f"for (let i = 0; i < {COUNT}; i++) ws.send(JSON.stringify({{type: 'channel_create', name: 'room-' + String(i).padStart(3, '0')}}))")
    wait(f"channelList.length >= {COUNT + 2}", "all channels made", 600)
    d.go("general")
    total = js("channelNames().length")
    wait(f"document.querySelector('#side-all-channels').textContent === 'All channels ({total})'", "row shows the number")

    # The row stays in sight under the scrolling list
    check("the list scrolls", js("(l => l.scrollHeight > l.clientHeight)(document.querySelector('#channel-sidebar-list'))"))
    d.click("#side-all-channels")
    wait("!!document.querySelector('#all-channels-page[open]')", "page open")
    check("search box has the keyboard", js("document.activeElement.type") == "search")
    check("page-wise: 100 cards first", js(CARDS) == 100, js(CARDS))
    check("count in the title", d.text("#all-channels-title .side-count") == str(total), d.text("#all-channels-title .side-count"))
    check("sorted by name", js(NAMES)[:3] == ["general", "launch", "room-000"], js(NAMES)[:3])
    js("(l => l.scrollTop = l.scrollHeight)(document.querySelector('#all-channels-page .channel-cards'))")
    wait(f"{CARDS} === 200", "next 100 on scroll")
    for _ in range(4):
        js("(l => l.scrollTop = l.scrollHeight)(document.querySelector('#all-channels-page .channel-cards'))")
        time.sleep(.15)
    wait(f"{CARDS} === {total}", "all after scrolling to the end")
    check("no 'more' row at the end", not d.sees(".channel-cards-more"))
    check("cards don't stick out", not d.fits("#all-channels-page .channel-card"), d.fits("#all-channels-page .channel-card"))

    # Kinds and actions
    card = "#all-channels-page .channel-card[data-channel=%s]"
    check("private kind", "Private" in d.text(card % "room-001" + " .channel-card-kind"))
    check("team kind", "Team channel" in d.text(card % "launch" + " .channel-card-kind"), d.text(card % "launch" + " .channel-card-kind"))
    check("general can't be renamed or deleted", js(f"[...document.querySelectorAll('{card % 'general'} [data-action]')].map(b => b.dataset.action)") == ["open"])
    check("hosted team channel: no Leave", "leave" not in js(f"[...document.querySelectorAll('{card % 'launch'} [data-action]')].map(b => b.dataset.action)"))
    check("team card counts its members", d.text(card % "launch" + " .channel-card-members") == "1 member", d.text(card % "launch" + " .channel-card-members"))
    check("private card has no member count", not js(f"!!document.querySelector('{card % 'room-001'} .channel-card-members')"))
    check("own channel: open, rename, delete", js(f"[...document.querySelectorAll('{card % 'room-001'} [data-action]')].map(b => b.dataset.action)") == ["open", "rename", "delete"])

    # Search: plain, any case; Escape empties it, then leads back
    d.fill("#all-channels-page input[type=search]", "ROOM-01")
    wait(f"{CARDS} === 10", "search room-01x")
    check("search counts", d.text("#all-channels-title .side-count") == f"10 of {total}", d.text("#all-channels-title .side-count"))
    d.fill("#all-channels-page input[type=search]", "nothing-like-this")
    wait("!!document.querySelector('.channel-cards-none')", "no match note")
    d.fill("#all-channels-page input[type=search]", "room-31")
    wait(f"{CARDS} === {COUNT - 310}", "room-31x")

    # Sort by last message: a new message moves its channel first
    claude.tool("chat_send", channel="room-315", message="news in 315", choices=[])
    wait(f"!!document.querySelector('{card % 'room-315'} .channel-card-unread')", "unread on the card while open")
    js("document.querySelector('#all-channels-page select').value = 'activity'; document.querySelector('#all-channels-page select').dispatchEvent(new Event('change'))")
    wait(f"({NAMES})[0] === 'room-315'", "newest first")
    check("sort is remembered", js("localStorage.getItem('wingsdesk-all-channels-sort')") == "activity")

    # Rename: Escape cancels, a bad name stays in the box, Enter renames
    d.click(card % "room-312" + " [data-action=rename]")
    wait("document.activeElement.closest('.channel-card-rename') !== null", "rename box")
    d.key("Escape")
    wait(f"!document.querySelector('.channel-card-rename') && !!document.querySelector('#all-channels-page[open]')", "Escape cancels only the rename")
    d.click(card % "room-312" + " [data-action=rename]")
    wait("document.activeElement.closest('.channel-card-rename') !== null", "rename box again")
    check("while renaming, the card's own buttons are away", not js(f"[...document.querySelectorAll('{card % 'room-312'} .channel-card-actions button')].some(b => b.checkVisibility({{visibilityProperty: true}}))"))
    js("document.activeElement.select()")
    d.key("Backspace")
    d.type("room-313")
    d.key("Enter")
    d.told("There is already a channel")
    check("the box stays", js("!!document.querySelector('.channel-card-rename')"))
    js("document.activeElement.select()")
    d.key("Backspace")
    d.type("Room 31 Renamed")
    check("name is cleaned while typing", js("document.activeElement.value") == "room-31-renamed", js("document.activeElement.value"))
    d.key("Enter")
    wait("channelList.includes('room-31-renamed') && !channelList.includes('room-312')", "renamed on the server")
    wait(f"!!document.querySelector('{card % 'room-31-renamed'}')", "card renamed")
    check("left panel renamed too", js("!!document.querySelector('.channel-sidebar-row[data-channel=room-31-renamed]')"))

    # Delete with the usual question: cancel keeps it, Delete removes it
    d.click(card % "room-311" + " [data-action=delete]")
    d.wait("!!document.querySelector('#ask-once[open]')", "question")
    d.click(("#ask-once button", "Cancel"))
    wait("!document.querySelector('#ask-once')", "cancelled")
    check("kept after cancel", js("channelList.includes('room-311')"))
    d.click(card % "room-311" + " [data-action=delete]")
    d.sure("Delete channel", "Delete #room-311?", "can’t be undone")
    wait(f"!channelList.includes('room-311') && !document.querySelector('{card % 'room-311'}')", "deleted, card gone")
    check("page still open", js("!!document.querySelector('#all-channels-page[open]')"))

    # Open: the chat of that channel, page closed
    d.click(card % "room-310" + " [data-action=open]")
    wait("activeChannel === 'room-310' && !document.querySelector('#all-channels-page')", "opened room-310")

    # Keyboard: Tab from the search reaches the sort and the first card's Open
    d.click("#side-all-channels")
    wait("!!document.querySelector('#all-channels-page[open]')", "open again")
    check("search is empty again", js("document.activeElement.value") == "")
    d.key("Tab")
    check("Tab to sort", js("document.activeElement.tagName") == "SELECT")
    d.key("Tab")
    check("Tab to the first card", js("document.activeElement.dataset.action") == "open" and js("document.activeElement.closest('.channel-card').dataset.channel") == "room-315", js("document.activeElement.outerHTML"))
    d.key("Escape")
    wait("!document.querySelector('#all-channels-page')", "Escape closes the page")

    # Speed: opening with all channels, and a new channel arriving while open
    t = js("(() => { const t = performance.now(); AllChannels.open(); return performance.now() - t; })()")
    check("opens fast", t < 300, t)
    # Browser close events can run after the next dialog has already opened.
    js("""for (let i = 0; i < 10; i++) {
        document.querySelector('#all-channels-page').close();
        AllChannels.open();
    }""")
    wait("document.querySelectorAll('#all-channels-page[open]').length === 1", "one page after rapid reopen")
    js("ws.send(JSON.stringify({type: 'channel_create', name: 'zz-late'}))")
    wait("channelList.includes('zz-late')", "late channel")
    js("document.querySelector('#all-channels-page input[type=search]').value = 'zz'; document.querySelector('#all-channels-page input[type=search]').dispatchEvent(new Event('input'))")
    wait(f"JSON.stringify({NAMES}) === '[\"zz-late\"]'", "a channel made while open is listed")
    js("document.querySelector('#all-channels-page').close()")

    # Themes, and a narrow window
    for name in ("default", "light"):
        theme(room, name)
        d.open()
        js("AllChannels.open()")
        wait("!!document.querySelector('#all-channels-page[open]')", "open")
        audit = [p for p in js("__audit()") if "channel-card" in p or "all-channels" in p]
        check(f"{name}: audit of the page is clean", not audit, audit)
    room.resize(375, 740)
    d.open()
    wait("!!document.querySelector('#channel-all-btn')?.checkVisibility({visibilityProperty: true})", "All in the top bar at 375")
    check("375: left panel row hidden", not js("document.querySelector('#side-all-channels').checkVisibility({visibilityProperty: true})"))
    d.click("#channel-all-btn")
    wait("!!document.querySelector('#all-channels-page[open]')", "open at 375 from the top bar")
    check("375: cards fit", not d.fits("#all-channels-page, #all-channels-page *"), d.fits("#all-channels-page, #all-channels-page *"))
    d.click(".all-channels-back")
    wait("!document.querySelector('#all-channels-page')", "back at 375")
    room.resize(1280, 800)

    assert not js("__errors"), js("__errors")
    print(f"PASS all channels: {total} channels page-wise, search, sort, rename, delete, open, keyboard, themes, 375")
