"""What can be done with a message: pin, delete, answer a question, open a path, copy; commands; an agent's name, role and colour.

Run: ../../.tools/desktop-qt/bin/python message_tools.py
"""
import asyncio
import json
import os
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from live_harness import LiveRoom
from page_tools import (Answer, OtherWindow, api, check, click, drag, finish, fits, hover, key, mouse, one, place, ready, says,
                        settled, soon, stored, write)

NASTY = "<img src=x onerror=window.__ran=1>"
NOTE = "document.querySelector('.toast')"


def ask(room, token, message, choices, channel="general"):
    """A question card, as an agent sends it."""
    async def send():
        async with streamablehttp_client(room.mcp_url, headers={"Authorization": "Bearer " + token}) as (read, put, _):
            async with ClientSession(read, put) as session:
                await session.initialize()
                return (await session.call_tool("chat_send", dict(sender="codex", message=message, channel=channel, choices=choices))).content[0].text
    return asyncio.run(send())


def say(page, text, channel="general"):
    """A message of the person, and its number."""
    page.js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: username, channel: '{channel}'}}))")
    page.wait(f"[...document.querySelectorAll('.message')].some(m => m.dataset.rawText === {json.dumps(text)})", text)
    return int(page.js(f"[...document.querySelectorAll('.message')].findLast(m => m.dataset.rawText === {json.dumps(text)}).dataset.id"))


def tool(page, number, button):
    """A button that shows when the mouse is over the message."""
    hover(page, f"#message-{number} .chat-bubble")
    time.sleep(.25)
    click(page, f"#message-{number} {button}")


def todos(room):
    return api(room, "/api/messages") and room.js("JSON.parse(JSON.stringify(todos))")


def roles(page):
    """The role on the message with code: it opens up when the mouse comes near."""
    hover(page, ".message:has(pre) .msg-sender")
    time.sleep(.3)
    click(page, ".message:has(pre) .bubble-role")


# A path in a message is opened by the computer's file manager: here a script that only writes down what it was asked.
bin_dir = Path(__import__("tempfile").mkdtemp())
(bin_dir / "xdg-open").write_text(f"#!/bin/sh\necho \"$1\" >> {bin_dir}/opened\n")
(bin_dir / "xdg-open").chmod(0o755)
os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"

