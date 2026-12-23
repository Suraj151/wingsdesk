"""The left panel shares its height: Channels, Workspaces, Jobs, Skills, Sessions in that order; with many items each
open list shows about three rows; when that is more than the window has, the panel folds Sessions, then Skills, then
Jobs for the moment, and the sections scroll above the last buttons, never behind them. At 1280x800, 1280x1000, 375x740 and folded (round buttons).

Run: ../../.tools/desktop-qt/bin/python side_heights.py
"""
import json
import sys

from live_harness import LiveRoom
from panel_tools import Desk, check
from side_lists import call

MEASURE = """(() => {
  const out = {}, side = document.querySelector('#side-scroll');
  for (const kind of ['skill', 'job', 'workspace']) {
    const box = document.querySelector('#side-' + kind), rows = box?.querySelector('.side-rows'), item = rows?.querySelector('.side-item');
    if (!box || box.hidden || !item || !box.checkVisibility({visibilityProperty: true})) { out[kind] = null; continue; }
    out[kind] = Math.round(rows.clientHeight / item.getBoundingClientRect().height * 10) / 10; out[kind + "Px"] = Math.round(item.getBoundingClientRect().height);
  }
  out.scrolls = side.scrollHeight > side.clientHeight + 1;
  out.foot = (f => !f || f.getBoundingClientRect().bottom <= innerHeight + 1)(document.querySelector('#side-foot'));
  out.under = (f => !f || f.getBoundingClientRect().top >= side.getBoundingClientRect().bottom - 1)(document.querySelector('#side-foot'));
  out.folded = ['session-dock-list', 'side-skill', 'side-job'].filter(id => document.querySelector(`[aria-controls="${id}"]`)?.dataset.auto);
  const sk = document.querySelector('#side-skill'), skr = sk?.querySelector('.side-rows');
  out.skillGap = sk && !sk.hidden && skr ? Math.round(sk.getBoundingClientRect().height - skr.scrollHeight - sk.querySelector('.side-more').getBoundingClientRect().height) : null;
  return out;
})()"""


def still(channels):
    """A late list must not move anything under a pointer aimed at a channel, however many channels there are."""
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        desk.js(f"for (let n = 1; n < {channels}; n++) ws.send(JSON.stringify({{type:'channel_create', name:'room-' + n}}))")
        desk.wait(f"document.querySelectorAll('#channel-sidebar-list .channel-sidebar-row').length === {channels}", f"{channels} channels")
        place = "['#channel-sidebar-list', '#side-all-channels'].map(s => { const r = document.querySelector(s).getBoundingClientRect(); return [Math.round(r.y), Math.round(r.height)]; })"
        before = desk.js(place)
        for n in range(8):
            call(desk, "/api/jobs", {"title": f"Job number {n}", "channel": "general", "created_by": "maya"})
            call(desk, "/api/workspaces?channel=general", {"name": f"space-{n}"})
        desk.js("Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-job .side-item').length >= 5 && document.querySelectorAll('#side-workspace .side-item').length >= 5", "the left lists")
        check(f"{channels} channels: nothing moves while the lists below fill", desk.js(place) == before, (before, desk.js(place)))
        check(f"{channels} channels: Settings stays in sight", desk.js(MEASURE)["foot"])


