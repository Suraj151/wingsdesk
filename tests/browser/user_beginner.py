"""A complete beginner on the first day: an empty app, odd names, double clicks, forms left half-way, a reload, a first
message without any agent. Every refusal has to say in plain words what to do, and nothing typed may vanish silently.
Faults are collected, so that one of them doesn't hide the next; the run fails at the end.
Run: ../../.tools/desktop-qt/bin/python user_beginner.py"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Desk

faults, count = [], 0


def expect(name, ok, detail=""):
    global count
    count += 1
    print("ok:" if ok else "FAULT:", name, "" if ok else f"({detail})", flush=True)
    if not ok:
        faults.append(name)


def seen(desk, script, tries=60):
    """Whether it becomes true: for what the app may never do."""
    for _ in range(tries):
        if desk.js(script):
            return True
        time.sleep(.05)
    return False


NAME_BOX = "document.querySelector('.channel-inline-create input')"
MESSAGES = "[...document.querySelectorAll('#messages .message:not([style*=none])')]"

with LiveRoom() as room:
    desk = Desk(room)
    js, wait = room.js, room.wait
    desk.open()

    def settle():
        time.sleep(.55)  # a second click within half a second is ignored on purpose

    def new_channel():
        settle()
        desk.click("#channel-sidebar-add")
        desk.click(("#channel-add-menu button span", "New channel"))
        wait(f"document.activeElement === {NAME_BOX}", "the name box is ready to type in")

    # --- Nothing there yet ---
    expect("an empty channel shows first steps", desk.sees(".first-steps"))
    desk.click("#input")
    desk.key("Enter")
    desk.type("   ")
    desk.key("Enter")
    expect("an empty message isn't sent", js(f"{MESSAGES}.length") == 0)
    desk.fill("#input", "Hello, is anybody there?")
    desk.key("Enter", times=2)
    wait(f"{MESSAGES}.length === 1", "the first message")
    expect("without an agent the message says that nobody was asked", seen(desk, f"{MESSAGES}[0].innerText.includes('No agent was asked. None is running.')"))
    expect("Enter twice sends once", js(f"{MESSAGES}.length") == 1)

    # --- Channel names ---
    new_channel()
    for typed, words in (("", "Use the letters a to z, numbers and hyphens. Start with a letter or number."), ("-abc", "Use the letters a to z, numbers and hyphens. Start with a letter or number."),
                         ("General", "There is already a channel called #general."), ("shared-x", "are kept for team channels")):
        desk.clear_notices()
        js(f"{NAME_BOX}.value = ''")
        desk.type(typed)
        desk.key("Enter")
        expect(f"the name {typed!r} is refused with a reason", seen(desk, f"[...document.querySelectorAll('.toast')].some(t => t.textContent.includes({json.dumps(words)}))"))
        expect(f"and the box with {typed!r} stays open to correct it", js(f"document.activeElement === {NAME_BOX}"))
    desk.clear_notices()
    js(f"{NAME_BOX}.value = ''")
    desk.type("Проект")
    desk.key("Enter")
    expect("letters that can't be used are explained, not only 'start with a letter'",
           seen(desk, "[...document.querySelectorAll('.toast')].some(t => /a (to|[-–]) ?z|english|small letters/i.test(t.textContent))", 20), desk.texts(".toast"))
    js(f"{NAME_BOX}.value = ''")
    desk.clear_notices()
    desk.type("My First Project")
    expect("spaces and capitals are turned into a usable name", js(f"{NAME_BOX}.value") == "my-first-project")
    desk.click(".channel-inline-create .confirm-btn", times=2)
    wait("activeChannel === 'my-first-project'", "the new channel is open")
    expect("a double click makes one channel", js("channelList.join()") == "general,my-first-project", js("channelList"))
    new_channel()
    desk.type("never")
    desk.key("Escape")
    expect("Escape makes no channel", not js(f"!!{NAME_BOX}") and js("channelList.length") == 2)
    expect("the + is back", desk.sees("#channel-sidebar-add"))

    # --- Reload in the middle ---
    desk.fill("#input", "A draft I have not sent")
    js("window.__old = true")
    room.call("Page.reload")
    wait("!window.__old && typeof ws !== 'undefined' && ws?.readyState === 1 && typeof historyLoading !== 'undefined' && !historyLoading", "the page after a reload")
    expect("the unsent text is still there after a reload", seen(desk, "document.querySelector('#input').value === 'A draft I have not sent'", 30), js("document.querySelector('#input').value"))
    expect("a reload opens the same channel", js("activeChannel") == "my-first-project")
    desk.fill("#input", "")

    # --- Forms with nothing in them ---
    CREATE = ("#jobs-panel button", "Create")
    settle()
    desk.click("#side-head-job .channel-sidebar-header-add")
    wait("document.activeElement?.matches('.job-create-title')", "the job form")
    desk.click(".job-create-body")
    desk.type("Please fix the login page")
    desk.click(CREATE)
    said = "(form => /title/i.test([...document.querySelectorAll('.toast'), ...form.querySelectorAll('[role=alert], [role=status], .work-problem')].map(e => e.textContent).join()))(document.querySelector('.job-create-form'))"
    expect("Create without a job title says that a title is missing", seen(desk, said, 20))
    expect("and nothing is lost", js("document.querySelector('.job-create-body')?.value") == "Please fix the login page")
    desk.fill(".job-create-title", "Fix <b>login</b> 🎉")
    settle()
    desk.click(CREATE, times=2)
    wait("board.jobs.length >= 1", "the job")
    expect("a double click makes one job", js("board.jobs.length") == 1)
    expect("odd characters stay as typed", js("board.jobs[0].title") == "Fix <b>login</b> 🎉" and not js("!!document.querySelector('.job-card b b, .side-name b')"))
    js("closePages()")

    settle()
    desk.click("#rules-toggle")
    desk.click("#rules-panel .jobs-create-btn")
    wait("document.activeElement?.matches('.rule-create-text')", "the rule form")
    desk.type("Answer in short")
    settle()
    desk.click("#side-job .side-more")
    wait("!document.querySelector('#jobs-panel').classList.contains('hidden')", "another page")
    settle()
    desk.click("#rules-toggle")
    wait("!document.querySelector('#rules-panel').classList.contains('hidden')", "back to the rules")
    if not js("!!document.querySelector('.rule-create-text')"):
        desk.click("#rules-panel .jobs-create-btn")
    expect("a half-written rule is still there after a look at another page", js("document.querySelector('.rule-create-text')?.value") == "Answer in short")
    js("closePages()")

    # --- A skill: the longest text in the app ---
    FIELD = "document.querySelector('.skill-form [name={}]')"

    def new_skill():
        settle()
        desk.click("#side-head-skill .channel-sidebar-header-add")
        wait("!!document.querySelector('.skill-form')", "the skill form")

    new_skill()
    for field, words in ((None, "Give the skill a name"), ("name", "what the skill is for"), ("description", "Write the instructions")):
        if field:
            desk.fill(f".skill-form [name={field}]", "checklist")
        settle()
        desk.click(("dialog button", "Make skill"))
        expect(f"the skill form says: {words}", seen(desk, f"document.querySelector('.skill-problem:not([hidden])')?.textContent.includes({json.dumps(words)})"))
    desk.fill(".skill-form [name=body]", "Ten minutes of careful instructions")
    desk.key("Escape")
    asked = "!!document.querySelector('#ask-once[open]')"
    kept = "document.querySelector('.skill-form [name=body]')?.value === 'Ten minutes of careful instructions'"
    ok = js(f"{asked} || {kept}")
    if not ok:
        new_skill()
        ok = js(kept)
    expect("Escape doesn't throw away half-written skill instructions", ok, "the form is empty when it is opened again, no question was asked")
    js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); closePages()")

    # --- Joining with something that is no invite ---
    settle()
    desk.click("#channel-sidebar-add")
    desk.click(("#channel-add-menu button span", "Join a team channel"))
    wait("!!document.querySelector('dialog[open] input')", "the join window")
    desk.type("hello world")
    expect("a wrong invite code says what to do", seen(desk, "/Copy the whole invite/.test(document.querySelector('dialog[open]')?.innerText)"))
    desk.key("Escape")
    wait("!document.querySelector('dialog[open]')", "closed")

    # --- An agent that isn't running ---
    desk.go("general")
    desk.fill("#input", "@claude can you help me?")
    desk.key("Escape")
    desk.key("Enter")
    wait("document.querySelector('#messages').innerText.includes('claude is not running')", "the answer about claude")
    last = js(f"{MESSAGES}.filter(m => m.innerText.includes('can you help me?')).at(-1).innerText")
    expect("one message doesn't say both 'No agent was asked' and 'it gets your message when it starts'", "No agent was asked" not in last, last)

    # --- The own name ---
    settle()
    desk.click("#settings-toggle")
    desk.fill("#setting-username", "")
    desk.key("Tab")
    expect("an empty name is put back", seen(desk, "document.querySelector('#setting-username').value === 'user'"))
    desk.fill("#setting-username", "<b>Zoë</b>")
    desk.key("Tab")
    wait("[...document.querySelectorAll('.toast')].some(t => /Use 1 to 32 letters/.test(t.textContent))", "why this name can't be used")
    expect("a name is never read as HTML", not js("!!document.querySelector('#sender-label b, #members-btn b')"))
    # Somebody who is really called Claude, or tries what happens.
    agent, token = room.register("claude")
    wait(f"!!agentConfig[{json.dumps(agent)}]", "the agent")
    desk.fill("#setting-username", agent)
    desk.key("Tab")
    time.sleep(.5)
    js("closePages()")
    room.post("/api/send", {"sender": agent, "text": "Written by the agent", "channel": "general"}, token)
    mine = f"{MESSAGES}.find(m => m.innerText.includes('Written by the agent'))"
    wait(f"!!{mine}", "the agent's message")
    expect("with an agent's name taken as the own name, the agent's messages don't look like the person's", not js(f"{mine}.classList.contains('self')"),
           f"the name {js('username')!r} was accepted")

    expect("no error in the page", not js("__errors.length"), js("__errors"))
    print(f"{count} checks, {len(faults)} faults")
    assert not faults, "A beginner meets: " + "; ".join(faults)
print("Beginner passed")
