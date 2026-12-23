"""Channels as a person handles them: create, rename and delete in the left panel and in the top bar.

Run: ../../.tools/desktop-qt/bin/python channel_manage.py
"""
import time

from live_harness import LiveRoom
from page_tools import (OtherWindow, api, check, click, drag, finish, fits, hover, key, mouse, one, place, ready, says, settled,
                        soon, stored, write)

ROW, TAB = ".channel-sidebar-row", ".channel-tab"
BOX = ".channel-inline-create input"
ASK = "#ask-once"


def row(name):
    return f"{ROW}[data-channel={name}]"


def names(page, of=ROW):
    return page.js(f"[...document.querySelectorAll('{of}')].filter(e => e.checkVisibility({{visibilityProperty: true}})).map(e => e.querySelector('span').textContent)")


def channels(room):
    return stored(room)["channels"]


def new(page, name, finish_with="Enter"):
    click(page, "#channel-sidebar-add, #channel-add-btn")
    click(page, "#channel-add-menu button", page.js("document.querySelector('#channel-add-menu button').textContent.trim()"))
    write(page, name)
    if finish_with:
        key(page, finish_with)


def said(page, name, text="hello"):
    """Post into a channel as the person, and wait for it."""
    click(page, "#input")
    write(page, text)
    key(page, "Enter")
    soon(page, f"[...document.querySelectorAll('.message')].some(m => m.checkVisibility({{visibilityProperty: true}}) && m.dataset.channel === '{name}' && m.innerText.includes('{text}'))", f"'{text}' stands in #{name}")


def open_row(page, name):
    click(page, row(name), at=.2)
    soon(page, f"activeChannel === '{name}' && document.querySelector('{ROW}.active').dataset.channel === '{name}'", f"#{name} is open")


def rename_box(page, name):
    hover(page, row(name))
    click(page, f'{ROW}[data-channel="{name}"] button[title=Rename]')


def ask_delete(page, name):
    hover(page, row(name))
    click(page, f'{ROW}[data-channel="{name}"] button[title=Delete]')