with LiveRoom() as room:
    codex, token = room.register("codex")
    ready(room)
    errors = "window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason)))"
    room.js(errors)
    other = OtherWindow(room)
    other.send("channel_create", name="side")
    room.wait("channelList.includes('side')", "second channel")

    # --- pins ---
    click(room, "#pins-toggle")
    check("no pins says so", room.js("document.querySelector('#pins-list strong').innerText") == "No pinned messages")
    click(room, "#pins-panel .page-back")
    first = say(room, "first " + NASTY)
    far = say(room, "in the side channel", "side")
    more = [say(room, f"line {n}") for n in range(30)]
    tool(room, more[-1], ".todo-hint")
    soon(room, f"document.querySelector('#message-{more[-1]}').classList.contains('msg-todo-todo')", "pinned")
    room.js(f"scrollToMessage({first}, true)")
    time.sleep(.3)
    tool(room, first, ".todo-hint")
    other.send("todo_add", id=far)
    soon(room, "Object.keys(todos).length === 3", "three pins, one from another window")
    click(room, "#pins-toggle")
    pins = "[...document.querySelectorAll('.todo-item')].map(i => i.querySelector('.msg-text').textContent)"
    check("in the order they were written, as text", room.js(pins) == ["first " + NASTY, "in the side channel", "line 29"], room.js(pins))
    click(room, ".todo-item:nth-child(1) .todo-check")
    soon(room, f"document.querySelector('.todo-item:nth-child(1)').classList.contains('todo-done') && todos[{first}] === 'done'", "ticked off")
    check("the message offers to unpin now", room.js(f"document.querySelector('#message-{first} .todo-hint').textContent") == "Unpin")
    click(room, ".todo-item:nth-child(1) .todo-check")
    soon(room, f"todos[{first}] === 'todo'", "and open again")
    click(room, ".todo-item:nth-child(3) .msg-text")
    soon(room, f"(() => {{ const r = document.querySelector('#message-{more[-1]}').getBoundingClientRect(); return r.top > 0 && r.bottom < innerHeight && document.querySelector('#message-{more[-1]}').classList.contains('highlight'); }})()", "a pin leads to its message")
    check("and the list closes", room.js("document.querySelector('#pins-panel').classList.contains('hidden')"))
    click(room, "#pins-toggle")
    click(room, ".todo-item:nth-child(2) .msg-text")
    soon(room, f"activeChannel === 'side' && document.querySelector('#message-{far}').classList.contains('highlight')", "also in another channel")
    click(room, "#pins-toggle")
    click(room, ".todo-item:nth-child(2) .dismiss-btn")
    soon(room, "document.querySelectorAll('.todo-item').length === 2", "unpinned")
    room.js("switchChannel('general')")
    room.js(f"scrollToMessage({first}, true)")
    tool(room, first, ".todo-hint")
    soon(room, f"todos[{first}] === 'done'", "the button on the message ticks it off")
    tool(room, first, ".todo-hint")
    soon(room, f"!todos[{first}]", "and then unpins it")
    check("the server has the one left", stored(room, "todos.json") == {str(more[-1]): "todo"} if (room.tmp / "data/todos.json").exists() else True)

    # --- deleting several ---
    room.js("scrollToBottom(true); autoScroll = true")
    time.sleep(.3)
    tool(room, more[-1], ".delete-btn")
    bar = "document.querySelector('#delete-bar')"
    check("one is chosen", room.js(f"{bar}.innerText.replace(/\\s+/g, ' ').trim()") == "Cancel 1 selected Delete (1)", room.js(f"{bar}.innerText"))
    click(room, f"#message-{more[-2]} .delete-radio")
    click(room, f"#message-{more[-1]} .delete-radio")
    check("another, and not the first", room.js("[...deleteSelected]") == [more[-2]])
    click(room, f"#message-{more[-2]} .delete-radio")
    check("none chosen, nothing to delete", room.js(f"[{bar}.querySelector('.delete-bar-count').textContent, {bar}.querySelector('.delete-bar-confirm').disabled]") == ["Select messages", True])
    key(room, "Escape")
    soon(room, f"!{bar}.offsetHeight && !document.querySelector('.delete-radio')", "Escape leaves it")
    tool(room, more[-5], ".delete-btn")
    time.sleep(.3)
    room.resize(1280, 1000)  # both ends on the screen: else finding the second scrolls the first away
    time.sleep(.3)
    drag(room, place(room, f"#message-{more[-4]} .delete-radio"), place(room, f"#message-{more[-1]} .delete-radio"), 30)
    check("dragging over them chooses them", room.js("[...deleteSelected].sort((a, b) => a - b)") == more[-5:], room.js("[...deleteSelected]"))
    other.send("delete", ids=[more[-3]])
    soon(room, f"!document.querySelector('#message-{more[-3]}')", "one of them is deleted in another window")
    check("and counts no more", room.js(f"{bar}.querySelector('.delete-bar-confirm').textContent") == "Delete (4)", room.js(f"{bar}.innerText"))
    room.resize(375, 740)
    fits(room, "#delete-bar, #delete-bar button", "the bar fits a phone")
    room.resize(1280, 800)
    click(room, ".delete-bar-cancel")
    soon(room, f"!{bar}.offsetHeight", "Cancel deletes nothing")
    check("the closed bar is out of reach of the Tab key", room.js("(() => { const b = document.querySelector('.delete-bar-cancel'); b.focus(); return document.activeElement !== b; })()"))
    check("nothing is deleted", room.js(f"!!document.querySelector('#message-{more[-1]}')"))
    time.sleep(.3)
    tool(room, more[-1], ".delete-btn")
    click(room, f"#message-{more[-2]} .delete-radio")
    click(room, ".delete-bar-confirm", count=2)
    soon(room, f"!document.querySelector('#message-{more[-1]}') && !document.querySelector('#message-{more[-2]}') && !!document.querySelector('#message-{more[-4]}')", "the chosen ones go")
    left = [m["id"] for m in api(room, "/api/messages?limit=500")]
    check("from the server too", not {more[-1], more[-2], more[-3]} & set(left) and more[-4] in left)
    tool(room, more[-4], ".delete-btn")
    timeline = room.js("(() => { const r = document.querySelector('#timeline').getBoundingClientRect(); return [r.top, r.bottom]; })()")
    at = room.js("document.querySelector('#timeline').scrollTop")
    x, y = place(room, f"#message-{more[-4]} .delete-radio")
    mouse(room, "mousePressed", x, y)
    mouse(room, "mouseMoved", x, timeline[0] + 20)
    soon(room, f"document.querySelector('#timeline').scrollTop < {at} - 50", "dragging to the top edge scrolls")
    mouse(room, "mouseMoved", x, sum(timeline) / 2)
    mouse(room, "mouseMoved", x, timeline[1] - 20)
    soon(room, f"document.querySelector('#timeline').scrollTop > {at} - 30", "and to the bottom edge back")
    mouse(room, "mouseReleased", x, timeline[1] - 20)
    key(room, "Escape")

    # --- question cards ---
    CARD = ".decision-choices[data-decision]"
    ask(room, token, "Which colour?", ["Red " + NASTY, "Blue"])
    soon(room, f"!!document.querySelector('{CARD}')", "a question arrives")
    check("answers are text, sending waits for a choice", room.js("[document.querySelectorAll('.decision-choice').length, document.querySelector('.decision-send').disabled]") == [3, True])
    room.js("document.activeElement.blur()")
    key(room, "2")
    check("a number key chooses", room.js("document.querySelector('.decision-choice[aria-pressed=true]').innerText.includes('Blue')"))
    click(room, ".decision-other-btn")
    write(room, "Gre")
    key(room, "Escape")
    check("Escape closes the own answer and chooses nothing", room.js("[document.querySelector('.decision-other').hidden, document.querySelector('.decision-send').disabled, document.activeElement.className]") == [True, True, "decision-choice decision-other-btn"])
    click(room, ".decision-other-btn")
    write(room, "x" * 2001, over=True)
    check("too long is said", room.js("[document.querySelector('.decision-actions [role=status]').textContent, document.querySelector('.decision-send').disabled]") == ["Use at most 2,000 characters.", True])
    write(room, "Green " + NASTY, over=True)
    room.open_page()
    settled(room)
    room.js(errors)
    soon(room, "document.querySelector('.decision-other textarea')?.value.startsWith('Green') && document.querySelector('.decision-actions [role=status]').textContent.startsWith('Draft restored')", "an answer being written survives a reload")
    status = "document.querySelector('.decision-actions [role=status]').textContent"
    for code, body, says_what in ((503, {"error": "x"}, "Server could not save your reply"), (403, {"error": "x"}, "Session expired"), (404, {"error": "x"}, "no longer available"),
                                  (400, {"error": "choice is required"}, "needs a restart"), (None, None, "Reply not confirmed")):
        with Answer(room, "*/resolve_decision", code, body) as server:
            click(room, ".decision-send")
            server.serve()
            soon(room, f"{status}.includes({json.dumps(says_what)}) && !document.querySelector('.decision-send').disabled", f"a failing answer ({code}) is explained and can be sent again")
    click(room, ".decision-other textarea")
    key(room, "Enter")
    soon(room, f"document.querySelector('.decision-resolved')?.textContent === {json.dumps('You answered: Green ' + NASTY)}", "Enter sends the own answer")
    replies = [m["text"] for m in api(room, "/api/messages")]
    check("the chat has it once", sum("Green" in t for t in replies) == 1, replies[-3:])
    ask(room, token, "Go on?", ["Yes", "No"])
    soon(room, f"!!document.querySelector('{CARD}')", "another question")
    click(room, ".decision-choice", "1Yes")
    click(room, ".decision-send", count=2)
    soon(room, "[...document.querySelectorAll('.decision-resolved')].some(d => d.textContent === 'You chose: Yes')", "a choice is sent")
    number = room.js("+[...document.querySelectorAll('.decision-resolved')].at(-1).closest('.message').dataset.id")
    check("once, and stored", next(m for m in api(room, "/api/messages") if m["id"] == number)["metadata"]["chosen"] == "Yes")
    ask(room, token, "From elsewhere?", ["One", "Two"])
    soon(room, f"!!document.querySelector('{CARD}')", "a third question")
    number = room.js(f"+document.querySelector('{CARD}').closest('.message').dataset.id")
    api(room, f"/api/messages/{number}/resolve_decision", {"choice": "Two"})
    soon(room, f"document.querySelector('#message-{number} .decision-resolved')?.textContent === 'You chose: Two'", "answered in another window, answered here")

    # --- commands ---
    def menu():
        return room.js("document.querySelector('#slash-menu').checkVisibility() ? [...document.querySelectorAll('.slash-cmd')].map(c => c.textContent) : []")
    click(room, "#input")
    write(room, "/po")
    check("commands that fit are offered", menu() == ["/poetry haiku", "/poetry limerick", "/poetry sonnet"], menu())
    hover(room, ".slash-item:nth-child(3)")
    check("the mouse marks one", room.js("document.querySelector('.slash-item.active .slash-cmd').textContent") == "/poetry sonnet")
    click(room, ".slash-item:nth-child(2)")
    check("a click writes it and sends nothing", room.js("[document.querySelector('#input').value, document.activeElement.id]") == ["/poetry limerick", "input"] and menu() == [])
    mouse(room, "mouseMoved", 5, 5)  # a resting mouse would mark the row under it
    write(room, "/c", over=True)
    key(room, "ArrowUp")
    key(room, "Tab")
    check("Up goes round to the last, Tab writes it", room.js("document.querySelector('#input').value") == "/clear", room.js("document.querySelector('#input').value"))
    mouse(room, "mouseMoved", 5, 5)  # a resting mouse would mark the row under it
    write(room, "/c", over=True)
    key(room, "Escape")
    check("Escape closes the list and keeps the text", menu() == [] and room.js("document.querySelector('#input').value") == "/c")
    write(room, "/summ", over=True)
    key(room, "Enter")
    check("one that needs an agent asks for it", room.js("[document.querySelector('#input').value, document.querySelector('#input').placeholder]") == ["/summary @", "Tag an agent: /summary @claude"], room.js("document.querySelector('#input').value"))
    check("and offers the agents", room.js("document.querySelector('#mention-menu').checkVisibility()"))
    click(room, ".mention-item")
    check("a click takes one", room.js("document.querySelector('#input').value") == "/summary @codex ", room.js("document.querySelector('#input').value"))
    write(room, "@", over=True)
    room.js("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")  # let the menu appear under the resting mouse
    key(room, "ArrowUp")
    key(room, "Enter")
    check("Up goes round among the names", room.js("document.querySelector('#input').value") == "@all agents ", room.js("document.querySelector('#input').value"))
    write(room, "hi @co", over=True)
    key(room, "Escape")
    check("Escape closes the names", not room.js("document.querySelector('#mention-menu').checkVisibility()") and room.js("document.querySelector('#input').value") == "hi @co")
    write(room, "", over=True)

    # --- clear the chat ---
    room.js("switchChannel('side')")
    click(room, "#clear-chat-btn")
    check("it asks first, for this channel", room.js("document.querySelector('#clear-chat-confirm').innerText").startswith("Clear all messages in #"))
    click(room, "#clear-chat-confirm .ch-confirm-no")
    check("no leaves it", not room.js("document.querySelector('#clear-chat-confirm')") and room.js(f"!!document.querySelector('#message-{far}')"))
    click(room, "#clear-chat-btn")
    click(room, "#timeline")
    check("a click elsewhere too", not room.js("document.querySelector('#clear-chat-confirm')"))
    click(room, "#clear-chat-btn")
    check("the cursor is on Cancel", room.js("document.activeElement.className") == "ch-confirm-no")
    key(room, "Escape")
    check("Escape too, and the cursor goes back", room.js("!document.querySelector('#clear-chat-confirm') && document.activeElement.id === 'clear-chat-btn'"))
    click(room, "#clear-chat-btn")
    room.js("switchChannel('general')")
    check("another channel closes the question", not room.js("document.querySelector('#clear-chat-confirm')"))
    room.js("switchChannel('side')")
    click(room, "#clear-chat-btn")
    click(room, "#clear-chat-confirm .ch-confirm-yes")
    soon(room, f"!document.querySelector('#message-{far}')", "yes clears this channel")
    check("and no other", room.js(f"!!document.querySelector('#message-{first}')") and any(m["id"] == first for m in api(room, "/api/messages?limit=500")))
    room.js("switchChannel('general')")

    # --- paths and copying ---
    folder = room.tmp / "papers"
    folder.mkdir()
    room.post("/api/send", {"text": f"See {folder}. A short message has no room for its role button beside the job button, so this one is longer.\n```\nprint('hi')\n```"}, token)
    soon(room, "!!document.querySelector('a.file-link')", "a path is a link")
    click(room, "a.file-link")
    for _ in range(50):
        if (bin_dir / "opened").exists():
            break
        time.sleep(.1)
    check("a click opens the folder", (bin_dir / "opened").exists() and (bin_dir / "opened").read_text().strip() == str(folder), folder)
    room.js(f"document.querySelector('a.file-link').dataset.path = '{folder}-is-gone'")
    click(room, "a.file-link")
    soon(room, "!!document.querySelector('.toast--error')", "a path that is gone is said")
    room.call("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"], origin=room.base)
    hover(room, ".message:has(pre) pre")
    click(room, ".message:has(pre) .code-copy-btn")
    soon(room, "document.querySelector('.code-copy-btn').textContent === 'copied!'", "code is copied")
    check("just the code", room.js("navigator.clipboard.readText()").strip() == "print('hi')", room.js("navigator.clipboard.readText()"))
    time.sleep(1.6)
    room.js("window.__clip = navigator.clipboard.writeText; navigator.clipboard.writeText = () => Promise.reject(new Error('blocked'))")
    click(room, ".message:has(pre) .code-copy-btn")
    soon(room, "document.querySelector('.code-copy-btn').textContent === 'copied!'", "a browser that blocks the clipboard still copies")
    time.sleep(1.6)
    room.js("window.__exec = document.execCommand; document.execCommand = () => false")
    click(room, ".message:has(pre) .code-copy-btn")
    soon(room, "document.querySelector('.code-copy-btn').textContent === 'failed'", "and one that allows nothing says so")
    room.js("document.execCommand = __exec; navigator.clipboard.writeText = __clip")

    # --- an agent's role on its messages ---
    room.js("scrollToBottom(true)")
    LAST = "document.querySelector('.message:has(pre) .bubble-role')"
    roles(room)
    soon(room, f"!!{one('.bubble-role-picker')}", "roles to choose from")
    time.sleep(.2)
    fits(room, ".bubble-role-picker", "the roles are on the screen")
    click(room, ".bubble-role-picker .role-preset-chip", "🔨 Builder")
    soon(room, f"{LAST}.textContent === 'Builder'", "a role is set")
    soon(room, "fetch('/api/roles', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json()).then(r => r.codex === 'Builder')", "on the server")
    roles(room)
    click(room, "#input")
    soon(room, "!document.querySelector('.bubble-role-picker')", "a click elsewhere closes the list")
    for role in ('the "boss"', "<b>bold</b>"):
        roles(room)
        click(room, ".bubble-role-input")
        write(room, role)
        key(room, "Enter")
        soon(room, f"{LAST}.textContent === {json.dumps(role)}", f"an own role: {role}")
        end = time.time() + 5  # the page shows it before the server has saved it
        while not (api(room, "/api/roles")["codex"] == role and role in stored(room)["custom_roles"]) and time.time() < end:
            time.sleep(.05)
        check("the server has it, and keeps it for later", api(room, "/api/roles")["codex"] == role and role in stored(room)["custom_roles"], (api(room, "/api/roles"), stored(room)["custom_roles"]))
        room.post("/api/send", {"text": "with the role " + role}, token)
        soon(room, f"[...document.querySelectorAll('.message')].at(-1).querySelector('.bubble-role')?.textContent === {json.dumps(role)}", "a new message shows it as it was typed")
    roles(room)
    click(room, ".bubble-role-input")
    key(room, "Escape")
    check("Escape closes the list", not room.js("document.querySelector('.bubble-role-picker')"))
    with Answer(room, "*/api/roles/codex", 500, {"error": "no"}) as server:
        roles(room)
        click(room, ".bubble-role-picker .role-preset-chip", "📋 Planner")
        server.serve()
        soon(room, f"!!document.querySelector('.toast--error') && {LAST}.textContent === '<b>bold</b>'", "a role that could not be saved is taken back, and said")

    # --- the same in the agent's own box ---
    PILL = "#status-codex"
    POP = ".pill-popover"
    click(room, PILL)
    check("the roles made here are offered", room.js("[...document.querySelectorAll('.pill-custom-label')].map(l => l.textContent)") == ['the "boss"', "<b>bold</b>"])
    click(room, POP + " .pill-custom-label", 'the "boss"')
    soon(room, "fetch('/api/roles', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json()).then(r => r.codex === 'the \"boss\"')", "a role with quotation marks is set whole")
    click(room, PILL)
    hover(room, POP + " .pill-custom-chip")
    click(room, POP + " .pill-custom-chip .pill-custom-trash")
    click(room, POP + " .pill-custom-chip.confirm-delete .pill-confirm-no")
    check("no keeps the role", len(stored(room)["custom_roles"]) == 2)
    click(room, POP + " .pill-custom-chip .pill-custom-trash")
    click(room, POP + " .pill-custom-chip.confirm-delete .pill-confirm-yes")
    soon(room, f"{LAST}.textContent === 'Choose a role'", "a deleted role is taken from the agent")
    time.sleep(.3)
    check("and from the server", stored(room)["custom_roles"] == ["<b>bold</b>"] and "codex" not in api(room, "/api/roles"), (stored(room)["custom_roles"], api(room, "/api/roles")))
    click(room, POP + " .pill-popover-custom-input")
    write(room, "Poet")
    key(room, "Enter")
    soon(room, f"{LAST}.textContent === 'Poet' && !document.querySelector('{POP}')", "a role typed here")
    click(room, PILL)
    click(room, POP + " .pill-role-chip", "None")
    soon(room, f"{LAST}.textContent === 'Choose a role'", "None takes it away")

    # --- colour ---
    click(room, PILL)
    click(room, POP + " .color-swatch[title='#84cc16']")
    check("a colour is used at once", room.js("document.querySelector('#status-codex').style.getPropertyValue('--agent-color')") == "#84cc16")
    soon(room, "document.querySelector('.message:has(pre) .chat-bubble').style.getPropertyValue('--bubble-color') === '#84cc16'", "on its messages too")
    room.js(f"(() => {{ const i = document.querySelector('{POP} .pill-popover-color-input'); i.value = '#123456'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    check("an own colour", room.js("JSON.parse(localStorage.getItem('wingsdesk-color-overrides')).codex") == "#123456")
    click(room, POP + " .pill-popover-color-reset")
    check("Reset takes the normal one", room.js("localStorage.getItem('wingsdesk-color-overrides')") == "{}")
    key(room, "Escape")

    # --- name ---
    click(room, PILL)
    check("the name is there to be changed", room.js("document.activeElement.className") == "pill-popover-input")
    write(room, "", over=True)
    key(room, "Enter")
    check("an empty name is not taken", room.js(f"!!document.querySelector('{POP}')"))
    write(room, 'Code "X" <b>', over=True)
    click(room, POP + " .pill-popover-confirm")
    soon(room, "!!document.querySelector('#status-code-x-b')", "renamed")
    check("shown as typed", room.js("document.querySelector('#status-code-x-b .status-label').textContent") == 'Code "X" <b>')
    soon(room, "document.querySelector('.message:has(pre) .msg-sender').textContent === 'code-x-b'", "its old messages carry the new name")
    click(room, "#status-code-x-b")
    check("and it is whole in the box the next time", room.js("document.querySelector('.pill-popover-input').value") == 'Code "X" <b>', room.js("document.querySelector('.pill-popover-input').value"))
    key(room, "Escape")
    check("Escape gives the focus back", room.js("document.activeElement.id") == "status-code-x-b")
    click(room, "#status-code-x-b")
    click(room, POP + " .pill-popover-label")
    click(room, "#timeline")
    check("a click outside closes it", not room.js(f"document.querySelector('{POP}')"))
    evil = '" autofocus onfocus="window.__ran=1'
    room.post("/api/register", {"base": "claude", "label": evil})
    soon(room, "!!document.querySelector('#status-claude')", "an agent arrives with a name that is code")
    click(room, "#status-claude")
    time.sleep(.3)
    check("its name is text", room.js("document.querySelector('.pill-popover-input').value") == evil[:24] or room.js("document.querySelector('.pill-popover-input').value") == evil, room.js("document.querySelector('.pill-popover-input').value"))
    key(room, "Escape")

    # --- hats ---
    async def hat(svg):
        async with streamablehttp_client(room.mcp_url, headers={"Authorization": "Bearer " + token}) as (read, put, _):
            async with ClientSession(read, put) as session:
                await session.initialize()
                return (await session.call_tool("chat_set_hat", dict(sender="code-x-b", svg=svg))).content[0].text
    print("   ", asyncio.run(hat('<svg viewBox="0 0 32 16"><rect width="32" height="16" fill="red"/></svg>')))
    HAT = ".message:has(pre) .hat-overlay"
    soon(room, f"!!document.querySelector('{HAT} img')?.naturalWidth", "a hat is worn")
    start = place(room, HAT)
    drag(room, start, (start[0] + 200, start[1]))
    soon(room, f"document.querySelector('{HAT}').style.visibility === '' && !document.querySelector('.hat-drag-ghost, .hat-trash')", "dropped beside the bin it goes back")
    start = hover(room, HAT)
    mouse(room, "mousePressed", *start)
    mouse(room, "mouseMoved", start[0] + 100, start[1])
    key(room, "Escape")
    soon(room, f"document.querySelector('{HAT}').style.visibility === '' && !document.querySelector('.hat-drag-ghost, .hat-trash')", "Escape lets go of it")
    mouse(room, "mouseReleased", start[0] + 100, start[1])
    hover(room, HAT)
    start = place(room, HAT)  # recheck the target after hover and layout changes
    mouse(room, "mousePressed", *start)
    soon(room, "!!document.querySelector('.hat-trash')", "the hat drag started")
    mouse(room, "mouseMoved", start[0] - 10, start[1])
    time.sleep(.3)
    bin_at = room.js("(() => { const r = document.querySelector('.hat-trash').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    mouse(room, "mouseMoved", *bin_at)
    check("the bin lights up", room.js("document.querySelector('.hat-trash').classList.contains('hover')"))
    mouse(room, "mouseReleased", *bin_at)
    soon(room, f"!document.querySelector('{HAT}') && !document.querySelector('.hat-trash')", "in the bin it is gone")
    check("and from the server", stored(room, "hats.json") == {}, stored(room, "hats.json"))
    for what, svg in (("an event", '<svg viewBox="0 0 32 16"><image href="x" onerror="window.__ran=2"/></svg>'),
                      ("a frame", '<svg viewBox="0 0 32 16"><foreignObject width="32" height="16"><iframe srcdoc="&lt;script&gt;parent.__ran=3&lt;/script&gt;"></iframe></foreignObject></svg>'),
                      ("a script in a script", '<svg viewBox="0 0 32 16"><scr<script></script>ipt>window.__ran=4</script><rect/></svg>'),
                      ("a split event", '<svg viewBox="0 0 32 16"><image href="x" oonx=nerror="window.__ran=5"/></svg>')):
        print("   ", asyncio.run(hat(svg)))
        time.sleep(.6)
        check(f"{what} in a hat does not run", room.js("window.__ran ?? null") is None, room.js("window.__ran ?? null"))
        room.js("delete window.__ran")
    check("no page errors, nothing ran from a message, a role or a name", room.js("[__errors, window.__ran ?? null]") == [[], None], room.js("[__errors, window.__ran ?? null]"))
    other.close()
finish("message_tools")
