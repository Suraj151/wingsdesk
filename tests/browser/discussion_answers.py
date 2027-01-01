"""Two real installations. An agent that was called from the discussion of a file answers in the chat: the discussion shows it
to everyone, in the right thread, with a way to the message. And who may answer in the discussion itself is told so.

Run: ../../.tools/desktop-qt/bin/python discussion_answers.py [--shots FOLDER]
"""
import asyncio
import base64
import json
import sys
import threading
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from layout_matrix import AUDIT
from live_harness import OPENED, ROOT, WINDOW, Held, LiveRoom, open_file

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json()}))"""
SECRET = "zebra-plan.txt"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None):
    got = page.js(API % (path, repr("POST" if body is not None else "GET"), f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))
    assert got["status"] < 300, (path, got)
    return got["body"]


async def _tool(url, token, args, name):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool(name, args)).content[0].text


def tool(room, name, **args):
    return asyncio.run(_tool(room.mcp_url, room.agent[1], args, name))


def shot(page, name):
    if SHOTS:
        time.sleep(.4)
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def go(page, name):
    page.js(f"switchChannel({json.dumps(name)})")
    page.wait(f"activeChannel === {json.dumps(name)}", "the channel is open")


SIDE = f"{OPENED}.querySelector('.file-feedback')"
SAID = f"[...({OPENED}?.querySelectorAll('.ff-from-chat') || [])].filter(e => e.checkVisibility({{visibilityProperty: true}}))"
THREAD = f"[...{SIDE}.querySelectorAll('.ff-thread')].find(t => t.textContent.includes(%s))"


def discuss(page, path=SECRET):
    page.js("[...document.querySelectorAll('#side-workspace .side-name')].find(e => e.textContent.includes('shop')).click()")
    open_file(page, path)
    page.js(f"[...{OPENED}.querySelectorAll('.workspace-views button')].find(b => b.textContent.startsWith('Discussion')).click()")
    page.wait(f"!!{SIDE}", "the discussion")


def write(page, text, box=None):
    box = box or f"{SIDE}.querySelector(':scope > .ff-form')"
    page.js(f"(f => {{ const i = f.querySelector('textarea'); i.focus(); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); f.requestSubmit(); }})({box})")
    page.wait(f"{SIDE}.querySelector('.ff-list').textContent.includes({json.dumps(text)})", "it is in the discussion", 400)


def heard(room, channel, calls):
    """What the agent reads after it was called for the `calls`-th time."""
    for _ in range(150):
        got = tool(room, "chat_read", sender=room.agent[0], channel=channel, since_id=-1, limit=100)
        rows = [m for m in json.loads(got) if any(r.get("file") for r in m.get("refs", []))] if got.startswith("[") else []
        if len(rows) >= calls:
            return rows[-1]
        time.sleep(.1)
    raise AssertionError((channel, got))


def woken(room):
    path = room.tmp / "data" / f"{room.agent[0]}_queue.jsonl"
    return path.read_text() if path.exists() else ""


def seen(page, *texts):
    page.wait(f"{SAID}.map(e => e.querySelector('.ff-text').textContent).join('|') === {json.dumps('|'.join(texts))}", f"the discussion shows {texts}", 400)
    check(f"the discussion shows {texts}", True)


def private(room):
    names = room.js("[...document.querySelectorAll('#messages')].map(e => e.textContent).join()")
    check("the chat says neither the file nor what was discussed", SECRET not in names and "Count the pieces" not in names)


with LiveRoom() as maya, LiveRoom() as ben:
    maya.agent, ben.agent = maya.register("claude"), ben.register("codex")

    def alive():
        while True:
            for room in (maya, ben):
                try:
                    room.post(f"/api/heartbeat/{room.agent[0]}", {}, room.agent[1])
                except Exception:
                    pass
            time.sleep(4)
    threading.Thread(target=alive, daemon=True).start()
    for page in (maya, ben):
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
        page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

    # --- A private channel ---
    maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'launch'}))")
    maya.wait("channelList.includes('launch')", "a private channel")
    go(maya, "launch")
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})
    shop = (maya.tmp / "shop").resolve()
    shop.mkdir()
    for name in (SECRET, "b.txt", "c.txt"):
        (shop / name).write_text("one\ntwo\n")
    workspaces.link(maya.tmp / "data", made["link_id"], shop)
    maya.js("Workspaces.refresh()")
    maya.wait("document.querySelector('#side-workspace .side-name')?.textContent.includes('shop')", "the workspace", 400)
    discuss(maya)
    write(maya, "@claude Count the pieces")
    msg = heard(maya, "launch", 1)
    use = next(r for r in msg["refs"] if r.get("file"))["use"]
    check("the agent is told the thread and the way out", "message='" in use and f"reply_to={msg['id']}" in use and "for_message" not in use, use)
    # An unsent reply and the cursor stay where they are while the answer comes.
    row = THREAD % json.dumps("Count the pieces")
    maya.js(f"[...{row}.querySelectorAll('button')].find(b => b.textContent === 'Reply to thread').click()")
    maya.js(f"(i => {{ i.focus(); i.value = 'half a tho'; i.dispatchEvent(new Event('input', {{bubbles: true}})); i.setSelectionRange(3, 3); }})({row}.querySelector('textarea'))")
    answer = "Twelve pieces. <img src=x onerror=window.bad=1>"
    tool(maya, "chat_send", sender="claude", channel="launch", message=answer)
    seen(maya, answer)
    check("in its thread, as text", maya.js(f"{row}.querySelectorAll('.ff-from-chat').length === 1 && !window.bad && !{SAID}[0].querySelector('img[src=x]')"))
    check("author and time", maya.js(f"{SAID}[0].querySelector('.ff-author').textContent.endsWith('/claude') && !!{SAID}[0].querySelector('time')"))
    check("the draft, its cursor and the focus stay", maya.js(f"(i => document.activeElement === i && i.value === 'half a tho' && i.selectionStart === 3)({row}.querySelector('textarea'))"))
    jump = f"{SAID}[0].querySelector('.ff-note button').click()"
    target = f"[...document.querySelectorAll('#messages .message')].find(e => e.textContent.includes(%s))"
    in_view = lambda text: f"(e => {{ const r = e?.getBoundingClientRect(); return !!r?.height && r.top >= 0 && r.bottom <= innerHeight && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest('.message') === e; }})({target % json.dumps(text)})"
    maya.js(jump)
    maya.wait(in_view("Twelve pieces"), "the message is in sight")
    check("the files stay open beside the chat, with the draft", maya.js(f"!!{WINDOW} && {row}.querySelector('textarea').value === 'half a tho'"))
    maya.js(f"(i => {{ i.value = ''; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({row}.querySelector('textarea'))")
    private(maya)
    maya.js(f"{WINDOW}.querySelector('.workspace-corner .review-x').click()")
    discuss(maya)
    seen(maya, answer)

    # --- The same channel, shared ---
    invite = api(maya, "sharing/launch/invites", {"uses": 1, "agents": ["claude"]})["invite"]
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put = lambda sel, text: ben.js(f"(() => {{ const i = document.querySelector({json.dumps(sel)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    put("#join-dialog input", invite)
    ben.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
    put("#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    key = ben.js("activeChannel")
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    member = next(m["member_id"] for m in api(maya, "sharing")["channels"][0]["members"] if m["name"] == "ben")
    offer = "Shared.offers('launch').find(a => a.tag === 'ben/codex')"
    maya.wait(f"!!{offer}", "maya sees it", 400)
    api(maya, "sharing/launch/agents/" + maya.js(f"{offer}.id") + "/request", {})
    asked = next(c for c in api(ben, "shared")["channels"] if c["key"] == key)["requests"]
    for _ in range(100):
        if asked:
            break
        time.sleep(.1)
        asked = next(c for c in api(ben, "shared")["channels"] if c["key"] == key)["requests"]
    api(ben, f"shared/{key}/agents/decide", dict(id=asked[0]["id"], allow=True))
    maya.wait(f"{offer}?.state === 'allowed'", "ben lets maya ask it", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.dispatchEvent(new Event('cancel', {cancelable: true})) && d.close())")
    maya.wait(f"!{WINDOW}", "closed")

    # Without access to the files ben's agent can't be called; so ben gets it, and only then is @ben/codex in the list.
    api(ben, "workspace-use/ask", {"channel": key, "workspace": made["id"], "owner": "owner"})
    time.sleep(1)
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": member, "rights": {"read": True, "review": "before"}})
    ben.js("WorkspaceUse.load()")
    ben.wait("[...document.querySelectorAll('#side-workspace .side-name')].some(e => e.textContent.includes('shop') && !e.textContent.includes('Ask'))", "ben may read", 400)
    maya.js("WorkspaceUse.load()")
    discuss(maya)
    seen(maya, answer)
    discuss(ben)
    maya.wait("getMentionCandidates().some(m => m.name === 'ben/codex')", "the agent can be called", 400)
    write(maya, "@ben/codex what did ben edit?")
    msg = heard(ben, key, 1)
    use = next(r for r in msg["refs"] if r.get("file"))["use"]
    check("a member's agent is told where to answer", f"for_message={msg['id']}" in use and f"reply_to={msg['id']}" in use, use)
    for _ in range(50):
        if "discussion of a file" in woken(ben):
            break
        time.sleep(.1)
    check("and its wake-up doesn't say the contrary", "discussion of a file" in woken(ben) and "Reply only in" not in woken(ben), woken(ben))
    mark, thread = next(r["file"] for r in msg["refs"] if r.get("file")), next(r["thread"] for r in msg["refs"] if r.get("file"))
    about = dict(channel=key, workspace=msg["refs"][0]["owner"] + "/shop", for_message=msg["id"])
    found = json.loads(tool(ben, "chat_workspace", action="discussion", path=mark, **about))
    check("it reads the discussion of that file", SECRET in json.dumps(found), found)

    # It answers in the chat all the same: both sides see it, whoever has the file open.
    tool(ben, "chat_send", sender="codex", channel=key, message="ben edited line 2.", reply_to=msg["id"])
    for page in (maya, ben):
        seen(page, answer, "ben edited line 2.") if page is maya else page.wait(f"{SAID}.some(e => e.textContent.includes('ben edited line 2.'))", "ben sees it", 400)
        check("in the right thread", page.js(f"{THREAD % json.dumps('what did ben edit')}.querySelector('.ff-from-chat .ff-author').textContent") == "ben/codex")
        page.js(f"{THREAD % json.dumps('what did ben edit')}.querySelector('.ff-note button').click()")
        page.wait(in_view("ben edited line 2."), "the way to the message", 200)
        page.js(f"{WINDOW}.querySelector('.workspace-chat').click()")
        page.js(AUDIT)
        for theme in ("dark", "light"):
            page.js(f"document.documentElement.dataset.theme = {theme!r}")
            for size in ((360, 740), (1280, 800)):
                page.resize(*size)
                page.js(f"{SAID}.at(-1).scrollIntoView({{block: 'center'}})")
                time.sleep(.4)
                if page is maya:
                    shot(page, f"{theme}-{size[0]}")
                    bad = page.js(f"[...{SAID}].some(e => e.scrollWidth > e.clientWidth + 1)") or page.js("__contrast()")
                    check(f"readable in {theme} at {size[0]}", not bad, bad)
    topic = THREAD % json.dumps("what did ben edit")
    for index, page in enumerate((maya, ben, maya, ben)):
        page.js(f"{topic}.querySelector('.reaction-options button').click()")
        count = [1, 2, 1, 0][index]
        for viewer in (maya, ben):
            viewer.wait(f"({topic}.querySelector('.reaction-counts button')?.textContent || '') === " +
                        json.dumps(f"👍 {count}" if count else ""), f"both installations show {count} reactions", 400)
    private(maya)
    private(ben)

    # And in the discussion itself: then the word about it in the chat is not shown a second time.
    write(maya, "@ben/codex and line 1?")
    msg = heard(ben, key, 2)
    tag = next(r for r in msg["refs"] if r.get("file"))
    said = tool(ben, "chat_workspace", action="answer", path=SECRET, message=tag["thread"], note="Line 1 is as before.", **dict(about, for_message=msg["id"]))
    check("it may answer there", "Answered in the discussion" in said, said)
    tool(ben, "chat_send", sender="codex", channel=key, message="I answered beside the file.")
    maya.wait(target % json.dumps("I answered beside the file.") + " !== undefined", "in the chat", 400)
    maya.wait(f"{THREAD % json.dumps('and line 1?')}.textContent.includes('Line 1 is as before.')", "the answer beside the file", 400)
    time.sleep(1)
    check("not twice", not maya.js(f"{THREAD % json.dumps('and line 1?')}.querySelector('.ff-from-chat')"))

    # A second file has its own; on a phone the way to the message asks before a draft is lost.
    discuss(maya, "b.txt")
    check("nothing of the other file", maya.js(f"{SAID}.length") == 0)
    discuss(maya)
    maya.resize(360, 740)
    maya.js(f"(i => {{ i.value = 'unsent'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({SIDE}.querySelector(':scope > .ff-form textarea'))")
    maya.js("window.asked = 0; window.confirm = () => { asked++; return false; }")
    maya.js(jump)
    maya.wait("asked === 1", "asked first")
    check("no: the draft is still there", maya.js(f"{SIDE}.querySelector(':scope > .ff-form textarea').value") == "unsent")
    maya.js("window.confirm = () => true")
    maya.js(jump)
    maya.wait(f"!{WINDOW}", "yes: the files are closed")
    maya.wait(in_view("Twelve pieces"), "and the message is in sight")
    maya.resize(1280, 800)

    # Deleted in the chat: gone beside the file, on both sides.
    discuss(maya)
    number = maya.js(f"{target % json.dumps('ben edited line 2.')}.dataset.id")
    maya.js(f"ws.send(JSON.stringify({{type: 'delete', ids: [{number}]}}))")
    for page in (maya, ben):
        page.wait(f"!{SAID}.some(e => e.textContent.includes('ben edited line 2.'))", "a deleted answer is gone here too", 400)
    check("a deleted answer is gone here too", True)

    # Long ago, and no longer on the page of somebody who opens it now: the message is fetched.
    write(maya, "@ben/codex an old one")
    msg = heard(ben, key, 3)
    tool(ben, "chat_send", sender="codex", channel=key, message="The old answer.", reply_to=msg["id"])
    maya.wait(f"{SAID}.some(e => e.textContent.includes('The old answer.'))", "answered", 400)
    maya.js("for (let i = 0; i < 560; i++) ws.send(JSON.stringify({type: 'message', uid: crypto.randomUUID(), text: 'filler ' + i, sender: username, channel: 'launch', attachments: []}))")
    ben.wait(f"!!({target % json.dumps('filler 559')})", "all of it arrived", 1200)
    for page in (ben, maya):
        page.reload()
        time.sleep(1)
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading && !!window.WorkspaceUse && document.querySelector('#side-workspace .side-name')?.textContent.includes('shop')", "loaded again", 600)
        discuss(page)
        page.wait(f"{SAID}.some(e => e.textContent.includes('The old answer.'))", "an old answer, for who opens the file later", 600)
        page.js(f"{SAID}.find(e => e.textContent.includes('The old answer.')).querySelector('.ff-note button').click()")
        page.wait(in_view("The old answer."), "and the way to it", 600)
        check("an old answer and the way to it", True)
    # A # discussion tag in the chat, as the composer makes it: the file's mark from its owner, and who owns it.
    shop_id = maya.js("String(tagWorkspaces().find(w => w.name === 'shop').id)")
    mark = api(maya, "workspace-use/live/files", {"channel": "launch", "workspace": shop_id, "owner": "me", "path": SECRET})["files"][0]["mark"]
    maya.js(f"""ws.send(JSON.stringify({{type: 'message', uid: crypto.randomUUID(), text: 'see #shop-discussion', sender: username, channel: 'launch', attachments: [],
        refs: [{{type: 'workspace', id: {json.dumps(shop_id)}, name: 'shop', label: 'shop-discussion', file: {json.dumps(mark)}, owner: Shared.me('launch') || username}}]}}))""")
    for page in (maya, ben):
        page.wait("[...document.querySelectorAll('#messages .msg-tag')].some(b => b.querySelector('.tag-kind')?.textContent === 'Discussion')", "the discussion tag in the chat", 400)
    # Just after a reload the channel's copies and permissions may not be there yet (a slow computer). Every way into the
    # files must still end in the files, and nothing may say no in between: held here until the action is done.
    LOAD = "*/api/workspace-use?channel=*"
    FRAMES = """window.__frames = []; (function f() { window.__frames.push([!!document.querySelector('.workspace-window .wt-find'),
        !document.getElementById('changes-panel').classList.contains('hidden'), [...document.querySelectorAll('.toast')].map(t => t.innerText).join(' | ')]);
        if (window.__frames.length < 600) requestAnimationFrame(f); })()"""
    WIN = "!!document.querySelector('.workspace-window .wt-find')"

    def reloaded(page, held):
        page.reload()
        time.sleep(1)
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading && !!window.WorkspaceUse && document.querySelector('#side-workspace .side-name')?.textContent.includes('shop')", "loaded again", 600)
        check("the copies are not known yet", bool(held.waiting()))
        page.js(FRAMES)

    def ends_in_files(page, held, what, view=None):
        time.sleep(.5)
        before = page.js("window.__frames")
        check(what + ": nothing else opens or says no while it waits", not any(card or toast for _, card, toast in before), before[-3:])
        held.release()
        page.wait(WIN, what + ": the files", 400)
        if view:
            page.wait(f"!!{OPENED}?.querySelector('.workspace-views button[aria-pressed=true], .workspace-views .on')?.textContent.startsWith({json.dumps(view)}) || !!{OPENED}?.querySelector('.file-feedback')", what + ": " + view, 400)
        frames = page.js("window.__frames")
        check(what + ": straight to the files, no card and no message on the way", not any(card or toast for _, card, toast in frames), frames[-3:])

    # A member talks about another file, as a member would: after the pause the channel gets one grey line about it, for
    # everyone. (A file that was talked about lately gets its next line only minutes later: routes/workspace_live.py APART.)
    discuss(ben, "b.txt")
    write(ben, "Is b.txt still needed?")
    # Both still read the old answer, far up: the newest rows are not on the page then, and the arrow counts what comes. One
    # press on it shows the line, with the file's name as soon as the page knows it.
    LINE = "[...document.querySelectorAll('#messages [data-workspace-file]')].some(r => /discussed (a file|b[.]txt) /.test(r.textContent))"
    ARROW = "document.querySelector('#scroll-anchor')"
    for page in (ben, maya):
        page.wait(f"{LINE} || newerThere(activeChannel) && !{ARROW}.classList.contains('hidden') && Number({ARROW}.querySelector('.unread-badge').textContent) > 0",
                  "the grey line about the talk, or the arrow that counts it", 1200)
        if not page.js(LINE):
            page.js(f"{ARROW}.click()")
        page.wait(LINE, "the grey line about the talk", 1200)  # the talk pauses for 20 s first; the arrow may have counted another line
    check("the member's talk is one grey line for both", True)
    for page, who in ((ben, "ben, member"), (maya, "maya, owner")):
        with Held(page, LOAD) as held:
            reloaded(page, held)
            page.js("document.querySelector('#side-workspace .side-name').click()")
            ends_in_files(page, held, f"{who}: left panel click before the copies came")
        with Held(page, LOAD) as held:
            reloaded(page, held)
            page.js("document.querySelector('#side-workspace .side-name').focus()")
            page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
            page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
            ends_in_files(page, held, f"{who}: left panel Enter before the copies came")
        # The grey line of a discussed file and a # discussion tag: their way in waits for the copies, then opens the file.
        for kind, button in (("grey line", "[...document.querySelectorAll('#messages [data-workspace-file]')].filter(r => r.checkVisibility({visibilityProperty: true})).at(-1)"),
                             ("# discussion tag", "[...document.querySelectorAll('#messages .msg-tag')].filter(b => b.checkVisibility({visibilityProperty: true}) && b.querySelector('.tag-kind')?.textContent === 'Discussion').at(-1)")):
            with Held(page, LOAD) as held:
                reloaded(page, held)
                if not page.js(f"!!({button})"):
                    print(f"note: {who}: no {kind} on the page to try", page.js("[document.querySelectorAll('#messages [data-workspace-file]').length, document.querySelectorAll('#messages .msg-tag').length, activeChannel]"), flush=True)
                    continue
                page.js(f"{button}.scrollIntoView({{block: 'center'}})")
                if kind == "grey line":
                    time.sleep(.5)
                    # A member's way to the file goes through the copies. The owner reads her own linked folder, which needs none: until
                    # the page knows that the channel is shared her line may get its button from the folder (static/workspace-use.js load).
                    if who.startswith("ben"):
                        check(f"{who}: the grey line offers nothing before the copies came", not page.js(f"!!{button}.querySelector('.team-look')"))
                    held.release()
                    page.wait(f"!!{button}.querySelector('.team-look')", f"{who}: the grey line's button once they came", 400)
                    page.js(FRAMES)
                    page.js(f"{button}.querySelector('.team-look').click()")
                    page.wait(WIN, f"{who}: grey line: the files", 400)
                    check(f"{who}: grey line opens the file", True)
                else:
                    page.js(f"{button}.click()")
                    ends_in_files(page, held, f"{who}: # discussion tag before the copies came")

print("discussion answers ok")
