"""asha's question of 20 December: a member asks the owner's agent to make a file in the owner's workspace.

ben picks #shop and writes to maya's agent. maya is asked once, her agent gets the message with the right workspace and
folder, the file lands there, and ben sees the answer. Then only a part of ben's own suggestion is accepted.
Run: ../../.tools/desktop-qt/bin/python ask_owner_agent.py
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


async def tool(url, token, args, name="chat_workspace"):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool(name, args)).content[0].text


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
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility())?.click();
        const ready = document.querySelectorAll('#channel-add-menu button').length === 3;
        document.querySelector('#channel-add-menu')?.remove();
        return ready; })()""", "a shared channel can be made")
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility())?.click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog input[value=claude]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility())?.click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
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
    queue = lambda: [json.loads(x) for x in (maya.tmp / "data" / f"{agents['maya'][0]}_queue.jsonl").read_text().splitlines()] if (maya.tmp / "data" / f"{agents['maya'][0]}_queue.jsonl").exists() else []
    maya.js("Changes.toggle(false)")
    ben.js("Changes.toggle(false)")
    def keys(*names):
        for name in names:
            for kind in ("keyDown", "keyUp"):
                ben.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode={"Tab": 9, "Enter": 13}[name],
                         **({"text": "\r"} if name == "Enter" and kind == "keyDown" else {}))

    def question(number):
        """Typed like a person: the agent's name, then # and three letters, Tab for the suggestion, Enter."""
        ben.js("document.querySelector('#input').focus()")
        ben.call("Input.insertText", text=f"@maya/claude please create testing{number}.txt in #sho")
        ben.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'maya/shop')", "# offers the workspace")
        keys("Tab", "Enter")
        says(maya, "#messages", f"testing{number}.txt", "maya sees the question", 600)

    question(1)
    ben.js("window.__wrong = []; const old = console.error; console.error = (...a) => { __wrong.push(a.map(x => String(x?.stack || x)).join(' ')); old(...a); }; 0")
    under = "[...document.querySelectorAll('#messages .not-asked')].at(-1)"
    ben.wait(f"{under}?.innerText.includes('maya/claude was not asked. You need maya’s permission first.')", "ben is told that nobody was asked")
    shot(ben, "not-asked")
    check("and the agent really has nothing", queue() == [], queue())
    ben.js(f"{under}.querySelector('button').click()")
    ben.wait(f"{under}.innerText.includes('maya gets your request')", "asked from right there")
    says(maya, "#agent-requests", "ben wants to use", "maya is asked", 600)
    question(2)
    ben.wait(f"{under}.innerText.includes('has not answered yet')", "and while it waits ben is told that too")
    check("the page goes on without an error", not ben.js("window.__wrong.length"), ben.js("window.__wrong"))
    maya.js("document.querySelector('#agent-requests .accept').click()")
    ben.wait("Shared.usable().includes('maya/claude')", "allowed", 600)
    question(3)
    for _ in range(100):
        if queue():
            break
        time.sleep(.1)
    check("the agent is asked once", len(queue()) == 1, queue())
    got = json.loads(asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(sender="claude", channel="launch"), "chat_read")))
    asked = [m for m in got if "testing3" in m.get("text", "")]
    check("with the workspace that was picked", asked and asked[0]["guest_allowed"] and asked[0]["refs"][0]["id"] == made["id"], asked)
    print("what the agent is told:", json.dumps(asked[0]), flush=True)
    (shop / "testing3.txt").write_text("hello\n")  # the agent works in its own owner's folder
    asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(sender="claude", channel="launch", message="@ben testing3.txt is ready in #shop.", reply_to=asked[0]["id"]), "chat_send"))
    says(ben, "#messages", "testing3.txt is ready", "ben gets the answer", 600)
    check("no note under a message that reached the agent", not ben.js("!![...document.querySelectorAll('#messages > .message')].find(e => e.innerText.includes('create testing3'))?.querySelector('.not-asked')"))

    # --- ben's agent suggests two files, maya takes only one of them ---
    ben.js("document.querySelector('#changes-toggle').click()")
    says(ben, "#workspace-list", "Ask to use", "can ask")
    click(ben, "Ask to use", "document.querySelector('#workspace-list')")
    allow(maya, "ben", "Suggest edits")
    click(maya, "Allow", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Suggest edits", "ben may suggest", 600)
    files = [dict(path=f"{n}.txt", op="create", version="", text=n + "\n") for n in ("one", "two")]
    suggest = lambda: asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(action="change", channel=ben.js("activeChannel"), workspace="maya/shop", files=files, note="Two files")))
    check("an agent outside the channel is told what is missing", "Your user can add you under Members" in suggest(), suggest())
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#members-dialog .member-ask + button').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    time.sleep(1)
    said = suggest()
    print("suggested:", said[:300], flush=True)
    says(maya, "#workspace-asks", "Look at it", "maya is asked", 600)
    click(maya, "Look at it", "document.querySelector('#workspace-asks')")
    click(maya, "Accept or decline…", "document.querySelector('.review-dialog')")
    maya.js("[...document.querySelectorAll('.review-share input[type=checkbox]')].find(b => b.value === 'two.txt').click()")
    click(maya, "Accept 1, decline 1", "document.querySelector('.review-share')")
    for _ in range(100):
        if (shop / "one.txt").exists():
            break
        time.sleep(.1)
    check("the accepted file is there, the other is not", (shop / "one.txt").read_text() == "one\n" and not (shop / "two.txt").exists())
    says(ben, "#messages", "maya accepted 1 file from ben", "ben sees which part was taken", 600)
    print("in the chat:", ben.js("[...document.querySelectorAll('#messages > .message')].slice(-2).map(e => e.innerText).join(' | ')"))
    print("ask_owner_agent: all passed")