with LiveRoom() as room:
    ready(room)
    other = OtherWindow(room)
    errors = "window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason)))"
    room.js(errors)

    # --- create ---
    new(room, "design")
    soon(room, "activeChannel === 'design'", "a new channel opens")
    check("the server has it", channels(room) == ["general", "design"], channels(room))
    said(room, "design")
    new(room, "design")
    says(room, "There is already a channel called #design.", "a taken name is refused in words")
    check("the box stays for another name", room.js(f"document.activeElement === document.querySelector('{BOX}')"))
    write(room, "", over=True)
    key(room, "Enter")
    says(room, "Use the letters a to z, numbers and hyphens. Start with a letter or number.", "an empty name is refused in words")
    write(room, "Ünï <b>Code</b> 12345678901234567890")
    check("letters a channel cannot have are left out", room.js(f"document.querySelector('{BOX}').value.length <= 100 && /^[a-z0-9-]+$/.test(document.querySelector('{BOX}').value)"), room.js(f"document.querySelector('{BOX}').value"))
    key(room, "Escape")
    check("Escape closes the box and the + is back", room.js(f"!document.querySelector('{BOX}') && {one('#channel-sidebar-add')} !== undefined"))
    check("nothing was made of it", channels(room) == ["general", "design"])
    new(room, "shared-plans")
    time.sleep(.5)
    check("a name the server does not take is refused in words, not silently",
          "shared-plans" in channels(room) or room.js("[...document.querySelectorAll('.toast')].some(t => t.textContent.includes('shared-'))"), channels(room))
    key(room, "Escape")
    new(room, "plans", None)
    click(room, ".channel-inline-create .confirm-btn")
    soon(room, "activeChannel === 'plans'", "the tick makes the channel too")
    new(room, "nope", None)
    click(room, ".channel-inline-create .cancel-btn")
    check("the cross makes none", room.js(f"!document.querySelector('{BOX}')") and "nope" not in channels(room))

    # --- the new-channel box is open and something else is asked ---
    new(room, "half", None)
    rename_box(room, "design")
    key(room, "Escape")
    check("the + is still there after renaming interrupted a new channel", room.js(f"!!{one('#channel-sidebar-add')}"))
    room.js("document.querySelector('#channel-sidebar-add').style.display = ''")  # so that one fault does not stop the rest

    new(room, "other", None)
    other.send("channel_create", name="elsewhere")
    soon(room, "channelList.includes('elsewhere')", "a channel made in another window appears")
    write(room, "-one")
    key(room, "Enter")
    soon(room, "activeChannel === 'other-one'", "typing a new name goes on when the list is drawn again")
    for name in ("elsewhere", "other-one"):
        other.send("channel_delete", name=name)
    soon(room, "channelList.length === 3", "both deleted again")

    # --- rename ---
    rename_box(room, "design")
    new(room, "x", None)
    key(room, "Escape")
    check("a row whose renaming was left for a new channel comes back", names(room) == ["# general", "# design", "# plans"], names(room))
    open_row(room, "design")
    rename_box(room, "design")
    check("the old name is there, selected", room.js("(() => { const i = document.activeElement; return [i.value, i.selectionStart, i.selectionEnd]; })()") == ["design", 0, 6])
    key(room, "Enter")
    check("the same name changes nothing", channels(room) == ["general", "design", "plans"] and room.js("activeChannel") == "design")
    rename_box(room, "design")
    write(room, "plans", over=True)
    key(room, "Enter")
    says(room, "There is already a channel called #plans.", "renaming to a taken name is refused in words")
    check("and the box stays", room.js(f"!!document.querySelector('{BOX}')"))
    write(room, "general", over=True)
    key(room, "Enter")
    check("general is taken as well", channels(room) == ["general", "design", "plans"])
    write(room, "-x", over=True)
    key(room, "Enter")
    check("a name may not start with a dash", channels(room) == ["general", "design", "plans"])
    key(room, "Escape")
    check("Escape puts the row back", names(room) == ["# general", "# design", "# plans"], names(room))
    rename_box(room, "design")
    write(room, "drawings", over=True)
    key(room, "Enter")
    soon(room, "channelList.includes('drawings') && document.querySelector('.channel-sidebar-row.active')?.dataset.channel === 'drawings'", "the open channel is renamed and stays open")
    check("the server renamed it in place", channels(room) == ["general", "drawings", "plans"], channels(room))
    soon(room, "[...document.querySelectorAll('.message')].some(m => m.checkVisibility({visibilityProperty: true}) && m.innerText.includes('hello'))", "its messages are still shown")
    check("stored messages moved along", any(m["channel"] == "drawings" and m["text"] == "hello" for m in api(room, "/api/messages")))
    said(room, "drawings", "after the rename")
    rename_box(room, "drawings")
    write(room, "shared-x", over=True)
    key(room, "Enter")
    time.sleep(.5)
    check("a refused rename leaves the person where they were", room.js("activeChannel") == "drawings", room.js("activeChannel"))
    room.open_page()
    settled(room)
    room.js(errors)

    # --- another window renames the channel that is open here ---
    open_row(room, "plans")
    said(room, "plans", "in plans")
    other.send("channel_rename", old_name="plans", new_name="ideas")
    soon(room, "channelList.includes('ideas')", "a rename elsewhere arrives")
    time.sleep(.3)
    check("somebody reading it stays in the renamed channel", room.js("activeChannel") == "ideas", room.js("activeChannel"))
    check("and sees its messages", room.js("[...document.querySelectorAll('.message')].some(m => m.checkVisibility({visibilityProperty: true}) && m.innerText.includes('in plans'))"))

    # --- something changes while a name is being typed ---
    rename_box(room, "drawings")
    write(room, "sket", over=True)
    other.send("channel_create", name="from-afar")
    soon(room, "channelList.includes('from-afar')", "a channel made elsewhere appears")
    write(room, "ches")
    check("typing goes on in the rename box", room.js(f"document.querySelector('{BOX}')?.value") == "sketches", room.js(f"[document.querySelector('{BOX}')?.value, document.activeElement.tagName]"))
    check("the row being renamed is not there twice", names(room).count("# drawings") == 0, names(room))
    check("the box is where the row was", room.js(f"document.querySelector('{BOX}').closest('.channel-inline-create').previousElementSibling?.dataset.channel") in ("general", "drawings"))
    room.js(f"document.querySelector('{BOX}').focus()")
    key(room, "Escape")
    check("all rows are back", sorted(names(room)) == ["# drawings", "# from-afar", "# general", "# ideas"], names(room))

    # --- renamed here while it is deleted elsewhere ---
    open_row(room, "from-afar")
    rename_box(room, "from-afar")
    write(room, "too-late", over=True)
    other.send("channel_delete", name="from-afar")
    soon(room, "!channelList.includes('from-afar')", "deleted elsewhere while open here")
    soon(room, "activeChannel === 'general' && document.querySelector('.channel-sidebar-row.active')?.dataset.channel === 'general'", "the person lands in general")
    room.js(f"document.querySelector('{BOX}')?.focus()")
    if room.js(f"!!document.querySelector('{BOX}')"):
        key(room, "Enter")
    time.sleep(.4)
    check("renaming a channel that is gone makes nothing", "too-late" not in channels(room) and room.js("activeChannel") == "general", (channels(room), room.js("activeChannel")))
    check("no box is left behind", room.js(f"!document.querySelector('{BOX}')"))

    # --- delete ---
    check("general has neither button", room.js(f"!document.querySelector('{ROW}[data-channel=general] button')"))
    open_row(room, "drawings")
    ask_delete(room, "drawings")
    asked = room.js(f"document.querySelector('{ASK}').innerText")
    check("it asks first and says what goes", "Delete #drawings?" in asked and "All its messages are deleted" in asked and "job" not in asked, asked)
    check("Enter would cancel", room.js("document.activeElement.textContent") == "Cancel")
    click(room, ASK + " button", "Cancel")
    check("Cancel keeps it", names(room)[1] == "# drawings" and "drawings" in channels(room), names(room))
    ask_delete(room, "drawings")
    key(room, "Escape")
    soon(room, f"!document.querySelector('{ASK}')", "Escape closes the question")
    check("and keeps the channel", "drawings" in channels(room))
    made = room.js("""(async () => { const send = (path, body) => fetch(path, {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: JSON.stringify(body)}).then(r => r.json());
        const job = await send('/api/jobs', {title: 'Draw a cart', channel: 'drawings', created_by: 'user'});
        const rule = await send('/api/rules', {action: 'propose', text: 'Use blue', channel: 'drawings'});
        return [job.id, rule.id]; })()""")
    soon(room, "localBoard.jobs.length === 1 && localRules.rules.length === 1", "a job and a rule in it")
    room.resize(360, 740)
    room.js("deleteChannel('drawings')")
    asked = room.js(f"document.querySelector('{ASK}').innerText")
    check("the question names them", "Its job moves to #general." in asked and "Its rule goes to the archive under Rules." in asked, asked)
    fits(room, f"{ASK}, {ASK} *", "the question fits a small phone")
    key(room, "Escape")
    room.resize(1280, 800)
    time.sleep(.3)
    ask_delete(room, "drawings")
    x, y = place(room, ASK + " button", "Delete channel")
    for n in (1, 2):  # a double click
        mouse(room, "mousePressed", x, y, count=n)
        mouse(room, "mouseReleased", x, y, count=n)
    soon(room, "!channelList.includes('drawings') && activeChannel === 'general'", "deleted, and general opens")
    check("only that one", channels(room) == ["general", "ideas"], channels(room))
    check("its messages are gone from the store", not any(m["channel"] == "drawings" for m in api(room, "/api/messages")))
    check("a double click asks for nothing else", not room.js(f"document.querySelector('{ASK}')"))
    check("the job and the rule went where it said", [(j["id"], j["channel"]) for j in api(room, "/api/jobs")] == [(made[0], "general")]
          and [(r["id"], r["status"], r["channels"]) for r in api(room, "/api/rules")] == [(made[1], "archived", [])])

    # --- unread count and names that look like HTML ---
    name, token = room.register("codex")
    room.post("/api/send", {"text": "<img src=x onerror=window.__ran=1> news", "channel": "ideas"}, token)
    soon(room, f"document.querySelector('{ROW}[data-channel=ideas] .channel-sidebar-row-unread')?.textContent === '1'", "an unread message counts")
    rename_box(room, "ideas")
    write(room, "thoughts", over=True)
    key(room, "Enter")
    soon(room, f"document.querySelector('{ROW}[data-channel=thoughts] .channel-sidebar-row-unread')?.textContent === '1'", "the count survives a rename")

    # --- the panel's width ---
    grip = place(room, "#channel-sidebar-grip")
    before = room.js("document.querySelector('#channel-sidebar').offsetWidth")
    drag(room, grip, (grip[0] + 60, grip[1]))
    wide = room.js("document.querySelector('#channel-sidebar').offsetWidth")
    check("dragging the edge makes it wider", wide == before + 60, (before, wide))
    grip = place(room, "#channel-sidebar-grip")
    drag(room, grip, (grip[0] + 900, grip[1]))
    check("up to a limit", room.js("document.querySelector('#channel-sidebar').offsetWidth") == 400)
    room.open_page()
    settled(room)
    room.js(errors)
    check("the width survives a reload", room.js("document.querySelector('#channel-sidebar').offsetWidth") == 400)
    soon(room, f"document.querySelector('{ROW}[data-channel=thoughts] .channel-sidebar-row-unread')?.textContent === '1'", "and so does the unread count")

    # --- the top bar ---
    room.js("setChannelSidebarMode('top')")
    for n in range(9):
        other.send("channel_create", name=f"topic-number-{n}")
    soon(room, "channelList.includes('topic-number-8')", "nine more channels")
    tabs = "document.querySelector('#channel-tabs')"
    check("more than fit", room.js(f"{tabs}.scrollWidth > {tabs}.clientWidth"))
    x, y = place(room, "#channel-tabs")
    room.call("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=200)
    soon(room, f"{tabs}.scrollLeft > 100", "the wheel moves the row")
    click(room, TAB, "# topic-number-8", at=.3)
    soon(room, "activeChannel === 'topic-number-8'", "a tab opens its channel")
    check("no buttons until it is clicked again", room.js(f"document.querySelector('{TAB}.active .channel-tab-actions').offsetWidth") == 0)
    click(room, TAB + ".active .channel-tab-label")
    soon(room, f"document.querySelector('{TAB}.active .channel-tab-actions').offsetWidth > 20", "a second click offers rename and delete")
    time.sleep(.3)
    click(room, TAB + ".active .ch-edit-btn")
    write(room, "topic-number-7", over=True)
    key(room, "Enter")
    says(room, "There is already a channel called #topic-number-7.", "a taken name is refused here too")
    key(room, "Escape")
    check("Escape brings the tab back", room.js(f"{one(TAB + '.active')}?.dataset.channel") == "topic-number-8")

    def buttons():
        if not room.js(f"document.querySelector('{TAB}.active').classList.contains('editing')"):
            click(room, TAB + ".active .channel-tab-label")
        time.sleep(.4)
    buttons()
    click(room, TAB + ".active .ch-edit-btn")
    write(room, "last", over=True)
    click(room, "#channel-tabs .channel-inline-create .confirm-btn")
    soon(room, "activeChannel === 'last' && channelList.at(-1) === 'last'", "renamed in the top bar")
    soon(room, f"document.querySelector('{TAB}.active')?.dataset.channel === 'last'", "and shown as the open one")
    buttons()
    click(room, TAB + ".active .ch-edit-btn")
    click(room, "#channel-tabs .channel-inline-create .cancel-btn")
    check("the cross leaves the name", channels(room)[-1] == "last")
    buttons()
    click(room, TAB + ".active .ch-delete-btn")
    check("the tab asks first", room.js(f"document.querySelector('{ASK} h2')?.textContent") == "Delete #last?")
    click(room, ASK + " button", "Cancel")
    check("no keeps it", room.js(f"document.querySelector('{TAB}.active .channel-tab-label').textContent") == "# last")
    buttons()
    click(room, TAB + ".active .ch-delete-btn")
    click(room, ASK + " button", "Delete channel")
    soon(room, "!channelList.includes('last') && activeChannel === 'general'", "yes deletes it")

    # --- a phone ---
    room.resize(375, 740)
    time.sleep(.3)
    click(room, TAB + "[data-channel=thoughts]", at=.3)
    buttons()
    click(room, TAB + ".active .ch-edit-btn")
    fits(room, ".channel-inline-create, .channel-inline-create button", "the rename box fits a phone")
    key(room, "Escape")
    new(room, "from-phone")
    soon(room, "activeChannel === 'from-phone'", "a channel made on a phone")
    fits(room, TAB + ".active", "the new tab is in view")

    # --- the connection is gone ---
    buttons()
    click(room, TAB + ".active .ch-edit-btn")
    write(room, "offline-name", over=True)
    room.js("ws.close()")
    key(room, "Enter")
    time.sleep(.2)
    check("a rename without a connection does not pretend", room.js("activeChannel") == "from-phone", room.js("activeChannel"))
    says(room, "Reconnecting. Try again in a moment.", "and says why")
    check("the server did not rename it", channels(room)[-1] == "from-phone")
    soon(room, "ws.readyState === 1 && !historyLoading", "connected again", 10)
    check("the name typed is still there", room.js(f"document.querySelector('{BOX}')?.value") == "offline-name", room.js(f"document.querySelector('{BOX}')?.value"))
    click(room, "#channel-tabs .channel-inline-create .confirm-btn")
    soon(room, "activeChannel === 'offline-name' && channelList.includes('offline-name')", "and can be used now")

    check("no page errors, nothing ran from a message", room.js("[__errors, window.__ran ?? null]") == [[], None], room.js("[__errors, window.__ran ?? null]"))
    other.close()
finish("channel_manage")
