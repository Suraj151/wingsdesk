"""One person alone in private channels, with mouse and keyboard only: where the keyboard is after each step,
what a form keeps, and that what one place says agrees with the other. Run: ../../.tools/desktop-qt/bin/python alone.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

FOCUS = "(e => e === document.body ? 'nothing' : (e.id || e.className))(document.activeElement)"


def focus(desk):
    return desk.js(FOCUS)


with LiveRoom() as room:
    desk = Desk(room)
    js, wait = desk.js, desk.wait
    desk.open()
    claude = Agent(room, "claude")
    wait("!!document.getElementById('status-claude')", "the agent is shown")

    # --- Channels ---
    desk.click("#channel-sidebar-add")
    desk.key("Enter")  # "New channel" is the first choice
    desk.type("Web Site_2 ")
    check("a channel name is typed as it will be: spaces and _ become -", js("document.activeElement.value") == "web-site-2-",
          js("document.activeElement.value"))
    desk.key("Enter")
    wait("activeChannel === 'web-site-2'", "the new channel is open")
    check("after creating a channel the cursor is in its message box", focus(desk) == "input", focus(desk))
    desk.type("draft here")
    desk.click("#channel-sidebar-list [data-channel=general]")
    check("a click on a channel puts the cursor into its message box", focus(desk) == "input" and js("document.activeElement.value") == "", focus(desk))
    desk.click("#settings-toggle")
    wait("!document.getElementById('settings-page').classList.contains('hidden')", "settings open")
    desk.click("#channel-sidebar-list [data-channel=web-site-2]")
    check("also from a page: the chat comes back with the draft and the cursor", focus(desk) == "input" and js("document.activeElement.value") == "draft here", focus(desk))
    js("document.getElementById('input').value = ''; 0")
    desk.click("#channel-sidebar-list [data-channel=web-site-2] button[title=Rename]")
    wait("document.activeElement.value === 'web-site-2'", "the name can be changed")
    desk.key("Escape")
    check("after renaming (here: Escape) the cursor is back in the message box", focus(desk) == "input", focus(desk))

    # --- Delete: nothing slides under the mouse, nothing is cut off ---
    desk.click("#input")
    desk.type("my own message")
    desk.key("Enter")
    wait("!!document.querySelector('#messages .message.self .delete-btn')", "the message is shown")
    x, y = desk.spot("#messages .message.self .delete-btn")
    desk.click("#messages .message.self .delete-btn")
    wait("document.getElementById('messages').classList.contains('delete-mode')", "choosing what to delete")
    time.sleep(.3)
    check("where Delete was, no other button (Pin) has come", not js(f"!!document.elementFromPoint({x}, {y}).closest('button')"),
          js(f"document.elementFromPoint({x}, {y}).className"))
    check("own messages are not pushed out of the window", js("[...document.querySelectorAll('#messages .message.self .chat-bubble')].every(b => b.getBoundingClientRect().right <= document.getElementById('timeline').getBoundingClientRect().right)"))
    desk.key("Escape")
    wait("!document.getElementById('messages').classList.contains('delete-mode')", "Escape ends choosing")

    # --- An agent hasn't read a message: said only where it stands ---
    late = "updateStatus({claude: {available: true, busy: false, label: 'Claude', unread: {general: {id: 1, seconds: 120}}}})"
    js(late + "; 0")
    check("the notice is not shown in another channel", js("document.getElementById('unread-notice').classList.contains('hidden')"))
    desk.click("#channel-sidebar-list [data-channel=general]")
    # Said again each time: a real status of the server, which knows no waiting message, can come in between.
    wait(f"({late}, document.getElementById('unread-notice').textContent.includes('message #1'))", "the notice in its channel")
    js("updateStatus({claude: {available: true, busy: false, label: 'Claude'}}); 0")
    desk.click("#channel-sidebar-list [data-channel=web-site-2]")

    # --- Jobs ---
    desk.click("#side-head-job .channel-sidebar-header-add")
    wait("document.activeElement.className === 'job-create-title'", "the form for a job")
    desk.type("Not this one")
    desk.key("Escape")
    desk.click("#side-head-job .channel-sidebar-header-add")
    check("Escape cancels: the text is gone", js("document.activeElement.value") == "")
    desk.type("Build the home page")
    desk.click("#jobs-panel .jobs-create-btn")
    check("+ New job closes the form", not desk.sees(".job-create-form"))
    desk.click("#jobs-panel .jobs-create-btn")
    check("but keeps what was typed", js("document.querySelector('.job-create-title').value") == "Build the home page")
    desk.key("Enter")
    check("Enter leads to the description", js("document.activeElement.className") == "job-create-body")
    desk.key("Enter")
    wait("!document.querySelector('.job-create-form')", "Enter in an empty description creates the job")
    job = js("board.jobs[0].id")
    wait(f"document.activeElement.closest('.job-card')?.dataset.id === '{job}'", "the keyboard is at the new job")
    check("the job title is a button for the keyboard", js("document.activeElement.getAttribute('role')") == "button")
    desk.key("Enter")
    wait(f"board.openId === {job} && document.activeElement.id === 'jobs-conv-input-text'", "Enter opens the job")
    desk.type("please start")
    desk.key("Enter")
    wait("document.querySelector('#jobs-conv-messages').innerText.includes('please start')", "the note is shown")
    check("'No messages yet' goes away with the first message", not js("!!document.querySelector('#jobs-conv-messages .jobs-empty')"))
    claude.tool("chat_send", message="I started.", job_id=job)
    wait("document.querySelector('#jobs-conv-messages').innerText.includes('I started.')", "the answer is shown")
    check("who wrote last answers next, as after opening the job again", js("document.getElementById('job-reply-target').value") == "claude")
    desk.click(("#job-state-row button", "Move to To do"))
    wait("document.querySelector('#job-state-row .job-state').textContent === 'To do'", "moved")
    check("the keyboard stays in the row of buttons", js("document.activeElement.closest('#job-state-row') !== null"), focus(desk))
    desk.click(".jobs-back-btn")
    wait(f"document.activeElement.closest('.job-card')?.dataset.id === '{job}'", "back in the list at the job just left")
    check("the list says what the job says: somebody has begun", desk.texts(f".job-card[data-id='{job}'] .job-ask") == ["Ask for the status"],
          desk.texts(f".job-card[data-id='{job}'] .job-ask"))
    desk.click((f".job-card[data-id='{job}'] button", "Close job"))
    wait("[...document.querySelectorAll('.jobs-group-header.archived')].some(h => h.textContent.includes('(1)'))", "closed")
    closed = "document.querySelector('.jobs-group-header.archived')"
    wait(f"{closed}?.getAttribute('aria-expanded') === 'true'", "the group a job went to is open")  # the list is drawn again meanwhile
    js(f"{closed}.focus()")
    desk.key("Enter")
    check("a group closes with the keyboard", js(f"{closed}.getAttribute('aria-expanded')") == "false")
    wait(f"getComputedStyle({closed}.nextElementSibling.firstElementChild).visibility === 'hidden'", "a closed group is not in the way of the keyboard")
    desk.key("Enter")
    check("and opens again", js(f"{closed}.getAttribute('aria-expanded')") == "true")
    desk.click("#jobs-panel .page-close")
    check("closing the page leads back to the message box", focus(desk) == "input", focus(desk))

    # --- Rules ---
    desk.click("#rules-toggle")
    desk.click("#rules-panel .sb-ghost-card")
    desk.type("Run the tests")
    desk.click("#rules-panel .jobs-create-btn")
    check("+ New rule closes the form", not desk.sees("#rules-list .job-create-form"))
    desk.click("#rules-panel .jobs-create-btn")
    check("a rule typed and closed with + New rule comes back", js("document.querySelector('.rule-create-text').value") == "Run the tests")
    desk.key("Enter")
    wait("document.activeElement.textContent === 'Activate'", "after saving the keyboard is at Activate of the new rule")
    desk.key("Enter")
    wait("document.querySelector('#rules-counter').textContent === '1 active'", "active")
    check("after Activate the keyboard is still at the rule, not on its channel's ×",
          js("document.activeElement.closest('.rule-controls') !== null"), focus(desk))
    # --- Search finds a message folded into "2 jobs were added" ---
    desk.click("#rules-panel .page-close")
    desk.click("#side-head-job .channel-sidebar-header-add")
    desk.type("Write the about page")
    desk.key("Enter")
    desk.key("Enter")
    desk.click("#jobs-panel .page-close")
    wait("!!document.querySelector('.message.job-group .job-group-summary, .job-group .job-group-summary')", "two jobs are folded together")
    check("the fold opens with the keyboard too", js("document.querySelector('.job-group-summary').getAttribute('role')") == "button")
    desk.click("#local-search-toggle")
    # With the search engine the shared search bar answers (find-bar.js); without it the older search.
    for _ in range(30):
        if js("!!document.querySelector('#local-search .local-find:not([hidden]) .find-bar')"):
            break
        time.sleep(.05)
    new = js("!!document.querySelector('#local-search .local-find:not([hidden]) .find-bar')")
    desk.type("about page")
    button = ("document.querySelector('#local-search .fb-text')" if new else "document.querySelector('#local-search button[type=submit]')") + ".getBoundingClientRect().top"
    before = js(button)
    desk.key("Enter")
    result = "#local-search .fb-row" if new else "#local-search section button"
    wait(f"!!document.querySelector('{result}')", "found")
    check("the search window doesn't move when the results come", js(button) == before, (before, js(button)))
    desk.click(result)
    wait("document.querySelector('.job-group')?.classList.contains('expanded')", "the message found is shown, its fold open")
    # --- A session: start it, think about ending it ---
    desk.click("#session-new")
    wait("!!document.querySelector('.session-tmpl-card')", "the kinds of session")
    desk.key("Enter")
    wait("document.activeElement.id === 'session-goal-input'", "the goal")
    desk.type("check the login code")
    desk.click(".session-start-btn")
    wait("!document.getElementById('session-bar').classList.contains('hidden')", "the session runs")
    check("after starting, the cursor is in the message box", focus(desk) == "input", focus(desk))
    where = "JSON.stringify([...document.querySelectorAll('#session-bar button')].filter(b => b.checkVisibility({visibilityProperty: true})).map(b => Math.round(b.getBoundingClientRect().left)))"
    before = js(where)
    desk.click("#session-end-btn")
    wait("!!document.querySelector('#session-end-confirm')", "the question")
    check("asking 'End Session?' moves no button of the bar", json.loads(js(where))[:4] == json.loads(before)[:4], (before, js(where)))
    desk.click("#session-end-confirm .session-inline-confirm-no")
    check("No leads back to End Session", focus(desk) == "session-end-btn", focus(desk))
    check("no errors on the page", not js("__errors.length"), js("__errors"))
    claude.on = False
    print("alone: all ok")
