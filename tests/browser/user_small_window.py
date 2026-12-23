"""Somebody with a small window or a phone (1024, 760, 480 and 375 wide, 500 high): writes, switches channels, opens and closes
every page and window, and makes the window smaller or larger while something is open. Nothing may be cut off or out of reach.
Faults are collected, so that one of them doesn't hide the next; the run fails at the end.
Run: ../../.tools/desktop-qt/bin/python user_small_window.py"""
import json
import time

from layout_matrix import AUDIT
from live_harness import LiveRoom
from panel_tools import Desk

faults, count = [], 0


def expect(name, ok, detail=""):
    global count
    count += 1
    print("ok:" if ok else "FAULT:", name, "" if ok else f"({detail})", flush=True)
    if not ok:
        faults.append(name)


LONG = "a-much-longer-channel-name-for-the-next-big-release"
OPEN = "[...document.querySelectorAll('dialog[open], #app-main > aside:not(.hidden)')].map(e => e.id || e.className)"
# The parts of somebody's day: what opens, by the button in the left panel or, without that panel, the one at the top.
PARTS = {"jobs-panel": ("#side-job .side-more", "#jobs-toggle"), "changes-panel": ("#side-workspace .side-more", "#changes-toggle"),
         "rules-panel": ("#rules-toggle",), "pins-panel": ("#pins-toggle",), "all-channels-page": ("#side-all-channels", "#channel-all-btn"),
         "session-launcher-modal": ("#session-new", "#session-new-top"), "agent-overview": ("#overview-toggle",), "approvals-dialog": ("#approvals-toggle",),
         "settings-dialog": ("#settings-toggle",), "local-search": ("#local-search-toggle",), "members-dialog": ("#members-btn",)}
# Controls that lie outside the window or under something else, though nobody can scroll to them.
CUT = r"""(box => [...document.querySelectorAll(box + ' :is(button, select, input)')].filter(e => e.checkVisibility({visibilityProperty: true}) && !e.matches('[tabindex="-1"]')).filter(e => {
    const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2, top = document.elementFromPoint(x, y);
    return r.top < 0 || r.left < 0 || r.bottom > innerHeight || r.right > innerWidth || !top || !(e.contains(top) || top.contains(e)); }).map(e => e.id || e.className))"""

