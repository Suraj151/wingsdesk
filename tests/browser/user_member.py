"""The invited member with few permissions, on a real second installation.

maya has private channels, jobs, rules, a workspace and earlier messages, and invites ben into one channel. ben must find
nothing of the rest, neither on his page, nor in an answer of the server, nor in the files his app keeps. Every "no" says
why. Then the permission changes, both edit the same thing at once, and ben is removed, each while his page is open.
All checks run, and the failed ones are listed at the end.
Run: ../../.tools/desktop-qt/bin/python user_member.py [--shots FOLDER]
"""
import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from live_harness import (OPENED, ROOT, WINDOW, LiveRoom, file_locked, file_text, files_ready, find_files, open_file, type_text)
from panel_tools import Agent, Desk

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
LONG = 400  # news of the other computer may take a few seconds
EDIT = dict(read=True, create=True, modify=True, delete=False, review="end")
READ = dict(read=True, create=False, modify=False, delete=False, review="before")
faults, done = [], 0


def check(name, ok, detail=""):
    global done
    done += 1
    print("ok:" if ok else "FAULT:", name, "" if ok else detail, flush=True)
    if not ok:
        faults.append(f"{name}: {detail}")
    return ok


def soon(desk, expr, name, detail="null", tries=LONG):
    for _ in range(tries):
        if desk.js(expr):
            return check(name, True)
        time.sleep(.05)
    return check(name, False, desk.js(detail))


def shot(desk, name):
    if SHOTS:
        (SHOTS / f"member-{name}.png").write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png")["data"]))


def ask(desk, path, body=None, method=None):
    """The status and the whole answer, as the page of this person gets it."""
    return desk.js(f"""fetch({json.dumps('/api/' + path)}, {{method: {json.dumps(method or ('GET' if body is None else 'POST'))},
        headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}}, body: {'undefined' if body is None else 'JSON.stringify(' + json.dumps(body) + ')'}}})
        .then(async r => [r.status, await r.text()])""")


def plain(answer):
    """A refusal a person understands: a sentence, no number, no name of a program part."""
    try:
        data = json.loads(answer[1])
    except ValueError:
        return False
    said = data.get("detail") or data.get("error")
    return isinstance(said, str) and len(said.split()) >= 4 and not re.search(r"\b[45]\d\d\b|_|Error|HTTP|null|undefined|\{", said)


def refused(desk, what, path, body=None, method=None, reason=True):
    answer = ask(desk, path, body, method)
    print("   ", what, "->", answer[0], answer[1][:200])
    check(f"refused: {what}", answer[0] >= 400 and "PRIVATE" not in answer[1], answer)
    if reason:  # what no button of the page can ask for needs no nice words
        check(f"says why: {what}", plain(answer), answer)


def private_things(maya):
    """Everything here is maya's alone. The channel "launch" is an ordinary one that she shares later."""
    room = maya.room
    for name in ("launch", "PRIVATE-salaries".lower()):
        # The rules and jobs go along when a channel is shared; everything of the other channel stays here.
        mark = "SHARED" if name == "launch" else "PRIVATE"
        maya.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
        maya.wait(f"channelList.includes('{name}')", name)
        maya.js(f"ws.send(JSON.stringify({{type: 'message', text: 'PRIVATE-talk in {name}', sender: username, channel: '{name}', attachments: []}}))")
        maya.api("jobs", "POST", dict(channel=name, title=f"{mark}-job in {name}", body=f"{mark}-body"))
        rule = maya.api("rules", "POST", dict(action="propose", channel=name, text=f"{mark}-rule in {name}"))
        maya.api("rules", "POST", dict(action="activate", id=rule["id"]))
    maya.wait("[...document.querySelectorAll('.message')].filter(m => /PRIVATE-talk/.test(m.dataset.rawText || '')).length === 2", "said")
    maya.api("workspaces?channel=private-salaries", "POST", dict(name="private-books"))
    path = (room.tmp / "PRIVATE-place" / "shop").resolve()
    (path / "src").mkdir(parents=True)
    (path / "src/cart.py").write_text("total = 1\n")
    (path / "README.md").write_text("Shop\n")
    (path / ".env").write_text("PASSWORD=PRIVATE-password\n")
    (path / ".gitignore").write_text("*.log\n")
    (path / "build.log").write_text("PRIVATE-log\n")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def invite(maya, ben):
    """With the Invite button of the channel that has a past."""
    maya.go("launch")
    maya.click("#invite-btn")
    maya.wait("!!document.querySelector('#invite-dialog')", "the invite window")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        maya.fill("#invite-dialog input", "maya")
    maya.click("#invite-dialog .primary")
    maya.wait("!!window.__copied", "the code", LONG)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    ben.fill("#join-dialog input", maya.js("__copied"))
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview", LONG)
    ben.fill("#join-dialog .shared-card ~ label input", "ben")
    ben.wait("document.querySelector('#join-dialog .primary')?.disabled === false", "the name is free")
    ben.click("#join-dialog .primary")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", LONG)
    return ben.js("activeChannel")


