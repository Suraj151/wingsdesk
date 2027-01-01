"""What ben, who holds Full system access to maya's computer, does in maya's channel with real clicks: members, agents, invites,
requests, messages, /clear and /continue. Nothing of it is offered before, after, or about maya and himself, and maya reads the list.

Three real installations. Run: python co_owner_members.py [--shots FOLDER]
"""
import json

from layout_matrix import AUDIT
from live_harness import LiveRoom
from system_rooms import api, begin, card, chat, click, give, ok, panel, says, shot, workspace

ERRORS = "window.addEventListener('error', e => (window.__errors ||= []).push(e.message)); window.addEventListener('unhandledrejection', e => (window.__errors ||= []).push(String(e.reason)))"
MEMBERS, ASK, BAR = "document.querySelector('#members-dialog')", "[...document.querySelectorAll('dialog[open]')].at(-1)", "document.querySelector('#agent-requests')"
WINDOW = "document.querySelector('dialog.review-share[open]')"


def row(name):
    return f"[...{MEMBERS}.querySelectorAll('.member-row')].find(r => r.querySelector('.member-name')?.textContent === {json.dumps(name)})"


def buttons(page, name):
    return page.js(f"[...({row(name)})?.querySelectorAll('button') || []].filter(b => b.checkVisibility()).map(b => b.textContent)")


def close(page):
    page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")


def members(page):
    close(page)
    page.js("document.querySelector('#members-btn').click()")
    page.wait(f"{MEMBERS}.checkVisibility()", "members")


def message(text):
    return f"[...document.querySelectorAll('#messages .message')].find(m => m.innerText.includes({json.dumps(text)}))"


def write(page, text):
    page.js(f"(i => {{ i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input')); sendMessage()")


