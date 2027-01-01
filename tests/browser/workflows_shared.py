"""Every way two people share a channel, from windows where nothing is open yet.

Two real installations: maya hosts #launch and #garden, ben joins both. What one of them does must appear at the other
by itself wherever it is listed, also in another channel, after a reload, and after the host was away.
Real clicks and keys only (see workflow_tools). Run: ../../.tools/desktop-qt/bin/python workflows_shared.py [--shots FOLDER]
"""
from contextlib import closing
import json
import random
import secrets
import socket
import sqlite3
import time
from types import SimpleNamespace

from live_harness import LiveRoom
from panel_tools import Agent
from workflow_tools import User, run, same, way

SHARE, JOBS, RULES, ASK, AWAY = "Share a channel", "Jobs of a shared channel", "Rules of a shared channel", "Ask another person's agent", "The host goes away"
LONG = 400  # a news of the other computer may take a few seconds
MENU = "#channel-add-menu button"


def menu(u, words):
    for _ in range(60):  # the entry for hosting comes with the first answer about sharing
        u.click("#channel-sidebar-add" if u.sees("#channel-sidebar-add") else "#channel-add-btn")
        time.sleep(.1)
        if any(words in t for t in u.texts(MENU)):
            return u.click(f"{MENU}:nth-of-type({1 + next(n for n, t in enumerate(u.texts(MENU)) if words in t)})")
        u.key("Escape")
        time.sleep(.2)
    raise AssertionError(f"no “{words}” in the + menu: {u.texts(MENU)}")


def code(u):
    """The invite code, as a person reads it in the dialog after pressing the button."""
    u.wait("!!document.querySelector('#invite-dialog')", "the dialog for invites")
    if u.sees("#invite-dialog input:not([readonly]):not([type=checkbox])"):
        u.fill("#invite-dialog input:not([readonly]):not([type=checkbox])", "maya")
    u.click("#invite-dialog .primary")
    u.wait("!!document.querySelector('#invite-dialog input[readonly]')?.value", "the code", LONG)
    found = u.js("document.querySelector('#invite-dialog input[readonly]').value")
    u.click("#invite-dialog button[aria-label='Close']") if u.sees("#invite-dialog button[aria-label='Close']") else u.key("Escape")
    u.wait("!document.querySelector('#invite-dialog')", "closed")
    return found


def own_port(room):
    """Maya's shared channels get a port that no other test uses and the system gives to nobody. On the usual ones (8311
    and up) another test on this computer could take it while she is away and answer ben instead."""
    for _ in range(100):
        port = random.randint(20000, 30000)
        with socket.socket() as s:
            try:
                s.bind(("", port))
                break
            except OSError:
                pass  # somebody has it already
    with closing(sqlite3.connect(room.tmp / "data" / "channel-sharing.sqlite3")) as db, db:  # not made before the first invite
        db.execute("CREATE TABLE lan_listener(port INTEGER,service TEXT)")
        db.execute("INSERT INTO lan_listener VALUES(?,?)", (port, secrets.token_hex(16)))


def join(u, invite, name="ben"):
    menu(u, "Join a team channel")
    u.wait("document.activeElement.closest('#join-dialog') !== null", "ready for the code")
    u.type(invite)
    u.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "what it is", LONG)
    u.fill("#join-dialog .shared-card ~ label input", name)
    if not u.js("document.querySelector('#join-dialog input[value=codex]').checked"):
        u.click("#join-dialog input[value=codex]")
    u.click("#join-dialog .primary")
    u.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", LONG)
    return u.js("activeChannel")


def go(w, u, channel):
    """To one of the two channels, by a click. The guest's channels have names of their own inside the page."""
    u.switch(w.keys[channel] if u is w.ben else channel)


def both(w, channel="launch"):
    for u in (w.maya, w.ben):
        u.leave()
        go(w, u, channel)
        u.closed()


def plus_job(u, title):
    u.plus("job")
    u.wait("document.activeElement.className === 'job-create-title'", "the form")
    u.type(title)
    u.click(("#jobs-list .create-btn", "Create"))
    u.wait("!document.querySelector('#jobs-list .job-create-form')", "created", LONG)
    u.leave()


def ask_to_use(u):
    """The button was called "Allow to use" in older versions, which these tests also run on."""
    u.wait("/(Ask|Allow) to use/.test(document.querySelector('#members-dialog').innerText)", "the button beside the agent", LONG)
    u.click(("#members-dialog button", "Ask to use" if "Ask to use" in u.text("#members-dialog") else "Allow to use"))


def row(u, kind, words):
    u.click((f"#side-{kind} .side-name > span", words))


