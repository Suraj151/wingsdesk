"""A shared channel between two real, throwaway installations, each with its own page: nothing is faked.

Maya hosts #launch and invites; Ben joins. Then: messages, a reply, a file and a picture both ways, Maya's agent
answering, deletion, removal, joining again, a restart of Maya's server and leaving. Ben's folders are searched for
what was said, and the browser's own error log of both pages must stay clean.
Run: ../../.tools/desktop-qt/bin/python shared_live.py [--shots FOLDER]
"""
import asyncio
import base64
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from live_harness import ROOT, LiveRoom, free_port

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

ROWS = "[...document.querySelectorAll('#messages > .message')].filter(e => e.dataset.channel === activeChannel)"
SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
MARKER = "marker-7f3a-launch-plan"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


async def agent_says(url, token, message):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await session.call_tool("chat_send", message)


async def tool(url, token, name, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool(name, args)).content[0].text


def ready(page):
    page.open_page()
    page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
    page.js("localStorage.setItem('help_seen', '1'); document.querySelectorAll('dialog[open]').forEach(d => d.close())")


def send(page, text):
    page.js(f"(() => {{ const i = document.querySelector('#input'); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input')); void sendMessage(); }})()")


def put(page, selector, text):
    page.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


def share_review(maya, ben, key, host_token, own_token):
    """Ben's agent explains a change in ben's folder. Maya gets it only after ben shared it, with only the chosen code."""
    repo = (ben.tmp / "shop").resolve()
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    git("init", "-q")
    (repo / "shop.py").write_text("price = 1\n")
    (repo / "private.py").write_text("key = 'old'\n")
    git("add", "."), git("commit", "-qm", "base")
    (repo / "shop.py").write_text("price = 2\n")
    (repo / "private.py").write_text("key = 'not for maya'\n")
    api = "fetch('/api/workspaces?channel=%s', {method: '%s', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s}).then(r => r.json())"
    made = ben.js(api % (key, "POST", "JSON.stringify({name: 'shop'})"))
    workspaces.link(ben.tmp / "data", made["link_id"], repo)
    theirs = maya.js(api % ("launch", "GET", "undefined"))["workspaces"]
    check("a workspace name reaches the host, its folder doesn't", [(w["name"], w["linked"]) for w in theirs] == [("shop", False)], theirs)
    put(maya, "#input", "@ben look at #sho")
    maya.js("document.querySelector('#input').focus(); Tags.load()")
    maya.js("(i => { i.setSelectionRange(99, 99); i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))")
    maya.wait("!!document.querySelector('#tag-menu .tag-item')", "the tag list")
    maya.js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true})); void sendMessage()")
    for page in (maya, ben):
        page.wait("document.querySelector('#messages .msg-tag')?.title === 'Workspace: shop'", "the tag on both sides", 400)
    said = asyncio.run(tool(ben.mcp_url, own_token, "chat_show_changes", dict(title="New price", problem="The price was old.", fix="The price is 2 now.",
        steps=[dict(title="Raise the price", path="shop.py", start=1, end=1, note="It was 1 before.")], channel=key, workspace="shop")))
    check("an agent makes a review in a shared channel", "saved" in said, said)
    ben.wait("!document.querySelector('#review-card').hidden", "ben's card", 200)
    time.sleep(1)
    check("maya has nothing before ben shares", maya.js("document.querySelector('#review-card').hidden && !document.querySelector('.review-file-card')"))
    ben.js("document.querySelector('#review-card .review-main').click()")
    ben.wait("document.querySelector('.review-head')?.innerText.includes('Share…')", "the review")
    ben.js("[...document.querySelectorAll('.review-head button')].find(b => b.textContent === 'Share…').click()")
    ben.js("document.querySelector('.review-share input[value=\"shop.py\"]').click(); document.querySelector('.review-share .review-main').click()")
    ben.wait("document.querySelector('.review-from')?.innerText.includes('Not sent yet')", "the preview " + ben.js("document.querySelector('.review-share .review-warn-text')?.textContent || ''"), 200)
    check("the preview names who can read it", "maya" in ben.js("document.querySelector('.review-from').innerText"), ben.js("document.querySelector('.review-from').innerText"))
    ben.js("document.querySelector('.review-head .review-main').click()")
    maya.wait("!!document.querySelector('#messages .review-file-card')", "maya gets the card", 600)
    ben.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    maya.js("document.querySelector('#messages .review-file-card').click()")
    maya.wait("document.querySelector('.review-from')?.innerText.includes('Shared by ben')", "maya opens it", 200)
    window = maya.js("document.querySelector('.review-dialog').innerText")
    check("with the explanation and the chosen code", "It was 1 before." in window and "price = 2" in window, window)
    maya.js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('private.py')).click()")
    maya.wait("document.querySelector('.review-file-view').innerText.includes('was not shared')", "the other file's code stayed with ben")
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    number = int(maya.js("document.querySelector('#messages .review-file-card').closest('.message').dataset.id"))
    read = lambda path: asyncio.run(tool(maya.mcp_url, host_token, "chat_read_review", dict(message_id=number, channel="launch", path=path)))
    check("the host's agent reads the explanations", "It was 1 before." in read("") and "not for maya" not in read(""), read(""))
    check("and only the shared lines", "+price = 2" in read("shop.py") and "Error" in read("private.py"), read("private.py"))
    number = int(ben.js("document.querySelector('#messages .review-file-card').closest('.message').dataset.id").split("-")[-1])
    check("ben's agent reads it as well", "It was 1 before." in asyncio.run(tool(ben.mcp_url, own_token, "chat_read_review", dict(message_id=number, channel=key))))


