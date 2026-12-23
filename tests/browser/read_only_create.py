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
from live_harness import ROOT, LiveRoom, reach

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
    maya.wait("window.Shared.canHost()", "a shared channel can be made")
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
    ben.js("document.querySelector('#changes-toggle').click()")
    says(ben, "#workspace-list", "maya/shop", "ben sees whose copy it is", 600)
    check("never where it is", str(shop) not in ben.js("document.documentElement.innerHTML") + json.dumps(api(ben, f"workspace-use?channel={key}")))
    base = {"channel": key, "workspace": made["id"], "owner": "owner"}
    no = api(ben, "workspace-use/read", {**base, "path": "README.md"})
    check("nothing can be read before maya allows it", no["status"] >= 400 and "Shop" not in json.dumps(no), no)
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    time.sleep(1)
    def request(action, **kwargs):
        return asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(channel=key, action=action, **kwargs)))
    check("agent cannot read before approval", "Error" in request("read", workspace="maya/shop", path="README.md"))

    click(ben, "Ask for access", "document.querySelector('#workspace-list')")
    says(ben, "#workspace-list", "Waiting for maya", "ben waits")
    allow(maya, "ben", "Read only")
    check("one sentence says what it means", "ben can read files in shop. Nothing can be changed." in maya.js("document.querySelector('.workspace-say').innerText"), maya.js("document.querySelector('.workspace-say').innerText"))
    shot(maya, "choose")
    click(maya, "Allow", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Read only", "ben is told", 600)
    ben.wait("!document.querySelector('#side-workspace').textContent.includes('Waiting for maya')", "no longer waiting")
    check("can read after approval", api(ben, "workspace-use/read", {**base, "path": "README.md"})["status"] == 200)
    check("agent can read after approval", "Shop" in request("read", workspace="maya/shop", path="README.md"))
    item = dict(path="testing.txt", op="create", version="", text="isolated test")
    target = shop / item["path"]
    def propose():
        return request("change", workspace="maya/shop", files=[item], note="Create testing.txt")
    result = propose()
    print("read only reply", result[:160])
    check("read only refuses a proposal", "Error" in result and not target.exists(), result)
    click(maya,"Change…","document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r=>r.closest('label').innerText.startsWith('Suggest edits')).click()")
    click(maya,"Save","document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Suggest edits", "may propose")
    result = propose()
    check("file is pending and not written", "pending" in result and not target.exists(), result)
    says(maya,"#workspace-asks","Look at it","request arrived")
    click(maya,"Look at it","document.querySelector('#workspace-asks')")
    maya.wait("document.querySelector('.review-lines')?.innerText.includes('isolated test')", "proposal contents")
    click(maya,"Accept or decline…","document.querySelector('.review-dialog')")
    click(maya,"Accept all","document.querySelector('.review-share')")
    for _ in range(100):
        if target.exists(): break
        time.sleep(.1)
    check("exact file after acceptance",target.read_text()==item["text"])
    click(maya, "Remove access", "document.querySelector('#workspace-list')")
    check("revocation blocks reads", api(ben, "workspace-use/read", {**base, "path": "README.md"})["status"] >= 400)
    check("revocation also blocks agent", "Error" in request("read", workspace="maya/shop", path="README.md"))