def open_job(u, title):
    row(u, "job", title)
    u.wait(f"document.querySelector('#jobs-conversation-view').checkVisibility({{visibilityProperty: true}}) && document.querySelector('#jobs-conv-title').textContent === {json.dumps(title)}", f"{title} opens", LONG)


# --- Share ---

@way(SHARE, "+, New team channel, invite, Join a team channel")
def _(w):
    for name in ("launch", "garden"):
        menu(w.maya, "New team channel")
        w.maya.wait("!!document.querySelector('#new-shared-dialog')", "the dialog")
        w.maya.type(name)
        w.maya.click("#new-shared-dialog input[value=claude]")
        w.maya.click("#new-shared-dialog .primary")
        w.keys[name] = join(w.ben, code(w.maya))
        w.maya.wait("document.querySelector('#members-count').textContent === '4'", "maya sees ben by himself in Members", LONG)
        w.ben.wait(f"[...document.querySelectorAll('#channel-sidebar-list [data-channel]')].some(e => e.innerText.includes('{name}'))", "in ben's channels")


@way(SHARE, "messages both ways, also into the channel that is not open")
def _(w):
    both(w)
    w.ben.send("hello from ben")
    w.maya.chat("hello from ben", tries=LONG)
    w.maya.send("hello from maya")
    w.ben.chat("hello from maya", tries=LONG)
    go(w, w.maya, "garden")
    w.ben.send("are you there")
    w.maya.wait("!!document.querySelector('#channel-sidebar-list [data-channel=launch] [class*=unread]')?.checkVisibility({visibilityProperty: true})", "a number on the channel", LONG)
    assert "are you there" not in " ".join(w.maya.rows()), "in the wrong channel"
    go(w, w.maya, "launch")
    w.maya.chat("are you there")


@way(SHARE, "the line above the box tells the truth")
def _(w):
    both(w)
    assert "jobs" not in w.ben.text("#shared-note-text"), w.ben.text("#shared-note-text")


# --- Jobs ---

@way(JOBS, "made by one with +, seen by the other: left panel, number, page")
def _(w):
    both(w)
    for a, b, title in ((w.ben, w.maya, "Ben's task"), (w.maya, w.ben, "Maya's task")):
        plus_job(a, title)
        b.shows("job", title, "at the other, nothing opened", LONG)
        b.closed()
        a.shows("job", title, "at home")
    for u in (w.maya, w.ben):
        same("number beside Jobs", u.count("job"), "2")
        go(w, u, "garden")
        u.hides("job", "task", "not in the other shared channel")
        go(w, u, "launch")
        u.shows("job", "Ben's task", "again after coming back", LONG)


@way(JOBS, "made while the other looks at another channel")
def _(w):
    both(w)
    for a, b, title in ((w.ben, w.maya, "Quiet one"), (w.maya, w.ben, "Quiet two")):
        go(w, b, "garden")
        plus_job(a, title)
        time.sleep(1)
        b.hides("job", title, "not in #garden")
        go(w, b, "launch")
        b.shows("job", title, "after coming back", LONG)


@way(JOBS, "written in, renamed and closed by the other while it is open")
def _(w):
    both(w)
    plus_job(w.maya, "Shared work")
    w.ben.shows("job", "Shared work", "at ben", LONG)
    open_job(w.ben, "Shared work")
    open_job(w.maya, "Shared work")
    for a, b, words in ((w.ben, w.maya, "from ben's side"), (w.maya, w.ben, "from maya's side")):
        a.click("#jobs-conv-input-text")
        a.type(words)
        a.key("Enter")
        b.wait(f"document.querySelector('#jobs-conv-messages').innerText.includes({json.dumps(words)})", "in the open job by itself", LONG)
    w.maya.click(("#job-state-row button", "Move to To do"))
    w.ben.wait("document.querySelector('#job-state-row').innerText.includes('To do')", "the state follows", LONG)
    time.sleep(.6)  # the app takes a second click within half a second for a double click
    w.maya.click(("#job-state-row button", "Remove job"))
    w.ben.hides("job", "Shared work", "gone from ben's left panel", LONG)
    both(w)


@way(JOBS, "after loading the page again, and in a narrow window")
def _(w):
    both(w)
    plus_job(w.maya, "Lasting task")
    w.ben.shows("job", "Lasting task", "at ben", LONG)
    for u in (w.ben, w.maya):
        u.start()
        go(w, u, "launch")
        u.shows("job", "Lasting task", "after loading again", LONG)
        u.closed()
    w.ben.phone()
    w.ben.page("job")
    w.ben.wait("document.querySelector('#jobs-list').innerText.includes('Lasting task')", "on the page")
    same("nothing sticks out", w.ben.fits("#jobs-panel *"), [])
    w.ben.leave()
    w.ben.desktop()


