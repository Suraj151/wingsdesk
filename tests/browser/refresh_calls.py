"""How many calls to the host's app one change costs, and what the page shows when calls are refused or the connection breaks off.

Two real installations. A small hook in the host's process writes down each call of the member, and refuses calls while a file
says so (no code of the app is changed for it). Run: python refresh_calls.py [--only count,refused,...]
"""
import json
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HOOK = Path(tempfile.mkdtemp(prefix="wd-hook-"))
CALLS, REFUSE, LATE = HOOK / "calls", HOOK / "refuse", HOOK / "late"  # refuse: {"until": time, "say": Retry-After or null}; late: while it is
# there, the member's app hears of no letter with the sync, as on a slow connection
CALLS.write_text("")
(HOOK / "sitecustomize.py").write_text(f'''
import json, sys, threading, time
def hook():
    while not hasattr(sys.modules.get("wingsdesk.sharing.host"), "create_app") and not hasattr(sys.modules.get("wingsdesk.sharing.host"), "Host") \\
            or not hasattr(sys.modules.get("wingsdesk.sharing.work"), "HostedChannel"):
        time.sleep(.01)
    time.sleep(.2)
    Host, Hosted = sys.modules["wingsdesk.sharing.host"].Host, sys.modules["wingsdesk.sharing.work"].HostedChannel
    rate, run = Host.rate, Hosted.run
    def counted(self, member, action, limit, window=60):
        if action in ("look", "work"):
            try: refuse = json.loads(open({str(REFUSE)!r}).read())
            except (OSError, ValueError): refuse = None
            if refuse and time.time() < refuse["until"]:
                open({str(CALLS)!r}, "a").write(f"{{time.time()}} refused {{action}}\\n")
                from fastapi import HTTPException
                raise HTTPException(429, "Please slow down", {{"Retry-After": str(refuse["say"])}} if refuse["say"] else None)
        return rate(self, member, action, limit, window)
    async def noted(self, channel, actor, method, path, data):
        if actor.id != "owner":
            open({str(CALLS)!r}, "a").write(f"{{time.time()}} {{method}} {{path or 'board'}}\\n")
        return await run(self, channel, actor, method, path, data)
    Host.rate, Hosted.run = counted, noted
    import os
    Member = sys.modules["wingsdesk.sharing.guest"].Membership
    Member.letters = property(lambda self: 0 if os.path.exists({str(LATE)!r}) else self.__dict__.get("letters", 0),
                              lambda self, value: self.__dict__.__setitem__("letters", value))
threading.Thread(target=hook, daemon=True).start()
''')
os.environ["PYTHONPATH"] = os.pathsep.join([str(HOOK), *filter(None, [os.environ.get("PYTHONPATH")])])

from live_harness import LiveRoom  # noqa: E402
from system_rooms import DIALOG, begin, card, chat, click, ok, panel, pick, ready, workspace  # noqa: E402

ONLY = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
wrong = []

ASKS = "document.querySelector('#workspace-asks')"


def calls(step, quiet=2.5):
    """What the member's app asked the host for because of `step`, until nothing came for `quiet` seconds."""
    CALLS.write_text("")
    step()
    seen, still = "", time.time()
    while time.time() - still < quiet:
        time.sleep(.1)
        if (now := CALLS.read_text()) != seen:
            seen, still = now, time.time()
    return Counter(" ".join(line.split()[1:]) for line in seen.splitlines())