with LiveRoom() as maya, LiveRoom() as ben, LiveRoom() as cleo:
    agents = begin(maya, {"ben": ben, "cleo": cleo})
    shop = workspace(maya, "shop")
    for page in agents:
        page.js(ERRORS)
    write(cleo, "a word of cleo")
    for page in (maya, ben):
        says(page, "a word of cleo", "the message is there", "document.querySelector('#messages')")

    ok("a plain member deletes no message of others", not ben.js(f"[...({message('a word of cleo')}).querySelectorAll('.delete-btn')].some(b => getComputedStyle(b).display !== 'none')"))
    members(ben)
    ok("and removes nobody", buttons(ben, "cleo") == [], buttons(ben, "cleo"))
    ok("and invites nobody", not ben.js(f"{MEMBERS}.innerText.includes('Invite people')"))
    close(ben)

    panel(ben)
    says(ben, "maya/shop", "ben sees the copy")
    click(ben, "Ask for access", card("shop"))
    says(maya, "ben wants to use", "maya sees the request", "document.querySelector('#workspace-asks')")
    give(maya)
    chat(ben)
    ben.wait("document.body.classList.contains('co-owner')", "ben's page knows it", 600)
    says(ben, "you can do what maya can", "the line above the message box", "document.querySelector('#shared-note')")

    members(ben)
    ben.wait(f"!!({row('maya/claude')})", "maya's agent", 400)
    ok("ben may remove cleo", "Remove" in buttons(ben, "cleo"), buttons(ben, "cleo"))
    ok("one row for maya's agent", ben.js(f"[...{MEMBERS}.querySelectorAll('.member-name')].filter(e => e.textContent === 'maya/claude').length") == 1)
    ok("nothing about maya", "Remove" not in buttons(ben, "maya"), buttons(ben, "maya"))
    ok("nothing about himself", buttons(ben, "ben") == [], buttons(ben, "ben"))
    ben.js(AUDIT)
    for size in ((1280, 800), (800, 600), (480, 800)):
        ben.resize(*size)
        for theme in ("default", "light"):
            ben.js(f"document.documentElement.dataset.theme = {json.dumps(theme)}; new Promise(r => setTimeout(r, 300))")
            found = ben.js("window.__audit('#members-dialog')")
            ok(f"readable {size} {theme}", not found, found)
            shot(ben, f"co-members-{size[0]}-{theme}")
    ben.resize(1280, 800)

    click(ben, "Remove", row("maya/claude"))
    click(ben, "Remove", ASK)
    ben.wait(f"({row('maya/claude')})?.innerText.includes('Not in this channel')", "the agent is out", 400)
    click(ben, "Add", row("maya/claude"))
    ben.wait(f"({row('maya/claude')})?.innerText.includes('Remove')", "and in again", 400)
    print("ok: agent out and in", flush=True)

    click(ben, "Invite people", MEMBERS)
    ben.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    click(ben, "Copy invite code", "document.querySelector('#invite-dialog')")
    ben.wait("!!window.__copied", "the code is made on maya's computer", 400)
    says(ben, "Open invites", "the open invite is listed", "document.querySelector('#invite-dialog')")
    shot(ben, "co-invite")
    click(ben, "Cancel", "document.querySelector('#invite-dialog .member-row')")
    ben.wait("!document.querySelector('#invite-dialog').innerText.includes('Open invites')", "cancelled", 400)
    close(ben)

    members(cleo)
    cleo.wait(f"!!({row('maya/claude')})", "cleo sees the agent", 400)
    click(cleo, "Ask to use", row("maya/claude"))
    says(ben, "cleo wants to use maya/claude", "ben sees cleo's request", BAR)
    click(ben, "Accept", BAR)
    cleo.wait(f"({row('maya/claude')})?.innerText.includes('Allowed to use')", "cleo may use it", 600)
    members(ben)
    click(ben, "Stop", MEMBERS)
    cleo.wait(f"!({row('maya/claude')})?.innerText.includes('Allowed to use')", "and no more", 600)
    close(cleo)
    close(ben)

    panel(cleo)
    says(cleo, "maya/shop", "cleo sees the copy")
    click(cleo, "Ask for access", card("shop"))
    says(ben, "cleo wants to use the workspace shop of maya", "ben sees the request for the workspace", "document.querySelector('#workspace-asks')")
    click(ben, "Choose access…", "document.querySelector('#workspace-asks')")
    ben.wait(f"{WINDOW}?.innerText.includes('only maya can give it')", "Full system access is not his to give", 400)
    ok("no such choice", ben.js(f"{WINDOW}.querySelectorAll('input[name=workspace-access]').length") == 4)
    shot(ben, "co-allow")
    ben.js(f"{WINDOW}.querySelectorAll('input[name=workspace-access]')[1].click()")  # Suggest edits
    click(ben, "Allow", WINDOW)
    cleo.wait("document.querySelector('#workspace-list').innerText.includes('Permission given')", "cleo has the access", 600)
    chat(cleo)

    said = api(cleo, "/api/workspace-use/change", dict(channel=cleo.js("activeChannel"), workspace=api(maya, "/api/workspaces?channel=launch")["workspaces"][0]["id"],
                                                       owner="owner", files=[dict(path="new.txt", op="create", version="", text="from cleo\n")], note="a file of cleo"))
    ok("cleo suggests a file", said.get("status") == "pending", said)
    says(ben, "cleo suggests a change to the workspace shop of maya", "ben sees the suggestion", "document.querySelector('#workspace-asks')")
    click(ben, "Look at it", "document.querySelector('#workspace-asks')")
    ben.wait("document.querySelector('.review-dialog')?.innerText.includes('From cleo')", "and its text", 400)
    shot(ben, "co-suggestion")
    click(ben, "Accept or decline…", "document.querySelector('.review-dialog')")
    ben.wait(f"{WINDOW}?.innerText.includes('written to maya’s folder')", "where it goes", 400)
    ok("no lasting permission is offered", not ben.js(f"{WINDOW}.innerText.includes('ask me again')"))
    shot(ben, "co-suggestion-answer")
    click(ben, "Accept all", WINDOW)
    says(cleo, "accepted your change", "cleo hears of it", "document.querySelector('#workspace-asks')")
    ben.wait("!document.querySelector('#workspace-asks').innerText.includes('suggests a change')", "answered", 400)
    ok("the file is there", (shop / "new.txt").read_text() == "from cleo\n")

    ben.js(f"({message('a word of cleo')}).scrollIntoView()")
    ben.js(f"[...({message('a word of cleo')}).querySelectorAll('.delete-btn')].at(-1).click()")
    click(ben, "Delete", ASK)
    for page in agents:
        page.wait(f"!({message('a word of cleo')})", "the message is gone", 600)
    print("ok: deleted for everyone", flush=True)

    write(ben, "/continue")
    ben.wait("document.querySelector('#input').value === ''", "continue is taken")
    write(maya, "one of maya")
    says(ben, "one of maya", "a new message", "document.querySelector('#messages')")
    write(ben, "/clear")
    says(ben, "for every member?", "clear asks first", "document.querySelector('#clear-chat-confirm')")
    click(ben, "Clear chat", "document.querySelector('#clear-chat-confirm')")
    try:
        for page in agents:
            page.wait(f"!({message('one of maya')})", "cleared", 300)
    except AssertionError:
        print("ben reads:", ben.js("[...document.querySelectorAll('.toast, #clear-chat-confirm')].map(e => e.innerText)"), ben.js("Shared.own(activeChannel, 'clear').then(JSON.stringify, e => e.status + e.message)"), flush=True)
        raise
    print("ok: cleared for everyone", flush=True)

    members(ben)
    click(ben, "Remove", row("cleo"))
    click(ben, "Remove", ASK)
    cleo.wait("Shared.status(activeChannel) === 'removed'", "cleo is out", 600)
    ben.wait(f"!({row('cleo')})", "and not in the list", 400)
    ok("the members page is still open", ben.js(f"{MEMBERS}.checkVisibility()"))

    panel(maya)
    click(maya, "Show list", "document.querySelector('#workspace-list')")
    maya.wait(f"!!{WINDOW}", "the list")
    text = maya.js(f"{WINDOW}.innerText")
    for words in ("removed cleo", "deleted a message of cleo", "made an invite", "added the agent claude", "deleted all messages", "allowed cleo to use a workspace", "accepted the change of cleo in the workspace shop", "Full system access given"):
        ok(f"maya reads: {words}", words in text, text)
    shot(maya, "co-list")
    close(maya)

    click(maya, "End access", "document.querySelector('#workspace-list')")
    ben.wait("!document.body.classList.contains('co-owner')", "over", 600)
    ben.wait(f"![...{MEMBERS}.querySelectorAll('button')].some(b => b.textContent === 'Invite people' && b.checkVisibility())", "nothing of it is offered any more", 400)
    ok("the host answers no more", ben.js("Shared.own(activeChannel, 'look').then(() => 200, e => e.status)") == 403)
    for page in agents:
        ok("no error on the page", not page.js("window.__errors?.length"), page.js("window.__errors"))
print("co_owner_members: all passed")
