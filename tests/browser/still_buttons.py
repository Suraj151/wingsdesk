"""What a person is about to press stays where it is while the rest of a window arrives.

A window opens at once and some of its lists come a moment later. With a slow server the place of every button and field is
taken in each frame, from the first one the window is painted in until everything has come: none of them moves.
Run: ../../.tools/desktop-qt/bin/python still_buttons.py [--only WINDOW] [--shots FOLDER]
"""
import base64
import json
import subprocess
import sys
import time
from pathlib import Path

from live_harness import ROOT, LiveRoom
from page_tools import check, finish
from panel_tools import Agent, Desk

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

ONLY = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
# People and invitations of the network, and answers that take their time, each another one.
PAGE = """
window.slow = 0; window.away = 0;
window.people = [{id:'a',name:'asha',device:'office',known:true,unsure:null},{id:'c',name:'ravi',device:'desk',unsure:'similar'},{id:'d',name:'Ravi',device:'lab',unsure:'similar'}];
window.near = {name:'maya',visible:true,device:'',known:[],blocked:[],incoming:[],outgoing:[]};
const real = window.fetch;
const answer = async (url, opts) => {
    const path = String(url).replace(location.origin, '');
    if (path === '/api/shared/preview') return Response.json({channel: 'garden', owner: 'ravi'});
    if (path === '/api/shared/name') return Response.json({available: false, reason: 'taken', suggestion: 'maya2'});
    if (!path.startsWith('/api/nearby')) return real(url, opts);
    if (path.endsWith('/name')) return Response.json({available: false, reason: 'taken', suggestion: 'maya2'});
    return Response.json(path.includes('/people') ? {people} : near);
};
window.fetch = async (url, opts) => {
    if (!slow || !String(url).replace(location.origin, '').startsWith('/api/')) return answer(url, opts);
    away++;
    try {
        const wait = slow * (1 + (away % 3) / 2);
        await new Promise(r => setTimeout(r, wait));
        return await answer(url, opts);
    } finally { away--; }
};
// The place of everything that can be pressed or typed in, in every frame.
window.watchPlaces = root => {
    const first = new Map(), moved = new Map(), name = e => (e.getAttribute('aria-label') || e.textContent || e.placeholder || e.id || e.className || e.tagName).trim().replace(/\\s+/g, ' ').slice(0, 40);
    let frames = 0, on = true;
    const look = () => {
        const box = document.querySelector(root);
        if (box) {
            frames++;
            for (const e of box.querySelectorAll('button, input, select, textarea, a[href], summary, [role=button]')) {
                if (!e.checkVisibility({visibilityProperty: true})) { first.delete(e); continue; }
                const r = e.getBoundingClientRect(), was = first.get(e);
                if (!r.width) continue;
                if (!was) { first.set(e, [r.left, r.top, frames]); continue; }
                const by = Math.max(Math.abs(r.left - was[0]), Math.abs(r.top - was[1]));
                if (by > 1 && by > (moved.get(name(e))?.[0] || 0)) moved.set(name(e), [Math.round(by), frames, was[2]]);
            }
        }
        if (on) requestAnimationFrame(look);
    };
    look();
    window.places = () => { on = false; return {frames, seen: [...first.keys()].map(name), moved: Object.fromEntries(moved)}; };
};
"""


class Still:
    def __init__(self, desk, room):
        self.desk, self.room, self.js, self.channel, self.incoming = desk, room, desk.js, "general", []

    def fresh(self):
        """As after the start of the app: nothing of the window was seen before."""
        self.desk.reload()
        self.desk.go(self.channel)
        self.desk.wait("Shared.canJoin() && !!Shared.nearby", "ready", 200)
        if self.incoming:
            self.js(f"near.incoming = {json.dumps(self.incoming)}; Shared.nearby.refresh(); 0")
            self.desk.wait("!document.querySelector('#nearby-inbox').hidden", "invitations have come", 100)

    def shot(self, name):
        if SHOTS:
            (SHOTS / f"{name}.png").write_bytes(base64.b64decode(self.room.call("Page.captureScreenshot", format="png")["data"]))

    def window(self, name, root, opening, needs="true", close=None, sizes=((1280, 800), (375, 640)), slow=500):
        """Opens it by `opening` and looks until `needs` is true, nothing is asked for any more and it was calm for a while."""
        if ONLY and ONLY != name:
            return
        for width, height in sizes:
            self.room.resize(width, height)
            for theme in ("dark", "light"):
                self.fresh()
                self.js(f"document.documentElement.dataset.theme = {json.dumps(theme)}")
                time.sleep(.3)
                what = f"{name}, {width} x {height}, {theme}"
                self.js(f"window.slow = {slow}; watchPlaces({json.dumps(root)}); {opening}; 0")
                self.desk.wait(f"!!document.querySelector({json.dumps(root)})", f"{what}: open", 100)
                time.sleep(.15)
                self.shot(f"{name}-{width}-{theme}-first")
                self.desk.wait(needs, f"{what}: everything has come", 200)
                end, calm = time.time() + 8, time.time()
                while time.time() < end and time.time() - calm < .6:  # one answer can lead to the next question
                    if self.js("away"):
                        calm = time.time()
                    time.sleep(.05)
                got = self.js("places()")
                self.shot(f"{name}-{width}-{theme}-last")
                self.js("window.slow = 0")
                check(f"{what}: {len(got['seen'])} buttons and fields stay in their places in {got['frames']} frames", got["frames"] > 20 and got["seen"] and not got["moved"], got["moved"] or got)
                if close:
                    self.js(close)
                else:
                    self.desk.key("Escape")
                self.desk.wait(f"!document.querySelector({json.dumps(root)})?.checkVisibility({{visibilityProperty: true}})", f"{what}: closed", 100)
        self.room.resize(1280, 800)