def sees(page, text, extra="true"):
    # Maya's own messages may start with the tag her "To:" button adds.
    page.wait(f"{ROWS}.filter(e => e.dataset.rawText?.endsWith({json.dumps(text)}) && {extra}).length === 1", f"sees {text}", 400)


def shots(name):
    """Both pages, dark and light, wide and narrow; nothing may be wider than the window."""
    for who, page in (("host", maya), ("guest", ben)):
        for width, height in ((1280, 800), (360, 740)):
            page.resize(width, height)
            for theme in ("default", "light"):
                page.js(f"document.documentElement.dataset.theme = '{theme}'; document.documentElement.style.colorScheme = '{'light' if theme == 'light' else 'dark'}'; scrollToBottom()")
                time.sleep(.5)
                wide = page.js("""[document.documentElement.scrollWidth - innerWidth, ...[...document.querySelectorAll('#channel-head > *, #input-row > *, dialog[open], #messages .message')]
                    .filter(e => e.checkVisibility({visibilityProperty: true})).map(e => Math.round(e.getBoundingClientRect().right - innerWidth))]""")
                assert page.js("!document.querySelector('dialog[open], #help-panel:not(.hidden)')"), f"something covers the {who} page"
                assert max(wide) <= 0, f"{name} {who} {theme} {width} too wide: {wide}"
                if SHOTS:
                    SHOTS.mkdir(parents=True, exist_ok=True)
                    (SHOTS / f"live-{name}-{who}-{theme}-{width}.png").write_bytes(
                        base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))
        page.resize(1280, 800)
    print("ok: both pages fit at 1280 and 360, dark and light:", name)


def errors(page):
    """What the browser's console shows in red."""
    page.js("1")
    found = []
    for event in page.events:
        p = event.get("params", {})
        if event.get("method") == "Runtime.exceptionThrown":
            found.append("exception: " + json.dumps(p["exceptionDetails"])[:400])
        elif event.get("method") == "Runtime.consoleAPICalled" and p["type"] == "error":
            found.append("console: " + json.dumps(p["args"])[:400])
        elif event.get("method") == "Log.entryAdded" and p["entry"]["level"] == "error":
            found.append(f"log: {p['entry']['text']} {p['entry'].get('url', '')}")
    page.events.clear()
    return found


def invite():
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }; if (!document.querySelector('#invite-dialog')) document.querySelector('#invite-btn').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelector('#invite-dialog').close()")
    return maya.js("__copied")


def join(link, name, taken):
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put(ben, "#join-dialog input", link)
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
    put(ben, "#join-dialog .shared-card ~ label input", taken)
    ben.wait(f"/{taken} is already used in this channel/.test(document.querySelector('#join-dialog').innerText)", "name taken")
    put(ben, "#join-dialog .shared-card ~ label input", name)
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog') && /You joined/.test(document.querySelector('#messages').innerText)", "joined", 400)
    print(f"ok: {taken} refused, joined as {name}")
    return ben.js("activeChannel")


