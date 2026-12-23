"""One own workspace in many channels, between two real installations on this computer (suraj #3957, #4010, #4047).

Maya hosts the team channel #t and has a private channel #a; ben joins #t. Nothing is faked: two homes, two servers on
ports from 18800 up, two headless pages. Every scenario runs on its own and says PASS or FAIL at the end, so one broken
part does not hide the others. With --slow every request of both pages waits 350 ms more (Chrome's network emulation)
and ben's app is frozen for two seconds before each step that crosses between the two apps.

Scenarios (in the order they run):
 1 maya's folder in #a and #t: ben sees it in #t only
 2 ben has access in #t and a file open, maya untags #t: the window says access removed, ben's typing stays, his agent is refused
 3 detach and attach again (maya tags #t again): the history is back, the access is not
 4 maya from #a and ben from #t in the same file: one text, no typing lost
 9 maya's agent acting for ben's message (for_message) has only ben's rights in #t, never maya's
10 access ends while ben has an edit open, a search is on its way, and his agent's request is on its way: nothing comes back
 5 ben's own folder tagged into #t (joined channel); maya's app away, then back
 6 the folder moves while ben has a file open
 7 maya deletes #t while ben is connected
 8 a network drop during untag, then ben's app reconnects

Run: ../../.tools/desktop-qt/bin/python own_channels_two.py [--shots FOLDER] [--slow] [--only 1,2,...]
"""
import asyncio
import base64
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

