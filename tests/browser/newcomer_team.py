"""The first hour of somebody new in a team channel: two computers, and what each of them sees."""
import base64
import json
from pathlib import Path
import sys
import time

from live_harness import ROOT, LiveRoom, file_text, files_ready, open_file, type_text
from page_tools import *

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces

NAMES = "[...document.querySelectorAll('#members-dialog .member-name')].map(e => e.textContent)"
ROWS = "[...document.querySelectorAll('.channel-sidebar-row')].map(e => e.innerText.replace(/\\s+/g, ' ').trim())"
LINE = """(() => { const all = [...document.querySelectorAll('#messages > *')].filter(e => e.checkVisibility({visibilityProperty: true})), at = all.findIndex(e => e.matches('.shared-from'));
    return at < 0 ? null : all.slice(at + 1).filter(e => e.dataset.rawText).map(e => e.dataset.rawText).join() })()"""


def named(page, name):
    page.js(f"ws.send(JSON.stringify({{type: 'update_settings', data: {{username: '{name}'}}}}))")
    page.wait(f"username === '{name}'", "name")


def say(page, text):
    page.js(f"document.querySelector('#input').focus()")
    write(page, text); key(page, "Enter")


def shot(page, name):
    if "--shots" in sys.argv:
        time.sleep(.3)
        (Path(sys.argv[sys.argv.index("--shots") + 1]) / f"{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def ctrl_s(page):
    page.call("Input.dispatchKeyEvent", type="rawKeyDown", key="s", code="KeyS", windowsVirtualKeyCode=83, modifiers=2)


def joins(ben, maya, name):
    invite = api(maya, f"/api/sharing/{name}/invites", {"uses": 1, "agents": []})["invite"]
    ben.js("closePages(); document.querySelector('#channel-sidebar-add').click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    ben.wait("!!document.querySelector('#join-dialog input')", "Join")
    click(ben, "#join-dialog input"); write(ben, invite)
    ben.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "whose channel", 400)
    click(ben, "#join-dialog .shared-card ~ label input"); write(ben, "ben", True)
    click(ben, "#join-dialog .primary")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    return ben.js("activeChannel")


with LiveRoom() as maya, LiveRoom() as ben:
    for page in (maya, ben):
        page.open_page()
        settled(page)
        page.wait("Shared.canHost() && Shared.canJoin()", "team channels")
    # A name from before the rule: it stays, also when another setting is saved.
    settings = maya.tmp / "data" / "settings.json"
    maya.restart_server(lambda: settings.write_text(json.dumps({**(json.loads(settings.read_text()) if settings.exists() else {}), "username": "Priya Sharma"})))
    maya.open_page()
    settled(maya)
    maya.wait("Shared.canHost()", "hosting")
    maya.js("ws.send(JSON.stringify({type: 'update_settings', data: {username: 'Priya Sharma', contrast: 'high'}}))")
    maya.wait("document.body.classList.contains('high-contrast')", "the other setting")
    check("a name with a space that is in use stays", maya.js("username") == "Priya Sharma" and not toasts(maya), toasts(maya))

    for text in ("before one", "before two"):
        maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'launch-of-the-summer-shop'}))") if text == "before one" else None
        maya.wait("channelList.includes('launch-of-the-summer-shop')", "channel")
        maya.js("switchChannel('launch-of-the-summer-shop')")
        say(maya, text)
        maya.wait(f"messageRows().some(e => e.dataset.rawText === '{text}')", text)
    name = "launch-of-the-summer-shop"
    first = joins(ben, maya, name)

    # --- Tags of a name with a space ---
    ben.js("document.querySelector('#input').focus()")
    write(ben, "hello @Pri")
    soon(ben, "document.querySelector('.mention-item')?.innerText.includes('Priya Sharma')", "the list offers Priya Sharma")
    key(ben, "Enter"); write(ben, "see this")
    soon(ben, "document.querySelector('#input').value === 'hello @Priya Sharma see this' && !document.querySelector('.mention-item')?.checkVisibility({visibilityProperty: true})", "and puts the whole name in")
    key(ben, "Enter")
    for page, who in ((ben, "ben"), (maya, "Priya")):
        soon(page, "[...document.querySelectorAll('#messages .mention')].some(e => e.textContent === '@Priya Sharma')", f"the tag is the whole name for {who}", 10)

    # --- Shared from here ---
    # With just two people here, a message without a tag goes to the other one (recipients.js, as tested in shared_live).
    after = "hello @Priya Sharma see this,@Priya Sharma after two"
    say(ben, "after two")
    maya.wait("messageRows().some(e => e.dataset.rawText === '@Priya Sharma after two')", "both", 400)
    soon(maya, f"{LINE} === {json.dumps(after)}", "the line stands above everything a member can read")
    maya.js("switchChannel('general')")
    maya.open_page(); settled(maya)
    maya.wait("Shared.host('launch-of-the-summer-shop')", "hosted", 400)
    time.sleep(1)
    maya.js(f"switchChannel('{name}')")
    soon(maya, f"{LINE} === {json.dumps(after)}", "also after a reload in another channel")
    check("once", maya.js("messageParts('.shared-from').length") == 1)

    # --- Remove: a double click must not answer the question ---
    maya.js("closePages(); document.querySelector('#members-btn').click()")
    maya.wait(f"{NAMES}.includes('ben')", "members")
    x, y = place(maya, "#members-dialog button[aria-label='Remove ben']")
    mouse(maya, "mouseMoved", x, y, "none")
    for n in (1, 2):
        mouse(maya, "mousePressed", x, y, count=n); mouse(maya, "mouseReleased", x, y, count=n)
        time.sleep(.15)
    time.sleep(1)
    check("a double click on Remove removes nobody", maya.js(f"{NAMES}.includes('ben')"))
    key(maya, "Escape")
    soon(maya, "!document.querySelector('#ask-once')", "Escape closes the question")
    click(maya, "#members-dialog button[aria-label='Remove ben']")
    soon(maya, "document.activeElement.textContent === 'Cancel' && document.querySelector('#ask-once')?.innerText.includes('Remove ben from #launch-of-the-summer-shop?')", "the question names the channel, and Cancel has the keyboard")
    key(maya, "Enter")
    soon(maya, f"!document.querySelector('#ask-once') && {NAMES}.includes('ben')", "Enter keeps the person")
    ben.js("document.querySelector('#members-btn').click()")
    click(ben, "#members-dialog button", "Leave channel")
    soon(ben, "document.activeElement.textContent === 'Cancel'", "Leave asks too, with Cancel in front")
    key(ben, "Enter")
    soon(ben, "!document.querySelector('#ask-once') && Shared.status(activeChannel) === 'live'", "Enter keeps the channel")
    ben.js("document.querySelector('#members-dialog').close()")

    # --- A channel that ended ---
    click(maya, "#members-dialog button[aria-label='Remove ben']")
    click(maya, "#ask-once button", "Remove")
    ben.wait(f"Shared.status('{first}') === 'removed'", "ended", 600)
    maya.js("document.querySelector('#members-dialog').close()")
    soon(ben, f"""(() => {{ const e = document.querySelector('.channel-sidebar-row[data-channel="{first}"] .tab-host'), r = e?.getBoundingClientRect();
        return e?.textContent === '· ended' && r.width > e.scrollWidth - 1 && r.right <= e.closest('.channel-sidebar-row').getBoundingClientRect().right }})()""", "the old one of a long name says ended, readable")
    ben.js("AllChannels.open()")
    card = lambda key: f"document.querySelector('.channel-card[data-channel=\"{key}\"]')"
    soon(ben, f"(t => /ended/.test(t) && !/0 members|Leave/.test(t) && /Remove from my list/.test(t))({card(first)}.innerText)", "All channels says so too, with the way to be rid of it")
    click(ben, f'.channel-card[data-channel="{first}"] [data-action=forget]')
    soon(ben, f"!{card(first)} && !Shared.keys().includes('{first}')", "one click takes the old one away")
    ben.js(f"closePages(); document.querySelector('#all-channels-page')?.close()")
    joins(ben, maya, name)
    ben.js("AllChannels.open()")
    soon(ben, f"(t => !/ended|Remove from/.test(t) && /2 members/.test(t) && /Leave/.test(t))([...document.querySelectorAll('.channel-card')].at(-1).innerText)", "back with a new code it is a channel like any other")
    ben.js("document.querySelector('#all-channels-page')?.close()")

    # --- A file of the other one ---
    repo = (maya.tmp / "shop").resolve(); repo.mkdir(); (repo / "notes.txt").write_text("hello\n")
    for letter in "abc":
        (repo / f"{letter}.txt").write_text(letter)
    made = api(maya, f"/api/workspaces?channel={name}", {"name": "shop"})
    workspaces.link(maya.tmp / "data", made["link_id"], repo)
    maya.js("WorkspaceUse.load().then(() => 1)")
    ben.wait("!!document.querySelector('#side-workspace .side-name')", "the workspace", 600)
    click(ben, "#side-workspace .side-name"); click(ben, "button", "Ask for access")
    maya.wait("!!" + one("button", "Choose access…"), "the question", 600)
    click(maya, "button", "Choose access…"); click(maya, "dialog[open] button", "Allow")
    ben.wait("!!" + one("button", "Open files"), "allowed", 600)
    click(ben, "button", "Open files"); files_ready(ben); open_file(ben, "notes.txt")
    click(ben, ".workspace-window .cm-content"); ctrl_s(ben)
    says(ben, "Click Suggest a change", "Ctrl+S in a file for suggestions says what to do")
    check("and nothing about being saved", not any("Saved" in t for t in toasts(ben)), toasts(ben))

    # --- A suggestion that was sent can be read again ---
    click(ben, ".workspace-suggest")
    ben.wait("!!document.querySelector('.workspace-note')", "the text to change", 200)
    type_text(ben, "hello from ben\n")
    click(ben, "button", "Suggest to Priya Sharma")
    says(ben, "gets your suggestion", "the suggestion is sent")
    soon(ben, "/^Your suggestion of /.test(document.querySelector('.workspace-mine')?.innerText)", "the file says that ben suggested something", 10)
    check("and still shows the owner's text", file_text(ben) == "hello\n", file_text(ben))
    click(ben, ".workspace-mine")
    soon(ben, "/hello from ben/.test(document.querySelector('.workspace-sent .cm-content')?.innerText) && /when Priya Sharma accepts it/.test(document.querySelector('.workspace-sent').innerText)", "one click shows what he sent")
    shot(ben, "suggestion-sent")
    click(ben, ".workspace-sent button", "Close")
    maya.wait("!!" + one("button", "Look at it"), "maya sees it", 400)
    request = api(maya, f"/api/workspace-use?channel={name}")["workspaces"][0]["requests"][0]["id"]
    api(maya, "/api/workspace-use/decide", {"channel": name, "workspace": made["id"], "request": request, "paths": ["notes.txt"]})
    ben.wait("document.querySelector('.workspace-window .cm-content').innerText.includes('hello from ben')", "the text is taken over", 400)
    soon(ben, "!document.querySelector('.workspace-mine')", "then the note about it is gone")

    # --- The host's app is closed while ben has a file open: no promise that can't be kept ---
    maya.call("Page.navigate", url="about:blank")
    maya.server.terminate(); maya.server.wait(20)
    soon(ben, "/Not connected\\. Keep this window open: new text is not saved/.test(document.querySelector('.workspace-window').innerText)", "a file without its owner says that new text is not saved", 40)
finish("newcomer_team")