# --- Rules ---

def suggest(w, text):
    """Ben's agent proposes a team rule."""
    said = w.agents["ben"].tool("chat_channel_work", channel=w.keys["launch"], kind="rule", action="add", text=text)
    assert "awaits" in said, said


@way(RULES, "ben adds one with +, maya sees it")
def _(w):
    both(w)
    w.ben.plus("rule")
    w.ben.wait("document.activeElement.className === 'rule-create-text'", "the form")
    w.ben.type("Say what you tested")
    w.ben.click((".create-btn", "Suggest rule"))
    w.maya.shows("rule", "Say what you tested Needs you", "waiting at the host", LONG)
    w.maya.page("rule")
    w.maya.click(("#rules-list .rule-controls button", "Approve"))
    w.maya.leave()
    w.ben.wait("ruleBook.here().some(r => r.text === 'Say what you tested' && r.status === 'active')", "active after approval", LONG)
    w.ben.leave()
    for u in (w.maya, w.ben):
        u.shows("rule", "Say what you tested", u.name, LONG)
        u.closed()
        go(w, u, "garden")
        u.hides("rule", "Say what you tested", "not in the other channel")
        go(w, u, "launch")
        u.shows("rule", "Say what you tested", "after coming back", LONG)


@way(RULES, "an agent suggests: both are asked, maya approves from her left panel")
def _(w):
    both(w)
    suggest(w, "Ask before you delete")
    for u in (w.maya, w.ben):
        u.shows("rule", "Ask before you delete Needs you", u.name, LONG)
        u.closed()
    w.maya.page("rule")
    w.maya.click(("#rules-list .rule-controls button", "Approve"))
    w.ben.wait("ruleBook.here().some(r => r.text === 'Ask before you delete' && r.status === 'active')", "in use at ben, nothing opened", LONG)
    w.ben.closed()
    w.maya.leave()


@way(RULES, "an agent suggests: ben declines")
def _(w):
    both(w)
    suggest(w, "A bad idea")
    w.ben.shows("rule", "A bad idea", "waits", LONG)
    w.maya.shows("rule", "A bad idea", "waits", LONG)
    w.ben.page("rule")
    w.ben.click(("#rules-list .rule-controls button", "Decline"))
    w.maya.hides("rule", "A bad idea", "gone at maya", LONG)
    w.ben.leave()


@way(RULES, "maya adds and removes one while ben looks at another channel")
def _(w):
    both(w)
    go(w, w.ben, "garden")
    w.maya.plus("rule")
    w.maya.type("Only small steps")
    w.maya.click((".create-btn", "Suggest rule"))
    w.maya.click(".rule-tags [aria-label='Approve in #launch']")
    w.maya.wait("ruleBook.here().some(r => r.text === 'Only small steps' && r.status === 'active')", "active at maya", LONG)
    w.maya.shows("rule", "Only small steps", "at maya", LONG)
    time.sleep(1)
    w.ben.hides("rule", "Only small steps", "not in #garden")
    go(w, w.ben, "launch")
    w.ben.shows("rule", "Only small steps", "after coming back", LONG)
    number = w.maya.js("[...document.querySelectorAll('#rules-list .rule-card')].find(c => c.innerText.includes('Only small steps')).dataset.id")
    w.maya.click(f"#rules-list .rule-card[data-id='{number}'] .rule-tags [aria-label='Remove from #launch']")
    w.ben.hides("rule", "Only small steps", "gone at ben by itself", LONG)
    w.maya.leave()


# --- Agents ---

def names_to(u):
    """The agents a message without a name reaches now."""
    return u.js("Recipients.current('').names")


@way(ASK, "ben asks in Members, maya allows, To: offers it; then stopped")
def _(w):
    both(w)
    assert not any("maya/claude" in n for n in names_to(w.ben)), "not before it is allowed"
    w.ben.click("#members-btn")
    ask_to_use(w.ben)
    w.ben.wait("document.querySelector('#members-dialog').innerText.includes('Waiting for approval')", "asked", LONG)
    go(w, w.maya, "garden")
    w.maya.wait("document.querySelector('#agent-requests').innerText.includes('ben wants to use')", "the question, in any channel", LONG)
    w.maya.click("#agent-requests .accept")
    w.ben.wait("document.querySelector('#members-dialog').innerText.includes('Allowed to use')", "the open dialog follows by itself", LONG)
    w.ben.escape()
    assert any("maya/claude" in n for n in names_to(w.ben)), names_to(w.ben)
    w.ben.send("@maya/claude hello claude")
    go(w, w.maya, "launch")
    w.maya.chat("hello claude", tries=LONG)
    w.maya.click("#members-btn")
    w.maya.click("#members-dialog [data-manage=claude]")
    w.maya.click(("#members-dialog .agent-users button", "Stop"))
    w.ben.told("You can no longer use")
    assert not any("maya/claude" in n for n in names_to(w.ben)), names_to(w.ben)
    w.maya.escape()


