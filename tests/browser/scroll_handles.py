"""Every scrolling place shows only its handle: no shaded track, no arrows."""
import base64
import json
import os
import sys
from pathlib import Path
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

# A list that sets one of the two standard properties gets Chrome's own bar back.
OWN_BAR = """[...document.querySelectorAll('*')].filter(e=>{const s=getComputedStyle(e);
    return s.scrollbarWidth==='thin' || s.scrollbarColor!=='auto'}).map(e=>e.id||e.className||e.tagName)"""

with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp)
    for n in range(90):
        (folder / f"file{n:02}.txt").write_text("text\n" * 200)
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click('#side-workspace .side-name')
    open_file(room, 'file01.txt')
    wait("[...document.querySelectorAll('.wt-scroll')].filter(e=>e.scrollHeight>e.clientHeight+50).length===2", "two long lists")

    for look in ('', 'desktop'):
        js(f"document.documentElement.classList.toggle('desktop', {str(bool(look)).lower()})")
        for theme in ('dark', 'light'):
            js(f"document.documentElement.dataset.theme='{theme}'")
            assert js(OWN_BAR) == [], (look, theme, js(OWN_BAR))
            bars = js("""[...document.querySelectorAll('.wt-scroll')].map(e=>{
                const part=p=>getComputedStyle(e,'::-webkit-scrollbar'+p);
                return [e.offsetWidth-e.clientWidth, part('-track').backgroundColor, part('-thumb').backgroundColor]})""")
            for width, track, thumb in bars:
                assert width == (10 if look else 8), (look, theme, width)
                assert track == 'rgba(0, 0, 0, 0)', (look, theme, track)
                assert thumb != 'rgba(0, 0, 0, 0)', (look, theme, thumb)
            if os.environ.get("WD_SHOTS"):
                Path(os.environ["WD_SHOTS"], f"scroll-{look or 'browser'}-{theme}.png").write_bytes(
                    base64.b64decode(room.call("Page.captureScreenshot")["data"]))
    js("delete document.documentElement.dataset.theme")

    # The handle still works with the mouse, and so does the wheel.
    for n in (0, 1):
        box = f"document.querySelectorAll('.wt-scroll')[{n}]"
        js(f"{box}.scrollTop=0")
        x, y = js(f"(()=>{{const r={box}.getBoundingClientRect();return [r.right-4,r.top+8]}})()")
        for kind, dy, down in (("mousePressed", 0, 1), ("mouseMoved", 60, 1), ("mouseReleased", 60, 0)):
            room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y + dy, button="left", clickCount=1, buttons=down)
        wait(f"{box}.scrollTop>50", f"handle {n}")
        before = js(f"{box}.scrollTop")
        room.call("Input.dispatchMouseEvent", type="mouseWheel", x=x - 80, y=y + 40, deltaX=0, deltaY=120)
        wait(f"{box}.scrollTop>{before}", f"wheel {n}")

    # The approvals page stands alone and has a style sheet of its own.
    owner = js("(css=>{const f=document.createElement('iframe'); document.body.append(f); const d=f.contentDocument,"
               " sheet=new f.contentWindow.CSSStyleSheet(); sheet.replaceSync(css); d.adoptedStyleSheets=[sheet];"
               " const p=d.createElement('pre'); p.textContent='line\\n'.repeat(99); d.body.append(p);"
               " const part=n=>f.contentWindow.getComputedStyle(p,'::-webkit-scrollbar'+n).backgroundColor;"
               " const r=[p.offsetWidth-p.clientWidth, part('-track'), part('-thumb')]; f.remove(); return r})("
               + json.dumps((ROOT / "static" / "owner.css").read_text()) + ")")
    assert owner[0] == 10 and owner[1] == 'rgba(0, 0, 0, 0)' != owner[2], owner
    print('scroll handles passed')