def leaks(maya, ben, key, when):
    """Nothing of maya's on ben's page, in what his server answers, or in the files of his app."""
    paths = ["shared", f"shared/{key}/messages", f"channel-work/{key}", f"channel-work/{key}/jobs", f"channel-work/{key}/rules", f"workspaces?channel={key}",
             f"workspace-use?channel={key}", f"team-work?channel={key}", "jobs", "rules", "messages", f"messages?channel={key}", f"reviews?channel={key}", f"skills?channel={key}",
             "overview", "sharing", "status", f"expectations?channel={key}", "sessions/active", "schedules", "rules/book"]
    said = {p: ask(ben, p)[1] for p in paths} | {"the page": ben.js("document.documentElement.outerHTML")}
    said["search"] = ask(ben, f"shared/{key}/find", dict(text="PRIVATE"))[1].replace('"text":"PRIVATE"', "")
    home = str(maya.room.tmp)
    for where, text in said.items():
        found = [text[max(0, m.start() - 60):m.end() + 60] for m in re.finditer("PRIVATE|private-salaries|private-books|" + re.escape(home), text)]
        check(f"nothing private in {where} {when}", not found, found[:2])
    files = [str(p.relative_to(ben.room.tmp)) for p in (ben.room.tmp / "data").rglob("*") if p.is_file() and any(w in p.read_bytes() for w in (b"PRIVATE", b"private-salaries", home.encode()))]
    check(f"nothing private in the files of ben's app {when}", not files, files)
    check(f"the channel's own rule came along {when}", "SHARED-rule in launch" in said[f"channel-work/{key}/rules"], said[f"channel-work/{key}/rules"][:300])
    check(f"the channel's own job came along {when}", "SHARED-job in launch" in said[f"channel-work/{key}/jobs"], said[f"channel-work/{key}/jobs"][:300])


def nothing_allowed(maya, ben, key, shop):
    base = {"channel": key, "workspace": shop, "owner": "owner"}
    maya.go("launch")
    maya.js("ws.send(JSON.stringify({type: 'message', text: 'hello from maya', sender: username, channel: 'launch', attachments: []}))")
    ben.wait("[...document.querySelectorAll('.message')].some(m => /hello from maya/.test(m.dataset.rawText))", "a message", LONG)
    number = ben.js("[...document.querySelectorAll('.message')].find(m => /hello from maya/.test(m.dataset.rawText)).dataset.id.split('-').at(-1)")
    refused(ben, "reads a file without permission", "workspace-use/read", {**base, "path": "README.md"}, reason=False)
    refused(ben, "lists files without permission", "workspace-use/files", base, reason=False)
    refused(ben, "writes without permission", "workspace-use/change", {**base, "files": [dict(path="new.txt", op="create", version="", text="x")], "note": ""})
    refused(ben, "deletes maya's message", f"shared/{key}/messages/{number}/remove", {})
    refused(ben, "a job that was removed", f"channel-work/{key}/jobs/999", {"title": "x"}, "PATCH")
    refused(ben, "a rule that was removed", f"channel-work/{key}/rules", {"action": "edit", "id": 999, "text": "x"})
    refused(ben, "maya's private channel by its name", "channel-work/private-salaries", reason=False)
    refused(ben, "its messages by its name", "workspaces?channel=private-salaries", reason=False)
    own = ben.js("[...document.querySelectorAll('.message')].filter(m => /hello from maya/.test(m.dataset.rawText)).map(m => m.querySelector('.delete-btn')?.checkVisibility({visibilityProperty: true}) || false)")
    check("no Delete beside maya's message", own == [False], own)


