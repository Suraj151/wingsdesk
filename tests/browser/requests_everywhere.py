"""Two real installations. A private channel with a workspace and jobs becomes a shared one: they stay. A request reaches
its owner in whichever channel they are, the channel shows a mark, and both go when it is answered.

Run: ../../.tools/desktop-qt/bin/python requests_everywhere.py [--shots FOLDER]
"""
import base64
import json
from pathlib import Path
import subprocess
import sys
import time

from live_harness import ROOT, LiveRoom

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json()}))"""


SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None


def look(page, name):
    """The open page in both sizes and themes: nothing is cut off."""
    for theme in ("dark", "light"):
        page.js(f"document.documentElement.dataset.theme = {theme!r}")
        for size in ((360, 740), (1280, 800)):
            page.resize(*size)
            time.sleep(.5)
            check(f"{name} fits in {theme} at {size[0]}", page.js("document.documentElement.scrollWidth <= innerWidth"))
            if SHOTS:
                (SHOTS / f"{name}-{theme}-{size[0]}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None):
    got = page.js(API % (path, repr("POST" if body is not None else "GET"), f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))
    assert got["status"] < 300, (path, got)
    return got["body"]


def press(page, text, within):
    page.wait(f"[...document.querySelectorAll('{within} button')].some(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}}))", f"the button {text}", 400)
    page.js(f"[...document.querySelectorAll('{within} button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}})).click()")


def go(page, name):
    page.js(f"switchChannel({json.dumps(name)})")
    page.wait(f"activeChannel === {json.dumps(name)}", "the channel is open")


BAR = "(document.querySelector('#workspace-asks')?.hidden ?? true ? '' : document.querySelector('#workspace-asks').innerText)"
MARK = "(document.querySelector('#channel-sidebar-list [data-channel=%s] .channel-needs')?.title || '')"
SIDE = "[...document.querySelectorAll('#side-workspace .side-name')].map(e => e.innerText.replace(/\\s+/g, ' ')).join()"


def told(page, words, channel, key):
    page.wait(f"{BAR}.includes({json.dumps(f'{words} in #{channel}')})", f"the request is shown outside #{channel}", 400)
    page.wait(f"{MARK % json.dumps(key)}.includes({json.dumps(words)})", "and the channel has a mark", 200)
    check(f"told in another channel: {words}", True)


def quiet(page, key, what):
    page.wait(f"{BAR} === '' && {MARK % json.dumps(key)} === ''", what, 400)
    check(what, True)


def project(room, name):
    path = (room.tmp / name).resolve()
    path.mkdir()
    (path / "main.cpp").write_text("int main() {}\n")
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "first"]):
        subprocess.run(["git", "-C", path, *args], check=True)
    return path


with LiveRoom() as maya, LiveRoom() as ben:
    for page in (maya, ben):
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
        page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    maya.js("ws.send(JSON.stringify({type: 'channel_create', name: 'launch'}))")
    maya.wait("channelList.includes('launch')", "a private channel")
    go(maya, "launch")
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})
    workspaces.link(maya.tmp / "data", made["link_id"], project(maya, "shop"))
    maya.js("Workspaces.refresh()")
    maya.wait(SIDE + " === 'shop'", "its workspace is in the list", 400)

    for text, channels in (("Test before you say done", ["launch"]), ("Only for me", ["general"])):
        rule = api(maya, "rules/book", {"text": text, "reason": "", "all": False, "channels": channels})
        api(maya, "rules", {"action": "activate", "id": rule["id"]})
    # Two jobs: one goes along, with a text not sent yet, and one can't, because it has its own copy of the project.
    job = api(maya, "jobs", {"title": "Pump", "body": "Fix the pump", "channel": "launch", "created_by": "user"})
    maya.js(f"""(async () => {{ const f = new FormData(); f.append('file', new Blob(['pressure 4 bar']), 'notes.txt');
        const up = await (await fetch('/api/upload', {{method: 'POST', headers: {{'X-Session-Token': SESSION_TOKEN}}, body: f}})).json();
        await fetch('/api/jobs/{job['id']}/messages', {{method: 'POST', headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
            body: JSON.stringify({{text: 'see the notes', sender: 'user', attachments: [{{name: up.name, url: up.url}}]}})}}); }})()""")
    kept = api(maya, "jobs", {"title": "Valve", "body": "", "channel": "launch", "created_by": "user"})
    api(maya, f"jobs/{kept['id']}/copy", {"workspace": made["id"]})
    maya.js("ws.send(JSON.stringify({type: 'message', channel: 'launch', text: 'OLD PRIVATE WORDS'}))")
    maya.wait("document.querySelector('#messages').innerText.includes('OLD PRIVATE WORDS')", "an older message")
    maya.js(f"openJobFromBreadcrumb({job['id']})")
    maya.wait("document.querySelector('#jobs-conv-messages, #jobs-conversation-view').innerText.includes('see the notes')", "the job is open", 200)
    maya.js("(i => { i.value = 'not sent yet'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#jobs-conv-input-text'))")
    invite = api(maya, "sharing/launch/invites", {"uses": 1, "agents": []})["invite"]
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put = lambda sel, text: ben.js(f"(() => {{ const i = document.querySelector({json.dumps(sel)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    put("#join-dialog input", invite)
    ben.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
    says = ben.js("document.querySelector('#join-dialog').innerText")
    check("before joining: whose computer, what becomes visible, who decides about files, what stays private",
          all(w in says for w in ("’s computer", "since it was shared", "Ask for access", "don’t see your own channels")), says)
    look(ben, "join")
    check("Join can be reached in a low window", ben.js("(d => d.scrollHeight <= d.clientHeight + 1 || getComputedStyle(d).overflowY !== 'visible')(document.querySelector('#join-dialog'))"))
    put("#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    key = ben.js("activeChannel")
    maya.wait("Shared.host('launch')", "the channel is shared", 400)
    maya.js("Workspaces.refresh()")
    row, = api(maya, "workspaces?channel=launch")["workspaces"]
    check("the workspace stays when a channel becomes shared", row["id"] == made["id"] and row["linked"] and maya.js(SIDE) == "shop", (row, maya.js(SIDE)))
    ben.wait(SIDE + ".endsWith('/shop Ask for access')", "and the member can ask to use it", 600)

    rules = [(r["text"], r["status"]) for r in api(ben, f"channel-work/{key}")["rules"]]
    check("the member reads the channel's own rules, and no others", rules == [("Test before you say done", "active")], rules)

    jobs = api(ben, f"channel-work/{key}")["jobs"]
    check("the member has the channel's job, whole, and not the one that stays", [(j["id"], j["title"], j["body"]) for j in jobs] == [(job["id"], "Pump", "Fix the pump")], jobs)
    words = next(m for m in jobs[0]["messages"] if m["text"] == "see the notes")
    got = ben.js(f"fetch('/api/shared/{key}/files/{words['attachments'][0]['file_id']}', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r => r.text())")
    check("the member opens its file", got == "pressure 4 bar", got)
    check("the older words of the channel stay private", "OLD PRIVATE WORDS" not in ben.js("document.querySelector('#messages').innerText") + json.dumps(jobs))
    maya.wait(f"JobBoard.of('launch').jobs.map(j => j.title).join() === 'Pump' && localBoard.jobs.map(j => j.title + j.channel).join() === 'Valvegeneral'", "the owner's page follows without a reload", 400)
    pump = "[...document.querySelectorAll('.job-breadcrumb-link')].find(e => e.textContent.includes(%s) && e.checkVisibility({visibilityProperty: true}))"
    unfold = "document.querySelector('.job-group:not(.expanded) .job-group-summary')?.click()"
    # The open job covers the chat: the line about it is reached by going back to the chat first, as a person does.
    back = "[...document.querySelectorAll('.page-back')].find(b => b.checkVisibility({visibilityProperty: true}))?.click()"
    maya.js(back)
    maya.js(unfold)
    maya.wait(f"!!({pump % json.dumps('Pump')})", "the old line about it", 200)
    maya.js(f"{pump % json.dumps('Pump')}.click()")
    maya.wait("board.channel === 'launch' && document.querySelector('#jobs-conversation-view').innerText.includes('see the notes')", "the old line opens the job in its new place", 300)
    check("the text that was not sent is still there", maya.js("document.querySelector('#jobs-conv-input-text').value") == "not sent yet", maya.js("document.querySelector('#jobs-conv-input-text').value"))
    look(maya, "job-owner")
    ben.js(f"toggleJobsPanel()")
    ben.wait("JobBoard.of(activeChannel).loaded", "ben's list", 300)
    ben.js(f"openJobFromBreadcrumb({job['id']})")
    ben.wait("document.querySelector('#jobs-conversation-view').innerText.includes('see the notes')", "ben reads the job", 300)
    look(ben, "job-member")
    maya.js(back)
    maya.js(unfold)
    maya.wait(f"!!({pump % json.dumps('Valve')})", "the old line about the other one", 200)
    maya.js(f"{pump % json.dumps('Valve')}.click()")
    maya.wait("activeChannel === 'general' && document.querySelector('#jobs-conversation-view').innerText.includes('This job stayed private, because it has its own copy of #shop')", "the job that stayed says why", 300)
    look(maya, "job-stayed")
    copy = api(maya, f"jobs/{kept['id']}/copy")
    check("and its copy still works", bool(copy.get("copy") or copy.get("workspace")), copy)
    for page in (maya, ben):
        page.js("if (!document.getElementById('jobs-panel').classList.contains('hidden')) toggleJobsPanel()")
    go(maya, "general")
    quiet(maya, "launch", "nothing waits yet")
    base = {"channel": key, "workspace": made["id"], "owner": "owner"}
    api(ben, "workspace-use/ask", base)
    told(maya, "ben wants to use your workspace shop", "launch", "launch")
    maya.reload()
    maya.wait("typeof historyLoading !== 'undefined' && !historyLoading && !!window.WorkspaceUse", "loaded again", 400)
    told(maya, "ben wants to use your workspace shop", "launch", "launch")
    press(maya, "Open #launch", "#workspace-asks")
    maya.wait("activeChannel === 'launch'", "the button opens the channel")
    press(maya, "Choose access…", "#workspace-asks")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Edit')).click()")
    maya.js("[...document.querySelectorAll('.review-share button.review-main')].at(-1).click()")
    maya.wait(BAR + " === ''", "answered", 400)
    go(maya, "general")
    quiet(maya, "launch", "after the answer nothing is left, in no channel")

    # The other way round: ben is a member and owns a copy, maya asks him while he is elsewhere.
    mine = api(ben, f"workspaces?channel={key}")["workspaces"][0]
    workspaces.link(ben.tmp / "data", mine["link_id"], project(ben, "copy"))
    ben.js("WorkspaceUse.load()")
    go(ben, "general")
    member = next(m["member_id"] for m in api(maya, "sharing")["channels"][0]["members"] if m["name"] == "ben")
    for _ in range(100):  # the host learns of the copy a moment later
        if member in api(maya, "workspaces?channel=launch")["workspaces"][0]["copies"]:
            break
        maya.js("new Promise(r => setTimeout(r, 100))")
    api(maya, "workspace-use/ask", {"channel": "launch", "workspace": made["id"], "owner": member})
    ben.wait(BAR + ".includes('wants to use your workspace shop in #launch')", "a member is told in another channel too", 400)
    check("a member is told in another channel too", True)
    go(ben, key)
    press(ben, "Decline", "#workspace-asks")
    ben.wait(BAR + " === ''", "declined", 400)
    go(ben, "general")
    quiet(ben, key, "and it is gone there as well")
print("requests everywhere ok")
