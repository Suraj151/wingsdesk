"""The first hour of somebody new, alone: every text leads to the next step, and nothing promises what is not there."""
from live_harness import LiveRoom
from page_tools import *

FACE = "(id => { const s = getComputedStyle(document.getElementById(id)); return [s.borderTopWidth, s.borderTopStyle, s.backgroundColor, s.borderRadius].join(' ') })"
TEXT = "[...document.querySelectorAll('dialog[open]')].map(d => d.innerText).join()"

with LiveRoom() as me:
    me.open_page()
    settled(me)

    # The first page asks for a name as long as there is none, and the guide has what comes first.
    soon(me, "/go out as “user”. Open Settings at the bottom left to enter your name/.test(document.querySelector('.first-steps').innerText)", "the first page says that a name is missing")
    me.js("toggleHelp()")
    soon(me, "document.querySelector('.hg-module')?.innerText.startsWith('Start an agent')", "the guide begins with starting an agent")
    said = me.js("[...document.querySelectorAll('.hg-module-title')].map(e => e.innerText).join()")
    check("and has people, workspaces, approvals and skills", all(w in said for w in ("Work with other people", "Workspaces", "Approvals", "Skills")), said)
    soon(me, "/^https:.*#feature-docs$/.test(document.querySelector('.hg-docs a')?.href)", "its last line leads to the documentation")
    key(me, "Escape")

    # Nobody is there to answer.
    click(me, "#input"); write(me, "hello"); key(me, "Enter")
    soon(me, "/None is running\\. Open Agents to start one/.test(document.querySelector('#messages').innerText)", "a message without an agent says where to start one")
    click(me, "#overview-toggle")
    soon(me, f"/WingsDesk → Start agent/.test({TEXT}) && !/registered|memory/.test({TEXT})", "the empty Agents page says how to start one")
    key(me, "Escape")
    click(me, "#approvals-toggle")
    soon(me, f"/in their own terminals/.test({TEXT}) && !/runs on port/.test({TEXT})", "Approvals says where to answer, without a port number")
    key(me, "Escape")

    # A name for oneself: the rule of the join window, only for a new name.
    me.js("SettingsDialog.toggle()")
    for bad, why in (("Priya Sharma", "Use 1 to 32 letters"), ("claude", "the name of an agent"), ("codex-2", "the name of an agent"), ("all", "a meaning of its own"), ("Host", "a meaning of its own")):
        me.js("document.querySelector('#setting-username').focus()")
        write(me, bad, True); key(me, "Enter")
        says(me, why, f"the name {bad} is refused with a reason")
        soon(me, "username === 'user' && document.querySelector('#setting-username').value === 'user'", f"and the field shows the old one after {bad}")
        me.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
    me.js("document.querySelector('#setting-username').focus()")
    write(me, "priya", True); key(me, "Enter")
    soon(me, "username === 'priya'", "priya is accepted")
    me.js("ws.send(JSON.stringify({type: 'channel_create', name: 'empty'})); FirstSteps")
    me.wait("channelList.includes('empty')", "an empty channel")
    me.js("switchChannel('empty')")
    soon(me, "!!document.querySelector('.first-steps')?.checkVisibility({visibilityProperty: true}) && !/“user”/.test(document.querySelector('.first-steps').innerText)", "with a name the first page no longer speaks of it")
    me.js("switchChannel('general'); SettingsDialog.open?.()")
    check("Settings speaks of everyone, not of a room", me.js(f"!/(?<!breathing )\\brooms?\\b/i.test([...document.querySelectorAll('dialog[open] :is(.sd-badge, .sd-note, .sd-help)')].map(e => e.textContent).join())"),
          me.js("[...document.querySelectorAll('dialog[open] :is(.sd-badge, .sd-note, .sd-help)')].map(e => e.textContent).filter(t => /(?<!breathing )\\broom/i.test(t))"))
    key(me, "Escape")

    # Channel names: a space becomes a hyphen in both forms, and the list shows the whole name.
    me.wait("Shared.canHost()", "hosting")
    me.js("document.querySelector('#channel-sidebar-add').click(); [...document.querySelectorAll('#channel-add-menu button')].at(-1).click()")
    me.wait("!!document.querySelector('#new-shared-dialog input')", "New team channel")
    click(me, "#new-shared-dialog input")
    for letter in "Team Launch":
        write(me, letter)
    check("“Team Launch” becomes team-launch", me.js("document.querySelector('#new-shared-dialog input').value") == "team-launch", me.js("document.querySelector('#new-shared-dialog input').value"))
    key(me, "Escape")
    me.js("ws.send(JSON.stringify({type: 'channel_create', name: 'team-launch-plan'}))")
    row = ".channel-sidebar-row[data-channel=team-launch-plan]"
    me.wait(f"!!document.querySelector('{row}')", "the channel")
    label = f"(e => [e.clientWidth, e.scrollWidth <= e.clientWidth])(document.querySelector('{row} .channel-sidebar-row-label'))"
    mouse(me, "mouseMoved", 900, 400, "none")
    before = me.js(label)
    check("a name of 16 letters is whole in the list", before[1], before)
    hover(me, row)
    soon(me, f"getComputedStyle(document.querySelector('{row} .channel-sidebar-row-actions')).opacity === '1'", "Rename and Delete come with the mouse")
    check("and the name does not move for them", me.js(label) == before, me.js(label))
    check("a long list doesn't squeeze the arrow", me.js("getComputedStyle(document.querySelector('.side-fold'), '::before').flexShrink") == "0")

    # The first job.
    me.js("document.querySelector('.channel-sidebar-header-add[title=\"New job\"]').click()")
    soon(me, "!!document.querySelector('.job-create-title')", "the form for a job")
    check("the card that leads to the form is away while it is open", not me.js("document.querySelector('#jobs-list .sb-ghost-card')?.checkVisibility({visibilityProperty: true})"))
    key(me, "Escape")
    soon(me, "(t => /click Create/.test(t) && !/choose an agent/.test(t))(document.querySelector('#jobs-list .sb-ghost-card').innerText)", "and is back afterwards, without a field that the form doesn't have")
    me.js("closePages()")

    # A session needs a goal; without an agent it says so and still starts.
    me.js("showSessionLauncher()")
    me.wait("!!document.querySelector('.session-tmpl-card')", "the types")
    click(me, ".session-tmpl-card")
    soon(me, "[...document.querySelectorAll('#session-form .review-warn-text')].some(e => /No agent is running/.test(e.innerText))", "said before the start: no agent is running")
    click(me, "#session-form button", "Start session")
    soon(me, "/Write the goal first/.test(document.querySelector('#session-form').innerText) && document.activeElement.id === 'session-goal-input'", "without a goal nothing starts, and the cursor is in the field")
    write(me, "Find a name"); click(me, "#session-form button", "Start session")
    soon(me, "!!activeSessionNow()", "with a goal it starts")

    me.resize(390, 740)
    me.wait("document.querySelector('.header-right #rules-toggle')?.checkVisibility({visibilityProperty: true})", "Rules in the top bar")
    check("on a phone Rules is a button like Agents", me.js(f"{FACE}('rules-toggle') === {FACE}('overview-toggle')"), me.js(f"{FACE}('rules-toggle') + ' / ' + {FACE}('overview-toggle')"))
finish("newcomer_alone")
