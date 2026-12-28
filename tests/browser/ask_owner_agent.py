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
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from layout_matrix import AUDIT, THEMES
from job_review import context, verify_job
from panel_tools import Agent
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
    worker, member = Agent(maya, "claude"), Agent(ben, "codex")
    agents = {"maya": (worker.name, worker.token), "ben": (member.name, member.token)}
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
    says(ben, "#workspace-list", "Ask for access", "can ask")
    click(ben, "Ask for access", "document.querySelector('#workspace-list')")
    allow(maya, "ben", "Suggest edits")
    click(maya, "Allow", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Suggest edits", "ben may suggest", 600)
    files = [dict(path=f"{n}.txt", op="create", version="", text=n + "\n") for n in ("one", "two")]
    suggest = lambda: asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(action="change", channel=ben.js("activeChannel"), workspace="maya/shop", files=files, note="Two files")))
    check("an agent outside the channel is told what is missing", "Your user can add you under Members" in suggest(), suggest())
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#ask-once .review-main').click()")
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

    # --- maya's own agent changes files for ben: ben's permission decides, not the agent's ---
    def mayas(**args):
        return asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(channel="launch", workspace="maya/shop", **args), "chat_workspace"))
    new = lambda path, text="hi\n": [dict(path=path, op="create", version="", text=text)]
    ben.js("closePages()")
    says(ben, "#workspace-asks", "Not accepted: two.txt. Accepted: one.txt.", "ben's notice says which file still needs work", 600)
    click(ben, "OK", "document.querySelector('#workspace-asks')")
    said = mayas(action="change", for_message=asked[0]["id"], files=new("ben/hello.cpp", "int main() {}\n"), note="A hello world")
    check("with Suggest edits it waits for maya", '"pending"' in said and not (shop / "ben").exists(), said)
    says(maya, "#workspace-asks", "ben suggests a change to shop", "maya is asked by a click, not in words", 600)
    says(ben, "#messages", "ben suggested a change to 1 file in maya/shop", "the line in the chat", 600)
    for what, args in (("a message that does not exist", dict(for_message=99999)), ("the agent's own message", dict(for_message=asked[0]["id"] + 1)), ("no message named", {})):
        said = mayas(action="change", files=new("x.txt"), **args)
        check(f"refused for {what}", said.startswith("Error") and not (shop / "x.txt").exists(), said)
    for path in ("../out.txt", ".env", "build.log", "/tmp/out.txt", ".git/hooks/pre-commit"):
        said = mayas(action="change", for_message=asked[0]["id"], files=new(path))
        check(f"refused: {path}", said.startswith("Error"), said)
    said = mayas(action="files", for_message=asked[0]["id"])
    check("the agent lists only what ben may see", "README.md" in said and ".env" not in said, said[:300])
    click(maya, "Look at it", "document.querySelector('#workspace-asks')")
    click(maya, "Accept or decline…", "document.querySelector('.review-dialog')")
    check("going on without asking is offered, not chosen", maya.js("document.querySelector('.workspace-always input').checked") is False)
    readable(maya, "the answer")
    shot(maya, "answer")
    click(maya, "Accept all", "document.querySelector('.review-share')")
    ben.js("closePages()")
    says(ben, "#workspace-asks", "maya accepted your change to maya/shop", "ben gets the answer, though the agent sent it", 600)
    check("written after the click", (shop / "ben/hello.cpp").read_text() == "int main() {}\n")
    click(ben, "OK", "document.querySelector('#workspace-asks')")
    rights = dict(read=True, create=True, modify=True, delete=False, review="end")
    got = api(maya, "workspace-use/answer", dict(channel="launch", workspace=made["id"], member=next(g["member"] for w in api(maya, "workspace-use?channel=launch")["body"]["workspaces"] for g in w["grants"] if g["name"] == "ben"), rights=rights))
    check("maya lets ben edit", got["status"] == 200, got)
    said = mayas(action="change", for_message=asked[0]["id"], files=new("ben/now.txt"))
    check("then it is written at once", '"applied"' in said and (shop / "ben/now.txt").exists(), said)

    # --- Maya answers her agent in words: once, from now on, ask me again ---
    def mine(text, **more):
        maya.js("closePages()")
        maya.js("(t => { const i = document.querySelector('#input'); i.focus(); i.value = t; i.setSelectionRange(t.length, t.length); i.dispatchEvent(new Event('input', {bubbles: true})); })(" + json.dumps(text) + ")")
        maya.js("sendMessage()")
        maya.wait(f"[...document.querySelectorAll('#messages > .message')].at(-1).innerText.includes({json.dumps(text.split(' ', 1)[1])})", "maya's words are sent", 300)
        return int(maya.js("[...document.querySelectorAll('#messages > .message')].at(-1).dataset.id"))
    words = lambda action, number: asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(action=action, channel="launch", workspace="maya/shop", for_message=number), "chat_workspace"))
    number = mine("@claude ask me again before you change something for ben")
    said = words("ask_again", number)
    check("it waits for maya again", not said.startswith("Error"), said)
    says(ben, "#messages", "maya lets ben use maya/shop: Suggest edits", "everyone reads that the permission changed", 600)
    said = mayas(action="change", for_message=asked[0]["id"], files=new("ben/words.txt"))
    check("so this one waits", '"pending"' in said, said)
    check("ben's words are not maya's", words("always", asked[0]["id"]).startswith("Error"))
    check("nor is an older message of maya", words("once", number).startswith("Error") and words("always", number).startswith("Error"))
    said = words("once", mine("@claude yes, only this once"))
    check("once: written", "ben/words.txt" in said and (shop / "ben/words.txt").exists(), said)
    said = mayas(action="change", for_message=asked[0]["id"], files=new("ben/more.txt"))
    check("and the next one waits again", '"pending"' in said and not (shop / "ben/more.txt").exists(), said)
    said = words("always", mine("@claude yes, and go on with what ben asks without asking me"))
    check("from now on: the waiting one is written", "ben/more.txt" in said and (shop / "ben/more.txt").exists(), said)
    said = mayas(action="change", for_message=asked[0]["id"], files=new("ben/free.txt"))
    check("and the next one at once", '"applied"' in said and (shop / "ben/free.txt").exists(), said)
    says(ben, "#messages", "maya lets ben use maya/shop: Edit.", "seen by everyone", 600)

    # --- A question with buttons: both see it, only maya can answer ---
    asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(sender="claude", channel="launch", message="ben wants me to run the tests. May I?", choices=["Approve", "Decline"]), "chat_send"))
    says(ben, "#messages", "maya is asked: Approve / Decline", "ben sees that maya is asked", 600)
    check("without buttons", not ben.js("!!document.querySelector('#messages .decision-choice')"))
    maya.js("closePages()")
    choice = "[...document.querySelectorAll('#messages .decision-choice')].find(b => b.textContent.endsWith('Approve'))"
    maya.wait(f"!!{choice}", "maya has the buttons", 300)
    maya.js(f"{choice}.click()")
    maya.js(f"{choice}.closest('.decision-choices').querySelector('.decision-send').click()")
    ben.wait("[...document.querySelectorAll('#messages > .message')].at(-1).innerText.includes('@claude Approve')", "ben sees the answer", 600)

    # --- A job of the team: ben asks maya's agent to start, it reports, maya says what is missing ---
    def jobtool(name, **args):
        return asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(sender="claude", channel="launch", **args), name))
    ben.js("[...document.querySelectorAll('#messages .convert-job-pill')].at(-1).click()")
    ben.wait("!!document.querySelector('#jobs-list .job-create-title')?.value", "a message becomes the text of a new job", 200)
    put(ben, "#jobs-list .job-create-title", "Write the help page")
    click(ben, "Create", "document.querySelector('#jobs-list .job-create-form')")
    says(maya, "#side-job", "Write the help page", "maya has the job on the left", 600)
    job = next(j["id"] for j in api(maya, "channel-work/launch/jobs")["body"] if j["title"] == "Write the help page")
    before = len(queue())
    ben.wait("[...document.querySelectorAll('#jobs-panel .job-ask')].some(b => b.checkVisibility({visibilityProperty: true}))", "ben can ask to start", 200)
    ben.js("[...document.querySelectorAll('#jobs-panel .job-ask')].find(b => b.checkVisibility({visibilityProperty: true})).click()")
    ben.wait("document.querySelector('#job-reply-target option[value=\"maya/claude\"]')?.checkVisibility({checkVisibilityCSS: true}) !== undefined && /^Ask .* to start$/.test(document.querySelector('#job-next button')?.textContent || '')", "with two agents it opens the job", 200)
    check("and asks nobody by itself", not ben.js("board.jobs[0].messages.length"))
    ben.js("(l => { l.value = 'maya/claude'; l.dispatchEvent(new Event('change', {bubbles: true})); })(document.querySelector('#job-reply-target'))")
    ben.wait("document.querySelector('#job-next button')?.textContent === 'Ask maya/claude to start'", "ben chooses maya's agent", 100)
    ben.js("document.querySelector('#job-next button').click()")
    says(ben, "#job-next", "maya/claude was asked to work on this", "and sees that it was asked", 600)
    for _ in range(100):
        if len(queue()) > before:
            break
        time.sleep(.1)
    check("the agent is woken once", len(queue()) == before + 1, queue()[before:])
    said = jobtool("chat_send", job_id=job, message="[done] Nothing read yet.")
    check("unclassified request blocks reporting", "independent review" in said, said)
    reviewer, unread = Agent(maya, "gemini"), Agent(maya, "codex")
    for agent in (reviewer, unread):
        check("selected for the channel", api(maya, "sharing/launch/agents/add", {"agent": agent.name})["status"] == 200)

    def reviewed_request(words):
        verify_job(worker, reviewer, job, words, "launch")
        # A third agent has never read it. The evidence gate can no longer mask the unread gate.
        return unread.tool("chat_send", channel="launch", job_id=job, message="[done] Nothing read yet.")

    refusal = "Error: Not sent: a person wrote in this job after you last read it. Read it, do what is missing, then report again."
    said = reviewed_request("Please start this job.")
    check("no report before it has read the job", said == refusal, said)
    check("the job says how to report", "[done]" in jobtool("chat_read", job_id=job))
    check("reported", "Sent" in jobtool("chat_send", job_id=job, message="[done] The page is written. Tested: opened it."))
    says(ben, "#job-next", "maya/claude says this is finished. Please check it.", "ben is asked to check", 600)
    says(maya, "#side-job", "ready to check", "maya sees it on the left", 600)
    says(maya, "#messages", "Ready to check: “Write the help page”", "and in the chat", 600)
    shot(ben, "job-ready")
    click(ben, "Not finished…", "document.querySelector('#job-next')")
    put(ben, "#jobs-conv-input-text", "The pictures are missing")
    ben.js("sendJobMessage()")
    says(ben, "#job-next", "maya/claude was asked to work on this", "it goes on", 600)
    said = jobtool("chat_send", job_id=job, message="[done] Finished.")
    check("new request blocks reporting", "independent review" in said, said)
    said = reviewed_request("The pictures are missing")
    check("no report over a new wish", said == refusal, said)
    said = jobtool("chat_send", job_id=job, message="[close] done")
    check("only a person removes it", said == "Error: Only a person can remove a job in a team channel. Say that it can be removed.", said)
    check("a suggestion", "Sent" in jobtool("chat_send", job_id=job, message="[suggestion] Add a search box"))
    ben.wait("!!document.querySelector('#jobs-panel .job-suggestion button')", "ben can answer it", 600)
    before = len(queue())
    ben.js("[...document.querySelectorAll('#jobs-panel .job-suggestion button')].find(b => /accept/i.test(b.textContent)).click()")
    for _ in range(100):
        if len(queue()) > before:
            break
        time.sleep(.1)
    check("accepting wakes the agent", len(queue()) == before + 1, queue()[before:])
    type_ = lambda text: ben.js("(t => { const i = document.querySelector('#input'); i.focus(); i.value = t; i.setSelectionRange(t.length, t.length); i.dispatchEvent(new Event('input', {bubbles: true})); })(" + json.dumps(text) + ")")
    ben.js("closePages()")
    type_("look at #Wri")
    ben.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'Write the help page')", "# offers the team's job", 200)
    ben.js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true}))")
    ben.js("sendMessage()")
    maya.wait("[...document.querySelectorAll('#messages .msg-tag')].some(b => b.textContent.includes('Write the help page'))", "maya gets it as a tag", 600)

    # --- The owner asks another member's agent about the own workspace (suraj's question of 21 December) ---
    def bens(action, **args):
        return asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(action=action, channel=key, workspace="maya/shop", **args)))
    woken = lambda: len((ben.tmp / "data" / f"{agents['ben'][0]}_queue.jsonl").read_text().splitlines()) if (ben.tmp / "data" / f"{agents['ben'][0]}_queue.jsonl").exists() else 0
    check("while nobody else may ask it, ben's agent needs no message", "README.md" in bens("files"))
    mine("@ben/codex can you check the files in #shop")
    under = "[...document.querySelectorAll('#messages .not-asked')].at(-1)"
    maya.wait(f"{under}?.innerText.includes('You need ben’s permission first.')", "maya needs ben's permission for his agent", 300)
    maya.js(f"{under}.querySelector('button').click()")
    says(ben, "#agent-requests", "maya wants to use", "ben is asked", 600)
    ben.js("document.querySelector('#agent-requests .accept').click()")
    maya.wait("Shared.usable().includes('ben/codex')", "allowed", 600)
    said = bens("files")
    check("now it has to say who asks", said.startswith("Error") and "for_message" in said, said)
    before = woken()
    number = mine("@ben/codex can you check the files in #shop")
    for _ in range(100):
        if woken() > before:
            break
        time.sleep(.1)
    check("ben's agent is woken", woken() == before + 1, woken())
    got = json.loads(asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(sender="codex", channel=key), "chat_read")))
    number = [m["id"] for m in got if "can you check the files" in m.get("text", "")][-1]  # ben's app has numbers of its own
    said = bens("files", for_message=number)
    check("for maya it lists the files, and no key", "README.md" in said and ".env" not in said, said[:300])
    check("and reads one", "Shop" in bens("read", path="README.md", for_message=number))
    said = bens("change", for_message=number, files=new("asked-by-maya.txt"), note="maya asked for it")
    check("and writes as ben may", '"applied"' in said and (shop / "asked-by-maya.txt").exists(), said)
    for why, wrong in (("an older message", number - 1), ("one that doesn't exist", 99999), ("ben's old message", asked[0]["id"])):
        check(f"refused with {why}", bens("read", path="README.md", for_message=wrong).startswith("Error"))
    maya.js("WorkspaceUse.load()")
    maya.js("document.querySelector('#side-workspace .side-name').click()")
    maya.wait("!!document.querySelector('.workspace-window [role=treeitem]')", "maya opens the workspace", 400)
    maya.js("(() => { const i = document.querySelector('.workspace-window .wt-find'); i.value = 'asked-by'; i.dispatchEvent(new Event('input', {bubbles: true})); })()")
    maya.wait("[...document.querySelectorAll('.workspace-window [role=treeitem]')].some(e => e.textContent.includes('asked-by-maya.txt'))", "with the new file", 400)
    maya.js("[...document.querySelectorAll('.workspace-window [role=treeitem]')].find(e => e.textContent.includes('asked-by-maya.txt')).dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 2}))")
    maya.wait("[...document.querySelectorAll('.workspace-window .workspace-views button')].some(b => b.textContent === 'Versions')", "open", 400)
    click(maya, "Versions", "document.querySelector('.workspace-window')")
    maya.wait("document.querySelector('.workspace-versions')?.innerText.includes('ben/codex, asked by maya')", "the versions say who asked", 400)
    shot(maya, "asked-by")
    person = next(g["member"] for w in api(maya, "workspace-use?channel=launch")["body"]["workspaces"] for g in w["grants"] if g["name"] == "ben")
    api(maya, "workspace-use/answer", dict(channel="launch", workspace=made["id"], member=person, rights=None))
    said = bens("read", path="README.md", for_message=number)
    check("taken back from ben: his agent gets nothing more, also for maya", said.startswith("Error") and "Shop" not in said, said)

    # Reverse direction: Ben owns the folder, Maya hosts the agent.
    project = folder(ben, "inventory")
    (project / "README.md").write_text("Inventory only\n")
    own = api(ben, f"workspaces?channel={key}", {"name": "inventory",
              "folder": workspaces.pick(ben.tmp / "data", project)["pick"]})["body"]
    maya.wait("document.querySelector('#side-workspace').innerText.includes('ben/inventory')", "guest workspace", 600)
    grant = dict(channel=key, workspace=own["id"], member="owner", rights=rights)
    check("guest allows host", api(ben, "workspace-use/answer", grant)["status"] == 200)
    ben.js("closePages()")
    put(ben, "#input", "@maya/claude check inventory and create counted.txt")
    ben.js("sendMessage()")
    says(maya, "#messages", "check inventory", "request at host", 600)
    context(worker, "launch", 0)
    rows = json.loads(asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(sender="claude", channel="launch"), "chat_read")))
    mid = next(m["id"] for m in reversed(rows) if "check inventory" in m.get("text", ""))
    def inventory(action, **fields):
        return asyncio.run(tool(maya.mcp_url, agents["maya"][1], dict(action=action, channel="launch",
                                workspace="ben/inventory", for_message=mid, **fields)))
    got = inventory("read", path="README.md")
    check("host reads guest's file", "Inventory only" in got, got)
    got = inventory("change", files=new("counted.txt"))
    check("only guest's copy changed", '"applied"' in got and (project / "counted.txt").read_text() == "hi\n"
          and not (shop / "counted.txt").exists(), got)
    check("guest revokes", api(ben, "workspace-use/answer", dict(grant, rights=None))["status"] == 200)
    got = inventory("read", path="README.md")
    check("host respects guest revocation", got.startswith("Error") and "Inventory only" not in got, got)
    print("ask_owner_agent: all passed")