def restart(room):
    """Stop this test's own server and start it again, with the shared channels at another port: as after a new address,
    the guest's saved route is wrong and the host has to be found on the network."""
    args = room.server.args
    room.server.terminate()
    room.server.wait(timeout=15)
    ben.wait("/can’t be reached right now/.test(document.querySelector('#shared-note').innerText)", "host away is said", 1200)
    check("offline pin works without contacting host", ben.js(f"({other}.querySelector('.todo-hint').click(), {other}.classList.contains('msg-todo'))"))
    send(ben, "Written while away")
    ben.wait("/^Not sent/.test(document.querySelector('#attachment-status').textContent) && document.querySelector('#input').value === 'Written while away'", "kept in the box", 600)
    print("ok: host away is said and the text is kept")
    with sqlite3.connect(room.tmp / "data/channel-sharing.sqlite3") as db:
        check("the network port is moved", db.execute("UPDATE lan_listener SET port=?", (free_port(),)).rowcount == 1)
    security = room.tmp / "data/network/channel.pem"
    good = security.read_bytes()
    security.write_bytes(b"damaged by a full disk")
    env = dict(os.environ, WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off", HOME=str(room.home))
    room.server = subprocess.Popen(args, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=open(room.tmp / "server2.err", "w"))
    key_file = next((room.home / ".local/state/wingsdesk").glob("desktop-*.key"))
    for _ in range(150):
        try:
            key = key_file.read_text().strip()
            urlopen(Request(room.base + "/", headers={"x-wingsdesk-desktop": key}), timeout=1).read()
            break
        except OSError:
            time.sleep(.2)
    else:
        raise TimeoutError("the host did not start again")
    room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
    ready(room)
    # A damaged security file: the owner is told in the channel, and putting the file back is enough.
    room.js("switchChannel('launch')")
    NOTE = "document.querySelector('#shared-note')"
    room.wait(f"!{NOTE}.hidden && /Nobody can connect to your team channels.*channel\\.pem is damaged/.test({NOTE}.innerText)", "the damaged file is told", 400)
    shots("damaged-security-file")
    room.js("document.querySelector('#shared-renew').click()")
    room.wait("/everyone in all your team channels must join again/.test(document.querySelector('#renew-dialog[open]')?.innerText)", "what a new file means is said first")
    room.js("[...document.querySelectorAll('#renew-dialog button')].find(b => b.textContent === 'Cancel').click()")
    room.wait("!document.querySelector('#renew-dialog')", "Cancel closes it")
    check("Cancel changes nothing", security.read_bytes() == b"damaged by a full disk")
    security.write_bytes(good)
    room.wait(f"{NOTE}.hidden", "the note goes away by itself with the file back", 400)


FILE = """(async () => { const c = document.createElement('canvas'); c.width = c.height = 40; c.getContext('2d').fillRect(0, 0, 40, 20);
  await uploadFiles([new File([await new Promise(r => c.toBlob(r))], '%s.png', {type: 'image/png'})]); })()"""
FACE = """(async () => { const c = document.createElement('canvas'); c.width = c.height = 200; const x = c.getContext('2d'); x.fillStyle = '%s'; x.fillRect(0, 0, 200, 200);
  await People.choose(new File([await new Promise(r => c.toBlob(r))], 'me.png', {type: 'image/png'})); })()"""

def agent_picture(page, token, sender, channel, text):
    path = page.tmp / 'sample.png'
    path.write_bytes(base64.b64decode(page.js("document.createElement('canvas').toDataURL().split(',')[1]")))
    result = asyncio.run(tool(page.mcp_url, token, "chat_send", dict(sender=sender, channel=channel, message=text, image_path=str(path))))
    check("agent image accepted", "Sent" in result, result)
    for window in (maya, ben):
        sees(window, text, "e.querySelector('.msg-attachments img')?.naturalWidth === 300")
    print("ok: agent picture in both windows", text)


def quit_info(page):
    from unittest.mock import patch
    from wingsdesk.desktop.ui import OverviewClient
    from wingsdesk.desktop.quit_activity import room_snapshot
    with patch.dict(os.environ, {"HOME": str(page.home)}):
        data = room_snapshot(OverviewClient(page.base))
    assert data is not None, "quit status missing"
    return data


with LiveRoom() as maya, LiveRoom() as ben:
    agent, token = maya.register("claude")
    own_agent, own_token = ben.register("codex")

    def alive():
        """What the agents' wrappers do: without it an agent counts as crashed after 15 seconds."""
        while True:
            for room, name, key in ((maya, agent, token), (ben, own_agent, own_token)):
                try:
                    room.post(f"/api/heartbeat/{name}", {}, key)
                except Exception:
                    pass  # the host restarts in this test
            time.sleep(4)
    threading.Thread(target=alive, daemon=True).start()
    for page in (maya, ben):
        page.call("Runtime.enable")
        page.call("Log.enable")
        # The first-run guide would open over the page.
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        ready(page)
    maya.js(FACE % "teal")
    check("looking at sharing switches nothing on", not list((maya.tmp / "data").glob("channel-sharing*")))

    # --- invite and join ---
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog input[value=claude]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    send(maya, "Before sharing")
    sees(maya, "Before sharing")
    check("no guest yet", not quit_info(maya)["hosting"])
    key = join(invite(), "ben", "Maya")
    check("only Maya hosts", quit_info(maya)["hosting"] and not quit_info(ben)["hosting"])
    listed = ben.js("[document.querySelector('#members-btn').click(), document.querySelector('#members-dialog').innerText][1]")
    check("the guest sees two people and the host's agent with the host's name", "maya" in listed and "ben" in listed
          and "maya/claude" in listed and "ben/codex" in listed and "Not in this channel" in listed, listed)
    def set_status(page, value):
        page.js(f"""(() => {{
            const select = document.getElementById('member-status');
            select.value = '{value}';
            select.dispatchEvent(new Event('change'));
        }})()""")

    for value, expected in (("busy", "busy"), ("away", "away"), ("offline", "offline"), ("auto", "active")):
        set_status(maya, value)
        ben.wait(f"""!!document.querySelector('#members-dialog .person-avatar[data-person="maya"][data-presence="{expected}"]')""",
                 f"host visible as {expected}")
    set_status(ben, "busy")
    maya.wait("""!!document.querySelector('#members-faces .person-avatar[data-person="ben"][data-presence="busy"]')""",
              "member status reaches host")
    set_status(ben, "auto")
    print("ok: member status updates in both directions", flush=True)
    check("no warning after joining", ben.js("!document.querySelector('#shared-note').classList.contains('problem')"))
    ben.js("document.querySelector('#members-dialog').close()")

    ben.js("""(() => {
        const original = window.fetch;
        window.fetch = async (...args) => {
            const response = await original(...args);
            if (args[1]?.method === 'POST' && args[0].endsWith('/messages')) {
                await new Promise(done => { window.finishDelivery = done; });
                window.fetch = original;
            }
            return response;
        };
    })()""")
    send(ben, 'first sentence')
    ben.wait('!!window.finishDelivery', 'first response held')
    send(ben, 'second sentence')
    put(ben, '#input', 'third unsubmitted draft')
    ben.js("window.finishDelivery()")
    sees(maya, 'first sentence')
    sees(ben, 'first sentence'); time.sleep(.5)
    check("unsubmitted draft stays in composer", ben.js("document.querySelector('#input').value") == "third unsubmitted draft")
    check("unsubmitted draft never reaches host", "third unsubmitted draft" not in maya.js(ROWS + '.map(e => e.dataset.rawText)'))
    put(ben, '#input', '')

    # --- messages, reply, files, pictures ---
    send(maya, MARKER)
    sees(maya, MARKER)
    sees(ben, MARKER, "e.querySelector('.msg-sender').textContent === 'maya' && !!e.querySelector('.away-badge')")
    # A joined row has a prefixed id, while the host uses a numeric local id.
    for actor, emoji, expected in ((ben, "👍", "👍 1"), (maya, "👍", "👍 2"),
                                   (ben, "😂", "👍 1😂 1"), (ben, "😂", "👍 1"), (maya, "👍", "")):
        actor.js(f"""{ROWS}.find(e => e.dataset.rawText?.endsWith({json.dumps(MARKER)}))
            .querySelector('.reaction-options [data-emoji="{emoji}"]').click()""")
        for page in (maya, ben):
            sees(page, MARKER, f"(e.querySelector('.reaction-counts')?.textContent || '') === {json.dumps(expected)}")
        if expected:
            actor.js(f"{ROWS}.find(e=>e.dataset.rawText?.endsWith({json.dumps(MARKER)})).querySelector('.reaction-counts button').click()")
            actor.wait("!!document.querySelector('.reaction-people li')", "shared reaction list")
            # A late copy of the same reactions (the answer and the broadcast) redraws the row: the open list stays.
            check("the reaction list stays open when the same reactions come again", actor.js(f"""(() => {{
                const row = {ROWS}.find(e => e.dataset.rawText?.endsWith({json.dumps(MARKER)}));
                MessageReactions.render(row, row._reactions);
                return !!document.querySelector('.reaction-people:popover-open li');
            }})()"""))
            actor.js("document.querySelector('.reaction-people li').click(); document.querySelector('.reaction-people button').click()")
            sees(actor, MARKER, f"e.querySelector('.reaction-counts').textContent === {json.dumps(expected)}")
    check("member and host see the same reaction counts and removals", True)
    check("older messages stay private", "Before sharing" not in ben.js("document.querySelector('#messages').textContent"))
    ben.wait("!!document.querySelector('#messages .person-avatar img')", "the host's picture", 400)
    ben.js(f"{ROWS}.find(e => e.dataset.rawText?.endsWith({json.dumps(MARKER)})).querySelector('.reply-btn').click()")
    send(ben, "Looks good")
    sees(ben, "Looks good", "e.classList.contains('self')")
    sees(maya, "Looks good", f"e.querySelector('.reply-quote').textContent.includes('{MARKER}') && e.querySelector('.msg-sender').textContent === 'ben' && !e.querySelector('.ask-line')")
    check("the guest is counted and the start is marked", maya.js(
        "document.querySelector('#members-count').textContent === '3' && !!document.querySelector('.shared-from')"), maya.js("document.querySelector('#members-count').textContent"))
    for giver, taker, name in ((ben, maya, "from-ben"), (maya, ben, "from-maya")):
        giver.js(FILE % name)
        giver.wait("pendingAttachments.length === 1", "uploaded " + giver.js("document.querySelector('#attachment-status').textContent"))
        send(giver, name)
        for page in (giver, taker):
            sees(page, name, "e.querySelector('.msg-attachments img')?.naturalWidth === 40")
        print("ok: file", name)
    send(ben, "My temporary note")
    for page in (maya, ben):
        sees(page, "My temporary note")
    mine = ROWS + ".find(e => e.dataset.rawText?.endsWith('My temporary note'))"
    other = ROWS + ".find(e => e.dataset.rawText?.endsWith('from-maya'))"
    check("guest can only delete own messages", ben.js(f"!!{mine}.querySelector('.delete-btn') && [...{other}.querySelectorAll('.delete-btn')].every(b => getComputedStyle(b).display === 'none')"))
    ben.js(f"{mine}.querySelector('.todo-hint').click(); renderTodosPanel()")
    check("pin appears only for Ben", ben.js("document.querySelector('#pins-list').textContent.includes('My temporary note')") and not maya.js(f"{mine}.classList.contains('msg-todo')"))
    time.sleep(.6)  # a second click within half a second is a double click, and the app takes it as one
    ben.js(f"{mine}.querySelector('.todo-hint').click()")
    ben.wait(f"{mine}.classList.contains('msg-todo-done')", "marked done")
    ben.js(f"{mine}.querySelector('.delete-btn').click(); document.querySelector('#ask-once .review-plain').click()")
    sees(ben, "My temporary note")
    ben.js(f"{mine}.querySelector('.delete-btn').click(); document.querySelector('#ask-once .review-main').click()")
    for page in (ben, maya):
        page.wait(f"!{mine}", "own message gone on both sides")
    check("deleted pin gone", ben.js("!Object.keys(Shared.pinned()).length"))
    agent_picture(maya, token, agent, "launch", "Picture from host agent")
    ben.js(FACE % "orange")
    maya.wait("[...document.querySelectorAll('#messages .person-avatar img')].length > 0", "the guest's picture", 600)
    asyncio.run(agent_says(maya.mcp_url, token, {"sender": agent, "message": "Agent here", "channel": "launch", "choices": []}))
    sees(ben, "Agent here", "e.querySelector('.msg-owner')?.textContent === 'maya/' && !!e.querySelector('.avatar svg')")
    maya.post("/api/send", {"text": "Agent here over REST", "channel": "launch"}, token)
    sees(ben, "Agent here over REST", "e.querySelector('.msg-owner')?.textContent === 'maya/' && !!e.querySelector('.avatar svg')")
    print("ok: the host's agent reaches the guest over MCP and over /api/send")

    # --- using the host's agent: only after the host accepts, and only until it is taken back ---
    queue = maya.tmp / "data" / f"{agent}_queue.jsonl"
    asked = lambda: queue.read_text().count("shared request") if queue.exists() else 0
    row = "[...document.querySelectorAll('#members-dialog .member-row')].find(r => /claude/.test(r.innerText))"
    to = lambda: ben.js("document.querySelector('#recipients-names').textContent")
    check("ben may not use the agent yet", to() == "People only", to())
    send(ben, "@claude before permission")
    sees(maya, "@claude before permission")
    time.sleep(1)
    check("a tag without permission starts nothing", asked() == 0)
    ben.js(f"document.querySelector('#members-btn').click(); {row}.querySelector('button').click()")
    ben.wait(f"/Waiting for approval/.test({row}.innerText)", "ben waits", 400)
    maya.wait("/ben wants to use Claude in #launch/.test(document.querySelector('#agent-requests').innerText)", "maya is asked", 400)
    check("host quit sees request", agent in quit_info(maya)["quit_reasons"])
    maya.js("document.querySelector('#agent-requests .accept').click()")
    ben.wait(f"!!{row}.querySelector('.access-badge.allowed')", "ben sees it is allowed", 600)
    ben.js("document.querySelector('#members-dialog').close()")
    check("the same To rule for ben", to() == "Everyone", to())
    check("asking alone starts nothing", asked() == 0)
    for text, shown in (("@claude please look", "@claude please look"), ("@Maya/claude please look", "@Maya/claude please look"), ("everyone please look", "@all everyone please look")):
        before = asked()
        send(ben, text)
        sees(maya, shown)
        for _ in range(50):
            if asked() > before:
                break
            time.sleep(.1)
        check(f"starts the agent once: {text}", asked() == before + 1, asked())
    before = asked()
    for text in ("@maya only you", "@ben/claude is mine"):
        send(ben, text)
        sees(maya, text)
    maya.js("document.querySelector('#members-btn').click()")
    maya.js("document.querySelector('#members-dialog [data-manage=claude]').click(); [...document.querySelectorAll('#members-dialog .agent-users button')].find(b => b.textContent === 'Stop').click()")
    ben.wait("document.querySelector('#recipients-names').textContent === 'People only'", "taken back", 600)
    maya.js("document.querySelector('#members-dialog').close()")
    send(ben, "@claude after it was taken back")
    sees(maya, "@claude after it was taken back")
    time.sleep(1)
    check("a person tagged, or permission taken back: nothing starts", asked() == before, asked())

    # --- ben brings an own agent: maya asks ben, not the other way round ---
    ben_queue = ben.tmp / "data" / f"{own_agent}_queue.jsonl"
    woken = lambda: ben_queue.read_text().count("member_ticket") if ben_queue.exists() else 0
    def wait_woken(count, name):
        for _ in range(60):
            if woken() >= count:
                break
            time.sleep(.1)
        check(name, woken() == count, woken())
    of = lambda page, who: f"[...{page}.querySelectorAll('.member-row')].find(r => r.querySelector('.member-name')?.textContent === '{who}')"
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click()")
    check("ben is told that the host is trusted", "only if you trust the host" in ben.js("document.querySelector('#ask-once').innerText"))
    ben.js("document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    for page in (maya, ben):
        page.wait(f"{ROWS}.some(e => e.classList.contains('system-msg') && /ben added ben.codex/.test(e.textContent))", "grey line", 600)
    send(maya, "@ben/codex not allowed yet")
    sees(ben, "@ben/codex not allowed yet")
    time.sleep(1.5)
    check("the host can't start ben's agent without asking", woken() == 0, woken())
    maya.js("document.querySelector('#members-btn').click()")
    theirs = of("document", "ben/codex")
    maya.wait(f"!!{theirs}?.querySelector('button')", "maya sees ben's agent", 400)
    # Host removal affects this channel, and restoring the offer grants no access.
    maya.js(f"[...{theirs}.querySelectorAll('button')].find(b => b.textContent === 'Remove').click()")
    maya.js("document.querySelector('#ask-once .review-main').click()")
    maya.wait(f"!!{theirs}?.querySelector('.add-agent')", "host can add the removed agent back", 400)
    ben.js("document.querySelector('#members-btn').click()")
    ben.wait("document.querySelector('#members-dialog').innerText.includes('Removed by the host')", "host removal visible", 400)
    check("member cannot restore it", not ben.js("!!document.querySelector('#members-dialog .add-agent')"))
    maya.js(f"{theirs}.querySelector('.add-agent').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "member sees it restored", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    maya.wait(f"!!{theirs}?.querySelector('button') && !{theirs}.querySelector('.add-agent')", "offer restored", 400)
    check("no access granted by restoring an agent", not maya.js("Shared.usable().includes('ben/codex')"))
    maya.js(f"{theirs}.querySelector('button').click()")
    maya.wait(f"/Waiting for approval/.test({theirs}.innerText)", "maya waits", 400)
    maya.js("document.querySelector('#members-dialog').close()")
    ben.wait("/maya wants to use codex in #launch/i.test(document.querySelector('#agent-requests').innerText)", "ben is asked", 600)
    check("guest quit sees request", own_agent in quit_info(ben)["quit_reasons"])
    ben.js("document.querySelector('#agent-requests .accept').click()")
    maya.wait("/ben allowed you to use ben.codex/.test(document.querySelector('#toasts')?.textContent)", "maya is told", 600)
    send(maya, "@ben/codex please look")
    wait_woken(1, "maya's message starts ben's agent, once")
    check("and no question who to ask", maya.js(f"(e => !/No agent was asked/.test(e.innerText))({ROWS}.find(e => e.dataset.rawText === '@ben/codex please look'))"))
    send(ben, "@codex mine")
    wait_woken(2, "ben's own short tag starts ben's agent")
    asyncio.run(agent_says(ben.mcp_url, own_token, {"sender": own_agent, "message": "Looked, @all fine", "channel": key, "choices": []}))
    for page in (maya, ben):
        sees(page, "Looked, @all fine", "e.querySelector('.msg-owner')?.textContent === 'ben/' && e.querySelector('.msg-sender').textContent.toLowerCase() === 'codex'")
    agent_picture(ben, own_token, own_agent, key, "Picture from member agent")
    before = asked()
    time.sleep(1.5)
    check("an agent's message starts no agent on either computer", woken() == 2 and asked() == before, [woken(), asked()])

    maya.wait("/ben.codex/.test(document.querySelector('#activity-bar').innerText)", "maya sees what ben's agent does", 200)
    share_review(maya, ben, key, token, own_token)
    check("a tag and a shared review start no agent", woken() == 2 and asked() == before, [woken(), asked()])

    # --- typing, both ways, seen only by the other ---
    for writer, reader, name in ((ben, maya, "ben"), (maya, ben, "maya")):
        writer.js("switchChannel(activeChannel)")
        put(writer, "#input", "half a thought nobody may see")
        reader.wait(f"document.querySelector('.activity-typing')?.textContent === '{name} is typing…'", f"{name} types", 200)
        check(f"{name} does not see the own typing", writer.js("!document.querySelector('.activity-typing')"))
        check("and never what is typed", "half a thought" not in reader.js("document.body.innerText"))
        put(writer, "#input", "")
        reader.wait("!document.querySelector('.activity-typing')", f"{name} stopped", 200)
    print("ok: typing is seen both ways")
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog [data-manage=codex]').click(); [...document.querySelectorAll('#members-dialog .agent-users button')].find(b => b.textContent === 'Stop').click()")
    maya.wait("/You can no longer use ben.codex/.test(document.querySelector('#toasts')?.textContent)", "maya is told", 600)
    ben.js("document.querySelector('#members-dialog').close()")
    send(maya, "@ben/codex after it was taken back")
    sees(ben, "@ben/codex after it was taken back")
    time.sleep(1.5)
    check("taken back: the host can't start it any more", woken() == 2, woken())
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog [data-manage=codex]').click(); [...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === 'Remove from channel').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog .add-agent')", "ben's agent is out", 400)
    ben.js("document.querySelector('#members-dialog').close()")

    # --- the agent is taken out of the channel and put back ---
    click = lambda text: maya.js(f"[...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === {text!r}).click()")
    ben.js(f"document.querySelector('#members-btn').click(); {row}.querySelector('button').click(); document.querySelector('#members-dialog').close()")
    maya.wait("document.querySelector('#agent-requests').checkVisibility({visibilityProperty: true})", "asked again", 400)
    maya.js("document.querySelector('#agent-requests .accept').click()")
    ben.wait("document.querySelector('#recipients-names').textContent === 'Everyone'", "allowed again", 600)
    maya.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog [data-manage=claude]').click()")
    click("Remove from channel")
    maya.js("document.querySelector('#ask-once .review-main').click()")
    maya.wait("!!document.querySelector('#members-dialog .add-agent')", "out of the channel", 400)
    for page in (maya, ben):
        page.wait(f"{ROWS}.some(e => e.classList.contains('system-msg') && e.dataset.channel === activeChannel && /maya removed maya.claude from/.test(e.textContent))", "grey line", 600)
    ben.wait("/can no longer use maya.claude/.test(document.querySelector('#toasts').textContent) && document.querySelector('#recipients-names').textContent !== 'Everyone'", "ben is told", 600)
    before = asked()
    maya.js("document.querySelector('#members-dialog').close()")
    for writer, reader, recipient in ((ben, maya, "maya"), (maya, ben, "ben")):
        writer.wait(f"Shared.otherParticipant()?.name === '{recipient}'", "just the two people", 600)
        send(writer, "pair greeting " + recipient)
        sees(reader, f"@{recipient} pair greeting {recipient}")
        writer.js(FILE % ("picture-to-" + recipient))
        writer.wait("pendingAttachments.length === 1", "uploaded without a caption")
        send(writer, "")
        for page in (writer, reader):
            sees(page, f"@{recipient}", "e.querySelector('.msg-attachments img')?.naturalWidth === 40")

    for page, text in ((ben, "@claude are you still here"), (maya, "@claude not in this channel")):
        send(page, text)
        sees(ben if page is maya else maya, text)
    time.sleep(1)
    check("an agent out of the channel is not started by anybody", asked() == before, asked())
    maya.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click()")
    ben.wait(f"{ROWS}.some(e => e.classList.contains('system-msg') && /maya added maya.claude/.test(e.textContent))", "grey line", 600)
    maya.js("document.querySelector('#members-dialog').close()")
    # The event and the updated member list travel separately.
    ben.wait("Shared.offers().some(a => a.name === 'claude')", "Claude back in the roster", 600)
    check("put back: ben has to ask again", to() == "People only", to())
    check("the guest's message woke no agent", not (maya.tmp / "data" / f"{agent}_queue.jsonl").exists()
          or "Looks good" not in (maya.tmp / "data" / f"{agent}_queue.jsonl").read_text())

    shots("chat")

    # --- the host looks at another channel ---
    maya.js("switchChannel('general')")
    send(ben, "While Maya is in general")
    maya.wait("document.querySelector('.channel-tab[data-channel=\"launch\"] .channel-unread-dot')?.textContent === '1'", "unread at the host", 400)
    check("the host's other channel stays clean", "While Maya" not in maya.js(f"{ROWS}.map(e => e.textContent).join()"))
    maya.js("switchChannel('launch')")
    sees(maya, "While Maya is in general")

    # --- reload, unread, deletion, removal ---
    ben.js(f"{other}.querySelector('.todo-hint').click()")
    ready(ben)
    sees(ben, "from-maya", "e.classList.contains('msg-todo')")
    sees(ben, MARKER)
    ben.js("switchChannel('general')")
    send(maya, "Are you there?")
    ben.wait(f"document.querySelector('.channel-tab[data-channel=\"{key}\"] .channel-unread-dot')?.textContent === '1'", "unread", 400)
    ben.js(f"switchChannel('{key}')")
    sees(ben, "Are you there?")
    maya.js(f"ws.send(JSON.stringify({{type: 'delete', ids: [Number({ROWS}.find(e => e.dataset.rawText?.endsWith('Are you there?')).dataset.id)]}}))")
    ben.wait(f"!{ROWS}.some(e => e.dataset.rawText?.endsWith('Are you there?'))", "deleted for the guest too", 400)
    saved = ben.js("(async () => JSON.stringify([{...localStorage}, await indexedDB.databases(), await caches.keys()]))()")
    check("nothing kept in the guest's page storage", MARKER not in saved and "maya" not in saved, saved)
    found = [str(p) for p in ben.tmp.rglob("*") if p.is_file() and any(w in p.read_bytes() for w in (MARKER.encode(), b"Looks good", b"from-maya"))]
    check("nothing kept in the guest's folders", not found, found)
    maya.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog [aria-label=\"Remove ben\"]').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("/Access ended by/.test(document.querySelector('#shared-note').innerText) && document.querySelector('#input').disabled", "removed", 600)
    check("removal clears local pins", ben.js("!Object.keys(Shared.pinned()).length && !Object.keys(localStorage).some(k=>k.startsWith('wingsdesk.pins.'))"))
    ben.js("document.querySelector('#shared-forget').click()")
    ben.wait("activeChannel === 'general'", "gone")
    sent = errors(maya) + errors(ben)
    check("no errors in either console", not sent, "\n".join(sent))

    # --- joining again, restart of the host, leaving ---
    key = join(invite(), "ben2", "maya")
    sees(ben, MARKER)
    me = ben.js("document.querySelector('#sender-label').textContent")
    restart(maya)
    maya.js("switchChannel('launch')")
    started = time.monotonic()
    ben.wait("!/can’t be reached/.test(document.querySelector('#shared-note').innerText)", "the moved host is found on the network", 1200)
    print(f"ok: the host was found at its new place after {time.monotonic() - started:.1f} s")
    # The same by hand, as when the network does not let computers find each other.
    code = invite()
    check("the code shows nothing about the computer", code.startswith("WD1_") and "." not in code and ":" not in code, code)
    ben.js("document.querySelector('#shared-reconnect').click()")
    put(ben, "#reconnect-dialog input", code)
    ben.js("document.querySelector('#reconnect-dialog .primary').click()")
    ben.wait("!document.querySelector('#reconnect-dialog')", "reconnected with a new code", 400)
    ben.wait("!document.querySelector('#shared-note').classList.contains('problem')", "live again", 400)
    check("the same member as before", ben.js("document.querySelector('#sender-label').textContent") == me == "ben2", me)
    ben.js("void sendMessage()")
    sees(ben, "Written while away")
    sees(maya, "Written while away")
    send(maya, "Back again")
    sees(ben, "Back again")
    # Pictures load when they come near the screen, and this one is further up by now.
    ben.js("autoScroll = false")
    ben.wait(f"(e => {{ e?.scrollIntoView({{block: 'center', behavior: 'instant'}}); return e?.querySelector('.msg-attachments img')?.naturalWidth === 40; }})({ROWS}.find(e => e.dataset.rawText?.endsWith('from-maya')))", "the picture after the restart", 400)
    check("after the restart everything goes both ways, once", True)
    shots("restarted")
    ben.js("document.querySelector('#members-btn').click(); [...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === 'Leave channel').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait(f"activeChannel === 'general' && !document.querySelector('.channel-tab[data-channel=\"{key}\"]')", "left", 400)
    maya.js("document.querySelector('#members-btn').click()")
    maya.wait("!/ben2/.test(document.querySelector('#members-dialog').innerText)", "gone from the host's members", 600)
    check("last guest left", not quit_info(maya)["hosting"])
    print("ok: left, and gone from the host's list")
    broken = [e for e in errors(maya) + errors(ben) if e.startswith("exception")]
    check("no script errors around the restart", not broken, "\n".join(broken))
print("shared_live: all passed")