def permission_changes(maya, ben, key, shop, path):
    """ben has the file open and has just typed. maya takes the right to write, and then everything."""
    member = json.loads(ask(maya, "sharing/launch")[1])["members"][1]["member_id"]
    say = lambda rights: ask(maya, "workspace-use/answer", {"channel": "launch", "workspace": shop, "member": member, "rights": rights})
    ask(ben, "workspace-use/ask", {"channel": key, "workspace": shop, "owner": "owner", "note": ""})
    maya.wait("document.querySelector('#workspace-asks')?.textContent.includes('ben wants to use')", "asked", LONG)
    got = say(EDIT)
    assert got[0] == 200, got
    ben.wait("[...document.querySelectorAll('#side-workspace .side-name')].some(e => /Edit/.test(e.innerText))", "ben may edit", LONG)
    ben.click("#side-workspace .side-name")
    files_ready(ben.room, 2)
    shown = find_files(ben.room, "")
    check("hidden and ignored files are not listed", not [p for p in shown if p.startswith(".env") or p.endswith(".log") or ".git/" in p], shown)
    base = {"channel": key, "workspace": shop, "owner": "owner"}
    refused(ben, "reads the passwords with Edit", "workspace-use/read", {**base, "path": ".env"}, reason=False)
    refused(ben, "reads outside of the folder", "workspace-use/read", {**base, "path": "../../data/settings.json"})
    version = json.loads(ask(ben, "workspace-use/read", {**base, "path": "src/cart.py"})[1])["version"]
    ask(ben, "workspace-use/change", {**base, "files": [dict(path="src/cart.py", op="delete", version=version, text="")], "note": ""})
    time.sleep(1)
    check("Edit deletes nothing without a yes", (path / "src/cart.py").exists())
    open_file(ben.room, "README.md")
    ben.until(lambda: file_locked(ben.room) is False, "ben can write", LONG)
    type_text(ben.room, "ben was here\n", whole=False)
    ben.until(lambda: "ben was here" in (path / "README.md").read_text(), "saved by itself", LONG)
    got = say(READ)
    assert got[0] == 200, got
    ben.until(lambda: file_locked(ben.room) is not False or not ben.js(f"!!{WINDOW}"), "locked", LONG)
    check("the open file is locked when writing is taken back", file_locked(ben.room) is True, ben.js(f"{WINDOW}?.innerText"))
    type_text(ben.room, "after the no\n", whole=False)
    time.sleep(1.5)
    check("and nothing more is written", "after the no" not in (path / "README.md").read_text() and "after the no" not in (file_text(ben.room) or ""))
    soon(ben, f"/Read only/.test({WINDOW}.innerText)", "the window says Read only", f"{WINDOW}?.innerText", 100)
    shot(ben, "read-only")
    refused(ben, "writes with Read only", "workspace-use/change", {**base, "files": [dict(path="new.txt", op="create", version="", text="x")], "note": ""})
    say(None)
    soon(ben, f"!{WINDOW} || {OPENED}?.dataset.path !== 'README.md' || /permission|may not|no longer|access/i.test({WINDOW}.innerText)", "when everything is taken back, the open window says so", f"{WINDOW}?.innerText")
    shot(ben, "nothing")
    print("    the window says:", repr(ben.js(f"{WINDOW}?.innerText?.slice(0, 500)")), ben.texts(".toast"))
    refused(ben, "reads after everything was taken back", "workspace-use/read", {**base, "path": "README.md"}, reason=False)
    # A click on another file of the list that is still there: the answer is for a person.
    if ben.js(f"!!{WINDOW}?.querySelector('.wt-find')"):
        ben.js(f"(i => {{ i.value = 'cart'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({WINDOW}.querySelector('.wt-find'))")
        tree = "[role=tree][aria-label=Files] [role=treeitem][data-path='src/cart.py']"
        ben.wait(f"!!document.querySelector({json.dumps(tree)}) || !{WINDOW}", "the file in the list", 100)
        if ben.js(f"!!document.querySelector({json.dumps(tree)})"):
            ben.click(tree)
            time.sleep(1.5)
            said = ben.js(f"{OPENED}?.innerText") or ""
            print("    a click on another file says:", repr(said), ben.texts(".toast"))
            shot(ben, "other-file")
            check("another file is refused in plain words", "total = 1" not in said and any(w in said + str(ben.texts(".toast")) for w in ("no longer have access", "Ask maya", "permission")), said)
    ben.js(f"{WINDOW}?.querySelector('.workspace-corner .review-x').click()")


