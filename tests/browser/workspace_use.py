"""Two real installations and one workspace: ben asks, maya chooses what is allowed, ben reads, suggests and edits.

Nothing is faked. Maya hosts and owns the folder in the first half, ben owns one in the second.
Run: ../../.tools/desktop-qt/bin/python workspace_use.py [--shots FOLDER]
"""
import asyncio
import base64
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from layout_matrix import AUDIT, THEMES
from live_harness import ROOT, LiveRoom

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json()}))"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None, method=None):
    return page.js(API % (path, repr(method or ("POST" if body is not None else "GET")), f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))


def shot(page, name):
    if SHOTS:
        time.sleep(.4)
        (SHOTS / f"use-{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def click(page, text, within="document"):
    page.js(f"""(() => {{ const b = [...{within}.querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility());
        if (!b) throw new Error('no button ' + {json.dumps(text)}); b.click(); }})()""")


def put(page, selector, text):
    page.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


def says(page, selector, text, what, tries=400):
    page.wait(f"document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})", what, tries)


async def tool(url, token, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool("chat_workspace", args)).content[0].text


def readable(page, what):
    """Text contrast and fit in all six themes, and the window on a phone."""
    page.js(AUDIT)
    before = page.js("document.documentElement.dataset.theme || ''")
    page.wait("!document.querySelector('.toast')", "notices gone: one that fades out has no fair contrast")
    for name in THEMES:
        page.js(f"document.documentElement.dataset.theme = {json.dumps(name)}")
        time.sleep(.3)
        bad = page.js("__contrast()")
        check(f"{what} is readable in {name}", not bad, bad)
    page.js(f"document.documentElement.dataset.theme = {json.dumps(before)}")
    for size in ((360, 740), (1280, 800)):
        page.resize(*size)
        time.sleep(.3)
        bad = page.js("__audit('dialog[open]:last-of-type')")
        check(f"{what} fits at {size[0]}", not bad, bad)


def folder(room, name):
    path = (room.tmp / name).resolve()
    (path / "src").mkdir(parents=True)
    (path / "src/cart.py").write_text("def total(items):\n    return sum(i.price for i in items)\n")
    (path / "README.md").write_text("Shop\n")
    (path / "old.txt").write_text("old\n")
    (path / ".env").write_text("PASSWORD=never-leaves\n")
    (path / ".gitignore").write_text("*.log\n")
    (path / "build.log").write_text("never-leaves\n")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def allow(page, who, choice):
    says(page, "#workspace-asks", f"{who} wants to use your workspace", "the request", 600)
    page.js("window.same = document.querySelector('#workspace-asks button'); WorkspaceUse.load().then(() => 1)")
    assert page.js("same.isConnected"), "read again, nothing new: the button under the mouse is not replaced"
    click(page, "Choose access…", "document.querySelector('#workspace-asks')")
    page.js(f"[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith({json.dumps(choice)})).click()")


with LiveRoom() as maya, LiveRoom() as ben:
    agents = {"maya": maya.register("claude"), "ben": ben.register("codex")}

    def alive():
        while True:
            for room, (name, key) in ((maya, agents["maya"]), (ben, agents["ben"])):
                try:
                    room.post(f"/api/heartbeat/{name}", {}, key)
                except Exception:
                    pass
            time.sleep(4)
    threading.Thread(target=alive, daemon=True).start()
    for page in (maya, ben):
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
        page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    # The entry for hosting comes with the first answer about sharing.
    maya.wait("Shared.canHost() && Shared.canJoin()", "the page knows what can be shared: before that, + makes a private channel", 400)
    maya.wait("""(() => {
        document.querySelector('#channel-add-menu')?.remove();
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility())?.click();
        const ready = document.querySelectorAll('#channel-add-menu button').length === 3;
        document.querySelector('#channel-add-menu')?.remove();
        return ready; })()""", "a shared channel can be made")
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility()).click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog input[value=claude]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility()).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put(ben, "#join-dialog input", maya.js("__copied"))
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
    put(ben, "#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    key = ben.js("activeChannel")

    # --- maya owns the folder ---
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    shop = folder(maya, "shop")
    workspaces.link(maya.tmp / "data", made["link_id"], shop)
    side = "[...document.querySelectorAll('#side-workspace .side-name')].map(e => e.innerText.replace(/\\s+/g, ' '))"
    check("ben's panel is closed", ben.js("document.querySelector('#changes-panel').classList.contains('hidden')"))
    maya.js("WorkspaceUse.load()")  # what choosing the folder in the app does
    ben.wait(f"{side}.join() === 'maya/shop Ask to use'", "ben's left panel shows maya's workspace by itself", 600)
    maya.wait(f"{side}.join() === 'shop'", "maya sees her own name for it")

    def tagged(what):
        """Typing # and the first letters offers the workspace, whatever this member may do with it."""
        page_open = ben.js("!document.querySelector('#changes-panel').classList.contains('hidden')")
        if page_open:  # it lies over the chat
            ben.js("Changes.toggle(false)")
        ben.js("(() => { const i = document.querySelector('#input'); i.focus(); i.value = 'a test file in #sho'; i.setSelectionRange(99, 99); i.dispatchEvent(new Event('input', {bubbles: true})); })()")
        ben.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'maya/shop')", "# offers it: " + what)
        ben.js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true}))")
        got = ben.js("[document.querySelector('#input').value, Tags.refs(document.querySelector('#input').value)]")
        check("and the tag means this workspace: " + what, got[0] == "a test file in #shop " and [r["id"] for r in got[1]] == [made["id"]], got)
        ben.js("(() => { const i = document.querySelector('#input'); i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); Tags.clear(); i.blur(); })()")
        if page_open:
            ben.js("Changes.toggle(true)")
    tagged("not asked yet")
    for page in (maya, ben):
        page.js("document.querySelector('#changes-toggle').click()")
    says(ben, "#workspace-list", "maya/shop", "ben sees whose copy it is", 600)
    check("never where it is", str(shop) not in ben.js("document.documentElement.innerHTML") + json.dumps(api(ben, f"workspace-use?channel={key}")))
    base = {"channel": key, "workspace": made["id"], "owner": "owner"}
    no = api(ben, "workspace-use/read", {**base, "path": "README.md"})
    check("nothing can be read before maya allows it", no["status"] >= 400 and "Shop" not in json.dumps(no), no)
    shot(ben, "ask")
    click(ben, "Ask to use", "document.querySelector('#workspace-list')")
    says(ben, "#workspace-list", "Waiting for maya", "ben waits")
    ben.wait(f"{side}.join() === 'maya/shop Waiting for maya'", "the left panel says so too")
    tagged("waiting")
    allow(maya, "ben", "Read only")
    check("one sentence says what it means", "ben can read files in shop. Nothing can be changed." in maya.js("document.querySelector('.workspace-say').innerText"), maya.js("document.querySelector('.workspace-say').innerText"))
    shot(maya, "choose")
    click(maya, "Allow", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Read only", "ben is told", 600)
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    ben.wait("document.querySelectorAll('.review-dialog .review-item').length >= 3", "the files", 400)
    check("hidden files stay hidden", ".env" not in ben.js("document.querySelector('.review-dialog').innerText"))
    for path in (".env", "build.log", ".git/config", "../shop/.env", "/etc/hostname", "src/../.env"):
        got = api(ben, "workspace-use/read", {**base, "path": path})
        check(f"refused: {path}", got["status"] >= 400 and "never-leaves" not in json.dumps(got), got)
    click(ben, "README.md", "document.querySelector('.review-dialog')")
    ben.wait("document.querySelector('.workspace-text')?.value === 'Shop\\n' && document.querySelector('.workspace-text').readOnly", "read, not changed", 400)
    version = api(ben, "workspace-use/read", {**base, "path": "README.md"})["body"]["version"]
    edit = {"path": "README.md", "op": "modify", "version": version, "text": "Ben was here\n"}
    api(ben, "workspace-use/change", {**base, "files": [edit], "note": "try"})
    time.sleep(1)
    check("read only writes nothing", (shop / "README.md").read_text() == "Shop\n")
    ben.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    for r in next(w for w in api(maya, "workspace-use?channel=launch")["body"]["workspaces"])["requests"]:
        api(maya, "workspace-use/decide", {"channel": "launch", "workspace": made["id"], "request": r["id"], "paths": [], "reason": "no"})

    ben_id = api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["grants"][0]["member"]

    # --- Suggest edits ---
    maya.js("Workspaces.show()")
    says(maya, "#workspace-list", "ben may use your copy", "maya sees who may use it")
    click(maya, "Change…", "document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Suggest edits')).click()")
    click(maya, "Save", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Suggest edits", "ben is told about the change", 600)
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    ben.wait("document.querySelectorAll('.review-dialog .review-item').length >= 3", "the files", 400)
    click(ben, "src/cart.py", "document.querySelector('.review-dialog')")
    ben.wait("!!document.querySelector('.workspace-text') && !document.querySelector('.workspace-text').readOnly", "can be edited", 400)
    put(ben, ".workspace-text", "def total(items):\n    return sum(i.price * i.count for i in items)\n")
    put(ben, ".workspace-note", "Count the pieces")
    page = ben
    page.js("window.confirm = text => { window.__asked = text; return false; }")
    click(page, "×", "document.querySelector('.review-dialog')")
    check("closing asks before an unsent change is lost", page.js("!!document.querySelector('.review-dialog') && /without sending/.test(__asked)"))
    page.js("window.confirm = () => true")
    readable(ben, "the files window")
    shot(ben, "edit")
    click(ben, "Suggest to maya", "document.querySelector('.review-dialog')")
    says(maya, "#workspace-asks", "ben suggests a change to shop", "maya is asked", 600)
    check("not written yet", "count" not in (shop / "src/cart.py").read_text())
    click(maya, "Look at it", "document.querySelector('#workspace-asks')")
    maya.wait("document.querySelector('.review-lines')?.innerText.includes('i.price * i.count')", "red and green lines", 200)
    shot(maya, "look")
    click(maya, "Accept or decline…", "document.querySelector('.review-dialog')")
    shot(maya, "accept")
    click(maya, "Accept all", "document.querySelector('.review-share')")
    for _ in range(100):
        if "count" in (shop / "src/cart.py").read_text():
            break
        time.sleep(.1)
    check("written after maya accepted", "i.price * i.count" in (shop / "src/cart.py").read_text())
    says(ben, "#workspace-list", "Written", "ben hears it", 600)

    # --- Edit and review later, with ben's agent ---
    click(maya, "Change…", "document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Edit and review later')).click()")
    click(maya, "Save", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Edit and review later", "ben may edit", 600)
    tagged("may edit")
    ask = lambda **a: asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(workspace="maya/shop", channel=key, **a)))
    check("an agent that is not in the channel gets nothing", "Error" in ask(action="files"))
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#members-dialog .member-ask + button').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    time.sleep(1)
    listed = ask(action="files")
    every = asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(action="list", channel=key)))
    check("ben's own agent sees every workspace and what it may do", "maya/shop" in every and "modify" in every and "delete" not in every, every)
    check("asking again is no new request", "already have access" in ask(action="ask"), ask(action="ask"))
    check("ben's own agent sees the files", "src/cart.py" in listed and ".env" not in listed, listed)
    got = json.loads(ask(action="read", path="README.md"))["result"]
    done = ask(action="change", note="A better first line", files=[dict(path="README.md", op="modify", version=got["version"], text="The shop\n"), dict(path="src/new.py", op="create", version="", text="x = 1\n")])
    check("written straight away", "applied" in done and (shop / "README.md").read_text() == "The shop\n" and (shop / "src/new.py").exists(), done)
    gone = ask(action="change", files=[dict(path="old.txt", op="delete", version=json.loads(ask(action="read", path="old.txt"))["result"]["version"], text="")])
    check("deleting is off", (shop / "old.txt").exists(), gone)
    stale = ask(action="change", files=[dict(path="README.md", op="modify", version=got["version"], text="lost update\n")])
    check("an old version never overwrites", (shop / "README.md").read_text() == "The shop\n", stale)
    maya.js("Workspaces.show()")
    says(maya, "#workspace-list", "Review changes", "maya can review later", 600)
    shot(maya, "panel")
    click(maya, "Review changes", "document.querySelector('#workspace-list')")
    maya.wait("document.querySelector('.review-dialog')?.innerText.includes('README.md')", "everything in one window", 200)
    maya.js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('README.md')).click()")
    maya.wait("document.querySelector('.review-dialog').innerText.includes('A better first line')", "with what the agent said")
    readable(maya, "the review")
    shot(maya, "later")
    click(maya, "Keep or undo…", "document.querySelector('.review-dialog')")
    maya.js("[...document.querySelectorAll('.review-share input[type=checkbox]')].find(b => b.value === 'README.md').click()")
    maya.js("document.querySelector('.review-share .review-main').click()")
    for _ in range(100):
        if (shop / "README.md").read_text() == "Shop\n":
            break
        time.sleep(.1)
    check("one undone, the other kept", (shop / "README.md").read_text() == "Shop\n" and (shop / "src/new.py").exists(), (shop / "README.md").read_text())

    # --- A shared agent is no way around ---
    maya.js("document.querySelector('#members-btn').click()")
    theirs = "[...document.querySelectorAll('.member-row')].find(r => r.querySelector('.member-name')?.textContent === 'ben/codex')"
    maya.wait(f"!!{theirs}?.querySelector('button')", "maya sees ben's agent", 400)
    maya.js(f"{theirs}.querySelector('button').click()")
    ben.wait("/maya wants to use codex/i.test(document.querySelector('#agent-requests').textContent)", "ben is asked", 600)
    ben.js("document.querySelector('#agent-requests .accept').click()")
    maya.js("document.querySelector('#members-dialog').close()")
    for _ in range(50):
        said = ask(action="files")
        if "other members can ask you" in said:
            break
        time.sleep(.2)
    check("an agent others may use can't open a member's workspace", "other members can ask you" in said, said)

    # --- Full access needs the warning; taking access away works at once ---
    click(maya, "Change…", "document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Full access')).click()")
    readable(maya, "the access choice")
    check("full access waits for the warning", maya.js("[...document.querySelectorAll('.review-share .review-main')].at(-1).disabled && !document.querySelector('.workspace-danger').hidden"))
    shot(maya, "full")
    maya.js("document.querySelector('.workspace-danger input').click()")
    click(maya, "Save", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Full access", "ben has full access", 600)
    old = api(ben, "workspace-use/read", {**base, "path": "old.txt"})["body"]
    api(ben, "workspace-use/change", {**base, "files": [dict(path="old.txt", op="delete", version=old["version"], text="")], "note": ""})
    check("now deleting works", not (shop / "old.txt").exists())
    # By hand: a new file, Windows line ends stay, deleting
    (shop / "win.txt").write_bytes(b"a\r\nb\r\n")
    (shop / "mixed.txt").write_bytes(b"a\r\nb\n")
    evil = "<img src=x onerror=window.__hit=1>.txt"
    (shop / evil).write_text("<script>window.__hit=1</script>\n")
    says(ben, "#workspace-list", "Full access", "still open")
    ben.js("(b => { b.click(); b.click(); })([...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'Open files'))")
    says(ben, ".review-dialog", "win.txt", "the new files are listed")
    check("a double click opens one window", ben.js("document.querySelectorAll('.review-dialog').length") == 1)
    click(ben, evil, "document.querySelector('.review-dialog')")
    ben.wait("document.querySelector('.workspace-text')?.value.includes('script')", "a file with code in its name")
    check("names and texts are never run", not ben.js("window.__hit") and not ben.js("!!document.querySelector('.review-dialog img')"))
    click(ben, "mixed.txt", "document.querySelector('.review-dialog')")
    ben.wait("document.querySelector('.workspace-file').innerText.includes('two kinds of line ends') && document.querySelector('.workspace-text').readOnly", "a mixed file is only shown")
    click(ben, "win.txt", "document.querySelector('.review-dialog')")
    ben.wait("document.querySelector('.workspace-text')?.value === 'a\\nb\\n' && !document.querySelector('.workspace-text').readOnly", "a Windows file")
    check("opening is no change", ben.js("[...document.querySelectorAll('.workspace-file .review-main')].at(-1).disabled"))
    put(ben, ".workspace-text", "a\nB\n")
    click(ben, "Save", "document.querySelector('.review-dialog')")
    for _ in range(100):
        if b"B" in (shop / "win.txt").read_bytes():
            break
        time.sleep(.1)
    check("only the changed line differs", (shop / "win.txt").read_bytes() == b"a\r\nB\r\n", (shop / "win.txt").read_bytes())
    click(ben, "New file…", "document.querySelector('.review-dialog')")
    put(ben, ".review-share input", "win.txt")
    click(ben, "Next", "document.querySelector('.review-share')")
    says(ben, ".review-share", "exists already", "a name that is taken")
    put(ben, ".review-share input", "src/tokenizer.py")
    click(ben, "Next", "document.querySelector('.review-share')")
    put(ben, ".workspace-text", "words = []\n")
    shot(ben, "new")
    click(ben, "Save", "document.querySelector('.review-dialog')")
    ben.wait("[...document.querySelectorAll('.review-dialog .review-item')].some(b => b.textContent === 'src/tokenizer.py')", "the new file is in the list", 400)
    check("written", (shop / "src/tokenizer.py").read_text() == "words = []\n")
    click(ben, "win.txt", "document.querySelector('.review-dialog')")
    ben.wait("document.querySelector('.workspace-path')?.textContent === 'win.txt' && !!document.querySelector('.workspace-text')", "open again")
    click(ben, "Delete", "document.querySelector('.review-dialog')")
    ben.wait("![...document.querySelectorAll('.review-dialog .review-item')].some(b => b.textContent === 'win.txt')", "gone from the list", 400)
    check("deleted", not (shop / "win.txt").exists())
    ben.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    hidden = api(ben, "workspace-use/read", {**base, "path": ".env"})
    check("hidden files stay hidden even so", hidden["status"] >= 400 and "never-leaves" not in json.dumps(hidden), hidden)
    click(maya, "Remove access", "document.querySelector('#workspace-list')")
    says(ben, "#workspace-list", "maya said no", "ben is told", 600)
    tagged("declined")
    check("and nothing can be read any more", api(ben, "workspace-use/read", {**base, "path": "README.md"})["status"] >= 400)

    # --- Long use: windows leave nothing behind ---
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": ben_id, "rights": dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])})
    says(ben, "#workspace-list", "Edit and review later", "allowed again", 1300)  # the fast steps above use up the member's requests for one minute
    maya.js("Workspaces.show()")
    says(maya, "#workspace-list", "ben may use your copy", "maya sees it")
    # "Too many requests" must not leave an old answer on the screen.
    ben.js("""(() => { const real = window.fetch; let refuse = 1;
        window.fetch = (u, o) => refuse && String(u).startsWith('/api/workspace-use?') ? (refuse--, Promise.resolve(new Response('{"detail":"Wait"}', {status: 429}))) : real(u, o); })()""")
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": ben_id, "rights": dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])})
    says(ben, "#workspace-list", "Read only", "asked again after a refusal", 400)
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": ben_id, "rights": dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])})
    says(ben, "#workspace-list", "Edit and review later", "and back", 400)
    def used(page):
        page.wait("!document.querySelector('.toast')", "notices gone")
        page.call("HeapProfiler.collectGarbage")
        return page.js("[performance.memory.usedJSHeapSize / 1e6, document.querySelectorAll('*').length]")
    def rounds(n):
        for _ in range(n):
            click(ben, "Open files", "document.querySelector('#workspace-list')")
            for _ in range(200):
                if ben.js("document.querySelectorAll('.review-dialog .review-item').length > 2"):
                    break
                time.sleep(.05)
            else:
                raise AssertionError("files: " + ben.js("document.querySelector('#workspace-list').innerText + (document.querySelector('.review-dialog')?.innerText || 'no window')"))
            time.sleep(1.2), maya.js("1")  # a person is not faster, and the host allows 240 requests a minute
            ben.js("document.querySelector('.review-dialog').close()")
            ben.wait("!document.querySelector('.review-dialog')", "closed")
            click(maya, "Change…", "document.querySelector('#workspace-list')")
            maya.js("document.querySelector('.review-share').close()")
    for _ in range(30):  # the minute before was busy; both connections stay in use
        time.sleep(1)
        maya.js("1"), ben.js("1")
    rounds(10)
    before = used(ben), used(maya)
    rounds(30)
    after = used(ben), used(maya)
    print("30 rounds, MB and elements:", before, "->", after)
    check("no window stays behind", all(b[1] - a[1] <= 30 and b[0] - a[0] < 2 for a, b in zip(before, after)), (before, after))
    ben.js("window.__old = fetch; window.fetch = (u, o) => String(u).includes('/files') ? Promise.reject(new TypeError('Failed to fetch')) : __old(u, o)")
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    ben.wait("(document.querySelector('#toasts')?.innerText || '').includes('can’t be reached')", "a lost connection is said in words")
    ben.js("window.fetch = __old")
    click(maya, "Remove access", "document.querySelector('#workspace-list')")

    # --- The other way round: ben owns, the host asks ---
    link = next(w for w in api(ben, f"workspaces?channel={key}")["body"]["workspaces"])["link_id"]
    bens = folder(ben, "bens-shop")
    workspaces.link(ben.tmp / "data", link, bens)
    ben.js("Workspaces.show()")
    maya.js("Workspaces.show()")
    says(maya, "#workspace-list", "ben/shop", "maya sees ben's copy", 600)
    click(maya, "Ask to use", "document.querySelector('#workspace-list')")
    allow(ben, "maya", "Edit and review later")
    click(ben, "Allow", "document.querySelector('.review-share')")
    says(maya, "#workspace-list", "Edit and review later", "maya may edit", 600)
    who = next(c for c in api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["copies"])["member"]
    back = {"channel": "launch", "workspace": made["id"], "owner": who}
    got = api(maya, "workspace-use/read", {**back, "path": "README.md"})["body"]
    api(maya, "workspace-use/change", {**back, "files": [dict(path="README.md", op="modify", version=got["version"], text="From maya\n")], "note": ""})
    check("only ben's copy changed", (bens / "README.md").read_text() == "From maya\n" and (shop / "README.md").read_text() == "Shop\n")
    lines = maya.js("[...document.querySelectorAll('#messages .system-msg, #messages .message')].map(e => e.textContent).join('\\n')")
    for line in ("ben asked to use maya/shop.", "maya lets ben use maya/shop: Read only.", "ben suggested a change to 1 file in maya/shop.", "maya accepted 1 file from ben in maya/shop.",
                 "ben’s agent codex changed 2 files in maya/shop.", "maya does not let ben use maya/shop.", "ben lets maya use ben/shop: Edit and review later."):
        check("everyone reads: " + line, line in lines, lines)
    check("and never a file name", "README" not in lines and "cart.py" not in lines, lines)
    for page, name in ((maya, "maya"), (ben, "ben")):
        for width, height in ((1280, 800), (360, 740)):
            page.resize(width, height)
            time.sleep(.3)
            check(f"{name}'s page fits at {width}", page.js("document.documentElement.scrollWidth <= innerWidth"))
    shot(ben, "phone")
    # --- Removing: a member not while others use it, the host always; also for someone who was away ---
    ben.resize(1280, 800)
    refused = api(ben, f"workspaces/{made['id']}?channel={key}", method="DELETE")
    check("ben can't remove what maya uses", refused["status"] == 409 and "still uses" in refused["body"]["detail"], refused)
    ben.js("Workspaces.show()")
    ben.wait("[...document.querySelectorAll('.workspace-x, .workspace-manage button')].filter(b => b.disabled).length === 2", "both are grey for ben")
    check("the host renames", api(maya, f"workspaces/{made['id']}?channel=launch", {"name": "store"}, method="PATCH")["status"] == 200)
    ben.js("Workspaces.show()")
    says(ben, "#workspace-list", "maya/store", "ben reads the new name", 600)
    check("the host removes", api(maya, f"workspaces/{made['id']}?channel=launch", method="DELETE")["status"] == 200)
    again = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    rows = api(ben, f"workspaces?channel={key}")["body"]["workspaces"]
    check("the new one is another one, without ben's folder", [r["id"] for r in rows] == [again["id"]] and again["id"] != made["id"] and not rows[0]["linked"], rows)
    check("old rights don't reach it", api(maya, "workspace-use/read", {**back, "path": "README.md"})["status"] != 200
          and api(maya, "workspace-use/read", {**back, "workspace": again["id"], "path": "README.md"})["status"] != 200)
    check("all files are still there", (bens / "README.md").read_text() == "From maya\n" and (shop / "README.md").exists())
    check("ben may remove it now", api(ben, f"workspaces/{again['id']}?channel={key}", method="DELETE")["status"] == 200
          and not api(maya, "workspaces?channel=launch")["body"]["workspaces"])
    print("workspace_use: all passed")
