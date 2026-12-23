"""Somebody who uses only the keyboard, then with the largest text and a page zoomed to 200 %: every main part is opened,
used and left with keys, the focus is always seen and comes back, nothing is cut off, every control has a name.
Faults are collected, so that one of them doesn't hide the next; the run fails at the end.
Run: ../../.tools/desktop-qt/bin/python user_keyboard.py"""
import json
import time

from keyboard_nav import ax_name
from layout_matrix import AUDIT
from live_harness import LiveRoom
from panel_tools import Desk

faults, count = [], 0


def seen_soon(room, script, tries=30):
    for _ in range(tries):
        if room.js(script):
            return True
        time.sleep(.05)
    return False


def expect(name, ok, detail=""):
    global count
    count += 1
    print("ok:" if ok else "FAULT:", name, "" if ok else f"({detail})", flush=True)
    if not ok:
        faults.append(name)


FOCUS = r"""(() => {
  const e = document.activeElement, r = e.getBoundingClientRect(), top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return {name: e.tagName + (e.id ? '#' + e.id : '') + ' ' + (e.getAttribute('aria-label') || e.title || e.textContent || e.placeholder || '').trim().slice(0, 30),
          body: e === document.body, side: !!e.closest('#channel-sidebar'), free: !!top && (e.contains(top) || top.contains(e))};
})()"""
OPEN = "[...document.querySelectorAll('dialog[open], #app-main > aside:not(.hidden), #channel-add-menu, #help-guide, #help-menu:not([hidden]), #schedule-popover:not(.hidden), .channel-inline-create')].map(e => e.id || e.className)"
# The button, and what opens with it.
PARTS = [("#channel-sidebar-add", "channel-add-menu"), ("#side-all-channels", "all-channels-page"), ("#session-new", "session-launcher-modal"),
         ("#side-skill .side-more", "skills-page"), ("#side-job .side-more", "jobs-panel"), ("#side-workspace .side-more", "changes-panel"),
         ("#rules-toggle", "rules-panel"), ("#approvals-toggle", "approvals-dialog"), ("#overview-toggle", "agent-overview"),
         ("#settings-toggle", "settings-dialog"), ("#local-search-toggle", "local-search"), ("#members-btn", "members-dialog"),
         ("#pins-toggle", "pins-panel"), ("#help-btn", "help-menu"), ("#schedule-btn", "schedule-popover")]