def open_job(desk, title):
    desk.click(("#side-job .side-name > span", title))
    desk.wait(f"document.querySelector('#jobs-conv-title').textContent === {json.dumps(title)}", f"{title} is open", LONG)


def both_edit(maya, ben, key):
    """The same title and the same rule, open at both. Whoever saves second must not wipe out the first unseen."""
    ask(maya, "channel-work/launch/jobs", dict(title="Plan the party", status="open"))
    ask(maya, "channel-work/launch/rules", dict(action="add", text="Be kind"))
    for desk in (maya, ben):
        desk.wait("[...document.querySelectorAll('#side-job .side-name > span')].some(e => e.textContent === 'Plan the party')", "the job at both", LONG)
        open_job(desk, "Plan the party")
        desk.click(("#job-state-row button", "Rename…"))
    maya.type("Plan the party in May")
    ben.type("Plan the party at home")
    maya.key("Enter")
    ben.wait("board.jobs.some(j => j.title === 'Plan the party in May')", "ben's app knows maya's title", LONG)
    check("ben's own words are still in the field", ben.js("document.querySelector('.job-title-input')?.value") == "Plan the party at home", ben.js("document.querySelector('.job-title-input')?.value"))
    ben.js("window.__asked = ''; window.confirm = t => { __asked = t; return true; }")
    ben.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
    shot(ben, "both-title")
    before = ben.js("document.querySelector('#jobs-panel').innerText + [...document.querySelectorAll('.toast, dialog[open]')].map(e => e.innerText)")
    ben.key("Enter")
    time.sleep(1.5)
    shot(ben, "conflict-title")
    check("stale job title available to copy", ben.js("document.querySelector('.job-title-input')?.value") == "Plan the party at home")
    now = next(j["title"] for j in json.loads(ask(maya, "channel-work/launch/jobs")[1]) if j["title"].startswith("Plan the party"))
    told = before + ben.js("document.querySelector('#jobs-panel').innerText + __asked + [...document.querySelectorAll('.toast, dialog[open]')].map(e => e.innerText)")
    check("a title that maya changed meanwhile is not replaced without a word", now == "Plan the party in May" and "changed" in told, now)

    for desk in (maya, ben):
        desk.js("closePages(); toggleRulesPanel()")
        desk.wait("ruleRows.some(r => r.text === 'Be kind')", "the rule at both", LONG)
        desk.js("editRule(ruleKey(ruleRows.find(r => r.text === 'Be kind')))")
    field = ".rule-card.editing .rule-edit-field"
    maya.fill(field, "Be kind to guests")
    ben.fill(field, "Be kind and quick")
    maya.click(".rule-card.editing .save-btn")
    ben.wait("ruleRows.some(r => r.text === 'Be kind to guests')", "ben's app knows maya's rule", LONG)
    check("ben's own rule text is still in the field", ben.js(f"document.querySelector('{field}')?.value") == "Be kind and quick")
    ben.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
    shot(ben, "both-rule")
    before = ben.js("document.querySelector('#rules-panel').innerText")
    ben.click(".rule-card.editing .save-btn")
    time.sleep(1.5)
    shot(ben, "conflict-rule")
    check("stale rule available to copy", ben.js(f"document.querySelector('{field}')?.value") == "Be kind and quick")
    now = [r["text"] for r in json.loads(ask(maya, "channel-work/launch/rules")[1]) if r["status"] == "active"]
    told = before + ben.js("document.querySelector('#rules-panel').innerText + __asked + [...document.querySelectorAll('.toast, dialog[open]')].map(e => e.innerText)")
    check("a rule that maya changed meanwhile is not replaced without a word", "Be kind to guests" in now and "changed" in told, now)

    # maya removes the rule while ben writes a better one.
    ask(maya, "channel-work/launch/rules", dict(action="add", text="Short rule"))
    ben.wait("ruleRows.some(r => r.text === 'Short rule')", "the rule", LONG)
    ben.js("document.querySelector('.rule-card.editing .cancel-btn')?.click()")
    ben.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
    ben.js("editRule(ruleKey(ruleRows.find(r => r.text === 'Short rule')))")
    ben.fill(field, "Short rule, with all my reasons")
    number = ben.js("ruleRows.find(r => r.text === 'Short rule').id")
    ask(maya, "channel-work/launch/rules", dict(action="delete", id=number))
    ben.wait("!ruleRows.some(r => r.text === 'Short rule' && r.status === 'active')", "removed at ben", LONG)
    time.sleep(.3)
    shot(ben, "rule-gone")
    said = ben.js(f"[!!document.querySelector('{field}') && !document.querySelector('{field}').closest('.rules-group-items.collapsed') && document.querySelector('{field}').value, [...document.querySelectorAll('.toast')].map(e => e.innerText).join()]")
    check("what ben was writing in a rule that maya removes does not vanish without a word", said[0] == "Short rule, with all my reasons" and "removed" in said[1], said)

    ask(maya, "channel-work/launch/rules", dict(action="restore", id=number))
    ben.wait("ruleRows.some(r => r.text === 'Short rule' && r.status === 'active')", "restored at ben", LONG)
    check("restoring a rule keeps the draft editable", ben.js(f"document.querySelector('{field}')?.value === 'Short rule, with all my reasons' && !document.querySelector('.rule-card.editing .save-btn').hidden"))

    # maya removes the job while ben answers in it.
    maya.js("closePages()"), ben.js("closePages()")
    ask(maya, "channel-work/launch/jobs", dict(title="Short life", status="open"))
    ben.wait("[...document.querySelectorAll('#side-job .side-name > span')].some(e => e.textContent === 'Short life')", "the job", LONG)
    open_job(ben, "Short life")
    ben.click("#jobs-conv-input-text")
    ben.type("a long answer from ben")
    number = ben.js("board.openId")
    ask(maya, f"channel-work/launch/jobs/{number}", None, "DELETE")
    ben.wait("!document.querySelector('#side-job').innerText.includes('Short life')", "gone at ben", LONG)
    time.sleep(.3)
    shot(ben, "job-gone")
    print("    after the removal:", ben.js("[document.querySelector('#jobs-conv-input-text').value, document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true}), JSON.stringify(board.drafts)]"), ben.texts(".toast"))
    kept = ben.js("document.querySelector('#jobs-conv-input-text').value + JSON.stringify(board.drafts) + document.querySelector('#jobs-panel').innerText + [...document.querySelectorAll('.toast')].map(e => e.innerText)")
    check("what ben was writing in a job that maya removes is not lost without a word", "a long answer from ben" in kept or "removed" in kept, kept[-300:])
    ben.js("closePages()")


