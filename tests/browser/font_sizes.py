"""Main text has one size in the left panel, the chat and the message box. Details have one smaller size. Both follow Settings."""
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

MAIN = [".channel-sidebar-row-label", ".side-name span", ".side-hash", "#approvals-toggle", "#overview-toggle",
        "#settings-toggle", "#messages .message .msg-text", "#input"]
DETAIL = [".side-fold", ".side-more", ".session-dock-none"]
SIZE = "(s => { const e = [...document.querySelectorAll(s)].find(e => e.offsetParent); return e ? parseFloat(getComputedStyle(e).fontSize) : null; })"


def main():
    with LiveRoom(1600, 900) as room:
        desk = Desk(room)
        desk.open()
        Agent(room, "claude")
        desk.js("""fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': window.__SESSION_TOKEN__},
            body: JSON.stringify({title: 'Fix cart totals on the checkout page', body: 'b', channel: 'general'})})""")
        desk.js("(() => { const i = document.querySelector('#input'); i.value = 'The cart is ready.'; i.dispatchEvent(new Event('input', {bubbles: true})); sendMessage(); })()")
        desk.wait("!!document.querySelector('.side-name') && !!document.querySelector('#messages .message .msg-text')", "a job and a message")
        for size in (14, 16, 18):
            desk.js(f"document.documentElement.style.setProperty('--app-font-size', '{size}px')")
            time.sleep(.3)
            main_ = {s: desk.js(f"{SIZE}({s!r})") for s in MAIN}
            detail = {s: desk.js(f"{SIZE}({s!r})") for s in DETAIL}
            check(f"main text at {size} px", set(main_.values()) == {size}, main_)
            check(f"details at {size} px", all(v and abs(v - size * 6 / 7) < .1 for v in detail.values()), detail)
            small = desk.js(f"{SIZE}('.side-name small')")
            check(f"the state below a name is clearly smaller at {size} px", abs(small - size * 11 / 14) < .1, small)
            check(f"nothing is wider than the panel at {size} px", desk.js("(() => { const p = document.querySelector('.side-name').closest('aside, nav, #channel-sidebar'); return p.scrollWidth <= p.clientWidth + 1; })()"))
            if "--shot" in sys.argv:
                import base64
                Path(sys.argv[-1] + f"{size}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
        # Many jobs: the rows scroll, "All jobs" and everything below it stay in sight.
        desk.js("""Promise.all([...Array(12)].map((_, i) => fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': window.__SESSION_TOKEN__},
            body: JSON.stringify({title: 'Job number ' + i, body: 'b', channel: 'general'})})))""")
        desk.wait("document.querySelectorAll('#side-job .side-item').length >= 12", "many jobs")
        seen = """(s => { const e = document.querySelector(s), b = e.getBoundingClientRect();
            return document.elementFromPoint(b.left + 20, b.top + b.height / 2)?.closest(s) === e && b.bottom <= innerHeight; })"""
        for size in (14, 18):
            for height in (900, 760):
                room.resize(1600, height)
                desk.js(f"document.documentElement.style.setProperty('--app-font-size', '{size}px')")
                time.sleep(.3)
                for at in ("0", "1e6"):
                    desk.js(f"document.querySelector('#side-job .side-rows').scrollTop = {at}")
                    got = {s: desk.js(f"{seen}({s!r})") for s in ("#side-job .side-more", "#rules-toggle", "#side-workspace .side-more", "#settings-toggle")}
                    if (size, height) == (18, 760):  # four groups in large letters: the panel itself scrolls to the last one
                        got["#side-workspace .side-more"] = desk.js("(() => { const p = document.querySelector('#channel-sidebar'), e = document.querySelector('#side-workspace .side-more'); p.scrollTop = 1e6;"
                            " const ok = e.getBoundingClientRect().bottom <= document.querySelector('#side-foot').getBoundingClientRect().top + 1; p.scrollTop = 0; return ok; })()")
                    check(f"in sight at {size} px, height {height}, scrolled {at}", all(got.values()), got)
                check("the last job can be reached", desk.js("(() => { const r = document.querySelector('#side-job .side-rows'), l = [...r.querySelectorAll('.side-item')].at(-1); return r.scrollHeight > r.clientHeight && l.getBoundingClientRect().bottom <= r.getBoundingClientRect().bottom + 1; })()"))
            if "--shot" in sys.argv:
                import base64
                Path(sys.argv[-1] + f"many{size}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
        for size, height in ((18, 540), (18, 480), (14, 480)):
            room.resize(1024, height)
            desk.js(f"document.documentElement.style.setProperty('--app-font-size', '{size}px')")
            time.sleep(.3)
            rows = desk.js("[...document.querySelectorAll('.side-list')].filter(l => l.querySelector('.side-item')).map(l => l.querySelector('.side-rows').clientHeight - l.querySelector('.side-item').offsetHeight)")
            check(f"one full row in a low window, {size} px, height {height}", rows and min(rows) >= 0, rows)
            check("Settings stays in sight", desk.js(f"{seen}('#settings-toggle')"))
            for s in ("#side-job .side-more", "#side-workspace .side-more"):
                desk.js(f"document.querySelector({s!r}).scrollIntoView({{block: 'center'}})")
                check(f"{s} can be reached", desk.js(f"{seen}({s!r})"))
    print("font_sizes: all passed")


if __name__ == "__main__":
    main()