def main():
    with LiveRoom(1280, 800) as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source=PAGE)
        desk = Desk(room)
        desk.open()
        still = Still(desk, room)
        Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Shared.canHost() && Shared.agentsIn().length === 2", "host with two agents")
        desk.js("ws.send(JSON.stringify({type: 'update_settings', data: {username: 'maya'}}))")
        for name in ("plain", "team"):
            desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
            desk.wait(f"channelList.includes('{name}')", f"#{name}")
        desk.wait("username === 'maya'", "named")
        # A shared channel with three open invites.
        desk.js("""(async () => { for (const uses of [1, 5, 10]) { const r = await fetch('/api/sharing/team/invites', {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'},
            body: JSON.stringify({uses, expires_in: 86400, agents: ['claude']})}); if (!r.ok) throw new Error(await r.text()); } })()""")
        desk.reload()
        desk.wait("!!Shared.host('team')", "shared", 400)
        desk.go("team")
        project = (room.tmp / "pump").resolve()
        project.mkdir()
        (project / "main.c").write_text("int main(void) { return 0; }\n")
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        for path, body in (("jobs", {"title": "Pump", "body": "Fix the pump", "channel": "team", "created_by": "maya"}),
                           ("workspaces?channel=team", {"name": "pump"}),
                           ("rules/book", {"text": "Test before you say done", "reason": "", "all": False, "channels": ["team"]})):
            got = desk.js("""fetch('/api/%s', {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: JSON.stringify(%s)}).then(async r => [r.status, await r.text()])""" % (path, json.dumps(body)))
            assert got[0] < 300, (path, got)
            if path.startswith("workspaces"):
                workspaces.link(room.tmp / "data", json.loads(got[1])["link_id"], project)
        still.channel = "team"
        invite = "document.querySelector('#invite-btn').click()"
        still.window("invite", "#invite-dialog", invite, "/Open invites/.test(document.querySelector('#invite-dialog').innerText) && document.querySelectorAll('.nearby-results .member-row').length === 3")
        # What a press adds to the lower part grows upwards: the button is still under the pointer for the next press.
        if not ONLY or ONLY == "invite":
            for width, height in ((1280, 800), (375, 640)):
                room.resize(width, height)
                still.fresh()
                desk.js("copyChatContent = async () => {}; " + invite + "; 0")
                place = "(e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; })(document.querySelector('#invite-dialog .primary'))"
                desk.wait("/Open invites/.test(document.querySelector('#invite-dialog').innerText)", "the list has come", 200)
                before = desk.js(place)
                desk.click(("#invite-dialog button", "Change"))
                check(f"{width}: the limits open above the button", desk.js(place) == before and desk.sees("#invite-dialog .invite-options select"), [before, desk.js(place)])
                desk.click("#invite-dialog .primary")
                desk.wait("/Copy it again/.test(document.querySelector('#invite-dialog .primary').textContent)", "copied", 200)
                check(f"{width}: the button for the next copy is where the first one was", desk.js(place) == before and desk.sees(("#invite-dialog button", "Make another code")), [before, desk.js(place)])
                still.shot(f"invite-copied-{width}")
                desk.key("Escape")
            room.resize(1280, 800)
        still.window("members", "#members-dialog", "document.querySelector('#members-btn').click()", "!!document.querySelector('#members-dialog .member-row')")
        for name, button, root in (("workspaces", "#changes-toggle", "#changes-panel"), ("rules", "#rules-toggle", "#rules-panel"), ("jobs", "#jobs-toggle", "#jobs-panel"), ("pins", "#pins-toggle", "#pins-panel")):
            still.window(name, root, f"document.querySelector('{button}').click()", close="closePages()")
        still.window("settings", "#settings-dialog", "document.querySelector('#settings-toggle').click()")
        still.channel = "plain"
        still.window("invite-first", "#invite-dialog", invite, "document.querySelectorAll('.nearby-results .member-row').length === 3")
        still.window("join", "#join-dialog", "document.querySelector('#channel-sidebar-add').click(); document.querySelectorAll('#channel-add-menu button')[1].click()", "!!document.querySelector('#join-dialog .nearby-card')")
        still.window("join-code", "#join-dialog", "document.querySelector('#channel-sidebar-add').click(); document.querySelectorAll('#channel-add-menu button')[1].click(); { const i = document.querySelector('#join-dialog input'); i.value = 'abc'; i.dispatchEvent(new Event('input', {bubbles: true})); }",
                     "/Use maya2/.test(document.querySelector('#join-dialog').innerText)")
        still.window("new-channel", "#new-shared-dialog", "document.querySelector('#channel-sidebar-add').click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
        still.incoming = [{"id": "x", "name": "ravi", "device": "desk", "channel": "garden", "state": "open"}, {"id": "y", "name": "asha", "device": "office", "channel": "kitchen", "state": "open"}]
        still.window("invitations", "#nearby-dialog", "document.querySelector('#nearby-inbox button').click()", "document.querySelectorAll('#nearby-dialog input[type=checkbox]').length >= 1")
        still.incoming = []
        still.window("about", "dialog.help-dialog[open]", "[...document.querySelectorAll('.help-item')].find(b => /About/.test(b.textContent))?.click()")
        still.window("updates", "dialog.help-dialog[open]", "[...document.querySelectorAll('.help-item')].find(b => /update/i.test(b.textContent))?.click()")
        check("no page errors", not desk.js("__errors"), desk.js("__errors"))
    finish("still_buttons")


if __name__ == "__main__":
    main()