def removed(maya, ben, key):
    """ben is in the middle of three things when maya removes him."""
    ben.go(key)
    ben.click("#input")
    ben.type("half a sentence")
    ben.js("showBoard(activeChannel, true); document.querySelector('#jobs-panel').classList.contains('hidden') && toggleJobsPanel(); board.openId && jobsBack(); showCreateJob()")
    ben.fill(".job-create-title", "My half job")
    ben.js("document.querySelector('#members-btn').click()")
    ben.wait("!!document.querySelector('#members-dialog[open]')", "Members is open")
    maya.go("launch")
    maya.js("closePages()")
    maya.click("#members-btn")
    maya.click('#members-dialog [aria-label="Remove ben"]')
    maya.click("#ask-once .review-main")
    ben.wait("document.querySelector('#shared-note').textContent.includes('Access ended by')", "ben's app knows", LONG)
    time.sleep(.5)
    check("Members says access ended", "Access ended by" in ben.text("#members-dialog"))
    shot(ben, "removed")
    told = "[...document.querySelectorAll('dialog[open], .toast, #jobs-panel, #shared-note, #connection-notice')].filter(e => e.checkVisibility({visibilityProperty: true, opacityProperty: true})).map(e => e.innerText).join(' | ')"
    said = ben.js(told)
    check("the open Members window does not pretend that a search found nobody", "Nobody by that name" not in said, said)
    ben.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("pageButton('jobs-panel', true)")  # Members took its place
    said = ben.js(told)
    check("the open Jobs page says that ben was removed", any(w in said for w in ("Access ended by", "no longer have access", "removed")), said)
    check("the job he was writing is not lost without a word", "removed" in said or "no longer" in said or ben.js("document.querySelector('.job-create-title')?.value") == "My half job", said)
    check("removed members see no invitation to create a job", ben.js("!document.querySelector('.jobs-create-btn').checkVisibility({visibilityProperty: true}) && !document.querySelector('#jobs-list .sb-ghost-card') && !document.querySelector('#side-head-job .channel-sidebar-header-add').checkVisibility({visibilityProperty: true})"))
    shot(ben, "removed-jobs")
    if ben.js("!!document.querySelector('.jobs-create-btn')?.checkVisibility({visibilityProperty: true})"):
        ben.js("document.querySelector('.job-create-form') || showCreateJob()")
        ben.fill(".job-create-title", "One more job")
        ben.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
        ben.click((".job-create-actions button", "Create"))
        soon(ben, "!!document.querySelector('.toast')", "Create answers", "document.querySelector('#jobs-panel').innerText", 100)
        said = " ".join(ben.texts(".toast"))
        check("Create says that ben is no member any more", any(w in said for w in ("no longer", "removed", "not a member")), said)
        shot(ben, "create-removed")
    ben.js("closePages()")
    said = ben.text("#shared-note")
    check("the chat says what happened and how to come back", "Access ended by maya" in said and "invite" in said, said)
    shot(ben, "removed-chat")
    left = "[document.querySelector('#side-job').innerText, document.querySelector('#side-workspace').innerText, document.querySelector('#messages').innerText].join('|')"
    soon(ben, f"!/Plan the party|maya.shop|hello from maya/.test({left})", "nothing of the channel is left on the page", left, 200)
    check("nothing can be written to the channel", ben.js("document.querySelector('#input').disabled"))
    refused(ben, "sends after the removal", f"shared/{key}/messages", dict(text="still here", client_id="a" * 32))
    refused(ben, "makes a job after the removal", f"channel-work/{key}/jobs", dict(title="still here"))
    names = maya.js("[...document.querySelectorAll('#members-dialog .member-name')].map(e => e.textContent)")
    check("maya's Members has no ben any more", "ben" not in names, names)


