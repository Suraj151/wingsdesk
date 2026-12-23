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
from live_harness import COVERED, OPENED, ROOT, WINDOW, LiveRoom, file_locked, file_text, files_ready, open_file, reach, type_text, wait_text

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
    reach(page, within)
    page.wait(f"[...({within})?.querySelectorAll('button') || []].some(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}}))", "button " + text, 400)
    page.js(f"""(() => {{ const b = [...{within}.querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}}));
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
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click();
        const ready = document.querySelectorAll('#channel-add-menu button').length === 3;
        document.querySelector('#channel-add-menu')?.remove();
        return ready; })()""", "a shared channel can be made")
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog input[value=claude]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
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
    maya.js("document.querySelector('#changes-toggle').click()")
    says(maya, "#workspace-list", "shop", "the host offers the linked folder")
    side = "#side-workspace"
    def tag(state):
        # The message box is in the chat: a page over it is left first, as a person does.
        ben.js("[...document.querySelectorAll('.page-back')].find(b => b.checkVisibility({visibilityProperty: true}))?.click()")
        ben.wait(f"!({COVERED})", "ben is in the chat")
        ben.js("Tags.clear();document.querySelector('#input').focus();document.querySelector('#input').select()")
        ben.call("Input.insertText", text="@maya/claude can you create testing file in #sho")
        menu = "#tag-menu .tag-item"
        ben.wait("document.querySelector('#tag-menu .tag-item')?.checkVisibility({visibilityProperty: true}) && document.querySelector('#tag-menu').innerText.includes('shop')", state, 350)
        check(state + " owner shown", "maya/shop" in ben.js("document.querySelector('#tag-menu .tag-item').innerText"))
        for event in ('keyDown','keyUp'):
            ben.call("Input.dispatchKeyEvent", type=event, key="Tab", code="Tab", windowsVirtualKeyCode=9)
        refs = ben.js("Tags.refs(document.querySelector('#input').value)")
        check(state + " correct ID", len(refs)==1 and refs[0]['type']=='workspace' and str(refs[0]['id'])==str(made['id']),refs)
        if state == "Suggest edits":
            ben.js("void sendMessage()")
            for page in (maya, ben):
                page.wait("document.querySelector('#messages .msg-tag')?.title === 'Workspace: shop'", "workspace tag on both sides", 400)
            check("tag received with original ID", maya.js("document.querySelector('#messages .msg-tag').closest('.message').tagRefs[0].id") == made["id"])
    says(ben, side, "Ask for access", "visible before access")
    tag("before access")
    base = {"channel":key,"workspace":made["id"],"owner":"owner"}
    check("ask",api(ben,"workspace-use/ask",base)["status"]==200)
    says(ben, side, "Waiting for maya", "pending")
    tag("waiting")
    allow(maya,"ben","Read only")
    click(maya,"Allow","document.querySelector('.review-share')")
    for choice in ["Read only","Suggest edits","Edit","Custom access","Full access"]:
        if choice != "Read only":
            reach(maya, "document.querySelector('#workspace-list')")  # answered in the chat: the grant is read on the Workspaces page
            maya.wait("[...document.querySelectorAll('#workspace-list .workspace-use strong')].some(e => e.textContent === 'ben')","grant exists",400)
            click(maya,"Change…","document.querySelector('#workspace-list')")
            if choice == "Custom access":
                maya.js("document.querySelector('.workspace-more input[type=checkbox]').click()")
            else:
                maya.js(f"[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith({choice!r})).click()")
            if choice == "Full access":
                maya.js("document.querySelector('.workspace-danger input').click()")
            click(maya,"Save","document.querySelector('.review-share')")
        says(ben,side,choice,choice)
        if choice == "Edit":
            ben.wait(f"{WINDOW}.querySelector('.workspace-may').textContent === 'Edit'", "the open window knows the new permission", 600)
            check("unsent draft retained", file_text(ben) == "unfinished" and ben.js(f"!!{OPENED}.querySelector('.workspace-note')"))
            # It was written as a suggestion that maya looks at first. The new permission must not turn it into a change without a word.
            ben.js(f"[...{OPENED}.querySelectorAll('button')].find(b => b.textContent === 'Suggest to maya' && !b.disabled)?.click()")
            time.sleep(1.5)
            check("the old suggestion is not written by its own button", (shop / "README.md").read_text() == "Shop\n", (shop / "README.md").read_text())
            ben.js(f"window.confirm = () => true; {WINDOW}?.querySelector('.workspace-corner .review-x').click()")
            version = api(ben, "workspace-use/read", {**base, "path": "README.md"})["body"]["version"]
            delayed = dict(path="README.md", op="modify", version=version, text="unfinished", expected_review="before")
            result = api(ben, "workspace-use/change", {**base, "files": [delayed]})
            check("delayed suggestion refused after grant changed",
                  result["status"] == 409 and "Permissions changed" in str(result["body"]), result)
            check("owner file unchanged", (shop / "README.md").read_text() == "Shop\n")
        tag(choice)
        if choice == "Suggest edits":
            ben.js("Workspaces.show()")
            says(ben, "#workspace-list", "Suggest edits", "can suggest")
            click(ben, "Open files", "document.querySelector('#workspace-list')")
            open_file(ben, "README.md")
            click(ben, "Suggest a change", OPENED)
            ben.wait(f"!!{OPENED}.querySelector('.workspace-note')", "the own draft", 400)
            check("editable suggestion", not file_locked(ben))
            type_text(ben, "unfinished")
    ben.js("Workspaces.show()")
    says(ben, "#workspace-list", "Full access", "granted")
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    open_file(ben, "README.md")
    wait_text(ben, "Shop\n", "the file")
    check("editable", not file_locked(ben))
    click(maya,"Remove access","document.querySelector('#workspace-list')")
    says(ben,side,"maya denied access","revoked")
    ben.wait(f"!{WINDOW}", "stale editor closed after revocation", 600)
    tag("revoked")
    check("revoked read denied",api(ben,"workspace-use/read",{**base,"path":"README.md"})["status"]>=400)