def slow(u, path, old):
    """The next answer for this path is an old one and takes two seconds. All later ones are real."""
    u.net(f"(() => {{ let first = true; return (m, p) => m === 'GET' && p.startsWith({json.dumps(path)}) && first ? (first = false, new Promise(r => setTimeout(() => r([200, {json.dumps(old)}]), 2000))) : null; }})()")


@way(ASK, "the question stays when an older answer about the channel comes late")
def _(w):
    both(w, "garden")
    go(w, w.maya, "launch")
    slow(w.maya, "/api/sharing", w.maya.api("sharing"))
    go(w, w.maya, "garden")
    w.ben.click("#members-btn")
    ask_to_use(w.ben)
    w.maya.wait("document.querySelector('#agent-requests').innerText.includes('ben wants to use')", "the question", LONG)
    time.sleep(2.3)
    assert "ben wants to use" in (w.maya.text("#agent-requests") or ""), "the question went away again"
    w.maya.net(None)
    w.maya.click(("#agent-requests button", "Deny"))
    w.ben.wait("document.querySelector('#members-dialog').innerText.includes('Not allowed')", "ben is told", LONG)
    w.ben.escape()


@way(SHARE, "there and back while an older answer about shared commits is still on its way")
def _(w):
    both(w, "garden")
    old = w.maya.api("team-work?channel=launch")
    old["commits"] = [{"id": "1" * 32, "workspace": "1", "member": old["me"], "name": "maya", "commit": "a" * 40, "subject": "Taken back long ago", "branch": "main", "files": 1, "pushed": True, "note": "", "at": time.time()}]
    slow(w.maya, "/api/team-work?", old)
    for channel in ("launch", "garden", "launch"):
        go(w, w.maya, channel)
    time.sleep(2.5)
    late = w.maya.js("[TeamWork.commits('').map(c => c.name), performance.getEntriesByType('resource').filter(e => e.name.includes('/api/team-work?')).length]")
    assert late[0] == [], f"an older answer replaced a newer one: {late}"
    w.maya.net(None)


# --- The host goes away ---

def leave_host(w):
    """Maya closes WingsDesk."""
    w.maya.room.call("Page.navigate", url="about:blank")
    w.maya.room.server.terminate()
    w.maya.room.server.wait(timeout=15)
    w.ben.wait("/can’t be reached/.test(document.querySelector('#shared-note').innerText)", "ben is told", 900)


def host_back(w):
    key = w.maya.room._start_server()
    w.maya.room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
    w.maya.start()
    w.mend()
    w.maya.wait("!!Shared.host('launch')", "shared again", LONG)
    w.ben.wait("!/can’t be reached/.test(document.querySelector('#shared-note').innerText)", "connected again", 1200)


@way(AWAY, "and comes back while ben just waits")
def _(w):
    both(w)
    plus_job(w.ben, "Before the break")
    w.maya.shows("job", "Before the break", "at maya", LONG)
    leave_host(w)
    w.ben.send("while you were away")
    w.ben.wait("document.querySelector('#input').value === 'while you were away' && /^Not sent/.test(document.querySelector('#attachment-status').textContent)", "kept in the box", LONG)
    host_back(w)
    go(w, w.maya, "launch")
    plus_job(w.maya, "After the break")
    w.ben.shows("job", "After the break", "news again", LONG)
    w.ben.shows("job", "Before the break", "and the old ones", LONG)
    w.ben.click("#send")
    w.maya.chat("while you were away", tries=LONG)


@way(AWAY, "ben loads his page meanwhile")
def _(w):
    both(w)
    leave_host(w)
    w.ben.start()
    if w.ben.js("activeChannel") != w.keys["launch"]:
        go(w, w.ben, "launch")
    w.ben.wait("/can’t be reached/.test(document.querySelector('#shared-note').innerText)", "still away", LONG)
    w.ben.page("job")
    w.ben.wait("[...document.querySelectorAll('.work-problem')].some(e => e.checkVisibility({visibilityProperty: true}))", "Jobs says why it is empty", LONG)
    w.ben.leave()
    time.sleep(12)  # no question is on its way any more
    host_back(w)
    w.ben.shows("job", "Before the break", "the jobs come by themselves", LONG)
    w.ben.shows("rule", "Say what you tested", "and the rules", LONG)
    w.ben.chat("hello from maya", tries=LONG)
    w.ben.page("job")
    assert not any(w.ben.texts(".work-problem")), w.ben.texts(".work-problem")
    w.ben.leave()


