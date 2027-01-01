"""Two or three real installations in one channel, for the tests of Full system access. No test of its own."""
import base64
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

from live_harness import ROOT

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
LIST, DIALOG = "document.querySelector('#workspace-list')", "document.querySelector('dialog.review-share[open]')"
SCREEN = "(document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-rows')?.innerText || '')"
zdot = tempfile.mkdtemp(prefix="wd-zdot-")
Path(zdot, ".zshrc").write_text("PS1='%1~ %# '\n")
os.environ["ZDOTDIR"] = zdot


def ok(name, value, detail=""):
    assert value, f"{name}: {detail}"
    print("ok:", name, flush=True)


def shot(page, name):
    if SHOTS:
        time.sleep(.3)
        (SHOTS / f"system-{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def picture(page, name):
    """The pictures of docs/images, in the default and the light theme: only with --docs."""
    if "--docs" not in sys.argv:
        return
    page.resize(1280, 960)
    page.wait("!document.querySelector('.toast')", "notices are gone", 600)
    before = page.js("document.documentElement.dataset.theme || ''")
    for theme in ("default", "light"):
        page.js(f"document.documentElement.dataset.theme = {json.dumps(theme)}; new Promise(r => setTimeout(r, 400))")
        (ROOT / "docs/images" / f"{name}-{theme}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))
    page.js(f"document.documentElement.dataset.theme = {json.dumps(before)}")
    page.resize(1280, 800)


def click(page, text, within="document"):
    """A trusted click, as the terminal's buttons need one. Not on a button that says it is working: that one takes no click."""
    find = f"[...({within})?.querySelectorAll('button') || []].find(b => b.textContent === {json.dumps(text)} && !b.disabled && b.checkVisibility({{visibilityProperty: true}}))"
    page.wait(f"!!{find}", "button " + text, 600)
    x, y = page.js(f"(() => {{ const b = {find}; b.scrollIntoView({{block:'center'}}); const r = b.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()")
    for event in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)


def says(page, text, what, within=LIST):
    page.wait(f"!!({within})?.innerText.includes({json.dumps(text)})", what, 600)
    print("ok:", what, flush=True)


def put(page, where, value):
    page.wait(f"!!document.querySelector({json.dumps(where)})", where)
    page.js(f"(e => {{ e.value = {json.dumps(value)}; e.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector({json.dumps(where)}))")


def panel(page):
    page.js("if (document.querySelector('#changes-panel').classList.contains('hidden')) document.querySelector('#changes-toggle').click()")


def chat(page):
    page.js("if (!document.querySelector('#changes-panel').classList.contains('hidden')) document.querySelector('#changes-toggle').click()")


def pick(page, title):
    page.js(f"[...{DIALOG}.querySelectorAll('label')].find(l => l.innerText.startsWith({json.dumps(title)})).querySelector('input').click()")


def ready(page):
    page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history", 400)


def card(name):
    return f"[...{LIST}.querySelectorAll('.workspace')].find(c => c.innerText.includes({json.dumps(name)}))"


def api(page, path, body=None):
    more = {"method": "POST" if body is not None else "GET", "headers": {"Content-Type": "application/json"}}
    if body is not None:
        more["body"] = json.dumps(body)
    return page.js(f"(o => {{ o.headers['X-Session-Token'] = SESSION_TOKEN; return fetch({json.dumps(path)}, o).then(r => r.json()); }})({json.dumps(more)})")


def workspace(page, name, channel="launch"):
    """A folder of this installation, tagged in the channel."""
    made = api(page, "/api/workspaces?channel=" + quote(channel, safe=""), {"name": name})
    path = (page.tmp / name).resolve()
    path.mkdir()
    (path / "README.md").write_text(name + "\n")
    workspaces.link(page.tmp / "data", made["link_id"], path)
    page.js("WorkspaceUse.load()")
    return path


def alive(agents):
    """The agents of these installations stay online: room -> (name, token)."""
    def beat():
        while True:
            for room, (name, key) in agents.items():
                try:
                    room.post(f"/api/heartbeat/{name}", {}, key)
                except Exception:
                    pass
            time.sleep(4)
    threading.Thread(target=beat, daemon=True).start()


def begin(maya, guests):
    """maya hosts #launch with their agent, the guests (name -> room) join it. -> agent of each installation"""
    agents = {maya: maya.register("claude"), **{room: room.register("codex") for room in guests.values()}}
    alive(agents)
    menu = """(() => { document.querySelector('#channel-add-menu')?.remove();
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click();
        return document.querySelectorAll('#channel-add-menu button').length === 3; })()"""
    for page in agents:
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        page.open_page()
        ready(page)
        page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        page.wait("Shared.canHost() && Shared.canJoin()", "sharing is known", 400)
        page.wait(menu, "add menu")
    maya.js("document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog input[value=claude]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    for name, room in guests.items():  # one invite each: it works once
        maya.js("window.__copied = ''; if (!document.querySelector('#invite-dialog')) document.querySelector('#invite-btn').click()")
        maya.wait("!!document.querySelector('#invite-dialog .primary')", "invite")
        maya.js("document.querySelector('#invite-dialog .primary').click()")
        maya.wait("!!window.__copied", "invite copied", 400)
        maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        room.js("document.querySelectorAll('#channel-add-menu button')[1].click()")
        put(room, "#join-dialog input", maya.js("__copied"))
        room.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
        put(room, "#join-dialog .shared-card ~ label input", name)
        room.js("document.querySelector('#join-dialog .primary').click()")
        room.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    return agents


def give(maya, minutes=None):
    """maya answers the waiting request with Full system access, by hand. No minutes: until ended."""
    click(maya, "Choose access…", "document.querySelector('#workspace-asks')")
    maya.wait(f"!!{DIALOG}", "the access window")
    pick(maya, "Full system access")
    if minutes:
        maya.js(f"(i => {{ i.value = {minutes}; i.dispatchEvent(new Event('input')); }})({DIALOG}.querySelector('input[type=number]'))")
    else:
        maya.js(f"{DIALOG}.querySelector('.workspace-system input[type=checkbox]').click()")
    maya.js("document.querySelector('.workspace-danger input').click()")
    click(maya, "Allow", DIALOG)
    maya.wait(f"!{DIALOG}", "given", 400)