with LiveRoom() as room:
    desk = Desk(room)
    js, wait = room.js, room.wait
    room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
    desk.open()

    def focus(selector):
        js(f"document.querySelector({json.dumps(selector)}).focus()")

    def enter():
        time.sleep(.55)  # a second press within half a second is ignored on purpose
        desk.key("Enter")

    def rounds(what):
        for opener, opens in PARTS:
            focus(opener)
            enter()
            wait(f"{OPEN}.includes({json.dumps(opens)})", f"{opens} opens with Enter {what}")
            time.sleep(.2)
            bad = js("__audit()")
            expect(f"{opens} fits {what}", not bad, bad)
            desk.key("Escape")
            wait(f"!{OPEN}.length", f"{opens} closes with Escape {what}")
            expect(f"the focus goes back to where {opens} was opened {what}", seen_soon(room, f"document.activeElement === document.querySelector({json.dumps(opener)})"), js(FOCUS)["name"])

    # --- A message, a channel, a job: only keys ---
    focus("#input")
    desk.type("Written without a mouse")
    desk.key("Enter")
    wait("document.querySelectorAll('#messages .message').length === 1", "the message")
    # The reaction buttons stand after Delete in the same row: a few more presses, until all of them were reached.
    names, wanted = [], ("Delete", "Pin", "Reply", "Convert to job")
    for _ in range(16):
        desk.key("Tab", shift=True)
        names.append(js(FOCUS)["name"])
        if all(any(w in n for n in names) for w in wanted):
            break
    expect("Shift+Tab reaches the message's own buttons", all(any(w in n for n in names) for w in ("Delete", "Pin", "Reply", "Convert to job")), names)
    focus("#channel-sidebar-add")
    enter()
    wait("document.activeElement.role === 'menuitem'", "the menu has the focus")
    desk.key("ArrowDown")
    expect("arrows walk the menu", js("document.activeElement.textContent.startsWith('Join a team')"))
    desk.key("ArrowUp")
    enter()
    wait("!!document.activeElement.closest('.channel-inline-create')", "the box for the name")
    desk.type("keys")
    desk.key("Enter")
    wait("activeChannel === 'keys'", "the new channel")
    expect("and the message box is ready", js("document.activeElement.id") == "input", js(FOCUS)["name"])
    focus(".channel-sidebar-row.active")
    desk.key("Tab")
    expect("Rename is seen when the keyboard reaches it", seen_soon(room, "document.activeElement.title === 'Rename' && +getComputedStyle(document.activeElement.parentElement).opacity > .5"), js(FOCUS)["name"])
    desk.key("Tab")
    enter()
    wait("!!document.querySelector('#ask-once[open]')", "Delete asks first")
    expect("the safe answer has the focus", js("document.activeElement.textContent") == "Cancel")
    desk.key("Escape")
    wait("!document.querySelector('#ask-once')", "Escape is no")
    expect("nothing was deleted", js("channelList.includes('keys')"))
    focus("#side-head-job .channel-sidebar-header-add")
    enter()
    wait("document.activeElement?.matches('.job-create-title')", "the job form")
    desk.type("Made with keys")
    desk.key("Enter")
    expect("Enter leads to the description", js("document.activeElement.matches('.job-create-body')"))
    desk.key("Enter")
    wait("board.jobs.length === 1", "the job")
    expect("the focus isn't lost after the job is made", not js(FOCUS)["body"], js(FOCUS)["name"])
    js("closePages()")

    # --- Every part ---
    rounds("at normal size")

    # --- The guide lies over everything: the keys must go to it ---
    focus("#input")
    focus("#help-btn")
    enter()
    enter()
    wait("!!document.querySelector('#help-guide')", "the guide")
    expect("the guide takes the focus", js("!!document.activeElement.closest('#help-guide')"), js(FOCUS)["name"] + " has it, behind the guide")
    behind = []
    for _ in range(4):
        desk.key("Tab")
        seen = js(FOCUS)
        if not seen["free"]:
            behind.append(seen["name"])
    expect("Tab doesn't walk through what the guide covers", not behind, behind)
    desk.key("Escape")
    wait("!document.querySelector('#help-guide')", "closed")

    # --- Names for a screen reader ---
    focus("#input")
    desk.type("Later")
    focus("#schedule-btn")
    enter()
    wait("!document.querySelector('#schedule-popover').classList.contains('hidden')", "the schedule window")
    unnamed = []
    for part in ("#sched-date", "#sched-hour", "#sched-minute", "#sched-ampm", ".sched-pop-close"):
        focus(part)
        if ax_name(room)[0] in ("", "×"):
            unnamed.append(part)
    expect("every control of the schedule window has a name", not unnamed, unnamed)
    desk.key("Escape")
    desk.fill("#input", "")

    # --- A low window: what has the focus must not lie under Rules, Approvals, Agents and Settings ---
    for width, height in ((1280, 600), (1024, 500)):
        room.resize(width, height)
        wait(f"innerHeight === {height}", "the size")
        js("document.querySelector('#channel-sidebar').scrollTop = 0")
        focus("#side-rail-toggle")
        covered, reached = [], 0
        for _ in range(30):
            desk.key("Tab")
            seen = js(FOCUS)
            if not seen["side"]:
                break
            reached += 1
            if not seen["free"]:
                covered.append(seen["name"])
        expect(f"Tab reaches the whole left panel at {width}x{height}", reached >= 15, reached)
        expect(f"nothing with the focus is covered at {width}x{height}", not covered, covered)

    # --- The largest text (and still pictures: Animations, Reduced), then 200 % zoom (half the page of a 1280x800 window) ---
    room.resize(1280, 800)
    js("localStorage.setItem('wingsdesk.appearance', JSON.stringify({theme: 'default', accent: 'violet', density: 'comfortable', size: '18', motion: 'reduce'}))")
    desk.open()
    wait("getComputedStyle(document.documentElement).getPropertyValue('--app-font-size').trim() === '18px'", "the largest text")
    rounds("with the largest text")
    room.resize(640, 400)
    desk.open()
    wait("!document.body.classList.contains('channels-in-sidebar')", "channels at the top")
    PARTS[:] = [("#channel-add-btn", "channel-add-menu"), ("#channel-all-btn", "all-channels-page"), ("#session-new-top", "session-launcher-modal"),
                ("#jobs-toggle", "jobs-panel"), ("#changes-toggle", "changes-panel")] + PARTS[6:-1]
    rounds("at 200 % zoom")
    focus("#input")
    desk.type("Later")
    focus("#schedule-btn")
    enter()
    wait("!document.querySelector('#schedule-popover').classList.contains('hidden')", "the schedule window")
    focus("#sched-recurring")
    js("document.activeElement.click()")
    box = js("(() => { const top = document.querySelector('#schedule-popover').getBoundingClientRect().top; return [Math.round(top), document.querySelector('header').getBoundingClientRect().bottom]; })()")
    expect("the schedule window isn't cut off at 200 % zoom", box[0] >= 0, f"its top edge is at {box[0]} px, so its title and × are off the screen")

    expect("no error in the page", not js("__errors.length"), js("__errors"))
    print(f"{count} checks, {len(faults)} faults")
    assert not faults, "With the keyboard or large text: " + "; ".join(faults)
print("Keyboard passed")