with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    js, wait = room.js, room.wait
    room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
    desk.open()
    js(f"['web-site', '{LONG}'].forEach(name => ws.send(JSON.stringify({{type: 'channel_create', name}})))")
    wait("channelList.length === 3", "the channels")

    def size(width, height):
        room.resize(width, height)
        wait(f"innerWidth === {width} && innerHeight === {height} && document.body.classList.contains('channels-in-sidebar') === {str(width > 760).lower()}", f"{width}x{height}")
        js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

    def settle():
        time.sleep(.55)  # a second click within half a second is ignored on purpose

    def button(names):
        """The one that is there, scrolled into sight as with the wheel."""
        name = next((n for n in names if desk.sees(n)), None)
        if name is None:
            # A short window folds Jobs, Skills or Sessions to make room. The heading opens it again, as a person does.
            side = js(f"(e => e?.closest('.side-list')?.id || null)(document.querySelector({json.dumps(names[0])}))")
            assert side, f"none of {names} can be seen"
            head = f"#channel-sidebar .side-fold[aria-controls='{side}']"
            js(f"document.querySelector({json.dumps(head)}).scrollIntoView({{block: 'center', behavior: 'instant'}})")
            desk.click(head)
            wait(f"!document.getElementById('{side}').hidden", f"{side} opened again")
            name = next(n for n in names if desk.sees(n))
        js(f"document.querySelector({json.dumps(name)}).scrollIntoView({{block: 'center', behavior: 'instant'}})")
        return name

    skills = {}
    for number, (width, height) in enumerate(((1024, 700), (1024, 500), (760, 700), (480, 500), (375, 700))):
        at = f"at {width}x{height}"
        size(width, height)
        # --- Write, and look into another channel ---
        for channel in ("web-site", LONG, "general"):
            row = f"[data-channel='{channel}']"
            desk.click((".channel-sidebar-row" if width > 760 else ".channel-tab") + row, part=.3)
            wait(f"activeChannel === '{channel}'", f"#{channel} {at}")
        text = f"Written {at}"
        desk.fill("#input", text)
        desk.click("#send")
        wait(f"[...document.querySelectorAll('#messages .message')].some(m => m.innerText.includes({json.dumps(text)}))", "sent " + at)
        spot = js("(() => { const m = [...document.querySelectorAll('#messages .message')].filter(e => e.checkVisibility({visibilityProperty: true})).at(-1).getBoundingClientRect(), f = document.querySelector('footer').getBoundingClientRect(); return [m.top, m.bottom, f.top, f.bottom, innerHeight]; })()")
        expect(f"the new message stands in full above the message box {at}", spot[0] >= 0 and spot[1] <= spot[2] + 1 and spot[3] <= spot[4] + 1, spot)
        desk.fill("#input", "one line\n" * 30)
        room_left = js("document.querySelector('#timeline').clientHeight")
        expect(f"a long draft leaves the messages and Send in sight {at}", room_left >= 80 and js(CUT + "('#input-row')") == [], f"{room_left} px, {js(CUT + '(\"#input-row\")')}")
        desk.fill("#input", "")

        # --- Every part opens, fits and closes ---
        for part, names in PARTS.items():
            desk.click(button(names))
            wait(f"{OPEN}.includes({json.dumps(part)})", f"{part} opens {at}")
            js("Promise.all(document.getAnimations().filter(a => a.effect?.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => 0)))")
            bad = [b for b in js("__audit()") if "channel-card-name" not in b]
            expect(f"{part} fits {at}", not bad, bad)
            close = js("(() => { const e = [...document.querySelectorAll('dialog[open], #app-main > aside:not(.hidden)')].at(-1); return !!e && [...e.querySelectorAll('button')].some(b => b.checkVisibility({visibilityProperty: true}) && /close|back/i.test(b.id + b.className + b.textContent + b.ariaLabel)); })()")
            expect(f"{part} has a button that closes it {at}", close)
            desk.key("Escape")
            if js(f"{OPEN}.length"):
                js("document.activeElement.blur()")
                desk.key("Escape")
            wait(f"!{OPEN}.length", f"{part} closes {at}")
        skills[width] = js("[...document.querySelectorAll('button, a')].some(b => b.checkVisibility({visibilityProperty: true}) && /skill/i.test(b.textContent + b.title + b.ariaLabel))")

        # --- The schedule window with everything ticked ---
        desk.fill("#input", "Later")
        settle()
        desk.click("#schedule-btn")
        wait("!document.querySelector('#schedule-popover').classList.contains('hidden')", "the schedule window")
        js("document.querySelector('#sched-recurring').checked || document.querySelector('#sched-recurring').click()")
        cut = js(CUT + "('#schedule-popover')")
        expect(f"the schedule window is whole {at}", not cut, cut)
        js("document.querySelector('#sched-recurring').click()")
        desk.key("Escape")
        desk.fill("#input", "")

    expect("skills can be opened at every width", all(skills.values()), f"no button for skills at {[w for w, there in skills.items() if not there]}")

    # --- The first steps name places that are right in this window ---
    size(480, 700)
    desk.click(".channel-tab[data-channel='web-site']", part=.3)
    wait("!!document.querySelector('.first-steps')?.checkVisibility({visibilityProperty: true})", "first steps")
    top = js("document.querySelector('#rules-toggle').getBoundingClientRect().top")
    expect("the first steps say where Rules really is on a phone", not ("Rules at the bottom" in desk.text(".first-steps") and top < 100), f"'at the bottom left', but the button is {round(top)} px from the top")

    # --- The window changes while something is open ---
    size(1280, 800)
    for part, names in PARTS.items():
        desk.click(button(names))
        wait(f"{OPEN}.includes({json.dumps(part)})", part)
        if part == "settings-dialog":
            desk.fill("#settings-search", "font")
        size(375, 600)
        bad = [b for b in js("__audit()") if "channel-card-name" not in b]
        expect(f"{part} stays open and fits when the window gets small", js(f"{OPEN}.includes({json.dumps(part)})") and not bad, bad)
        if part == "settings-dialog":
            expect("what was searched in Settings stays", js("document.querySelector('#settings-search').value") == "font")
        size(1280, 800)
        expect(f"{part} is still open when it gets large again", js(f"{OPEN}.includes({json.dumps(part)})"))
        js("document.querySelectorAll('dialog:modal').forEach(d => d.close()); closeReader(); closePages()")
        wait(f"!{OPEN}.length", "closed")
    settle()
    desk.click("#side-head-job .channel-sidebar-header-add")
    wait("document.activeElement?.matches('.job-create-title')", "the job form")
    desk.type("Half a title")
    size(480, 500)
    expect("a half-written job stays, with the focus", js("document.activeElement.value") == "Half a title")
    js("closePages()")
    size(1280, 800)
    desk.click("#channel-sidebar-add")
    desk.click(("#channel-add-menu button span", "New channel"))
    desk.type("half-a-name")
    size(700, 600)
    expect("a half-written channel name stays in sight", js("[...document.querySelectorAll('.channel-inline-create input')].some(i => i.checkVisibility({visibilityProperty: true}) && i.value === 'half-a-name')"),
           "the box is in the left panel, which is gone, and the focus is on nothing")

    expect("no error in the page", not js("__errors.length"), js("__errors"))
    print(f"{count} checks, {len(faults)} faults")
    assert not faults, "In a small window: " + "; ".join(faults)
print("Small window passed")
