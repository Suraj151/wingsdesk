"""Asking again always arrives: after a no, after End, after the time ran out and after the person took it back. And a press on a
button counts, also when the list is drawn again while the button is down.

Two real installations, every answer about workspaces slowed down. Run: python ask_again.py [--rounds N] [--only lock,small,press,access,system,terminal,terminal-end]
"""
import json
import sqlite3
import sys
import time

from live_harness import LiveRoom
from system_rooms import DIALOG, LIST, api, begin, card, click, give, ok, panel, pick, workspace

ROUNDS = int(sys.argv[sys.argv.index("--rounds") + 1]) if "--rounds" in sys.argv else 5
ONLY = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else ["lock", "small", "press", "access", "system", "terminal"]
PACE = 8  # seconds a round takes at least: faster than any person the app says "Too many requests at once"
ASKS = "document.querySelector('#workspace-asks')"
REQUEST = "document.querySelector('.terminal-request[open]')"
SLOW = """(() => { const real = fetch; window.fetch = async (u, o) => {
    if (/api.(workspace-use|workspaces)/.test(String(u))) await new Promise(r => setTimeout(r, 50 + Math.random() * 450));
    return real(u, o); }; })()"""
ASK, SYSTEM, TERMINAL = "Ask for access", "Ask for full system access", "Ask for terminal access"


def button(within, text):
    return f"[...({within})?.querySelectorAll('button') || []].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}}))"


def held_press(page, within, text, redraw, hold=.6):
    """Down on the button, the list is drawn again, up: as slow as a finger can be. -> what the page saw"""
    page.wait(f"!!{button(within, text)}", "button " + text, 600)
    x, y, hit = page.js(f"""(() => {{ const b = {button(within, text)}; b.scrollIntoView({{block: 'center'}}); const r = b.getBoundingClientRect();
        const x = r.x + r.width / 2, y = r.y + r.height / 2; window.__clicked = 0;
        document.addEventListener('click', e => {{ if (e.target.closest('button')?.textContent === {json.dumps(text)}) __clicked++; }}, {{capture: true, once: true}});
        return [x, y, b.contains(document.elementFromPoint(x, y))]; }})()""")
    ok(f"“{text}” can be reached", hit, (x, y))
    page.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
    redraw() if callable(redraw) else page.js(redraw)
    time.sleep(hold)
    page.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
    time.sleep(.1)
    ok(f"the press on “{text}” counts, though the list was drawn again", page.js("__clicked") == 1)