@way(AWAY, "ben's WingsDesk is started again")
def _(w):
    both(w)
    w.ben.room.restart_server()
    w.ben.start()
    w.mend()
    go(w, w.ben, "launch")
    w.ben.shows("job", "Before the break", "jobs", LONG)
    w.ben.shows("rule", "Say what you tested", "rules", LONG)
    w.ben.chat("hello from maya", tries=LONG)


# --- The end of it ---

@way(SHARE, "the channel gets another name")
def _(w):
    both(w, "garden")
    w.maya.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'garden', new_name: 'yard'}))")  # in another window
    w.maya.wait("activeChannel === 'yard' && document.querySelector('#channel-head-name').textContent === '# yard'", "at maya")
    w.ben.wait("document.querySelector('#channel-head-name').textContent === '# yard'", "at ben", LONG)
    plus_job(w.ben, "Dig")
    w.maya.shows("job", "Dig", "jobs go on", LONG)
    w.maya.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'yard', new_name: 'garden'}))")
    w.ben.wait("document.querySelector('#channel-head-name').textContent === '# garden'", "and back", LONG)
    w.maya.wait("activeChannel === 'garden'", "and back")


@way(SHARE, "maya removes ben, ben comes back with a new code")
def _(w):
    both(w)
    w.maya.click("#members-btn")
    w.maya.click("#members-dialog button[aria-label='Remove ben']")
    w.maya.click(("#ask-once button", "Cancel"))
    w.maya.click("#members-dialog button[aria-label='Remove ben']")
    w.maya.click("#ask-once .review-main")
    w.ben.wait("/Access ended by/.test(document.querySelector('#shared-note').innerText)", "ben is told", LONG)
    w.ben.wait("document.querySelectorAll('#side-job .side-item').length === 0", "the jobs are gone", LONG)
    w.ben.wait("ruleBook.here().length === 0", "the rules are gone", LONG)
    assert "shared-" not in (w.ben.text("#app-main") or ""), "the channel's inner name is on the screen"
    assert "hello from maya" not in " ".join(w.ben.rows()), "and the messages"
    w.maya.wait("!document.querySelector('#members-dialog').innerText.includes('ben')", "gone from the open list")
    w.maya.escape()
    w.ben.click("#shared-forget")
    w.ben.wait("activeChannel === 'general'", "taken off the list")
    w.maya.click("#invite-btn")
    w.keys["launch"] = join(w.ben, code(w.maya))
    w.ben.shows("job", "Before the break", "the jobs are back", LONG)
    w.maya.wait("document.querySelector('#members-count').textContent === '4'", "maya sees him again", LONG)


@way(SHARE, "ben leaves while maya looks at Members")
def _(w):
    both(w)
    w.maya.click("#members-btn")
    w.maya.wait("document.querySelector('#members-dialog').innerText.includes('ben')", "ben is a member", LONG)
    w.ben.click("#members-btn")
    w.ben.click(("#members-dialog button", "Leave channel"))
    w.ben.click(("#ask-once button", "Cancel"))
    w.ben.click(("#members-dialog button", "Leave channel"))
    w.ben.click(("#ask-once button", "Leave"))
    w.ben.wait("activeChannel === 'general' && !document.querySelector('#members-dialog').open", "ben left", LONG)
    w.maya.wait("!document.querySelector('#members-dialog').innerText.includes('ben')", "gone from the open list by himself", LONG)
    w.maya.escape()


class World(SimpleNamespace):
    def mend(self):
        for user in (self.maya, self.ben):
            agent = self.agents.get(user.name)
            try:
                assert agent and agent.on
                user.room.post(f"/api/heartbeat/{agent.name}", {}, agent.token)
            except Exception:
                if agent:
                    agent.on = False
                self.agents[user.name] = Agent(user.room, "claude" if user.name == "maya" else "codex")


def main():
    with LiveRoom() as one, LiveRoom() as two:
        for room in (one, two):
            (room.home / ".local").chmod(0o700)  # as on a real computer; in an open folder no access is kept
        own_port(one)
        maya, ben = User(one, "maya"), User(two, "ben")
        w = World(maya=maya, ben=ben, keys={}, agents={})
        w.mend()
        maya.start()
        ben.start()
        run("workflows_shared", w, {"maya": maya, "ben": ben})


if __name__ == "__main__":
    main()
