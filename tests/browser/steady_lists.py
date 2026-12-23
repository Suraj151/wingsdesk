"""A # or @ list that is open beside a field of its own must not move the buttons under the mouse when it closes.

steady_under_mouse covers the pages. These lists are only made inside a file discussion or a dialog: the # list is lent to
the field (Tags.borrow) and the @ list belongs to the discussion. Pressing a button takes the cursor out of the field and
the lists close; if they took room, the button jumps away before the mouse is let go and the click is lost.
Each case: open the list, press the button for a usual click (130 ms) and for a slow one (450 ms), and the click must land.
Run: ../../.tools/desktop-qt/bin/python steady_lists.py
"""
import base64
import json
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk

failed = []
SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None


def check(name, ok, detail=""):
    print(("ok: " if ok else "FAIL: ") + name + ("" if ok else f" ({detail})"), flush=True)
    if not ok:
        failed.append(name)


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    room.resize(900, 760)
    js = desk.js
    js(r"""(async () => {
        await import('/static/live-people.js');
        await import('/static/file-feedback.js');
        const link = document.createElement('link');
        link.rel = 'stylesheet'; link.href = '/static/live.css'; document.head.append(link);
        const mod = await import('/static/code-editor.js?v=10');
        const surface = document.createElement('div');
        surface.style.cssText = 'position:fixed;inset:0;z-index:999;background:var(--bg);display:grid;grid-template-columns:1fr 380px';
        document.body.append(surface);
        const code = document.createElement('div');
        code.className = 'workspace-text code';
        window.side = document.createElement('div');
        side.style.cssText = 'min-height:0;overflow:auto;border-left:1px solid var(--border)';
        surface.append(code, side);
        window.ed = mod.mount(code, {path: 'cart.py', text: 'def total(items):\n    return sum(i.price for i in items)\n', readOnly: false, live: {client: 'b', version: 3}});
        const item = {id: 1, who: 'Ben', text: '@Maya Count the pieces too?', at: 1700000000, from: 22, to: 40, quote: 'return sum', answers: [], replies: []};
        const second = {id: 2, who: 'Maya', at: 1700000100, text: 'And the tax?', answers: [], replies: []};
        window.api = FileFeedback.open(side, {path: 'shop/cart.py', channel: activeChannel, items: [item, second], editor: ed,
            selection: () => ({from: 0, to: 0, version: 3}), mentions: () => [{name: 'Maya'}, {name: 'Max'}], send: async () => ({ok: true})});
        window.q = s => side.querySelector(s);
        window.__ready = true;
    })()""")
    desk.wait("window.__ready === true", "the discussion")
    # Every click is written down and stopped, so nothing is sent.
    js("""window.__got = []; addEventListener('click', e => { if (!window.__armed) return; __got.push(e.target); e.preventDefault(); e.stopImmediatePropagation(); }, true);
        window.__center = e => { const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; };
        window.__type = (f, text) => { f.focus(); f.value = text; f.setSelectionRange(text.length, text.length); f.dispatchEvent(new Event('input', {bubbles: true})); };""")

    def case(name, field, text, menu, target, hold):
        for _ in range(40):  # the # list has its entries once the page has asked for them
            js(f"__type({field}, {json.dumps(text)})")
            time.sleep(.15)
            shown = js(f"(m => !!m && m.checkVisibility({{visibilityProperty: true}}))({menu})")
            if shown:
                break
        if SHOTS and hold < .2:
            (SHOTS / (name.replace(" ", "_").replace(",", "").replace("#", "tag").replace("@", "at") + ".png")).write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
        check(f"{name}: the list is open", shown, js(f"document.activeElement?.outerHTML.slice(0, 80)"))
        x, y = js(f"window.__aimed = {target}; __got = []; __armed = true; __center(__aimed)")
        desk.mouse("mouseMoved", x, y)
        desk.mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)
        time.sleep(hold)
        desk.mouse("mouseReleased", x, y, button="left", clickCount=1)
        time.sleep(.1)
        js("__armed = false")
        got = js("__got.length ? (__got[0] === __aimed || __aimed.contains(__got[0]) ? '' : __got[0].tagName + '.' + __got[0].className) : 'no click at all'")
        check(f"{name}, held {int(hold * 1000)} ms: the click lands on the button", not got, got)

    js("Tags.load?.()")
    desk.wait("!!document.querySelector('#side-workspace, #channel-list')", "the left panel")
    MAIN, MAIN_SEND = "q('.file-feedback > form textarea')", "q('.file-feedback > form button[type=submit]')"
    x, y = js(f"__center({MAIN})")  # a real press first: a field focused by a script in a page without the focus gets no focus event
    desk.mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)
    desk.mouse("mouseReleased", x, y, button="left", clickCount=1)
    for hold in (.13, .45):
        case("discussion box, # list", MAIN, "#", "document.getElementById('tag-menu')", MAIN_SEND, hold)
        case("discussion box, @ list", MAIN, "@M", "q('.file-feedback > form .ff-menu')", MAIN_SEND, hold)
    js("[...side.querySelectorAll('.ff-header button')].find(b => b.textContent === 'Reply to thread' && b.checkVisibility({visibilityProperty: true})).click()")
    js("window.__reply = [...side.querySelectorAll('.ff-thread form')].find(f => !f.hidden)")
    desk.wait("!!__reply?.querySelector('textarea').checkVisibility({visibilityProperty: true})", "the reply box")
    REPLY = "__reply.querySelector('textarea')"
    for hold in (.13, .45):
        case("reply box, # list, Send", REPLY, "#", "document.getElementById('tag-menu')", "__reply.querySelector('button[type=submit]')", hold)
        case("reply box, # list, the next thread", REPLY, "#", "document.getElementById('tag-menu')", "[...side.querySelectorAll('.ff-header button')].filter(b => b.checkVisibility({visibilityProperty: true}) && (__reply.compareDocumentPosition(b) & 4)).at(0)", hold)
        case("reply box, @ list, the next thread", REPLY, "@M", "__reply.querySelector('.ff-menu')", "[...side.querySelectorAll('.ff-header button')].filter(b => b.checkVisibility({visibilityProperty: true}) && (__reply.compareDocumentPosition(b) & 4)).at(0)", hold)
    js("api.destroy(); ed.destroy(); side.parentNode.remove()")

    # The schedule dialog lends the # list to its message box.
    js("ScheduleEdit.open({id: 'x1', prompt: 'look', channel: activeChannel, refs: [], targets: ['claude'], interval_seconds: 3600, next_run: Date.now() / 1000 + 3600})")
    desk.wait("!!document.querySelector('.schedule-dialog textarea')", "the schedule dialog")
    for hold in (.13, .45):
        for button in ("Cancel", "Save"):
            case(f"schedule dialog, # list, {button}", "document.querySelector('.schedule-dialog textarea')", "look #", "document.getElementById('tag-menu')",
                 f"[...document.querySelectorAll('.schedule-dialog button')].find(b => b.textContent === '{button}')", hold)
    errors = js("__errors.splice(0)")
    check("no error on the page", not errors, errors[:3])

print("steady lists: " + ("all passed" if not failed else f"{len(failed)} failed"))
sys.exit(1 if failed else 0)