def main():
    with LiveRoom(1280, 900) as host, LiveRoom(1280, 900) as guest:
        maya, ben = Desk(host), Desk(guest)
        for desk in (maya, ben):
            desk.open()
        agent = Agent(host, "claude")
        maya.wait("!!agentConfig.claude && Shared.canHost()", "the agent is there")
        path = private_things(maya)
        ben.wait("Shared.canJoin()", "can join")
        key = invite(maya, ben)
        made = maya.api("workspaces?channel=launch", "POST", dict(name="shop"))
        workspaces.link(host.tmp / "data", made["link_id"], path)
        maya.js("WorkspaceUse.load().then(() => 1)")
        ben.wait("document.querySelector('#side-workspace').innerText.includes('maya/shop')", "ben sees that there is a workspace", LONG)
        for step, work in (("a new member", lambda: leaks(maya, ben, key, "just joined")), ("no permission", lambda: nothing_allowed(maya, ben, key, made["id"])),
                           ("permission changes", lambda: permission_changes(maya, ben, key, made["id"], path)), ("both edit", lambda: both_edit(maya, ben, key)),
                           ("leaks at the end", lambda: leaks(maya, ben, key, "after the work")), ("removed", lambda: removed(maya, ben, key))):
            start = time.time()
            try:
                work()
            except AssertionError as error:
                shot(ben, "stopped"), shot(maya, "stopped-maya")
                check(step, False, str(error)[:600])
                for desk in (maya, ben):
                    desk.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); closePages()")
            print(f"-- {step}: {time.time() - start:.0f} s", flush=True)
        for desk, name in ((maya, "maya"), (ben, "ben")):
            errors = desk.js("window.__errors || []")
            check(f"no error in {name}'s page", not errors, errors)
        agent.on = False
    print(f"{done} checks, {len(faults)} faults")
    if faults:
        raise SystemExit("\n".join(faults))


if __name__ == "__main__":
    main()
