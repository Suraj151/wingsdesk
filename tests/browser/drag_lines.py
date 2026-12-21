"""Every dividing line follows the pointer, and what it divides moves with it in every frame, also without a rest.

All five lines: left panel, page beside the chat, workspace window, its file list, its list of changes. While one is
dragged it lights up as a thin line, while the part to take hold of stays as wide as it was; Escape brings the old size
back; letting go counts without a last move; a click changes nothing; and a line that is taken away during the drag leaves
nothing behind.
"""
import sys, time
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

bad = []
def check(name, ok, more=""):
    print(("ok: " if ok else "BAD: ") + name, "" if ok else more, flush=True)
    if not ok: bad.append(name)

with LiveRoom(1440, 860) as room:
    desk = Desk(room); desk.open(); js, wait = desk.js, desk.wait
    folder = nested(room.tmp); (folder / 'hello.txt').write_text('hello')
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST', headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")

    def mouse(kind, x, y):
        room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1, buttons=int(kind != "mouseReleased"))
    def key(name):
        for kind in ("keyDown", "keyUp"): room.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=27)
    def at(grip): return js(f"(r=>[r.x+r.width/2,r.y+r.height/2])(document.querySelector({grip!r}).getBoundingClientRect())")
    def frame(): js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))).then(() => 1)")
    clean = "!document.querySelector('.dragging') && !document.documentElement.classList.contains('line-dragged')"

    def one(name, grip, size, by, down=False):
        """`size`: the JS number that the line changes, `by`: pixels that are inside its limits."""
        px = lambda: js(size)
        def to(x, y, d): return (x, y + d) if down else (x + d, y)
        x, y = at(grip); first = px()
        mouse("mousePressed", x, y); mouse("mouseReleased", x, y)
        check(f"{name}: a click changes nothing", px() == first and js(clean), (first, px()))
        mouse("mousePressed", x, y)
        off, sizes = [], []
        for i in range(1, 21):  # there, back, and there again, without a rest
            d = by * (i if i <= 10 else 20 - i) / 10 or by / 10
            p = to(x, y, d); mouse("mouseMoved", *p); frame()
            off.append(abs(at(grip)[down] - p[down])); sizes.append(px())
        check(f"{name}: the line is under the pointer at every step", max(off) <= 2, off)
        check(f"{name}: and the page beside it moves with every step", all(abs(a - b) >= 1 for a, b in zip(sizes[:19], sizes[1:19])) and
              abs(abs(sizes[9] - first) - abs(by)) <= 6, (first, sizes))
        look = js(f"(g => [getComputedStyle(g).backgroundSize, parseFloat(getComputedStyle(g, '::before').height), g.offsetWidth, g.offsetHeight])(document.querySelector({grip!r}))")
        check(f"{name}: it lights up 3 pixels wide, and 6 or more can be taken hold of", (look[1] == 3 if down else look[0].startswith("3px")) and min(look[2:]) >= 6, look)
        p = to(x, y, by); mouse("mouseMoved", *p); frame()
        rest = px(); key("Escape")
        check(f"{name}: Escape brings the old size back", abs(px() - first) <= 1 and js(clean), (first, rest, px()))
        mouse("mouseMoved", *to(x, y, by / 2)); mouse("mouseReleased", *to(x, y, by / 2))
        check(f"{name}: and the drag is over", abs(px() - first) <= 1, (first, px()))
        x, y = at(grip); p = to(x, y, by)
        mouse("mousePressed", x, y); mouse("mouseMoved", *p); mouse("mouseReleased", *p)
        after = at(grip)
        check(f"{name}: let go at once, it stands there", abs(after[down] - p[down]) <= 6 and abs(px() - rest) <= 1 and js(clean), (after, p, rest, px()))
        mouse("mousePressed", *after); mouse("mouseReleased", *to(*after, -by / 2))
        check(f"{name}: let go elsewhere without any move, it stands there", abs(at(grip)[down] - to(*after, -by / 2)[down]) <= 6, at(grip))
        x, y = at(grip); held = px()
        mouse("mousePressed", x, y); mouse("mouseMoved", *to(x, y, by / 2)); js(f"document.querySelector({grip!r}).style.display='none'"); time.sleep(.1)
        check(f"{name}: hidden during a drag, it leaves nothing", js(clean))
        mouse("mouseReleased", *to(x, y, by / 2)); js(f"document.querySelector({grip!r}).style.display=''")
        check(f"{name}: and the size stays", abs(px() - held) <= 1, (held, px()))
        after = at(grip)
        far = to(x, y, -5000); mouse("mousePressed", *after); mouse("mouseMoved", *far); frame()
        seen = at(grip); mouse("mouseReleased", *far)
        now = at(grip)
        check(f"{name}: at its limit the line shows where it will stand", abs(seen[down] - now[down]) <= 6, (seen, now))
        x, y = now
        mouse("mousePressed", x, y); mouse("mouseMoved", *to(x, y, by))
        js(f"window.gone=document.querySelector({grip!r}); window.spot=[gone.parentNode,gone.nextSibling]; gone.remove()")
        mouse("mouseMoved", *to(x, y, by)); mouse("mouseReleased", *to(x, y, by))
        check(f"{name}: taken away during a drag, it leaves nothing", js(clean))
        js("spot[0].insertBefore(gone, spot[1]?.isConnected ? spot[1] : null)")

    one("left panel", "#channel-sidebar-grip", "document.querySelector('#channel-sidebar').offsetWidth", 90)
    check("dragged far left, the panel is folded", js("LeftRail.folded()"))
    x, y = at("#channel-sidebar-grip")
    mouse("mousePressed", x, y); mouse("mouseMoved", x + 200, y); mouse("mouseReleased", x + 200, y)
    check("dragged wider, it is open again", not js("LeftRail.folded()") and abs(js("document.querySelector('#channel-sidebar').offsetWidth") - 252) <= 4,
          js("document.querySelector('#channel-sidebar').offsetWidth"))
    width = js("document.querySelector('#channel-sidebar').offsetWidth")
    check("the width is remembered", js("+localStorage.getItem('wingsdesk-channel-sidebar-w') || Object.entries(localStorage).filter(([k])=>/sidebar.*w/i.test(k)).map(e=>+e[1]).find(Boolean)") == width)

    js("localStorage.setItem('wingsdesk-page-beside','1')"); room.call("Page.reload"); time.sleep(1)
    wait("window.Tags && window.pageButton && document.querySelector('#page-grip') && !document.querySelector('#channel-sidebar').classList.contains('hidden')", "reloaded")
    js("pageButton('rules-panel', true)")
    wait("document.querySelector('#page-grip').offsetWidth > 0", "page beside the chat")
    one("page beside the chat", "#page-grip", "document.querySelector('#rules-panel').offsetWidth", -60)
    js("closePages()")

    wait("!!document.querySelector('#side-workspace .side-name')", "sidebar again")
    desk.click('#side-workspace .side-name'); open_file(room, 'hello.txt')
    one("file list", ".workspace-tree-divider", "document.querySelector('.workspace-tree-divider').previousElementSibling.offsetWidth", 80)
    one("list of changes", ".wt-split", "document.querySelector('.wt-split').previousElementSibling.offsetHeight", 90, down=True)
    js("[...document.querySelectorAll('dialog[open] button, .center-reader button')].find(b=>b.textContent==='Chat').click()")
    wait("document.querySelector('.workspace-grip').offsetWidth > 0", "chat beside the files")
    one("workspace window", ".workspace-grip", "document.querySelector('.workspace-grip').parentElement.offsetWidth", -50)

print("drag_lines:", "all passed" if not bad else f"{len(bad)} BAD: {bad}")
sys.exit(bool(bad))