def owner_counts():
    """suraj's panel: 3 channels, 1 workspace, 17 jobs, 3 skills. No gap under Skills, Workspaces in sight above the last
    buttons, Sessions folded only while the window is short, opened by hand it stays, and back when there is room."""
    with LiveRoom(1280, 870) as room:
        desk = Desk(room)
        desk.open()
        desk.js("for (const name of ['launch', 'garden']) ws.send(JSON.stringify({type:'channel_create', name}))")
        for n in range(17):
            call(desk, "/api/jobs", {"title": f"[Grid trial {n:02}] Job", "channel": "general", "created_by": "maya"})
        call(desk, "/api/workspaces?channel=general", {"name": "wingsdesk"})
        for n in range(3):
            call(desk, "/api/skills", {"name": f"trial-{n}", "description": "d", "body": "b", "all": True})
        desk.js("Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-job .side-item').length >= 17 && document.querySelectorAll('#side-skill .side-item').length === 3", "the lists")
        settle = "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        desk.js(settle)
        order = desk.js("[...document.querySelectorAll('#channel-sidebar .side-fold')].map(b => b.textContent.trim().split(' ')[0])")
        check("order by use", order == ["Channels", "Workspaces", "Jobs", "Skills", "Sessions"], order)
        m = desk.js(MEASURE)
        print("870", json.dumps(m))
        check("870: the sections end above the last buttons, nothing behind them", m["under"] and m["foot"], m)
        check("870: Sessions folded first, then Skills; Jobs keeps three rows; nothing scrolls",
              m["folded"] in (["session-dock-list"], ["session-dock-list", "side-skill"]) and m["job"] >= 2.8 and not m["scrolls"], m)
        desk.js("document.querySelector('[aria-controls=\"side-skill\"]').click()"); desk.js(settle); desk.js(settle)
        m = desk.js(MEASURE)
        check("870: Skills opened by hand stays open, with no empty gap under it (the list padding only)", m["skillGap"] is not None and abs(m["skillGap"]) <= 8, m)
        check("870: and the last buttons still in sight", m["under"] and m["foot"], m)
        check("870: Workspaces in sight", desk.js("document.querySelector('#side-workspace .side-item').checkVisibility({visibilityProperty: true})"))
        check("the folded heading says why", "Folded to make room" in desk.js("document.querySelector('[aria-controls=\"session-dock-list\"]').title"))
        room.resize(1280, 640); desk.js(settle); desk.js(settle)
        m = desk.js(MEASURE)
        print("640", json.dumps(m))
        desk.js("document.querySelector('#side-scroll').scrollTop = 9999")
        check("640: scrolled to the end, the Fold button never lies over the channels (its own row above the sections)",
              desk.js("document.querySelector('#side-rail-toggle').getBoundingClientRect().bottom <= document.querySelector('#side-scroll').getBoundingClientRect().top + 1"))
        desk.js("document.querySelector('#side-scroll').scrollTop = 0")
        check("640: Jobs folds too, Skills opened by hand stays open, the last buttons stay in sight",
              "side-job" in m["folded"] and "side-skill" not in m["folded"] and m["foot"] and m["under"], m)
        room.resize(1280, 1100); desk.js(settle); desk.js(settle)
        m = desk.js(MEASURE)
        print("1100", json.dumps(m))
        check("1100: room again, nothing folded", m["folded"] == [] and desk.js("!document.querySelector('#session-dock-list').hidden"), m)
        check("folding by the panel is not saved", desk.js("localStorage.getItem('wingsdesk-fold-session-dock-list')") != "closed")


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        # A late list update must not move All channels under a pointer aimed at the second channel.
        desk.js("for (const name of ['launch', 'garden']) ws.send(JSON.stringify({type:'channel_create', name}))")
        desk.wait("document.querySelectorAll('#channel-sidebar-list .channel-sidebar-row').length === 3", "three channels")
        row = "#channel-sidebar-list [data-channel='launch'] .channel-sidebar-row-label"
        x, y = desk.spot(row)
        for n in range(8):
            call(desk, "/api/jobs", {"title": f"Job number {n}", "channel": "general", "created_by": "maya"})
            call(desk, "/api/workspaces?channel=general", {"name": f"space-{n}"})
        desk.js("Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-job .side-item').length >= 5 && document.querySelectorAll('#side-workspace .side-item').length >= 5", "the left lists")
        check("the same point still hits launch after the other lists fill",
              desk.js(f"""document.elementFromPoint({x}, {y})?.closest('.channel-sidebar-row')?.dataset.channel === 'launch'"""))
        for w, h in ((1280, 800), (1280, 1000), (375, 740)):
            room.resize(w, h)
            desk.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            m = desk.js(MEASURE)
            print(w, h, json.dumps(m), flush=True)
            shown = [v for k, v in m.items() if k in ("skill", "job", "workspace") and v is not None]
            if "--look" not in sys.argv:
                check(f"{w}x{h}: every open list shows about three rows or more", all(v >= 2.8 for v in shown) and (shown or w < 600), m)
                if h >= 1000:
                    check(f"{w}x{h}: a tall window needs no panel scrolling", not m["scrolls"], m)
                check(f"{w}x{h}: Settings and the last buttons stay in sight", m["foot"], m)
        room.resize(1280, 800)
        desk.js("document.body.classList.add('side-folded')")
        desk.wait("document.querySelector('#side-workspace .side-item')?.checkVisibility({visibilityProperty: true})", "the round buttons")
        m = desk.js(MEASURE)
        print("folded", json.dumps(m))
        if "--look" not in sys.argv:
            check("folded: every row is a round button of 36 px and the panel itself does not scroll", m["jobPx"] == 36 and m["workspacePx"] == 36 and m["foot"] and not m["scrolls"], m)
        desk.js("document.body.classList.remove('side-folded')")
    owner_counts()
    for channels in (6, 30):
        still(channels)
    print("side heights: all passed")


if __name__ == "__main__":
    main()
