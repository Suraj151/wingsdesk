"""Two real installations in one file: everybody types at once, sees the other, searches, comments, goes back to an earlier version.

Nothing is faked. Maya hosts and owns the folder. Run: ../../.tools/desktop-qt/bin/python workspace_live.py [--shots FOLDER] [--reconnect] [--large]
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
    page.wait(f"!![...{WINDOW}.querySelectorAll('[role=tree][aria-label=Files] [role=treeitem]')].find(e => e.textContent.includes({json.dumps(path.split('/')[-1])}))", "the tree shows " + path, 300)
    page.js(f"[...{WINDOW}.querySelectorAll('[role=tree][aria-label=Files] [role=treeitem]')].find(e => e.textContent.includes({json.dumps(path.split('/')[-1])})).dispatchEvent(new MouseEvent('click', {{bubbles: true, detail: 2}}))")
    page.wait(f"{BOX}?.dataset.path === {json.dumps(path)} && {BOX}.querySelector('.cm-content')?.checkVisibility({{visibilityProperty: true}})", path + " is open", 400)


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


if "--large" in sys.argv:
    from large_team import TeamRoom
else:
    TeamRoom = LiveRoom

with TeamRoom() as maya, LiveRoom() as ben:
    if "--reconnect" in sys.argv:
        from workflows_shared import own_port
        own_port(maya)
        for page in (maya, ben):
            (page.home / ".local").chmod(0o700)
    share(maya, ben)
    if "--index" in sys.argv:
        maya.js("(() => { const i = document.querySelector('#input'); i.value = 'Please review the cart changes.'; i.dispatchEvent(new Event('input')); void sendMessage(); })()")
        ben.wait("[...document.querySelectorAll('#messages .message')].some(m=>m.innerText.includes('cart changes') && m.querySelector('.msg-num')?.textContent === '#' + m.dataset.id.split('-').pop())", "shared message number")
    key = ben.js("activeChannel")
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    shop = (maya.tmp / "shop").resolve()
    if "--large" in sys.argv:
        import large_project
        large_project.populate(shop)
    else:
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
    me = next(m for room in maya.js("fetch('/api/sharing', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")["channels"] if room["channel"] == "launch" for m in room["members"] if m["name"] == "ben")["member_id"]
    rights = lambda **r: api(maya, "workspace-use/answer", dict(channel="launch", workspace=made["id"], member=me, ack_full=True,
                                                               rights=r and dict(dict(read=True, create=True, modify=True, delete=False, review="end"), **r) or None))
    assert (rights(delete=True, review="full") if "--large" in sys.argv else rights(read=True))["status"] == 200
    for page in (maya, ben):
        page.resize(1440, 900)
        page.js("Changes.toggle(true)")
        page.wait("!![...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'Open files')", "Open files is there for both", 600)
    if "--large" in sys.argv:
        large_project.exercise(sys.modules[__name__], shop, maya, ben)
        sys.exit(0)
    words = maya.js("document.querySelector('#workspace-list .workspace').innerText")
    check("the card is short", all(x not in words for x in ("Ask an agent", "working on", "Unlink", "Rename")), words)
    shot(maya, "card-owner")
    shot(ben, "card-member")
    for page in (maya, ben):
        click(page, "Open files", "document.querySelector('#workspace-list')")
        page.wait(f"{WINDOW}?.querySelectorAll('[role=treeitem]').length > 1", "the tree", 400)
        check("a key never shows", ".env" not in page.js(f"{WINDOW}.innerText"))
        open_file(page, "src/cart.py")
    check("the owner's says whose it is", "Yours" in maya.js(f"{WINDOW}.querySelector('.workspace-may').textContent"))

    if "--index" in sys.argv:
        def press(selector):
            ben.wait(f"!!document.querySelector('{selector}')", selector)
            ben.js(f"document.querySelector('{selector}').click()")
        def staged():
            return subprocess.check_output(["git", "-C", str(shop), "diff", "--cached", "--name-only"]).decode()
        ben.js("(() => { const i = document.querySelector('.wt-find'); i.value = ''; i.dispatchEvent(new Event('input', {bubbles:true})); })()")
        (shop / "notes.md").write_text("Check totals")
        (shop / "guide.md").write_text("Review tax")
        press(".wt-refresh:not([hidden])")
        press("[data-git=stage]")
        ben.wait("!!document.querySelector('[data-git=unstage]')", "single staged")
        assert len(staged().splitlines()) == 1
        assert not ben.js("!!document.querySelector('.wt-commit:not([hidden])')")
        press(".wt-group-head")
        ben.wait("!!document.querySelector('.wt-group-head[aria-expanded=false]')", "fold")
        press(".wt-group-head")
        press(".workspace-chat")
        ben.wait("document.querySelector('.workspace-window').getBoundingClientRect().right <= document.querySelector('#messages').getBoundingClientRect().left+1", "chat on right")
        shot(ben, "member-index")
        press("[data-git=stage_all]")
        ben.wait("!document.querySelector('[data-git=stage_all]')", "all staged")
        assert len(staged().splitlines()) == 2
        press("[data-git=unstage_all]")
        ben.wait("!document.querySelector('[data-git=unstage_all]')", "unstaged")
        assert not staged()
        assert rights(create=False, modify=False, review="before")["status"] == 200
        ben.wait("document.querySelector('.wt-refresh')?.hidden && !document.querySelector('[data-git]')", "read access")
        assert rights(delete=True, review="full")["status"] == 200
        press(".wt-refresh:not([hidden])")
        press("[data-git=stage]")
        press("[data-git=unstage]")
        ben.wait("!document.querySelector('[data-git=unstage]')", "full access unstage")
        assert not staged()
        press(".workspace-chat")
        ben.wait("!document.querySelector('#app-main.reader-beside')", "chat hidden")
        # Preview the approval UI without granting anyone a terminal.
        maya.js("Hub.emit('terminal_pair',{request:{step:'offer',id:'preview',channel:'launch',project:'shop',name:'ben'}})")
        maya.wait("document.querySelector('.terminal-request')?.innerText.includes('commit and push')", "owner warning")
        shot(maya, "approval")
        print("Shared index controls passed")
        sys.exit(0)

    if "--reconnect" in sys.argv:
        def draft(page):
            click(page, "Discussion", BOX)
            field = f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input')"
            page.js(f"{field}.focus()")
            page.call("Input.insertText", text="Keep this draft 📝")
            click(page, "File", BOX)
            check("draft marked on File", "Draft" in page.js(f"{BOX}.querySelector('.workspace-views').innerText"))
            check("unload protected", page.js("!window.dispatchEvent(new Event('beforeunload', {cancelable:true}))"))
            page.js("window.__ask = 0; window.confirm = () => { ++window.__ask; return false; }")
            for action in [".review-x", ".workspace-tab-x"]:
                page.js(f"{WINDOW}.querySelector('{action}').click()")
            page.js("closeReader()")
            check("file, window and navigation all ask", page.js("__ask === 3 && WorkspaceWindow.current().hasUnsaved() === true"))
            click(page, "Discussion", BOX)
            return field

        def stop(page):
            page.call("Page.navigate", url="about:blank")
            page.server.terminate()
            page.server.wait(timeout=20)

        def start(page):
            token = page._start_server()
            page.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop":token})
            page.open_page()
            page.call("Page.bringToFront")
            page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "connected", 600)
            page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

        field = draft(ben)
        stop(maya)
        cursor(ben, 0)
        ben.call("Input.insertText", text="# guest offline\n")
        ben.wait(f"{BOX}.querySelector('.workspace-state').textContent.includes('Not connected')", "offline warning", 700)
        start(maya)
        maya.wait("!!Shared.host('launch')", "owner is back", 600)
        maya.js("switchChannel('launch')")
        ben.js("window.dispatchEvent(new Event('focus'))")
        ben.wait(f"!!{WINDOW}?.querySelector('.workspace-undone')", "recovery", 2400)
        check("unsaved text is never called saved", ben.js(f"{BOX}.querySelector('.workspace-state').textContent !== 'Saved'"))
        check("draft still visible", ben.js(f"{field}.value === 'Keep this draft 📝' && {field}.checkVisibility({{visibilityProperty: true}})"))
        click(ben, "Put my text in", BOX)
        until(lambda: cart.read_text().count("guest offline") == 1, "recovered edit saved once", 40)
        ben.js(f"{field}.focus()")
        press(ben, "Enter")
        ben.wait(f"!{field}.value && !WorkspaceWindow.current().hasUnsaved()", "sent and saved", 500)
        stop(ben)
        start(ben)
        ben.wait(f"Shared.is('{key}')", "guest rejoined", 900)
        ben.wait(f"!!document.querySelector('#channel-sidebar-list [data-channel={key}] .channel-sidebar-row-label')", "joined channel", 400)
        ben.js(f"document.querySelector('#channel-sidebar-list [data-channel={key}] .channel-sidebar-row-label').click()")
        ben.wait("document.querySelector('#side-workspace .side-name')?.innerText.includes('maya/shop')", "guest sees workspace", 900)
        ben.js("document.querySelector('#side-workspace .side-name').click()")
        ben.wait(f"!!{WINDOW}?.querySelector('[role=treeitem]')", "guest opens workspace", 600)
        open_file(ben, "src/cart.py")
        until(lambda: text(ben) == cart.read_text(), "guest restart shows the saved text")
        maya.wait("!!document.querySelector('#side-workspace .side-name')", "owner workspace", 400)
        maya.js("document.querySelector('#side-workspace .side-name').click()")
        maya.wait(f"!!{WINDOW}?.querySelector('[role=treeitem]')", "owner opens workspace", 600)
        open_file(maya, "src/cart.py")
        # Freeze only the guest renderer while the host types.
        ben.call("Page.setWebLifecycleState", state="frozen")
        cursor(maya, 0)
        maya.call("Input.insertText", text="# changed during sleep\n")
        until(lambda: "changed during sleep" in cart.read_text(), "host saves during guest sleep")
        ben.call("Page.setWebLifecycleState", state="active")
        ben.js("window.dispatchEvent(new Event('focus'))")
        until(lambda: same(maya, ben, has=("changed during sleep",)), "guest catches up after waking")

        click(ben, "Discussion", BOX)
        ben.wait(f"{BOX}.querySelector('.ff-list').innerText.includes('Keep this draft')", "guest restart shows the comment", 400)
        click(ben, "File", BOX)
        field = draft(ben)
        # Hold back writes while the owner withdraws permission. Other traffic stays live.
        ben.js("""window.__fetch = window.fetch;
            window.fetch = (path, opts) => String(path).endsWith('/live/push')
                ? Promise.reject(new TypeError('offline')) : __fetch(path, opts);""")
        cursor(ben, 0)
        ben.call("Input.insertText", text="# must stay local\n")
        ben.wait(f"{BOX}.querySelector('.workspace-state').textContent.includes('Not connected')", "unsent edit", 300)
        assert rights()["status"] == 200
        ben.wait(f"!{BOX}.querySelector('.cm-content').isContentEditable", "access revoked", 600)
        check("draft remains available to copy", ben.js(f"{field}.value === 'Keep this draft 📝' && {field}.checkVisibility({{visibilityProperty: true}})"))
        ben.js("window.fetch = window.__fetch; window.__copy = ''; copyChatContent = async t => { __copy = t; }")
        ben.wait(f"!!{BOX}.querySelector('.workspace-undone') && {field}.readOnly", "can recover", 400)
        click(ben, "Copy my text", BOX)
        check("local copy after revocation", ben.js("__copy.includes('must stay local')"))
        check("no sending or applying after revocation", ben.js(f"{BOX}.querySelector('.ff-submit').disabled && !{BOX}.innerText.includes('Put my text in')"))
        check("nothing written after revocation", "must stay local" not in cart.read_text())
        ben.wait(f"{BOX}.querySelector('.workspace-undone').innerText.includes('The owner denied access to this workspace.')", "confirmed denial explained", 300)
        ben.wait("document.querySelector('#side-workspace').innerText.includes('maya denied access') && document.querySelector('.workspace-may').textContent === 'Access denied by owner'", "no stale edit permission", 300)
        shot(ben, "ask-again")
        click(ben, "Ask for access", BOX)
        ben.wait(f"{BOX}.innerText.includes('Waiting for approval')", "access request pending", 200)
        until(lambda: api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["asks"], "owner receives the request")
        check("request preserves draft without saving", ben.js(f"{field}.value === 'Keep this draft 📝' && {field}.readOnly") and "must stay local" not in cart.read_text())
        print("workspace reconnect passed")
        sys.exit(0)

    # --- An agent that ben starts after he joined ---
    ben.js("document.querySelector('#members-btn').click()")
    ben.wait("!!document.querySelector('#members-dialog .members-list')", "the members", 100)
    check("no agent of his yet", not ben.js("!!document.querySelector('#members-dialog .add-agent')"))
    ben.register("claude")
    ben.wait("[...document.querySelectorAll('#members-dialog .member-row')].some(r => r.innerText.includes('ben/claude') && r.querySelector('.add-agent'))", "the new one is offered at once", 100)
    ben.js("document.querySelector('#members-dialog .add-agent').click()")
    ben.js("document.querySelector('#ask-once .review-main')?.click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=claude]')", "and can be added", 400)
    ben.js("document.querySelector('#members-dialog').close()")

    # --- Both type at once ---
    cursor(maya, 0)
    cursor(ben, len(cart.read_text()))
    for n in range(12):
        maya.call("Input.insertText", text=f"# maya {n}\n" if n % 2 == 0 else f"# 😀 {n}\n")
        ben.call("Input.insertText", text=f"b{n} = {n}\n")
    until(lambda: same(maya, ben, has=("# maya 10", "# 😀 11", "b11 = 11")), "both have every word of both")
    got = text(maya)
    check("in the order each wrote them", got.index("b0 =") < got.index("b5 =") < got.index("b11 ="), got)
    until(lambda: cart.read_text() == got, "saved by itself")
    for page in (maya, ben):
        page.wait(f"{BOX}.querySelector('.workspace-state').textContent === 'Saved'", "and said", 300)
        page.wait(f"{WINDOW}.querySelectorAll('.workspace-face').length === 2", "both faces are at the top", 300)
        page.wait(f"!!{BOX}.querySelector('.live-lines .live-face')", "and one at the line of the other", 300)
    maya.wait(f"{WINDOW}.querySelector('.wt-count').textContent === '1'", "the changed file is listed at once", 100)
    shot(maya, "together")
    # Check the same avatar in both profiles while the editor is mounted.
    def presence(source, name, value, selector=".workspace-face"):
        source.js(f"""(() => {{
            const select = document.getElementById('member-status');
            select.value = '{value}';
            select.dispatchEvent(new Event('change'));
        }})()""")
        expected = "active" if value == "auto" else value
        for page in (maya, ben):
            page.wait(f"""(nodes => nodes.length && nodes.every(box => {{
                const dot = getComputedStyle(box, '::after'), outer = box.closest('.live-face');
                return box.dataset.presence === '{expected}' && dot.display !== 'none' &&
                    parseFloat(dot.width) >= 5 && outer.title.endsWith(' · {expected.title()}') &&
                    outer.getAttribute('aria-label') === outer.title;
            }}))([...{WINDOW}.querySelectorAll('{selector} .person-avatar[data-person="{name}"]')])""",
                      f"{name} {expected} in {selector}", 300)

    presence(maya, "maya", "busy")
    presence(ben, "ben", "away")
    presence(maya, "maya", "offline")
    presence(maya, "maya", "auto")
    presence(ben, "ben", "auto")
    check("both sides see current availability without reopening", same(maya, ben, has=("b11 = 11",)))

    # --- One grey line for the file ---
    for page in (maya, ben):
        page.wait("""(rows => rows.filter(r => !r.classList.contains('file-folded')).length === 1 && rows.at(-1).textContent.startsWith('ben and maya edited '))
            ([...document.querySelectorAll('#messages [data-workspace-file]')])""", "one grey line says who edits", 300)
    sent = [m["text"] for m in maya.js("fetch('/api/messages?channel=launch', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")]
    check("the line itself never has the name of the file", any("edited a file in maya/shop." in t for t in sent) and not any("cart" in t for t in sent), sent)

    # --- Another program on maya's computer ---
    cart.write_text("# from another program\n" + cart.read_text())
    until(lambda: same(maya, ben, has=("# from another program",)), "what another program writes appears for both")

    # --- Feedback on a line ---
    click(ben, "Discussion", BOX)
    at = len(text(ben)[:text(ben).index("return sum")].encode("utf-16-le")) // 2
    cursor(ben, at, at + len("return sum(i.price"))
    ben.js(f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
    ben.call("Input.insertText", text="Count the pieces too? @ma")
    ben.wait(f"{BOX}.querySelector('.ff-menu').checkVisibility({{visibilityProperty: true}}) && {BOX}.querySelector('.ff-menu').innerText.includes('@maya')", "@ offers who may open the file", 100)
    press(ben, "Enter")
    press(ben, "Enter")
    maya.wait(f"{BOX}.querySelector('.workspace-views .news')?.textContent === 'Discussion 1'", "maya sees a mark for new feedback", 300)
    click(maya, "Discussion", BOX)
    maya.wait(f"{BOX}.innerText.includes('Count the pieces too?')", "and reads it", 300)
    check("with the line it is about", "return sum(i.price" in maya.js(f"{BOX}.querySelector('.ff-thread').innerText"))
    presence(ben, "ben", "busy", ".ff-avatar")
    presence(ben, "ben", "auto", ".ff-avatar")
    maya.js(f"(() => {{ const i = {BOX}.querySelector('.ff-thread .ff-input'); [...{BOX}.querySelectorAll('.ff-thread button')].find(b => b.textContent === 'Reply to thread').click(); i.value = 'Yes, please.'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    maya.js(f"{BOX}.querySelector('.ff-thread [aria-label=\"Send reply\"]').click()")
    ben.wait(f"{BOX}.innerText.includes('Yes, please.')", "ben reads the answer", 300)
    said = "[...document.querySelectorAll('#messages .message')].find(m => m.textContent.includes('please look at the discussion of a file in'))"
    maya.wait(f"!!{said}", "maya gets a message in the channel", 300)
    check("it has neither the file nor the words", "cart" not in maya.js(f"{said}.innerHTML") and "pieces" not in maya.js(f"{said}.textContent"), maya.js(f"{said}.innerHTML"))
    maya.js(f"{BOX}.querySelector('.workspace-views').closest('.workspace-window').querySelector('.review-x').click()")
    maya.js(f"{said}.querySelector('.msg-tag').click()")
    maya.wait(f"{WINDOW} && {BOX}?.dataset.path === 'src/cart.py' && {BOX}.querySelector('.ff-thread')?.checkVisibility({{visibilityProperty: true}})", "and one click opens the file with its discussion", 400)
    shot(ben, "feedback")
    readable(ben, "the window with feedback")
    # Who closes a discussion: ben, who started it, and maya, whose workspace it is. Each sees who did it, and nobody else may.
    def buttons(page, words):
        row = f"[...{BOX}.querySelectorAll('.ff-thread')].find(t => t.textContent.includes({json.dumps(words)}))"
        return page.js(f"[...({row}?.querySelectorAll('.ff-header button') || [])].filter(b => b.style.display !== 'none' && !b.hidden).map(b => b.textContent)")

    def close(page, words, label):
        page.js(f"[...[...{BOX}.querySelectorAll('.ff-thread')].find(t => t.textContent.includes({json.dumps(words)})).querySelectorAll('.ff-header button')].find(b => b.textContent === {json.dumps(label)}).click()")

    def both_see(words, why):
        for page in (maya, ben):
            page.wait(f"{BOX}.querySelector('.file-feedback').innerText.includes({json.dumps(words)})", why, 300)

    first = "Count the pieces too?"
    for page, name in ((ben, "ben"), (maya, "maya")):
        check(f"{name} may close it", buttons(page, first) == ["Reply to thread", "Mark done"], buttons(page, first))
        close(page, first, "Mark done")
        both_see(f"Done by {name} · ben: ", f"both see that {name} closed it")
        shot(ben, "done-by-" + name)
        close(page, first, "Reopen")
        for each in (maya, ben):
            each.wait(f"!{BOX}.querySelector('.ff-done')", "open again for both", 300)
    for page in (maya, ben):
        close(page, first, "Mark done")  # both at once
    both_see("Done by ", "closed once")
    names = {page.js(f"{BOX}.querySelector('.ff-done > button').textContent") for page in (maya, ben)}
    check("with the same name for both", len(names) == 1, names)
    maya.js(f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
    maya.call("Input.insertText", text="Only maya closes this")
    press(maya, "Enter")
    both_see("Only maya closes this", "a discussion of maya")
    check("maya may close her own", buttons(maya, "Only maya closes") == ["Reply to thread", "Mark done"], buttons(maya, "Only maya closes"))
    check("ben may only answer it", buttons(ben, "Only maya closes") == ["Reply to thread"], buttons(ben, "Only maya closes"))
    close(ben, "Only maya closes", "Mark done")  # a click on the hidden button, as from an old page
    ben.wait(f"{BOX}.querySelector('.file-feedback').innerText.includes('Only the person who started this discussion')", "the owner's app refuses it and says why", 300)
    check("it is still open for both", all(p.js(f"{BOX}.querySelectorAll('.ff-done').length") == 1 for p in (maya, ben)))
    close(maya, "Only maya closes", "Mark done")
    both_see("Done by maya · maya: Only", "closed by maya")
    click(ben, "File", BOX)
    click(maya, "File", BOX)

    # --- Earlier versions ---
    click(maya, "Versions", BOX)
    maya.wait(f"{BOX}.querySelectorAll('.workspace-versions button').length >= 2", "earlier versions", 300)
    maya.js(f"[...{BOX}.querySelectorAll('.workspace-versions button')].at(-1).click()")
    maya.wait(f"{BOX}.querySelector('.workspace-version')?.innerText.includes('def total') && !{BOX}.querySelector('.workspace-version').innerText.includes('maya 0')", "the first one, as it was", 300)
    shot(maya, "versions")
    maya.js("window.confirm = t => { window.__asked = t; return true; }")
    click(maya, "Bring this version back", BOX)
    check("it asks first", "Everyone sees" in maya.js("__asked"))
    until(lambda: same(maya, ben) and "# maya 0" not in text(ben) and "def total" in text(ben), "both have the earlier text")
    until(lambda: "# maya 0" not in cart.read_text(), "and the file too")

    # --- Search, a new file, and going to a person ---
    ben.js(f"{WINDOW}.querySelector('.workspace-search-toggle').click()")
    ben.js(f"(() => {{ const i = {WINDOW}.querySelector('.workspace-search input'); i.value = 'shop'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    ben.wait(f"{WINDOW}.querySelector('.workspace-hit')?.innerText.includes('README.md')", "found in another file", 300)
    ben.js(f"{WINDOW}.querySelector('.workspace-hit-line').click()")
    ben.wait(f"{BOX}?.dataset.path === 'README.md'", "a click opens it", 300)
    check("two files are open", ben.js(f"{WINDOW}.querySelectorAll('.workspace-tab').length") == 2)
    shot(ben, "search")
    ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-face')].find(b => b.title.startsWith('maya')).click()")
    ben.wait(f"{BOX}?.dataset.path === 'src/cart.py'", "a click on maya's picture goes to her file", 300)

    # --- From the grey line to who changed what ---
    ben.js(f"{WINDOW}.querySelector('.review-x').click(); closePages()")
    ben.wait("[...document.querySelectorAll('#messages [data-workspace-file]')].some(r => /(edited|discussed) src\\/cart.py in maya\\/shop/.test(r.textContent) && /Who changed what|Open discussion/.test(r.textContent))", "with access the line has the name", 300)
    shot(ben, "line")
    ben.js("[...document.querySelectorAll('#messages [data-workspace-file] button')].at(-1).click()")
    ben.wait(f"{BOX}?.dataset.path === 'src/cart.py' && ({BOX}.querySelectorAll('.workspace-versions button').length >= 2 || {BOX}.querySelector('.ff-thread')?.checkVisibility({{visibilityProperty: true}}))", "and opens its versions or its discussion", 400)
    click(ben, "File", BOX)

    # --- The connection is interrupted while ben goes on writing ---
    ben.js("""window.__fetch = fetch; let cut = 1; window.fetch = async (u, o) => {
        if (String(u).includes('/live/push') && cut === 1) { cut = 2; return new Response('{"gone":true}', {headers: {'content-type': 'application/json'}}); }
        if (String(u).includes('/live/open') && cut === 2) { await new Promise(r => setTimeout(r, 2500)); cut = 0; }
        return __fetch(u, o);
    }""")
    cursor(ben, 0)
    ben.call("Input.insertText", text="# before ")
    time.sleep(1)
    ben.call("Input.insertText", text="and TYPED later\n")
    cursor(maya, len(text(maya).encode("utf-16-le")) // 2)
    maya.call("Input.insertText", text="# maya meanwhile\n")
    ben.wait(f"{BOX}.querySelector('.workspace-undone')?.innerText.includes('not saved')", "ben is told", 400)
    ben.js("window.fetch = __fetch")
    click(ben, "Put my text in", BOX)
    until(lambda: same(maya, ben, has=("# before and TYPED later", "# maya meanwhile")), "nothing is lost, of neither")

    # --- Eight people and a long name, also in a narrow window ---
    ben.js("""window.__fetch = fetch; window.fetch = async (u, o) => {
        const r = await __fetch(u, o);
        if (!String(u).includes('/live/files')) return r;
        const d = await r.json();
        if (d.people) d.people = {'README.md': [...'abcdefgh'].map(n => ({member: n, name: 'person-' + n.repeat(20), client: n, writing: false}))};
        return new Response(JSON.stringify(d), {headers: {'content-type': 'application/json'}});
    }""")
    for width in (1440, 700, 360):
        ben.resize(width, 800)
        want = 2 if width < 1000 else 6
        ben.wait(f"{WINDOW}.querySelectorAll('.workspace-faces .workspace-face').length === {want}", f"{want} pictures at {width}", 400)
        check(f"Chat and close are there at {width}", ben.js(f"{WINDOW}.querySelector('.workspace-chat').checkVisibility({{visibilityProperty: true}}) && {WINDOW}.querySelector('.review-x').checkVisibility({{visibilityProperty: true}})"))
        outside = ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-corner > button, .workspace-faces button')].filter(b => {{ const r = b.getBoundingClientRect(); return r.width < 20 || r.right > innerWidth || document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.closest('button') !== b; }}).map(b => b.textContent)")
        check(f"pictures, Chat and close can be clicked at {width}", outside == [], outside)
        ben.js(f"{WINDOW}.querySelector('.workspace-face.more').click()")
        check("all people are in the list", ben.js(f"{WINDOW}.querySelectorAll('.workspace-crowd-row').length") >= 8)
        shot(ben, f"crowd-{width}")
        ben.js(f"{WINDOW}.querySelector('.workspace-face.more').click()")
    ben.js("window.fetch = __fetch")
    ben.resize(1440, 900)

    # --- The permission is changed while ben writes ---
    rights(review="before")
    ben.wait(f"!!{BOX}.querySelector('.workspace-suggest')", "now ben can only suggest", 600)
    cursor(ben, 0)
    ben.call("Input.insertText", text="NOT ALLOWED")
    time.sleep(1.5)
    check("and nothing of it is written", "NOT ALLOWED" not in cart.read_text() + (text(maya) or ""))
    click(ben, "Suggest a change", BOX)
    ben.wait(f"!!{BOX}.querySelector('.workspace-note')", "the own draft", 300)
    cursor(ben, 0)
    ben.call("Input.insertText", text="# suggested\n")
    shot(ben, "suggest")
    click(ben, "Suggest to maya", BOX)
    until(lambda: api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["requests"], "maya gets the suggestion")
    check("not written yet", "# suggested" not in cart.read_text())
    rights()
    ben.wait(f"!{WINDOW}", "taken back: the window closes", 900)
    check("and nothing can be read any more", api(ben, "workspace-use/live/files", {"channel": key, "workspace": made["id"], "owner": "owner"})["status"] == 403)

    # --- A private channel has the same window ---
    maya.js(f"{WINDOW}.querySelector('.review-x').click(); switchChannel('general')")
    own = api(maya, "workspaces?channel=general", {"name": "notes"})["body"]
    (maya.tmp / "notes").mkdir()
    (maya.tmp / "notes/todo.md").write_text("# Todo\n")
    workspaces.link(maya.tmp / "data", own["link_id"], (maya.tmp / "notes").resolve())
    maya.js("Changes.toggle(true); Workspaces.show()")
    maya.wait("[...document.querySelectorAll('#workspace-list .workspace')].some(c => c.innerText.startsWith('notes') && c.innerText.includes('Open files'))", "the private workspace", 400)
    maya.js("[...document.querySelector('#workspace-list .workspace[aria-label=\"Workspace notes\"]').querySelectorAll('button')].find(b => b.textContent === 'Open files').click()")
    maya.wait(f"{WINDOW}?.querySelectorAll('[role=treeitem]').length >= 1", "its files", 400)
    open_file(maya, "todo.md")
    cursor(maya, 7)
    maya.call("Input.insertText", text="- buy milk\n")
    until(lambda: (maya.tmp / "notes/todo.md").read_text() == "# Todo\n- buy milk\n", "written in the private channel too")
    # Alone in a private channel: the picture is one's own, in the corner and in the tree, and says what it does here.
    maya.wait(f"{WINDOW}.querySelectorAll('.workspace-corner .live-face, [role=tree] .live-face').length >= 2", "maya's own picture", 400)
    said = maya.js(f"[...{WINDOW}.querySelectorAll('.live-face')].map(e => [e.title, e.querySelector('[data-picture]')?.dataset.picture, e.querySelector('[data-presence]')?.dataset.presence, (r => document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === e || !r.width)(e.getBoundingClientRect())])")
    check("never offline in one's own window", all(t.startswith("maya (you) · ") and p == "/api/profile/avatar" and s != "offline" for t, p, s, _ in said), said)
    check("pointing at it shows that", any(there for *_, there in said), said)
    # An agent, asked in the discussion.
    name, token = maya.register("claude")
    maya.wait("getMentionCandidates().some(m => m.name === 'claude')", "the agent is there", 400)
    click(maya, "Discussion", BOX)
    maya.js(f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
    maya.call("Input.insertText", text="@claude is milk enough?")
    press(maya, "Enter")
    maya.wait("[...document.querySelectorAll('#messages .message')].some(m => m.textContent.includes('@claude please look at the discussion of a file in'))", "the agent is called in the chat", 300)
    asked = maya.js("fetch('/api/messages?channel=general', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")[-1]["metadata"]["refs"][0]
    use = lambda **a: asyncio.run(tool(maya.mcp_url, token, dict(a, channel="general", workspace=f"{asked['owner']}/{asked['name']}")))
    got = json.loads(use(action="discussion", path=asked["file"]))["result"]
    check("it reads the file's name and the question", (got[0]["path"], got[0]["items"][0]["text"]) == ("todo.md", "@claude is milk enough?"), got)
    check("and answers there", "Answered" in use(action="answer", path="todo.md", message=got[0]["items"][0]["id"], note="Add bread."))
    maya.wait(f"{BOX}.querySelector('.ff-thread').innerText.includes('Add bread.') && {BOX}.querySelector('.ff-thread').innerText.includes('/claude')", "seen at once with the agent's name", 300)
    shot(maya, "agent")
    click(maya, "File", BOX)
    click(maya, "Chat", WINDOW)
    maya.wait("""(() => { const i = document.querySelector('#input'), r = i.getBoundingClientRect(); return i.checkVisibility({visibilityProperty: true}) && !i.closest('[inert]') && i.contains(document.elementFromPoint(r.x + 9, r.y + 9)); })()""", "the chat stands beside it", 100)
    maya.wait("(() => { const m = document.querySelector('#app-main').getBoundingClientRect(), r = document.querySelector('#messages').getBoundingClientRect(), w = document.querySelector('.workspace-window').getBoundingClientRect(); return Math.abs(w.left - m.left) < 3 && r.left >= w.right - 1 && r.left - w.right < 20; })()", "without a gap between them", 100)
    maya.js(f"document.querySelector('.workspace-grip').dispatchEvent(new KeyboardEvent('keydown', {{key: 'ArrowRight'}}))")
    check("and the border can be moved", maya.js("localStorage.getItem('wingsdesk-window-width')") == "65")
    shot(maya, "chat")
    readable(maya, "the window beside the chat")
    # The way back is written on the button, and a question to an agent does not change how the next window opens.
    wide = "Math.abs(document.querySelector('.workspace-window').getBoundingClientRect().width - document.querySelector('#app-main').getBoundingClientRect().width) < 3"
    click(maya, "Hide chat", WINDOW)
    maya.wait(wide, "the files have the whole width again", 100)
    click(maya, "Ask an agent", BOX)
    maya.wait(f"!{wide} && [...{WINDOW}.querySelectorAll('button')].some(b => b.textContent === 'Hide chat')", "the chat comes for the question, with its way back", 100)
    # Whoever leaves the chat there and comes back gets the files as at the start, however they come back.
    space = "document.querySelector('#side-workspace .side-name').click()"
    click(maya, "Versions", BOX)
    maya.js(f"{WINDOW}.dataset.same = '1'")
    maya.js(space)
    check("it is the same window, not a new one", maya.js(f"{WINDOW}?.dataset.same") == "1")
    first = wide + f" && {BOX}.innerText.includes('buy milk') && {BOX}.querySelector('[aria-pressed=true]').textContent === 'File'"
    maya.wait(first, "the workspace on the left leads back to the file", 100)
    for leave in (f"{WINDOW}.querySelector('.review-x').click()", "document.querySelector('.channel-sidebar-row.active').click()", "document.querySelector('#side-workspace .side-more').click()"):  # Agents, Approvals and Settings keep it below (tool_pages.py)
        click(maya, "Chat", WINDOW)
        maya.wait(f"!({wide})", "the chat is beside it", 100)
        maya.js(leave)
        maya.wait("!document.querySelector('.workspace-window')", f"left with {leave}", 200)
        maya.js("closePages(); " + space)
        maya.wait(f"!!{BOX} && " + first, f"as at the start after {leave}", 400)
    # How a Markdown file reads: it follows the text, loads nothing from outside, and a link opens the other file.
    folder = maya.tmp / "notes"
    (folder / "plan.md").write_text("# Plan\n")
    maya.js(f"(i => {{ i.value = ''; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({WINDOW}.querySelector('.wt-find'))")
    maya.wait(f"[...{WINDOW}.querySelectorAll('[role=treeitem]')].some(e => e.textContent.includes('plan.md'))", "a second file", 400)
    click(maya, "File", BOX)
    maya.js(f"window.__asked = []; new PerformanceObserver(l => l.getEntries().forEach(e => __asked.push(e.name))).observe({{entryTypes: ['resource']}})")
    with open(folder / "todo.md", "a") as f:
        f.write("\n[the plan](plan.md)\n\n![a cat](https://example.invalid/cat.png)\n\n<img src=x onerror=\"window.__bad=1\">\n" + "\nline\n" * 80)
    click(maya, "Preview", BOX)
    PREVIEW = f"{BOX}.querySelector('.workspace-preview')"
    maya.wait(f"{PREVIEW}?.querySelector('h1')?.textContent === 'Todo' && {PREVIEW}.querySelector('li')?.textContent === 'buy milk' && {PREVIEW}.textContent.includes('line')", "the file as it reads", 400)
    shot(maya, "preview")
    check("nothing runs and nothing is loaded from outside", maya.js(f"!window.__bad && !{PREVIEW}.querySelector('img[src^=http], script, [onerror]') && !__asked.some(u => u.includes('example.invalid'))"), maya.js("__asked"))
    maya.js(f"{PREVIEW}.scrollTop = 600")
    with open(folder / "todo.md", "a") as f:
        f.write("\n## Added meanwhile\n")
    maya.wait(f"{PREVIEW}.querySelector('h2')?.textContent === 'Added meanwhile'", "it follows", 400)
    check("and stays at its place", abs(maya.js(f"{PREVIEW}.scrollTop") - 600) < 3, maya.js(f"{PREVIEW}.scrollTop"))
    readable(maya, "the preview")
    maya.js(f"[...{PREVIEW}.querySelectorAll('a')].find(a => a.textContent === 'the plan').click()")
    maya.wait(f"{WINDOW}.querySelector('.workspace-tab.active')?.textContent.includes('plan.md')", "the link opens the file", 200)
    maya.js(f"{WINDOW}.querySelector('.review-x').click()")
    bad = [m for p in (maya, ben) for m in getattr(p, "errors", [])]
    check("no error in the pages", not bad, bad)
print("workspace_live: all passed")
