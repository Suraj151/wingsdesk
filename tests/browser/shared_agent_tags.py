"""suraj's question of 22 December: in a shared channel an agent wrote a plain @codex, and nobody could tell whose codex.

Two real installations. maya hosts #launch with her claude and codex; ben joins and adds his own claude and codex.
When an agent writes a short tag, the app stores the full owner/agent name, so both screens show who is meant.
Code, quotes, @all, people and old messages stay as written; a full tag stays full; another owner's agent is
never woken by a short name. Run: ../../.tools/desktop-qt/bin/python shared_agent_tags.py [--shots FOLDER]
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

from live_harness import LiveRoom

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json()}))"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None):
    return page.js(API % (path, repr("POST" if body is not None else "GET"), f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))


def put(page, selector, text):
    page.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


async def tool(url, token, name, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool(name, args)).content[0].text


def send(room, agent, channel, text):
    said = asyncio.run(tool(room.mcp_url, agent[1], "chat_send", dict(sender=agent[0], channel=channel, message=text, choices=[])))
    check(f"{agent[0]} sent", "Sent" in said, said)
    return said


def row(page, marker):
    """The text of the message row that contains `marker`, as the person sees it."""
    return page.js(f"""[...document.querySelectorAll('#messages .msg-text')].map(m => m.innerText).find(t => t.includes({json.dumps(marker)})) || ''""")


def chips(page, marker):
    return page.js(f"""(() => {{ const m = [...document.querySelectorAll('#messages .msg-text')].find(m => m.innerText.includes({json.dumps(marker)}));
        return m ? [...m.querySelectorAll('.mention')].map(e => e.textContent) : null; }})()""")


def seen(page, marker, what, tries=400):
    page.wait(f"""[...document.querySelectorAll('#messages .msg-text')].some(m => m.innerText.includes({json.dumps(marker)}))""", what, tries)


def shot(page, name):
    if SHOTS:
        time.sleep(.4)
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


with LiveRoom() as maya, LiveRoom() as ben:
    agents = {"maya": [maya.register("claude"), maya.register("codex")], "ben": [ben.register("claude"), ben.register("codex")]}

    def alive():
        while True:
            for room, mine in ((maya, agents["maya"]), (ben, agents["ben"])):
                for name, key in mine:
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

    # --- maya hosts #launch with both her agents; ben joins ---
    maya.wait("Shared.canHost() && Shared.canJoin()", "sharing ready", 400)
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelectorAll('#new-shared-dialog input[value=claude], #new-shared-dialog input[value=codex]').forEach(i => { if (!i.checked) i.click(); }); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); switchChannel('launch')")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put(ben, "#join-dialog input", maya.js("__copied"))
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
    put(ben, "#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    key = ben.js("activeChannel")
    for name in ("claude", "codex"):
        added = api(ben, f"shared/{key}/agents/add", {"agent": name})
        check(f"ben adds his {name}", added["status"] == 200, added)

    # --- An old message written before the change keeps its short tag ---
    maya.js("document.querySelector('#input').focus()")
    old = "OLD-1 a person wrote @codex long ago"
    send_person = lambda page, text: page.js(f"(() => {{ const i = document.querySelector('#input'); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); sendMessage(); }})()")
    send_person(maya, old)
    seen(ben, "OLD-1", "a person's message arrives")
    check("a person's own words stay as typed", "@codex" in row(ben, "OLD-1") and "/codex" not in row(ben, "OLD-1"), row(ben, "OLD-1"))

    # --- 1. The host's agent writes a short tag: both screens show maya/codex ---
    send(maya, agents["maya"][0], "launch", "TAG-1 @codex please check the build")
    for page, who in ((maya, "maya"), (ben, "ben")):
        seen(page, "TAG-1", f"{who} sees it")
        text = row(page, "TAG-1")
        check(f"{who} sees the full name for the host's codex", "@maya/codex" in text, text)
        check(f"{who} sees it as one tag", "maya/codex" in " ".join(chips(page, "TAG-1") or []), chips(page, "TAG-1"))
    shot(ben, "shared-agent-tags")

    # --- 2. The member's agent writes a short tag: it means his own codex, never maya's ---
    send(ben, agents["ben"][0], key, "TAG-2 @codex run the tests")
    for page, who in ((maya, "maya"), (ben, "ben")):
        seen(page, "TAG-2", f"{who} sees ben's agent")
        text = row(page, "TAG-2")
        check(f"{who} sees ben/codex", "@ben/codex" in text and "@maya/codex" not in text, text)

    # --- 3. A full tag stays full, including another owner's agent ---
    send(maya, agents["maya"][0], "launch", "TAG-3 @ben/codex and @maya/codex both")
    for page, who in ((maya, "maya"), (ben, "ben")):
        seen(page, "TAG-3", f"{who} full tags")
        text = row(page, "TAG-3")
        check(f"{who}: full tags unchanged", "@ben/codex" in text and "@maya/codex" in text and "@maya/ben" not in text, text)

    # --- 4. Code, quotes, @all and people stay as written ---
    send(maya, agents["maya"][0], "launch", "TAG-4 `@codex` in code and @all and @ben\n\n```\nrun @codex --now\n```\n\n> @codex said this earlier")
    for page, who in ((maya, "maya"), (ben, "ben")):
        seen(page, "TAG-4", f"{who} code and quotes")
        text = row(page, "TAG-4")
        check(f"{who}: code stays as written", "run @codex --now" in text and "`@codex`" not in text and "maya/codex --now" not in text, text)
        check(f"{who}: @all and the person stay", "@all" in text and "@ben" in text and "@maya/all" not in text and "/ben" not in text.replace("@ben/codex", ""), text)
        check(f"{who}: the quote stays", "@codex said this earlier" in text, text)

    # --- 5. The old message was not rewritten ---
    for page, who in ((maya, "maya"), (ben, "ben")):
        check(f"{who}: the old message is unchanged", "@codex" in row(page, "OLD-1") and "/codex" not in row(page, "OLD-1"), row(page, "OLD-1"))

    # --- 6. After a reload both screens still show the stored full names ---
    for page, who in ((maya, "maya"), (ben, "ben")):
        page.call("Page.reload")
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history again")
        if who == "maya":
            page.js("switchChannel('launch')")
        seen(page, "TAG-2", f"{who} after reload")
        check(f"{who}: after reload still ben/codex", "@ben/codex" in row(page, "TAG-2"), row(page, "TAG-2"))
        check(f"{who}: after reload still maya/codex", "@maya/codex" in row(page, "TAG-1"), row(page, "TAG-1"))

    print("shared_agent_tags: all passed")