import live_harness
from live_harness import OPENED, ROOT, WINDOW, LiveRoom, file_text, files_ready, open_file

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402
from wingsdesk.sharing.guest import RETRY_MAX  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
SLOW = "--slow" in sys.argv
ONLY = {int(n) for n in sys.argv[sys.argv.index("--only") + 1].split(",")} if "--only" in sys.argv else set(range(1, 11))
LATENCY = 350
API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json().catch(() => null)}))"""
SECRET = "Shop-7f3a"  # the text of README.md: it must never reach ben once his access has ended
# A focused run still needs the link made by 1. Retagging (3) needs
# untagging (2), and later access cases need that link active again.
if 3 in ONLY:
    ONLY.add(2)
if 2 in ONLY and ONLY.intersection({4, 6, 7, 9, 10}):
    ONLY.add(3)
if ONLY.intersection({2, 4, 6, 7, 9, 10}):
    ONLY.add(1)
RESULTS = []


# --- Ports 18800 and up: never the ports of another shared-channel test on this computer ---
_next = [int(os.environ.get("WD_PORT_BASE", "18800"))]  # two runs at once: give the second 19300
_last = _next[0] + 1000  # a range above the base, whatever the base is (the full round gives 24200 and 24250)


def own_port():
    while _next[0] < _last:
        port = _next[0]
        _next[0] += 1
        if live_harness.claim_port(port):  # also not one that a second run at the same time is about to start on
            return port
    raise RuntimeError(f"no free port from WD_PORT_BASE to {_last}")


live_harness.free_port = own_port


class Failed(AssertionError):
    pass


def check(name, ok, detail=""):
    if not ok:
        raise Failed(f"{name}: {str(detail)[:1500]}")
    print("ok:", name, flush=True)


SOFT = []


def soft(name, ok, detail=""):
    """A check after which the scenario goes on: the steps after it still say what they find."""
    if ok:
        print("ok:", name, flush=True)
    else:
        SOFT.append(f"{name}: {str(detail)[:500]}")
        print("NOT OK:", SOFT[-1], flush=True)
    return ok


def soft_wait(page, expr, what, tries=400):
    try:
        page.wait(expr, what, tries)
        print("ok:", what, flush=True)
        return True
    except AssertionError as error:
        return soft(what, False, str(error)[:400])


def api(page, path, body=None, method=None):
    return page.js(API % (path, repr(method or ("POST" if body is not None else "GET")),
                          f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))


def later(page, name, path, body):
    """A request the page sends now; its answer is looked at later (window.__later[name])."""
    page.js(f"(window.__later ??= {{}})[{json.dumps(name)}] = null; void ({API % (path, repr('POST'), 'JSON.stringify(' + json.dumps(body) + ')')})"
            f".then(r => window.__later[{json.dumps(name)}] = r, e => window.__later[{json.dumps(name)}] = {{status: 0, body: String(e)}})")


def shot(page, name):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        time.sleep(.3)
        (SHOTS / f"own2-{'slow-' if SLOW else ''}{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def click(page, text, within="document"):
    page.js(f"""(() => {{ const b = [...{within}.querySelectorAll('button')].find(b => b.textContent.trim().startsWith({json.dumps(text)}) && b.checkVisibility({{visibilityProperty: true}}));
        if (!b) throw new Error('no button ' + {json.dumps(text)}); b.click(); }})()""")


def until(ok, what, seconds=30):
    end, last = time.time() + seconds * (2 if SLOW else 1), ""
    while time.time() < end:
        try:
            got = ok()
        except Exception as error:  # a page that is just loading again
            got, last = None, error
        if got:
            print("ok:", what, flush=True)
            return got
        time.sleep(.1)
    raise Failed(f"{what}: never true {last}")


async def _tool(url, token, name, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool(name, args)).content[0].text


def tool(page, token, name="chat_workspace", **args):
    return asyncio.run(_tool(page.mcp_url, token, name, args))


def ready(page):
    page.open_page()
    page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history", 600)
    page.js("localStorage.setItem('help_seen', '1'); document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    if SLOW:
        page.call("Network.emulateNetworkConditions", offline=False, latency=LATENCY, downloadThroughput=-1, uploadThroughput=-1)


def go(page, name):
    page.js(f"switchChannel({json.dumps(name)})")
    page.wait(f"activeChannel === {json.dumps(name)}", "the channel is open " + name, 400)


def create(page, name):
    page.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
    page.wait(f"channelList.includes('{name}')", "the channel " + name, 400)


def join(page, invite, name):
    page.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")

    def put(sel, text):
        page.js(f"(() => {{ const i = document.querySelector({json.dumps(sel)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    put("#join-dialog input", invite)
    page.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "preview", 600)
    put("#join-dialog .shared-card ~ label input", name)
    page.js("document.querySelector('#join-dialog .primary').click()")
    page.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 600)
    return page.js("activeChannel")


def project(room, name):
    path = (room.tmp / name).resolve()
    (path / "src").mkdir(parents=True)
    (path / "README.md").write_text(SECRET + "\n")
    (path / "src/cart.py").write_text("def total(items):\n    return sum(i.price for i in items)\n")
    (path / ".env").write_text("PASSWORD=never-leaves\n")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


# --- Frame by frame: what the member's window shows in every frame while something changes ---
FRAMES = """(() => {
  window.__frames = []; cancelAnimationFrame(window.__frameLoop || 0);
  const step = () => {
    const w = document.querySelector('.workspace-window'), f = w && [...w.querySelectorAll('.workspace-file')].find(e => e.checkVisibility({visibilityProperty: true}));
    const c = f?.querySelector('.cm-content');
    __frames.push({t: Math.round(performance.now()), open: !!w, path: f?.dataset.path || '', editable: !!c && c.isContentEditable,
      removed: /access removed/i.test((w || document.body).innerText)});
    if (__frames.length < 6000) window.__frameLoop = requestAnimationFrame(step);
  };
  step();
})()"""


def frames(page):
    """After the window said "access removed" (or closed, or stopped editing) no frame may show the file editable again."""
    # The DOM wait can finish just before the recorder's callback. Let that
    # callback observe the change before stopping it. Keep every prior frame.
    got = page.js("""new Promise(resolve => requestAnimationFrame(() => {
        cancelAnimationFrame(window.__frameLoop);
        resolve(window.__frames);
    }))""") or []
    if not got and page.js(f"!{OPENED}?.querySelector('.cm-content')?.isContentEditable"):
        print("frames: none, the page was loaded again; nothing is editable now", flush=True)
        return got, 0, []
    said = next((i for i, f in enumerate(got) if f["removed"] or not f["open"] or not f["path"] or not f["editable"]), None)
    late = [f for f in got[said:] if f["editable"] and f["path"]] if said is not None else []
    print(f"frames: {len(got)} recorded, ended at frame {said}, editable after that: {len(late)}", flush=True)
    return got, said, late


def freeze(room, seconds):
    """--slow: the app stops answering for a moment, as on a busy computer or a slow network."""
    if SLOW:
        room.server.send_signal(signal.SIGSTOP)
        time.sleep(seconds)
        room.server.send_signal(signal.SIGCONT)


def scenario(number, title):
    def wrap(work):
        if number not in ONLY:
            return work
        print(f"\n=== {number}. {title}", flush=True)
        start = time.time()
        SOFT.clear()
        try:
            work()
            if SOFT:
                raise Failed(" | ".join(SOFT))
            RESULTS.append((number, title, "PASS", "", round(time.time() - start, 1)))
        except Exception as error:
            traceback.print_exc()
            why = f"{type(error).__name__}: {error}"
            if SOFT and not why.startswith("Failed: " + SOFT[0][:20]):
                why = " | ".join(SOFT) + " | then " + why
            RESULTS.append((number, title, "FAIL", why[:1500], round(time.time() - start, 1)))
            for who, page in (("maya", maya), ("ben", ben)):
                try:
                    shot(page, f"{number}-fail-{who}")
                except Exception:
                    pass
        finally:
            for room in (maya, ben):  # never leave an app frozen for the next one
                try:
                    room.server.send_signal(signal.SIGCONT)
                except Exception:
                    pass
            for page in (maya, ben):  # the next scenario starts with nothing open
                try:
                    page.call("Network.emulateNetworkConditions", offline=False, latency=LATENCY if SLOW else 0, downloadThroughput=-1, uploadThroughput=-1)
                    page.js(f"window.confirm = () => true; {WINDOW}?.querySelector('.workspace-corner .review-x')?.click(); document.querySelectorAll('dialog[open]').forEach(d => d.close())")
                except Exception:
                    pass
        return work
    return wrap


def channels_of(page, own_id, channel):
    rows = (api(page, f"workspaces?channel={channel}")["body"] or {}).get("workspaces", [])
    row = next((w for w in rows if w.get("own_id") == own_id), None)
    return row and {c["channel"]: c for c in row.get("channels", [])}


def tag(channels, previous=None):
    body = {"channels": channels}
    if previous is not None:
        body["previous"] = previous
    got = api(maya, f"workspaces/own/{own}/channels", body, "PUT")
    return got


def ben_lists(name="shop"):
    rows = (api(ben, f"workspaces?channel={key}")["body"] or {}).get("workspaces", [])
    return [w["name"] for w in rows if w["name"] == name]


def base():
    return {"channel": key, "workspace": here["t"], "owner": "owner"}


def ben_reads(path="README.md"):
    return api(ben, "workspace-use/read", {**base(), "path": path})


def leaked(answer):
    return SECRET in json.dumps(answer)


def member_id():
    return next(m for room in api(maya, "sharing")["body"]["channels"] if room["channel"] == "t" for m in room["members"] if m["name"] == "ben")["member_id"]


def grant(full=True, read_only=False):
    full = full and not read_only
    rights = dict(read=True, create=not read_only, modify=not read_only, delete=full and not read_only, review="full" if full else "end")
    got = api(maya, "workspace-use/answer", dict(channel="t", workspace=here["t"], member=ben_id, ack_full=full and not read_only, rights=rights))
    check("maya gives ben access in #t" + (" (read only)" if read_only else ""), got["status"] == 200, got)
    until(lambda: ben_reads()["status"] == 200, "ben can read")


def revoke():
    got = api(maya, "workspace-use/answer", dict(channel="t", workspace=here["t"], member=ben_id, rights=None))
    check("maya takes ben's access back", got["status"] == 200, got)


def open_in_t(path="README.md"):
    ben.js(f"window.confirm = () => true; {WINDOW}?.querySelector('.workspace-corner .review-x')?.click()")
    ben.wait(f"!{WINDOW}", "no window is open before", 400)
    go(ben, key)
    ben.js("Changes.toggle(true); Workspaces.refresh?.()")
    ben.wait("!![...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'Open files')", "Open files on ben's card", 900)
    # The card of maya/shop: ben's own workspaces in #t have cards too (scenario 5).
    card = "[...document.querySelectorAll('#workspace-list .workspace')].find(c => c.innerText.includes('maya/shop'))"
    ben.wait(f"!!{card} && [...{card}.querySelectorAll('button')].some(b => b.textContent === 'Open files')", "Open files on maya/shop", 900)
    ben.js(f"[...{card}.querySelectorAll('button')].find(b => b.textContent === 'Open files').click()")
    if not soft_wait(ben, f"{WINDOW}?.innerText.includes('maya/shop')", "Open files opens the window of maya/shop at the first click", 200):
        shot(ben, "open-files-first-click")
        ben.js(f"[...{card}.querySelectorAll('button')].find(b => b.textContent === 'Open files').click()")
        ben.wait(f"{WINDOW}?.innerText.includes('maya/shop')", "the window of maya/shop at the second click", 900)
    files_ready(ben, 2, 900)
    try:
        open_file(ben, path, tries=300)
    except AssertionError as error:
        # The window brings back the tabs of before. A tab of a file whose access ended once must open again from the tree.
        shot(ben, f"reopen-{path.replace('/', '-')}")
        soft(f"{path} opens again from the tree after access came back", False,
             ben.js(f"JSON.stringify({{tabs: [...{WINDOW}.querySelectorAll('.workspace-tab-name')].map(b => b.title), seen: {OPENED}?.dataset.path, text: {OPENED}?.innerText.slice(0, 300)}})"))
        ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-tab-name')].find(b => b.title === {json.dumps(path)})?.click()")
        open_file(ben, path, tries=600)


def open_in_a(path="README.md"):
    go(maya, "a")
    maya.js("Changes.toggle(true); Workspaces.show()")
    card = "document.querySelector('#workspace-list .workspace[aria-label=\"Workspace shop\"]')"
    maya.wait(f"!!{card} && [...{card}.querySelectorAll('button')].some(b => b.textContent === 'Open files')", "maya's card in #a", 900)
    maya.js(f"[...{card}.querySelectorAll('button')].find(b => b.textContent === 'Open files').click()")
    files_ready(maya, 2, 900)
    open_file(maya, path, tries=900)


def type_at(page, at, words):
    page.js(f"""(async () => {{ const {{EditorView}} = await import('/static/vendor/codemirror.js?v=3');
        const v = EditorView.findFromDOM({OPENED}.querySelector('.cm-content')); v.focus();
        const at = {at} < 0 ? v.state.doc.length : {at}; v.dispatch({{selection: {{anchor: at, head: at}}}}); }})()""")
    for ch in words:  # key by key, as a person types
        page.call("Input.insertText", text=ch)


def db_rows(room, sql, *args):
    with sqlite3.connect(room.tmp / "data" / "workspaces.sqlite3") as db:
        return db.execute(sql, args).fetchall()


def window_closed_or_locked(page, what):
    page.wait(f"!{WINDOW} || /access removed/i.test({WINDOW}.innerText) || !{OPENED}?.querySelector('.cm-content')?.isContentEditable", what, 900)


with LiveRoom() as maya, LiveRoom() as ben:
    print("maya", maya.base, "ben", ben.base, "slow" if SLOW else "", flush=True)
    agents = {"maya": maya.register("claude"), "ben": ben.register("codex")}

    def alive():
        while True:
            for room, (name, token) in ((maya, agents["maya"]), (ben, agents["ben"])):
                try:
                    room.post(f"/api/heartbeat/{name}", {}, token)
                except Exception:
                    pass  # stopped on purpose in some scenarios
            time.sleep(4)
    threading.Thread(target=alive, daemon=True).start()
    for page in (maya, ben):
        page.call("Runtime.enable")
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        ready(page)
    maya.js("ws.send(JSON.stringify({type: 'update_settings', data: {username: 'maya'}}))")
    maya.wait("username === 'maya'", "her name")
    create(maya, "a")
    create(maya, "t")
    go(maya, "t")
    key = join(ben, api(maya, "sharing/t/invites", {"uses": 1, "agents": [agents["maya"][0]]})["body"]["invite"], "ben")
    maya.wait("Shared.host('t')", "#t is shared", 600)
    create(ben, "b")
    ben_id = member_id()
    # ben's agent is in #t: it may act for him where he has access.
    go(ben, key)
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in #t", 600)
    ben.js("document.querySelector('#members-dialog').close()")

    shop = project(maya, "shop")
    made = api(maya, "workspaces?channel=a", {"name": "shop"})["body"]
    workspaces.link(maya.tmp / "data", made["link_id"], shop)
    own = next(w for w in api(maya, "workspaces?channel=a")["body"]["workspaces"] if w["name"] == "shop").get("own_id")
    here = {"a": made["id"]}
    print("own id:", own, flush=True)

    @scenario(1, "maya's folder in #a and #t: ben sees it in #t only")
    def s1():
        check("the folder has an own group", bool(own), api(maya, "workspaces?channel=a")["body"])
        got = tag(["a", "t"], ["a"])
        check("tagged into the team channel", got["status"] == 200 and not got["body"].get("problems"), got)
        both = channels_of(maya, own, "a")
        check("the card in #a names both channels", both and set(both) == {"a", "t"} and both["t"]["kind"] == "hosted" and not both["t"]["off"], both)
        check("and so does the one in #t", set(channels_of(maya, own, "t") or {}) == {"a", "t"})
        here["t"] = both["t"]["id"]
        until(lambda: ben_lists() == ["shop"], "ben's app lists shop in #t")
        side = "[...document.querySelectorAll('#side-workspace .side-name')].map(e => e.innerText.replace(/\\s+/g, ' ')).join('|')"
        go(ben, key)
        ben.wait(f"{side}.includes('maya/shop')", "ben's left panel shows maya/shop", 900)
        check("ben never sees #a", "a" not in ben.js("channelList"))
        others = [w for w in api(ben, f"workspaces/elsewhere?channel={key}")["body"]["workspaces"] if w["name"] == "shop"]
        check("in ben's other channels it is listed at most once", len(others) <= 1, others)
        check("nothing about the folder reaches ben", str(shop) not in json.dumps(api(ben, f"workspace-use?channel={key}")["body"]))
        check("nothing can be read before access is given", ben_reads()["status"] >= 400 and not leaked(ben_reads()))
        said = tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")
        check("nor by ben's agent", SECRET not in said, said)
        go(maya, "a")
        shot(maya, "1-host-a")
        shot(ben, "1-guest-t")

    @scenario(2, "untag while ben has a file open: access removed, typing kept, agent refused")
    def s2():
        grant()
        said = tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")
        check("before: ben's agent reads the file", SECRET in said, said)
        open_in_t()
        type_at(ben, -1, "unsaved words of ben")
        check("ben's words are in his window", "unsaved words of ben" in (file_text(ben) or ""))
        ben.js(FRAMES)
        freeze(ben, 2)
        got = tag(["a"], ["a", "t"])
        check("maya untags #t", got["status"] == 200 and not got["body"].get("problems"), got)
        c = channels_of(maya, own, "a")
        check("#t is off, #a stays", c and c.get("t", {}).get("off") in (True, None) and not c["a"]["off"], c)
        soft_wait(ben, f"!{WINDOW} || /access removed/i.test(document.body.innerText)", "ben's page says access removed", 900)
        time.sleep(1)
        seen, said_at, late = frames(ben)
        soft("after that, no frame lets ben type into maya's file", said_at is not None and not late, (said_at, late[:3], seen[-3:]))
        words = ben.js("document.body.innerText.match(/[Aa]ccess removed[^\\n]*/)?.[0] || ''")
        soft("the words say so and name the channel", "access removed" in words.lower() and "#t" in words, words)
        print("ben reads:", words)
        shot(ben, "2-guest-removed")
        kept = ben.js(f"""(() => {{ const t = 'unsaved words of ben';
            if (({WINDOW})?.innerText.includes(t) || [...document.querySelectorAll('.cm-content')].some(c => c.textContent.includes(t))) return 'window';
            for (const s of [localStorage, sessionStorage]) for (let i = 0; i < s.length; i++) if ((s.getItem(s.key(i)) || '').includes(t)) return 'stored:' + s.key(i);
            return ''; }})()""")
        print("draft kept in:", kept)
        soft("ben's unsaved typing stays as a draft", bool(kept), kept)
        if ben.js(f"!!{OPENED}?.querySelector('.cm-content')?.isContentEditable"):
            type_at(ben, -1, " typed after untag")
        time.sleep(3)
        soft("nothing typed after the untag reaches maya's disk", "typed after untag" not in (shop / "README.md").read_text(), (shop / "README.md").read_text())
        until(lambda: ben_reads()["status"] >= 400, "ben's app is refused")
        check("without the text", not leaked(ben_reads()))
        said = tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")
        check("ben's agent is refused", SECRET not in said and "error" in said.lower(), said)
        said = tool(ben, agents["ben"][1], channel=key, action="list")
        check("and no longer lists it", "maya/shop" not in said, said)
        until(lambda: ben_lists() == [], "shop is gone from #t for ben")
        soft("the grant of #t was ended (gate_left) and is kept on record", db_rows(maya, "SELECT count(*) FROM gate_left WHERE link=(SELECT token FROM links WHERE workspace=?)", here["t"])[0][0] >= 1,
             (db_rows(maya, "SELECT * FROM gate_left"), db_rows(maya, "SELECT id,link,kind,member FROM gate_records WHERE kind IN ('grant','pending')")))
        check("maya still has it in #a", any(w["name"] == "shop" for w in api(maya, "workspaces?channel=a")["body"]["workspaces"]))
        check("and not in #t", not any(w["name"] == "shop" for w in api(maya, "workspaces?channel=t")["body"]["workspaces"]))
        last = tag([], ["a"])
        check("the last channel can't be untagged", last["status"] == 409 and "Remove" in json.dumps(last["body"]), last)
        stale = tag(["a", "t"], ["a", "t"])
        check("an old list of channels is refused with the current one", stale["status"] == 409 and stale["body"].get("channels") == ["a"], stale)

    @scenario(3, "detach, then attach again: the history is back, the access is not")
    def s3():
        versions = "SELECT count(*) FROM file_versions WHERE link=(SELECT token FROM links WHERE workspace=?)"
        before = db_rows(maya, versions, here["t"])[0][0]
        got = tag(["a", "t"], ["a"])
        check("tagged again", got["status"] == 200 and not got["body"].get("problems"), got)
        check("the same link as before", channels_of(maya, own, "a")["t"]["id"] == here["t"], channels_of(maya, own, "a"))
        until(lambda: ben_lists() == ["shop"], "ben sees shop again")
        check("the history of #t is kept", db_rows(maya, versions, here["t"])[0][0] == before)
        soft("the ended grant is still on record", db_rows(maya, "SELECT count(*) FROM gate_left WHERE link=(SELECT token FROM links WHERE workspace=?)", here["t"])[0][0] >= 1)
        soft("ben has no access until it is given again", ben_reads()["status"] >= 400 and not leaked(ben_reads()), ben_reads())
        go(ben, key)
        ben.js("Changes.toggle(true); Workspaces.refresh?.()")
        soft_wait(ben, "document.querySelector('#workspace-list')?.innerText.includes('Ask for access')", "ben's card offers Ask for access", 900)
        said = tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")
        soft("neither has his agent", SECRET not in said, said)
        shot(ben, "3-guest-retagged")
        grant()
        check("given again, it works", ben_reads()["status"] == 200)

    @scenario(4, "maya from #a and ben from #t in the same file: one text, nothing lost")
    def s4():
        if ben_reads()["status"] != 200:
            grant()
        (shop / "src/cart.py").write_text("one\ntwo\n")
        open_in_a("src/cart.py")
        open_in_t("src/cart.py")
        until(lambda: file_text(maya) == "one\ntwo\n" and file_text(ben) == "one\ntwo\n", "both see the file")
        for n in range(3):  # both at once, one key at a time; one CDP connection each
            a = threading.Thread(target=type_at, args=(maya, 0, f"m{n} "))
            b = threading.Thread(target=type_at, args=(ben, -1, f" b{n}"))
            a.start(), b.start(), a.join(), b.join()
        want = lambda t: bool(t) and all(f"m{n} " in t for n in range(3)) and all(f" b{n}" in t for n in range(3))
        until(lambda: want(file_text(maya)) and file_text(maya) == file_text(ben), "one text in both windows with every key")
        until(lambda: want((shop / "src/cart.py").read_text()), "and on the disk", 40)
        shot(maya, "4-host-a")
        shot(ben, "4-guest-t")

    @scenario(9, "maya's agent acting for ben's message has only ben's rights in #t")
    def s9():
        revoke()
        until(lambda: ben_reads()["status"] >= 400, "ben has no access")
        def ben_asks(words):
            """ben writes to maya's agent in #t: -> the id maya's agent knows it by. The newest ask counts."""
            go(ben, key)
            ben.js("Changes.toggle(false); document.querySelector('#input').focus()")
            asked = f"@maya/claude {words} in #shop {time.time():.0f}"
            ben.call("Input.insertText", text=asked)
            for kind in ("keyDown", "keyUp"):
                ben.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, **({"text": "\r"} if kind == "keyDown" else {}))
            return asked

        asked = ben_asks("please write ben.txt")
        time.sleep(2)  # the note under the message comes with the answer of maya's app
        if ben.js("!!document.querySelector('#messages .not-asked button')"):  # ben may ask maya's agent only after maya allows it
            ben.js("[...document.querySelectorAll('#messages .not-asked')].at(-1).querySelector('button').click()")
            maya.wait("!!document.querySelector('#agent-requests .accept')", "maya is asked to let ben use her agent", 900)
            maya.js("document.querySelector('#agent-requests .accept').click()")
            ben.wait("Shared.usable().includes('maya/claude')", "allowed", 900)
        number = until(lambda: next((m["id"] for m in json.loads(tool(maya, agents["maya"][1], "chat_read", sender=agents["maya"][0], channel="t"))
                                     if asked[13:] in m.get("text", "")), None), "maya's agent has ben's message")
        mayas = lambda **a: tool(maya, agents["maya"][1], **{"channel": "t", "workspace": "maya/shop", **a})
        for action, args in (("read", dict(path="README.md")), ("files", {}), ("search", dict(path="Shop")),
                             ("change", dict(files=[dict(path="ben.txt", op="create", version="", text="x\n")], note="for ben"))):
            said = mayas(action=action, for_message=number, **args)
            soft(f"for ben without access: {action} gives nothing", SECRET not in said and not (shop / "ben.txt").exists(), said[:300])
        go(maya, "t")
        maya.js("(t => { const i = document.querySelector('#input'); i.focus(); i.value = t; i.dispatchEvent(new Event('input', {bubbles: true})); sendMessage(); })('@claude read README.md in #shop for me')")
        mine = until(lambda: next((m["id"] for m in json.loads(tool(maya, agents["maya"][1], "chat_read", sender=agents["maya"][0], channel="t"))
                                   if "for me" in m.get("text", "")), None), "maya's agent has maya's own message")
        own_said = mayas(action="read", path="README.md", for_message=mine)
        soft("acting for maya's own message it reads (owner rights)", SECRET in own_said, own_said[:300])
        grant(read_only=True)
        asked = ben_asks("please read README.md")  # maya wrote to her agent after ben: ben asks again
        number = until(lambda: next((m["id"] for m in json.loads(tool(maya, agents["maya"][1], "chat_read", sender=agents["maya"][0], channel="t"))
                                     if asked[13:] in m.get("text", "")), None), "maya's agent has ben's new message")
        said = mayas(action="read", path="README.md", for_message=number)
        check("with ben's read right it reads for ben", SECRET in said, said[:300])
        said = mayas(action="change", for_message=number, files=[dict(path="ben.txt", op="create", version="", text="x\n")], note="for ben")
        check("but it can't write for ben: ben may only read", not (shop / "ben.txt").exists(), said[:300])
        said = mayas(action="read", path="README.md", for_message=number, channel="a")
        check("ben's message in #t gives nothing in #a", SECRET not in said, said[:300])

    @scenario(10, "access ends during an open edit, a search and an agent request: nothing comes back")
    def s10():
        grant()
        # (a) an open edit, then the grant is taken back
        try:
            open_in_t()
            ben.js(FRAMES)
            revoke()
            if ben.js(f"!!{OPENED}?.querySelector('.cm-content')?.isContentEditable"):
                type_at(ben, -1, " typed while revoked")
            soft_wait(ben, f"!{WINDOW} || /access removed/i.test({WINDOW}.innerText) || !{OPENED}?.querySelector('.cm-content')?.isContentEditable",
                      "the edit stops when the grant is taken back", 900)
            _, said_at, late = frames(ben)
            soft("no editable frame after that", said_at is not None and not late, late[:3])
        except AssertionError as error:
            soft("the window could be used for the edit", False, str(error)[:300])
            revoke()
        time.sleep(3)
        soft("typing after the grant was taken back never reaches the disk", "typed while revoked" not in (shop / "README.md").read_text(), (shop / "README.md").read_text())
        answer = api(ben, "workspace-use/live/files", {**base(), "folder": ""})
        soft("the live file list is refused after revoke", answer["status"] >= 400 and "README" not in json.dumps(answer), answer)
        # (b) a search on its way when #t is untagged: held at ben's app, which answers only after the untag
        grant()
        ben.server.send_signal(signal.SIGSTOP)
        try:
            later(ben, "search", "workspace-use/live/search", {**base(), "words": SECRET[:4]})
            later(ben, "read", "workspace-use/read", {**base(), "path": "README.md"})
            later(ben, "files", "workspace-use/files", {**base(), "folder": ""})
            got = tag(["a"], ["a", "t"])
            check("maya untags #t while ben's requests wait", got["status"] == 200, got)
        finally:
            ben.server.send_signal(signal.SIGCONT)
        for name in ("search", "read", "files"):
            answer = until(lambda: ben.js(f"window.__later?.[{json.dumps(name)}]"), f"the {name} is answered")
            soft(f"the {name} on its way returns nothing", answer["status"] >= 400 and not leaked(answer) and "README" not in json.dumps(answer), answer)
        # (c) an agent request on its way
        tag(["a", "t"], ["a"])
        grant()
        box = {}
        ben.server.send_signal(signal.SIGSTOP)
        try:
            call = threading.Thread(target=lambda: box.update(said=tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")))
            call.start()
            time.sleep(1)
            got = tag(["a"], ["a", "t"])
            check("maya untags #t while ben's agent waits", got["status"] == 200, got)
        finally:
            ben.server.send_signal(signal.SIGCONT)
        call.join(90)
        soft("the agent's request on its way returns nothing", SECRET not in box.get("said", ""), box)
        tag(["a", "t"], ["a"])  # back, for the scenarios after this one
        until(lambda: ben_lists() == ["shop"], "shop is back in #t")

    @scenario(5, "ben's own folder in #t (joined channel), maya's app away and back")
    def s5():
        mine = project(ben, "notes")
        made_b = api(ben, "workspaces?channel=b", {"name": "notes"})["body"]
        workspaces.link(ben.tmp / "data", made_b["link_id"], mine)
        ben_own = next(w for w in api(ben, "workspaces?channel=b")["body"]["workspaces"] if w["name"] == "notes").get("own_id")
        check("ben's folder has a group", bool(ben_own))
        got = api(ben, f"workspaces/own/{ben_own}/channels", {"channels": ["b", key], "previous": ["b"]}, "PUT")
        check("ben tags his folder into #t", got["status"] == 200 and not got["body"].get("problems"), got)
        kinds = {c["channel"]: c["kind"] for c in got["body"]["workspace"]["channels"]}
        check("the team channel is joined", kinds.get(key) == "joined", kinds)
        until(lambda: any(w["name"] == "notes" for w in api(maya, "workspaces?channel=t")["body"]["workspaces"]), "maya sees ben's notes in #t")
        check("maya's # list has no folder of ben", str(mine) not in json.dumps(api(maya, "workspace-use?channel=t")["body"]))
        maya.server.terminate()
        maya.server.wait(timeout=15)
        off = None
        try:
            ben.wait(f"Shared.status({json.dumps(key)}) !== 'live'", "ben's app sees maya away", 1500)
            got = api(ben, f"workspaces/own/{ben_own}/channels", {"channels": ["b"], "previous": ["b", key]}, "PUT")
            print("untag with the host away:", got)
            soft("untag with the host away tells ben that maya is away", got["status"] in (200, 409) and "away" in json.dumps(got["body"]).lower(), got)
            row = next(w for w in api(ben, "workspaces?channel=b")["body"]["workspaces"] if w["name"] == "notes")
            off = {c["channel"]: c["off"] for c in row["channels"]}.get(key)
            soft("nothing half done: refused and still tagged, or closed at once", got["status"] == 409 and off is False or got["status"] == 200 and off is True, (got["status"], row["channels"]))
            check("his private channel works as before", row["linked"])
            shot(ben, "5-guest-host-away")
        finally:
            maya.restart_server(same_address=True)
            ready(maya)
        if off:  # closed while she was away: maya must learn it once she is back
            until(lambda: not any(w["name"] == "notes" and w.get("copies", [1]) for w in api(maya, "workspaces?channel=t")["body"]["workspaces"]), "back, maya no longer sees ben's copy",
                  RETRY_MAX * 1.25 + 15)  # a member asks a host that was away again after at most RETRY_MAX (+25 % jitter)
            got = api(ben, f"workspaces/own/{ben_own}/channels", {"channels": ["b", key], "previous": ["b"]}, "PUT")
            check("tagged again", got["status"] == 200 and not got["body"].get("problems"), got)
            until(lambda: any(w["name"] == "notes" for w in api(maya, "workspaces?channel=t")["body"]["workspaces"]), "maya sees it again")
        ben.wait(f"Shared.status({json.dumps(key)}) === 'live'", "ben's app finds maya again", 1800)
        go(maya, "t")
        got = api(ben, f"workspaces/own/{ben_own}/channels", {"channels": ["b"], "previous": ["b", key]}, "PUT")
        check("untag works when she is back", got["status"] == 200 and not got["body"].get("problems"), got)
        until(lambda: not any(w["name"] == "notes" and w.get("copies", [1]) for w in api(maya, "workspaces?channel=t")["body"]["workspaces"]), "maya no longer sees ben's copy")
        got = api(ben, f"workspaces/own/{ben_own}/channels", {"channels": ["b", key], "previous": ["b"]}, "PUT")
        check("and tagging again too", got["status"] == 200 and not got["body"].get("problems"), got)
        until(lambda: any(w["name"] == "notes" for w in api(maya, "workspaces?channel=t")["body"]["workspaces"]), "maya sees it again")

    @scenario(6, "the folder moves while ben has a file open")
    def s6():
        if ben_reads()["status"] != 200:
            grant()
        open_in_t()
        ben.js(FRAMES)
        moved = (maya.tmp / "shop-moved").resolve()
        subprocess.run(["cp", "-a", str(shop), str(moved)], check=True)
        token = workspaces.pick(maya.tmp / "data", moved)["pick"]
        freeze(ben, 2)
        got = api(maya, f"workspaces/own/{own}/link", {"folder": token}, "PUT")
        check("maya moves the folder for every channel", got["status"] == 200, got)
        rows = db_rows(maya, "SELECT folder FROM links WHERE token IN (SELECT token FROM own_links WHERE own=?)", own)
        check("#a and #t point to the new folder", {r[0] for r in rows} == {str(moved)}, rows)
        window_closed_or_locked(ben, "ben's window stops editing the old folder")
        _, said_at, late = frames(ben)
        check("no frame lets ben type into the old folder after that", said_at is not None and not late, late[:3])
        until(lambda: ben_reads()["status"] >= 400, "ben's access ended with the move")
        shot(ben, "6-guest-moved")
        grant()
        check("given again, ben reads the new folder", leaked(ben_reads()), ben_reads())

    @scenario(7, "maya deletes #t while ben is connected")
    def s7():
        if ben_reads()["status"] != 200:
            grant()
        open_in_t()
        ben.js(FRAMES)
        go(maya, "t")
        maya.js("deleteChannel('t')")
        maya.wait("!!document.querySelector('#ask-once[open]')", "it asks first")
        maya.js("[...document.querySelectorAll('#ask-once button')].find(b => b.textContent === 'Delete channel').click()")
        maya.wait("!channelList.includes('t')", "deleted", 600)
        ben.wait(f"Shared.status({json.dumps(key)}) === 'removed'", "ben hears it", 1500)
        window_closed_or_locked(ben, "ben's window closes")
        _, said_at, late = frames(ben)
        check("no frame lets ben type after that", said_at is not None and not late, late[:3])
        check("ben's app is refused", ben_reads()["status"] >= 400 and not leaked(ben_reads()))
        said = tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")
        check("and his agent", SECRET not in said, said)
        row = next(w for w in api(maya, "workspaces?channel=a")["body"]["workspaces"] if w["name"] == "shop")
        check("maya keeps it in #a, the deleted channel is gone from its card", [c["channel"] for c in row["channels"]] == ["a"], row["channels"])
        shot(ben, "7-guest-deleted")
        shot(maya, "7-host-a")

    @scenario(8, "network drop during untag, then ben reconnects")
    def s8():
        global key, ben_id
        if "t" not in maya.js("channelList"):  # 7 deleted it: a new team channel for this one
            create(maya, "t")
            go(maya, "t")
            key = join(ben, api(maya, "sharing/t/invites", {"uses": 1, "agents": []})["body"]["invite"], "ben")
            maya.wait("Shared.host('t')", "#t is shared", 600)
        c = channels_of(maya, own, "a") or {}
        if not c.get("t") or c["t"]["off"]:
            got = tag(["a", "t"])
            check("tagged into #t", got["status"] == 200 and not got["body"].get("problems"), got)
        here["t"] = channels_of(maya, own, "a")["t"]["id"]
        until(lambda: ben_lists() == ["shop"], "ben sees shop")
        ben_id = member_id()
        grant()
        open_in_t()
        ben.js(FRAMES)
        ben.call("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        ben.server.send_signal(signal.SIGSTOP)  # ben's app is cut off from maya's
        try:
            got = tag(["a"], ["a", "t"])
            check("maya untags while ben is cut off", got["status"] == 200, got)
            time.sleep(3)
        finally:
            ben.server.send_signal(signal.SIGCONT)
            ben.call("Network.emulateNetworkConditions", offline=False, latency=LATENCY if SLOW else 0, downloadThroughput=-1, uploadThroughput=-1)
        until(lambda: ben_reads()["status"] >= 400, "after the reconnect ben's app is refused", 60)
        check("without the text", not leaked(ben_reads()))
        soft_wait(ben, f"!{WINDOW} || /access removed/i.test({WINDOW}.innerText) || !{OPENED}?.querySelector('.cm-content')?.isContentEditable", "ben's window stops editing", 900)
        _, said_at, late = frames(ben)
        soft("no frame lets ben type after that", said_at is not None and not late, late[:3])
        if ben.js(f"!!{OPENED}?.querySelector('.cm-content')?.isContentEditable"):
            type_at(ben, -1, " typed after the drop")
            time.sleep(3)
            soft("typing after the reconnect never reaches the disk", "typed after the drop" not in (shop / "README.md").read_text(), (shop / "README.md").read_text())
        until(lambda: ben_lists() == [], "and shop is gone from #t", 60)
        said = tool(ben, agents["ben"][1], workspace="maya/shop", channel=key, action="read", path="README.md")
        check("his agent is refused", SECRET not in said, said)
        shot(ben, "8-guest-after-drop")

    for page, who in ((maya, "maya"), (ben, "ben")):
        err = (page.tmp / "server.err").read_text(errors="replace")
        bad = [line for line in err.splitlines() if "Traceback" in line or " ERROR " in line]
        print(f"{who}'s server log: {len(bad)} error lines")
        if bad:
            print("\n".join(err.splitlines()[-30:]))
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            (SHOTS / f"own2-{'slow-' if SLOW else ''}{who}-server.log").write_text(err[-300000:])

print("\n--- own_channels_two" + (" (slow)" if SLOW else "") + " ---")
for number, title, result, why, seconds in RESULTS:
    print(f"{number}. {result} {title} ({seconds}s){': ' + why if why else ''}")
sys.exit(0 if RESULTS and all(r[2] == "PASS" for r in RESULTS) else 1)