with LiveRoom() as maya, LiveRoom() as ben:
    begin(maya, {"ben": ben})
    if "press" in ONLY:
        workspace(maya, "depot")
    workspace(maya, "shop")
    SHOP = card("shop")
    for page in (maya, ben):
        page.js(SLOW)
    panel(ben)

    def asked(what):
        maya.wait(f"!!({ASKS})?.innerText.includes('ben ')", what, 400)

    def answered(what):
        maya.wait(f"!({ASKS})?.innerText.includes('ben ')", what, 400)

    def allow(level):
        click(maya, "Choose access…", ASKS)
        maya.wait(f"!!{DIALOG}", "the access window", 400)
        pick(maya, level)
        click(maya, "Allow", DIALOG)

    def rounds(name, step):
        for n in range(ROUNDS):
            began = time.time()
            step(f"{name}, round {n + 1}")
            time.sleep(max(0, PACE - (time.time() - began)))
        ok(f"{name}: {ROUNDS} of {ROUNDS} arrived", True)

    def sent():
        return ben.js("__sent")

    def state(text=ASK):
        """What the button says and whether it takes a click. The two always go together."""
        return ben.js(f"""(() => {{ const b = [...({SHOP}).querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)});
            if (!b) return null; const busy = getComputedStyle(b, '::after').content.includes('Working');
            return [b.disabled || !!b.dataset.waiting, busy]; }})()""")

    if "lock" in ONLY:
        ben.js("""(() => { const real = fetch; window.__sent = 0; window.__mode = ''; window.fetch = async (u, o) => {
            if (!String(u).endsWith('/workspace-use/ask')) return real(u, o);
            __sent++;
            if (__mode === 'fail') { await new Promise(r => setTimeout(r, 300)); return new Response('{"detail": "Not now."}', {status: 503}); }
            if (__mode === 'gone') { await new Promise(r => setTimeout(r, 300)); throw new TypeError('Failed to fetch'); }
            if (__mode === 'before') await new Promise(r => setTimeout(r, 1500));
            const got = await real(u, o);
            if (__mode === 'after') await new Promise(r => setTimeout(r, 4000));
            return got; }; })()""")
        for mode in ("fail", "gone"):
            ben.js(f"__mode = '{mode}'; __sent = 0")
            click(ben, ASK, SHOP)
            ok(f"{mode}: the locked button says that it works", state() == [True, True], state())
            ben.wait("document.body.innerText.includes(" + ("'Not now.'" if mode == "fail" else "'be reached'") + ")", "the reason", 200)
            ben.wait(f"!!{button(SHOP, ASK)} && !{button(SHOP, ASK)}.disabled", "free again", 100)
            ok(f"{mode}: afterwards it has its words and takes a click", state() == [False, False] and sent() == 1, (state(), sent()))
        ben.js("__mode = 'before'; __sent = 0")
        click(ben, ASK, SHOP)
        ben.js("Workspaces.refresh()")
        for _ in range(8):
            time.sleep(.12)
            ok("slow: drawn again while it runs, the button stays locked and says so", state() == [True, True], state())
            ben.js(f"{button(SHOP, ASK)}.click()")
        asked("the slow request")
        ok("slow: many clicks sent one request", sent() == 1, sent())
        ben.js("__mode = 'after'; __sent = 0")
        click(maya, "Decline", ASKS)
        ben.wait(f"({SHOP}).innerText.includes('denied')", "the no", 400)
        # another state while the old answer is still on its way
        click(ben, SYSTEM if ben.js(f"!!{button(SHOP, SYSTEM)}") else ASK, SHOP)
        asked("asked with a late answer")
        ben.js("closePages()")
        time.sleep(.3)
        panel(ben)
        click(maya, "Choose access…", ASKS)
        maya.wait(f"!!{DIALOG}", "the access window", 400)
        pick(maya, "Read only")
        click(maya, "Allow", DIALOG)
        ben.wait(f"({SHOP}).innerText.includes('Open files')", "the answer", 200)
        ok("late: the new state is free before the old answer came", state(SYSTEM) == [False, False], state(SYSTEM))
        for _ in range(12):
            time.sleep(.4)
            ok("late: the old answer locks and changes nothing", state(SYSTEM) == [False, False], state(SYSTEM))
        # more requests than the app allows in a minute: what is on the page stays there
        ben.js("""(() => { const real = fetch; window.__full = true; window.fetch = async (u, o) => __full && String(u).includes('/api/workspace-use?')
            ? new Response('{"detail": "Too many requests at once."}', {status: 429}) : real(u, o); })()""")
        ben.js("Workspaces.refresh()")
        time.sleep(1.5)
        ok("too many requests: the cards stay", state(SYSTEM) == [False, False], state(SYSTEM))
        ben.js("__full = false")
        # the other computer does not answer: Cancel gives the button back
        ben.js("__mode = ''; __sent = 0")
        ben.call("Network.enable")
        ben.call("Network.emulateNetworkConditions", offline=False, latency=16000, downloadThroughput=-1, uploadThroughput=-1)
        click(ben, SYSTEM, SHOP)
        ben.wait("!!document.querySelector('.app-still')", "Still working", 700)
        ok("no answer: locked and says so", state(SYSTEM) == [True, True], state(SYSTEM))
        click(ben, "Cancel", "document.querySelector('.app-still')")
        ben.call("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        ben.wait(f"!!{button(SHOP, SYSTEM)} && !{button(SHOP, SYSTEM)}.disabled || ({SHOP}).innerText.includes('Waiting')", "free after Cancel", 200)
        ok("no answer: after Cancel nothing stays locked", state(SYSTEM) in (None, [False, False]), state(SYSTEM))
        maya.js("closePages()")
        ben.wait(f"({SHOP}).innerText.includes('Waiting for maya')", "the request had left before Cancel: the card says so", 900)
        asked("the cancelled one arrived")
        click(maya, "Decline", ASKS)
        answered("answered after Cancel")
        panel(maya)
        click(maya, "Remove access", SHOP)
        maya.js("closePages()")

    if "small" in ONLY:
        for width, height in ((1280, 800), (360, 740)):
            ben.resize(width, height)
            panel(ben)
            for n in range(3):
                click(ben, ASK, SHOP)
                asked(f"asked at {width}x{height}")
                click(maya, "Decline", ASKS)
                answered(f"answered at {width}x{height}")
                ben.wait(f"!!{button(SHOP, ASK)} && !{button(SHOP, ASK)}.disabled", "the button is back", 300)
                at = ben.js(f"""(() => {{ const b = {button(SHOP, ASK)}; b.scrollIntoView({{block: 'center'}}); const r = b.getBoundingClientRect();
                    return [b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)), r.x >= 0 && r.right <= innerWidth && r.y >= 0 && r.bottom <= innerHeight, Math.round(r.x), Math.round(r.y), innerWidth, innerHeight]; }})()""")
                ok(f"{width}x{height}: after a no the button is in view and nothing lies over it", at[0] and at[1], at)
        ben.resize(1280, 800)
        panel(ben)

    if "press" in ONLY:
        held_press(ben, SHOP, ASK, "Workspaces.refresh()")
        asked("the request of the held press")
        held_press(maya, ASKS, "Decline", lambda: click(ben, ASK, card("depot")), 1.5)  # another request comes at that moment
        maya.wait(f"!({ASKS}).innerText.includes('workspace shop') && ({ASKS}).innerText.includes('depot')", "the first is declined, the other waits", 400)
        click(maya, "Decline", ASKS)
        answered("declined with a held press")
        ben.js("document.querySelector('#members-btn').click()")
        held_press(ben, "document.querySelector('#members-dialog')", ben.js("[...document.querySelectorAll('#members-dialog .shared-list button, #members-dialog button')].filter(b => b.checkVisibility() && /^(Ask to use|Ask again|Add|Manage)$/.test(b.textContent))[0].textContent"),
                   "document.querySelector('#members-dialog').redraw()")
        ben.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); document.querySelector('#members-btn').click()")
        click(ben, "Ask to use", "document.querySelector('#members-dialog')")
        AGENTS = "document.querySelector('#agent-requests')"
        maya.wait(f"({AGENTS}).innerText.includes('ben wants to use')", "the agent's request", 400)
        # A second person asks for the agent while the button is down (their request is put into what the server says).
        more = """(async () => { const real = fetch; window.fetch = async (u, o) => { const got = await real(u, o);
            if (!/api.sharing/.test(String(u)) || (o?.method || 'GET') !== 'GET') return got;
            const data = await got.clone().json().catch(() => null), text = JSON.stringify(data);
            const add = x => { if (x && typeof x === 'object') { if (Array.isArray(x.requests) && x.requests.length === 1) x.requests.push({...x.requests[0], id: 'another', member: 'cleo'}); Object.values(x).forEach(add); } };
            add(data); return new Response(JSON.stringify(data), {status: got.status}); }; handleServerEvent({type: 'sharing_changed'}); })()"""
        held_press(maya, AGENTS, "Allow" if maya.js(f"!!{button(AGENTS, 'Allow')}") else maya.js(f"({AGENTS}).querySelector('button').textContent"), more, 1)
        ben.js("document.querySelectorAll('dialog[open].shared-confirm').forEach(d => d.close()); closePages()")
        panel(ben)

    if "access" in ONLY:
        def declined(what):
            click(ben, ASK, SHOP)
            asked("asked: " + what)
            click(maya, "Decline", ASKS)
            answered("answered: " + what)
        rounds("access, after a no", declined)
        panel(maya)

        def removed(what):
            click(ben, ASK, SHOP)
            maya.js("closePages()")
            asked("asked: " + what)
            allow("Read only")
            answered("given: " + what)
            panel(maya)
            click(maya, "Remove access", SHOP)
        rounds("access, after it was taken back", removed)
        maya.js("closePages()")

    if "system" in ONLY:
        click(ben, ASK, SHOP)
        asked("the first request")
        allow("Read only")
        answered("the first request is answered: its line is gone")  # or Decline below would press the button of this one

        def declined(what):
            click(ben, SYSTEM, SHOP)
            asked("asked: " + what)
            click(maya, "Decline", ASKS)
            answered("answered: " + what)
        rounds("full system access, after a no", declined)

        def ended(what):
            click(ben, SYSTEM, SHOP)
            maya.js("closePages()")
            asked("asked: " + what)
            give(maya)
            panel(maya)
            click(maya, "End access", SHOP)
        rounds("full system access, after End", ended)

        def ran_out(what):
            click(ben, SYSTEM, SHOP)
            maya.js("closePages()")
            asked("asked: " + what)
            give(maya, 1)
            ben.wait(f"({SHOP})?.innerText.includes('Full system access')", "held: " + what, 400)
            with sqlite3.connect(next((maya.tmp / "data").rglob("workspaces.sqlite3")), timeout=10) as db:  # its minute is over now
                db.execute("UPDATE system_grants SET until=? WHERE ended IS NULL", (time.time() - 1,))
        rounds("full system access, after its time", ran_out)

        def taken_back(what):
            click(ben, SYSTEM, SHOP)
            asked("asked: " + what)
            row = next(w for w in api(ben, "/api/workspace-use?channel=" + ben.js("activeChannel"))["workspaces"] if w["name"] == "shop")
            api(ben, "/api/workspace-use/system-end", dict(channel=ben.js("activeChannel"), workspace=row["id"], member=row["copies"][0]["member"], side="held"))
            answered("taken back: " + what)
        rounds("full system access, after it was taken back", taken_back)

    if "terminal" in ONLY or "terminal-end" in ONLY:
        def terminal(what, then):
            click(ben, TERMINAL, SHOP)
            maya.wait(f"!!{REQUEST}", "asked: " + what, 600)
            then()
            for page in (maya, ben):
                page.wait(f"!{REQUEST}", "closed: " + what, 600)
        if "terminal" in ONLY:
            rounds("terminal, after a no", lambda what: terminal(what, lambda: click(maya, "Decline", REQUEST)))
            rounds("terminal, after it was taken back", lambda what: terminal(what, lambda: ben.js(f"{REQUEST}.dispatchEvent(new Event('cancel', {{cancelable: true}}))")))

        def session(what):
            def allow_and_end():
                click(maya, "Allow session", REQUEST)
                panel(maya)
                end = f"[...({SHOP})?.querySelectorAll('button') || []].find(b => /terminal.*End access$/.test(b.textContent))"
                maya.wait(f"!!{end} && !{REQUEST}", "running: " + what, 900)
                click(maya, maya.js(end + ".textContent"), SHOP)
                maya.js("closePages()")
            terminal(what, allow_and_end)
        rounds("terminal, after End", session)
    print("Asking again: passed")
