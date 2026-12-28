"""Two real installations in one file: everybody types at once, sees the other, searches, comments, goes back to an earlier version.

Nothing is faked. Maya hosts and owns the folder. Run: ../../.tools/desktop-qt/bin/python workspace_live.py [--shots FOLDER]
"""
import asyncio
import base64
import json
import subprocess
import sys
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from layout_matrix import AUDIT, THEMES
from live_harness import ROOT, LiveRoom

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None


async def tool(url, token, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool("chat_workspace", args)).content[0].text


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None):
    return page.js(f"""fetch('/api/{path}', {{method: {json.dumps('GET' if body is None else 'POST')}, headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
        body: {'undefined' if body is None else 'JSON.stringify(' + json.dumps(body) + ')'}}}).then(async r => ({{status: r.status, body: await r.json()}}))""")


def shot(page, name):
    if SHOTS:
        time.sleep(.5)
        (SHOTS / f"live-{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


WINDOW = "document.querySelector('.workspace-window')"
BOX = f"[...({WINDOW}?.querySelectorAll('.workspace-file') || [])].find(f => f.checkVisibility({{visibilityProperty: true}}))"


def click(page, text, within="document"):
    page.js(f"""(() => {{ const b = [...{within}.querySelectorAll('button')].find(b => b.textContent.trim().startsWith({json.dumps(text)}) && b.checkVisibility({{visibilityProperty: true}}));
        if (!b) throw new Error('no button ' + {json.dumps(text)}); b.click(); }})()""")


def text(page):
    return page.js(f"""(async () => {{ const {{EditorView}} = await import('/static/vendor/codemirror.js?v=3');
        const c = {BOX}?.querySelector('.cm-content'); return c ? EditorView.findFromDOM(c).state.doc.toString() : null; }})()""")


def press(page, key):
    for kind in ("keyDown", "keyUp"):
        page.call("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode={"Enter": 13}[key], **({"text": "\r"} if kind == "keyDown" else {}))


def cursor(page, at, to=None):
    page.js(f"""(async () => {{ const {{EditorView}} = await import('/static/vendor/codemirror.js?v=3');
        const v = EditorView.findFromDOM({BOX}.querySelector('.cm-content')); v.focus(); v.dispatch({{selection: {{anchor: {at}, head: {at if to is None else to}}}}}); }})()""")


def until(ok, what, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if got := ok():
            print("ok:", what, flush=True)
            return got
        time.sleep(.05)
    raise AssertionError(what)


def same(*pages, has=()):
    texts = [text(p) for p in pages]
    return len(set(texts)) == 1 and texts[0] is not None and all(h in texts[0] for h in has)


def open_file(page, path):
    page.js(f"""(() => {{ const i = {WINDOW}.querySelector('.wt-find'); i.value = {json.dumps(path)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()""")
    page.wait(f"!![...{WINDOW}.querySelectorAll('[role=treeitem]')].find(e => e.textContent.includes({json.dumps(path.split('/')[-1])}))", "the tree shows " + path, 300)
    page.js(f"[...{WINDOW}.querySelectorAll('[role=treeitem]')].find(e => e.textContent.includes({json.dumps(path.split('/')[-1])})).dispatchEvent(new MouseEvent('click', {{bubbles: true, detail: 2}}))")
    page.wait(f"{BOX}?.dataset.path === {json.dumps(path)} && !!{BOX}.querySelector('.cm-content')", path + " is open", 400)


def share(maya, ben):
    for page in (maya, ben):
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
        page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    api(maya, "settings", None)
    maya.wait("Shared.canHost() && Shared.canJoin()", "sharing is ready", 400)
    maya.wait("""(() => { document.querySelector('#channel-add-menu')?.remove();
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click();
        return document.querySelectorAll('#channel-add-menu button').length === 3; })()""", "a shared channel can be made")
    maya.js("document.querySelectorAll('#channel-add-menu button')[2].click()")
    maya.js("(() => { const i = document.querySelector('#new-shared-dialog input'); i.value = 'launch'; i.dispatchEvent(new Event('input', {bubbles: true})); document.querySelector('#new-shared-dialog .primary').click(); })()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    maya.js("if (username === 'user') { const i = document.querySelector('#invite-dialog input'); i.value = 'maya'; i.dispatchEvent(new Event('input', {bubbles: true})); }")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    ben.js(f"(() => {{ const i = document.querySelector('#join-dialog input'); i.value = {json.dumps(maya.js('__copied'))}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
    ben.js("(() => { const i = document.querySelector('#join-dialog .shared-card ~ label input'); i.value = 'ben'; i.dispatchEvent(new Event('input', {bubbles: true})); document.querySelector('#join-dialog .primary').click(); })()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)


def readable(page, what):
    page.js(AUDIT)
    page.wait("!document.querySelector('.toast')", "notices gone")
    before = page.js("document.documentElement.dataset.theme || ''")
    for name in THEMES:
        page.js(f"document.documentElement.dataset.theme = {json.dumps(name)}")
        time.sleep(.3)
        bad = page.js("__contrast()")
        check(f"{what} is readable in {name}", not bad, bad)
    page.js(f"document.documentElement.dataset.theme = {json.dumps(before)}")
    for size in ((360, 740), (900, 700), (1440, 900)):
        page.resize(*size)
        time.sleep(.4)
        bad = page.js("__audit('.workspace-window')")
        check(f"{what} fits at {size[0]}", not bad, bad)


with LiveRoom() as maya, LiveRoom() as ben:
    share(maya, ben)
    key = ben.js("activeChannel")
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    shop = (maya.tmp / "shop").resolve()
    (shop / "src").mkdir(parents=True)
    cart = shop / "src/cart.py"
    cart.write_text("def total(items):\n    return sum(i.price for i in items)\n")
    (shop / "README.md").write_text("Shop\n")
    (shop / ".env").write_text("PASSWORD=never-leaves\n")
    subprocess.run(["git", "init", "-q", str(shop)], check=True)
    subprocess.run(["git", "-C", str(shop), "add", "src", "README.md"], check=True)
    subprocess.run(["git", "-c", "user.name=m", "-c", "user.email=m@example.com", "-C", str(shop), "commit", "-qm", "x"], check=True)
    workspaces.link(maya.tmp / "data", made["link_id"], shop)
    maya.js("WorkspaceUse.load()")
    ben.wait("document.querySelector('#side-workspace .side-name')?.innerText.includes('maya/shop')", "ben sees the workspace", 600)
    me = next(m for m in maya.js("fetch('/api/sharing', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")["channels"][0]["members"] if m["name"] == "ben")["member_id"]
    rights = lambda **r: api(maya, "workspace-use/answer", dict(channel="launch", workspace=made["id"], member=me, ack_full=True,
                                                               rights=r and dict(dict(read=True, create=True, modify=True, delete=False, review="end"), **r) or None))
    assert rights(read=True)["status"] == 200
    for page in (maya, ben):
        page.resize(1440, 900)
        page.js("Changes.toggle(true)")
        page.wait("!![...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'Open files')", "Open files is there for both", 600)
    words = maya.js("document.querySelector('#workspace-list .workspace').innerText")
    check("the card is short", all(x not in words for x in ("Ask an agent", "working on", "Unlink", "Rename")), words)
    shot(maya, "card-owner")
    shot(ben, "card-member")
    for page in (maya, ben):
        click(page, "Open files", "document.querySelector('#workspace-list')")
        page.wait(f"{WINDOW}?.querySelectorAll('[role=treeitem]').length > 1", "the tree", 400)
        check("a key never shows", ".env" not in page.js(f"{WINDOW}.innerText"))
        guide = page.js(f"{WINDOW}.querySelector('.workspace-intro').innerText")
        check("live editing guide", "real time" in guide, guide)
        check("only owner gets Terminal", ("Terminal" in guide) == (page is maya), guide)
        check("only owner gets channel tagging instructions", ("Edit channels" in guide) == (page is maya), guide)
        open_file(page, "src/cart.py")
    check("the owner's says whose it is", "Yours" in maya.js(f"{WINDOW}.querySelector('.workspace-may').textContent"))
    def buttons(page, words):
        row = f"[...{BOX}.querySelectorAll('.ff-thread')].find(t => t.textContent.includes({json.dumps(words)}))"
        return page.js(f"[...({row}?.querySelectorAll('.ff-header button') || [])].filter(b => b.style.display !== 'none' && !b.hidden).map(b => b.textContent)")

    def close(page, words, label):
        # The news of a click can be on the page before its answer; until then the button is off, and a click is nothing.
        page.wait(f"!![...[...{BOX}.querySelectorAll('.ff-thread')].find(t => t.textContent.includes({json.dumps(words)})).querySelectorAll('.ff-header button')].find(b => b.textContent === {json.dumps(label)} && !b.disabled)", label + " can be clicked", 300)
        page.js(f"[...[...{BOX}.querySelectorAll('.ff-thread')].find(t => t.textContent.includes({json.dumps(words)})).querySelectorAll('.ff-header button')].find(b => b.textContent === {json.dumps(label)}).click()")

    def both_see(words, why):
        for page in (maya, ben):
            page.wait(f"{BOX}.querySelector('.file-feedback').innerText.includes({json.dumps(words)})", why, 300)

    first = "Count the pieces too?"
    for page in (maya, ben):
        click(page, "Discussion", BOX)
    for page, msg in ((ben, first), (maya, "Only maya closes this")):
        page.js(f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
        page.call("Input.insertText", text=msg)
        press(page, "Enter")
        both_see(msg, "new thread")
        close(maya, msg, "Mark done")
        both_see("Done by maya · " + ("ben" if page is ben else "maya") + ": ", "closed")
    # A returning starter keeps their thread, without gaining file-edit rights.
    before_revoke = cart.read_bytes()
    assert rights()["status"] == 200
    ben.wait(f"!{WINDOW}", "revoking access closes the member's window", 600)
    check("no file access while revoked", api(ben, "workspace-use/live/files", {
        "channel": key, "workspace": made["id"], "owner": "owner"})["status"] == 403)
    assert rights(read=True, modify=False, create=False, review="before")["status"] == 200
    ben.wait("WorkspaceUse.holders(" + json.dumps(made["id"]) + ").some(c => c.state === 'allowed' && c.rights.read && !c.rights.modify)", "read-only grant arrives", 600)
    ben.js("document.querySelector('#side-workspace .side-name').click()")
    ben.wait(f"!!{WINDOW}?.querySelector('[role=treeitem]')", "member can browse again", 400)
    guide = ben.js(f"{WINDOW}.querySelector('.workspace-intro').innerText")
    check("read-only guide", "Discussion" in guide and all(w not in guide for w in
          ("Terminal", "Commit", "Edit text", "Suggest a change", "Edit channels")), guide)
    open_file(ben, "src/cart.py")
    check("restored read-only", ben.js(f"{BOX}.querySelector('.cm-content').getAttribute('aria-readonly') === 'true'"))
    click(ben, "Discussion", BOX)
    both_see("Done by maya · maya: Only", "owner thread still closed")
    check("member can reopen their own", buttons(ben, first) == ["Reopen"], buttons(ben, first))
    check("no reopen on the owner's thread", not buttons(ben, "Only maya closes"), buttons(ben, "Only maya closes"))
    close(ben, "Only maya closes", "Reopen")  # simulate an old window with a stale control
    ben.wait(f"{BOX}.querySelector('.file-feedback').innerText.includes('Only the person who started this discussion')", "owner refuses stale reopen", 300)
    check("both threads remain closed", all(p.js(f"{BOX}.querySelectorAll('.ff-done').length") == 2 for p in (maya, ben)))
    close(ben, first, "Reopen")
    both_see(first, "starter reopened")
    for page in (maya, ben):
        page.wait(f"{BOX}.querySelectorAll('.ff-done').length === 1", "just one reopened", 300)
    close(ben, first, "Mark done")
    both_see("Done by ben · ben: ", "both see the starter close it again")
    field = f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input')"
    ben.js(f"{field}.focus()")
    ben.call("Input.insertText", text="Keep this unsent")
    assert rights()["status"] == 200
    ben.wait(f"{field}.readOnly && {field}.value === 'Keep this unsent'", "draft locked", 600)
    assert rights(read=True, modify=False, create=False, review="before")["status"] == 200
    ben.wait(f"!{field}.readOnly && {field}.value === 'Keep this unsent'", "draft editable again", 600)
    check("file still read-only", ben.js(f"{BOX}.querySelector('.cm-content').getAttribute('aria-readonly') === 'true'"))
    check("no autosend", maya.js(f"!{BOX}.querySelector('.ff-list').innerText.includes('Keep this unsent')"))
    ben.js(f"{field}.focus()")
    press(ben, "Enter")
    both_see("Keep this unsent", "sent after access returns")
    # The field is locked until the answer is there, which can be after the news of the message.
    ben.wait(f"!{field}.readOnly && {field}.value === ''", "the field is free again", 300)
    check("no file changes", cart.read_bytes() == before_revoke)
    assert rights(read=True)["status"] == 200
    ben.wait(f"{BOX}.querySelector('.cm-content').isContentEditable", "editing granted", 600)
    ben.js(f"{field}.focus()")
    ben.call("Input.insertText", text="Second draft")
    ben.js("""window.__fetch = window.fetch;
        window.fetch = (path, opts) => String(path).endsWith('/live/push')
            ? Promise.reject(new TypeError('offline')) : __fetch(path, opts);""")
    cursor(ben, 0)
    ben.call("Input.insertText", text="# local only\n")
    ben.wait(f"{BOX}.querySelector('.workspace-state').textContent.includes('Not connected')", "unsent edit", 300)
    assert rights()["status"] == 200
    ben.wait(f"!!{BOX}.querySelector('.workspace-undone') && {field}.readOnly", "both drafts locked", 600)
    ben.js("window.fetch = window.__fetch")
    assert rights(read=True, modify=False, create=False, review="before")["status"] == 200
    ben.wait(f"!{field}.readOnly && {field}.value === 'Second draft'", "both drafts recovered", 600)
    check("unsent file kept separately", ben.js(f"!!{BOX}.querySelector('.workspace-undone')"))
    check("no writes on restoring access", cart.read_bytes() == before_revoke)