with LiveRoom() as maya, LiveRoom() as ben:
    begin(maya, {"ben": ben})
    workspace(maya, "shop")
    time.sleep(3)
    total = {}

    def cost(name, step):
        found = calls(step)
        total[name] = sum(found.values())
        print(f"calls: {name}: {sum(found.values())} {dict(found)}", flush=True)

    if not ONLY or "count" in ONLY:
        for page_open in (False, True):
            where = "Workspaces open" if page_open else "chat open"
            panel(ben) if page_open else chat(ben)
            time.sleep(3)
            cost(f"{where}, nothing changes", lambda: None)
            n = len(total)
            cost(f"{where}, the host adds a workspace", lambda: workspace(maya, f"extra{n}"))
            cost(f"{where}, one rule", lambda: maya.js("fetch('/api/channel-work/launch/rules', {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: JSON.stringify({action: 'propose', text: 'Rule ' + Math.random(), reason: 'x'})}).then(r => r.status)"))
            panel(ben)
            ben.wait(f"!!{card('shop')}", "the card", 400)
            cost(f"{where}, ben asks for access", lambda: click(ben, "Ask for access", card("shop")))
            if not page_open:
                chat(ben)

            def allow():
                click(maya, "Choose access…", ASKS)
                maya.wait(f"!!{DIALOG}", "the access window", 400)
                pick(maya, "Read only")
                click(maya, "Allow", DIALOG)
            cost(f"{where}, maya allows it", allow)
            panel(maya)
            cost(f"{where}, maya takes it back", lambda: click(maya, "Remove access", card("shop")))
            chat(maya)
        if not ONLY:
            limits = {"nothing changes": 0, "adds a workspace": 5, "one rule": 4, "asks for access": 5, "allows it": 5, "takes it back": 5}
            for name, count in total.items():
                ok(f"{name}: {count} calls", count <= next(n for words, n in limits.items() if name.endswith(words)), count)

    def case(name, work):
        """Each case on its own: one that fails does not hide the others."""
        if ONLY and name not in ONLY:
            return
        try:
            began = time.time()
            work()
            print(f"ok: {name} ({time.time() - began:.1f} s)", flush=True)
        except AssertionError as error:
            wrong.append(name)
            print(f"FAILED: {name}: {str(error)[:600]}", flush=True)
            REFUSE.unlink(missing_ok=True)  # the next case begins with fresh pages and nothing that waits
            for page in (maya, ben):
                page.open_page()
                ready(page)
            maya.js("switchChannel('launch')")
            time.sleep(2)
            if maya.js(f"!!({ASKS})?.innerText.includes('ben ')"):
                answered()

    def refuse(seconds, say):
        REFUSE.write_text(json.dumps({"until": time.time() + seconds, "say": say}))
        CALLS.write_text("")

    def asked(page=maya, where="", tries=300):
        page.wait(f"!!({ASKS})?.innerText.includes('ben wants to use your workspace shop{where}')", "the request on the owner's page", tries)

    def answered():
        maya.js("switchChannel('launch'); 0")
        click(maya, "Decline", ASKS)
        maya.wait(f"!({ASKS})?.innerText.includes('ben ')", "answered", 300)
        panel(ben)
        ben.wait(f"({card('shop')})?.innerText.includes('denied') && [...({card('shop')}).querySelectorAll('button')].some(b => b.textContent === 'Ask for access' && !b.disabled)", "the no arrived", 700)

    def ask():
        panel(ben)
        click(ben, "Ask for access", card("shop"))

    def refused(say, most):
        """maya answers while the host refuses every call of ben. ben's page must show it soon after the host allows calls again."""
        def work():
            ask()
            asked()
            time.sleep(2)
            refuse(6, say)
            began = time.time()
            click(maya, "Decline", ASKS)
            ben.wait(f"({card('shop')})?.innerText.includes('denied')", "the new state", 800)
            took, calls_ = time.time() - began, [line for line in CALLS.read_text().splitlines() if " refused " in line]
            print(f"   shown after {took:.1f} s, {len(calls_)} refused calls", flush=True)
            assert took < 6 + most, f"{took:.1f} s"
            assert len(calls_) <= (2 if say else 9), calls_
            assert not ben.js("[...document.querySelectorAll('.list-stale')].some(e => e.checkVisibility())")
        return work
    case("refused", refused(6, 3))        # the host says when
    case("refused-older", refused(None, 11))  # an older host does not

    # The connection of the page breaks off, and the first read afterwards fails too.
    def dropped():
        ask()
        asked()
        ben.js("""(() => { const real = window.fetch; window.__down = true; window.__back = 0; window.fetch = async (u, o) => {
            if (__down || String(u).startsWith('/api/shared') && !String(u).includes('/', 12) && __back++ < 1) throw new TypeError('Failed to fetch');
            return real(u, o); }; ws.close(); })()""")
        time.sleep(.5)
        click(maya, "Decline", ASKS)
        time.sleep(4)
        ben.js("__down = false; ws.close()")
        began = time.time()
        ben.wait(f"({card('shop')})?.innerText.includes('denied')", "the new state after the connection came back", 260)
        print(f"   shown {time.time() - began:.1f} s after the connection was back", flush=True)
        ben.reload()
    case("dropped", dropped)

    # The owner opens another channel at the moment the request comes: the read of the channel they left counts for nobody.
    def switched():
        maya.js("switchChannel('launch'); closePages()")
        time.sleep(1)
        maya.js("""(() => { const real = window.fetch; window.__hold = true; window.fetch = async (u, o) => {
            if (__hold && String(u).startsWith('/api/workspace-use?channel=launch')) { __hold = false; setTimeout(() => switchChannel('general'), 50); await new Promise(r => setTimeout(r, 700)); }
            return real(u, o); }; })()""")
        ask()
        maya.wait("activeChannel === 'general'", "the other channel", 200)
        asked(where=" in #launch", tries=200)
        maya.reload()
        answered()
    case("switched", switched)

    # Allowed, but the member's app has not heard of it yet. Whatever the person does next asks for it.
    def late():
        def left():
            ben.js("[...document.querySelectorAll('#side-workspace .side-name')].find(e => e.textContent.includes('shop')).click()")
        for name, look, shown in (
                ("a click in the left panel", left, "!!document.querySelector('.workspace-window .wt-find')"),
                ("the Workspaces page", lambda: panel(ben), f"({card('shop')})?.innerText.includes('Read only')")):
            ask()
            asked()
            chat(ben)
            time.sleep(1)
            LATE.write_text("")
            try:
                click(maya, "Choose access…", ASKS)
                maya.wait(f"!!{DIALOG}", "the access window", 400)
                pick(maya, "Read only")
                click(maya, "Allow", DIALOG)
                maya.wait(f"!({ASKS})?.innerText.includes('ben ')", "allowed", 300)
                time.sleep(2)
                look()
                ben.wait(shown, name + " shows the new permission", 100)
                print(f"   ok: {name}", flush=True)
            finally:
                LATE.unlink()
            ben.js("document.querySelector('.workspace-window .workspace-corner .review-x')?.click()")
            panel(maya)
            click(maya, "Remove access", card("shop"))
            chat(maya)
            panel(ben)
            ben.wait(f"[...({card('shop')})?.querySelectorAll('button') || []].some(b => b.textContent === 'Ask for access' && !b.disabled)", "taken back", 700)
    case("late", late)

    # The owner is in another channel, and the one read about the others fails.
    def elsewhere(status):
        def work():
            maya.js("switchChannel('general')")
            time.sleep(1.5)
            maya.js(f"""(() => {{ const real = window.fetch; window.__n = 0; window.fetch = async (u, o) => {{
                if (String(u).startsWith('/api/workspace-use/summary') && __n++ < 2) {{ if (!{status}) throw new TypeError('Failed to fetch'); return new Response('{{}}', {{status: {status} || 200}}); }}
                return real(u, o); }}; }})()""")
            ask()
            asked(where=" in #launch", tries=200)
            maya.reload()
            answered()
        return work
    case("elsewhere-503", elsewhere(503))
    case("elsewhere-connection", elsewhere(0))

    # No page of the owner is open while it comes, and the app is started again before any page is opened.
    def closed():
        maya.js("switchChannel('general')")
        maya.call("Page.navigate", url="about:blank")
        ask()
        time.sleep(2)
        maya.open_page()
        ready(maya)
        asked(where=" in #launch")
        answered()
    case("closed", closed)

    def terminal():
        """A terminal request that comes while the owner's page is closed stands there when it opens."""
        maya.call("Page.navigate", url="about:blank")
        panel(ben)
        click(ben, "Ask for terminal access", card("shop"))
        ben.wait("!!document.querySelector('.terminal-request')?.innerText.includes('Waiting for maya')", "sent", 300)
        time.sleep(2)
        maya.open_page()
        ready(maya)
        maya.wait("!!document.querySelector('.terminal-request[open]')?.innerText.includes('ben requests terminal access')", "the request on a page opened later", 200)
        time.sleep(.5)
        assert maya.js("document.querySelectorAll('.terminal-request').length") == 1
        click(maya, "Decline", "document.querySelector('.terminal-request')")
        ben.wait("!document.querySelector('.terminal-request')", "the no arrived", 300)
    case("terminal", terminal)

    def stopped():
        """The app of the owner was closed after the letter was stored and before it was handled. The channel is not opened."""
        import sqlite3
        maya.js("switchChannel('general')")
        time.sleep(.5)

        def store():
            db = sqlite3.connect(maya.tmp / "data" / "channel-sharing.sqlite3")
            room, member = db.execute("SELECT room,id FROM members").fetchone()
            shop = db.execute("SELECT id FROM workspace_names WHERE name='shop'").fetchone()[0]
            with db:
                db.execute("INSERT INTO letters(id,room,sender,target,kind,body,at) VALUES(?,?,?,'owner','ask',?,?)",
                           (int(time.time() * 1000), room, member, json.dumps({"workspace": shop, "mark": "a" * 32, "note": ""}), time.time()))
            db.close()
        maya.restart_server(store, same_address=True)
        maya.open_page()
        ready(maya)
        maya.js("if (activeChannel !== 'general') switchChannel('general')")
        asked(where=" in #launch")
    case("stopped", stopped)
if wrong:
    raise SystemExit("FAILED: " + ", ".join(wrong))
print("Refresh and requests: passed")
