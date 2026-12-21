"""The left panel shares its height: with many jobs, workspaces and skills each open list shows about three rows,
and when that is more than the window has, the panel scrolls as a whole. At 1280x800, 1280x1000, 375x740 and folded (round buttons).

Run: ../../.tools/desktop-qt/bin/python side_heights.py
"""
import json
import sys

from live_harness import LiveRoom
from panel_tools import Desk, check
from side_lists import call

MEASURE = """(() => {
  const out = {}, side = document.querySelector('#channel-sidebar');
  for (const kind of ['skill', 'job', 'workspace']) {
    const box = document.querySelector('#side-' + kind), rows = box?.querySelector('.side-rows'), item = rows?.querySelector('.side-item');
    if (!box || box.hidden || !item || !box.checkVisibility()) { out[kind] = null; continue; }
    out[kind] = Math.round(rows.clientHeight / item.getBoundingClientRect().height * 10) / 10; out[kind + "Px"] = Math.round(item.getBoundingClientRect().height);
  }
  out.scrolls = side.scrollHeight > side.clientHeight + 1;
  out.foot = (f => !f || f.getBoundingClientRect().bottom <= innerHeight + 1)(document.querySelector('#side-foot'));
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
        desk.wait("document.querySelector('#side-workspace .side-item')?.checkVisibility()", "the round buttons")
        m = desk.js(MEASURE)
        print("folded", json.dumps(m))
        if "--look" not in sys.argv:
            check("folded: every row is a round button of 36 px and the panel itself does not scroll", m["jobPx"] == 36 and m["workspacePx"] == 36 and m["foot"] and not m["scrolls"], m)
        desk.js("document.body.classList.remove('side-folded')")
    for channels in (6, 30):
        still(channels)
    print("side heights: all passed")


if __name__ == "__main__":
    main()
