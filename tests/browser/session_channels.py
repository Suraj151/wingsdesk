"""Sessions and channels together: other channels as background, a channel of its own, the result coming back, sending it on.

The real server, real clicks, agents with the real tools. Run: ../../.tools/desktop-qt/bin/python session_channels.py [--shots FOLDER]
"""
import base64
import json
import sys
import time
from pathlib import Path

from layout_matrix import AUDIT, THEMES
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
MODAL, BAR = "#session-launcher-modal", "#session-bar"


def open_past_session(desk):
    # The session history and other lists arrive separately after reloading.
    desk.wait("!!document.querySelector('#side-job .side-item') && !!document.querySelector('#side-workspace .side-item')", "sidebar loaded")
    desk.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    if desk.js("document.querySelector('#session-dock-list').hidden"):
        desk.click('[aria-controls="session-dock-list"]')
        desk.wait("document.querySelector('.session-dock-past').checkVisibility({visibilityProperty: true})", "session history reopens")
    desk.click(".session-dock-past")


def shot(room, name):
    if SHOTS:
        time.sleep(.4)
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


def readable(desk, what):
    desk.js(AUDIT + "\ndocument.querySelector('#day-float')?.remove();")  # it fades in and out; layout_matrix checks its colours
    desk.wait("!document.querySelector('.toast')", "notices gone", 900)
    for name in THEMES:
        desk.js(f"document.documentElement.dataset.theme = {json.dumps(name)}")
        time.sleep(.3)
        bad = desk.js("__contrast()")
        check(f"{what} is readable in {name}", not bad, bad)
    desk.js("document.documentElement.dataset.theme = ''")


def choose(desk, name):
    desk.click("#session-new")
    desk.wait(f"!!document.querySelector('{MODAL}')", "the window")
    desk.js(f"[...document.querySelectorAll('.session-tmpl-card')].find(c => c.querySelector('.session-tmpl-name').textContent === {json.dumps(name)}).click()")
    desk.wait("!!document.querySelector('#session-goal-input')", "its form")


def act(desk, selector, value):
    desk.js(f"(e => {{ e.value = {json.dumps(value)}; e.dispatchEvent(new Event('change', {{bubbles: true}})); }})(document.querySelector({json.dumps(selector)}))")


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    claude, codex = Agent(room, "claude"), Agent(room, "codex")
    desk.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "two agents")
    for name in ("launch", "ideas"):
        desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
        desk.wait(f"channelList.includes('{name}')", name)
    job = desk.api("jobs", "POST", dict(title="Choose the database", channel="general", created_by="user", body="Before release"))
    desk.api("workspaces?channel=general", "POST", dict(name="shop"))
    desk.wait("tagJobs().length === 1", "the job is known")

    # --- The panel ---
    check("both parts have their name", [t.split("\n")[0].title() for t in desk.texts("#channel-sidebar .side-fold")] == ["Channels", "Workspaces", "Jobs", "Skills", "Sessions"], desk.texts("#channel-sidebar .side-fold"))
    check("and say when there is nothing", "No session is running." in desk.text("#session-dock-list"))
    for part, name in (("#channel-sidebar-list", "channel-sidebar-list"), ("#session-dock-list", "session-dock-list")):
        desk.click(f".side-fold[aria-controls='{name}']")
        check(f"{name} folds", not desk.sees(part))
    desk.open()
    check("and stays folded after loading again", not desk.sees("#channel-sidebar-list") and not desk.sees("#session-dock-list"))
    for name in ("channel-sidebar-list", "session-dock-list"):
        desk.click(f".side-fold[aria-controls='{name}']")
    check("and opens again", desk.sees("#channel-sidebar-list") and desk.sees("#session-dock-list"))
    desk.js("setChannelSidebarMode('top', false)")
    desk.click("#session-new-top")
    check("the top bar has a way in too", desk.sees(MODAL))
    desk.key("Escape")
    desk.wait(f"!document.querySelector('{MODAL}')", "Escape closes it")
    desk.js("setChannelSidebarMode('sidebar', false)")

    # --- The form ---
    choose(desk, "Debate")
    desk.fill("#session-goal-input", "Should the shop use SQLite?")
    shot(room, "session-new")
    readable(desk, "the window")
    check("simple first: the rest is closed", not desk.sees("#session-workspace"))
    desk.click(".session-more > summary")
    act(desk, "[data-option=rounds]", "2")
    check("it says how many answers", "take turns: 8 answers in all" in desk.text("#session-form > .session-hint"), desk.text("#session-form > .session-hint"))
    act(desk, "#session-job", str(job["id"]))
    desk.wait("document.querySelector('#session-workspace').options.length === 2", "the workspaces")
    desk.js("(s => { s.value = s.options[1].value; })(document.querySelector('#session-workspace'))")
    desk.click("#session-read > summary")
    desk.click("#session-read input[role=combobox]")
    desk.type("launch")
    desk.key("Enter")
    desk.click("#session-own-channel")
    desk.js(f"document.querySelector('{MODAL}').scrollTop = 9999")
    shot(room, "session-options")
    readable(desk, "the options")
    desk.js("(b => [...b.children].find(c => c.textContent.startsWith('Planning')).click())(document.querySelector('.session-grid'))")
    check("another type keeps the goal", desk.js("document.querySelector('#session-goal-input').value") == "Should the shop use SQLite?")
    desk.js("window.savedConfirm = window.confirm; window.confirm = () => false")
    desk.key("Escape")
    check("declining discard keeps the draft", desk.js("document.querySelector('#session-goal-input').value") == "Should the shop use SQLite?")
    desk.js("window.confirm = () => true")
    desk.key("Escape")
    desk.wait(f"!document.querySelector('{MODAL}')", "closed")
    desk.js("window.confirm = window.savedConfirm")

    choose(desk, "Planning")
    desk.fill("#session-goal-input", "Move the shop to SQLite")
    desk.click(".session-more > summary")
    act(desk, "#session-job", str(job["id"]))
    desk.click("#session-read > summary")
    desk.click("#session-read input[role=combobox]")
    desk.type("launch")
    desk.key("Enter")
    desk.click("#session-own-channel")
    for role, agent in (("planner", claude), ("challenger", codex), ("synthesiser", claude)):
        act(desk, f"[data-role={role}]", agent.name)
    desk.click(f"{MODAL} .session-start-btn")
    desk.wait("activeChannel === 'move-the-shop-to'", "its own channel opens", 400)
    own = desk.js("activeChannel")
    s = desk.api("sessions/active?channel=" + own)
    check("the server keeps what was chosen", s["setup"]["origin"] == "general" and s["setup"]["channels"] == ["launch"] and s["setup"]["job"]["id"] == job["id"], s["setup"])
    desk.wait(f"[...document.querySelectorAll('#session-dock-list [data-session]')].map(e => e.dataset.session).join() === '{s['id']}'", "only this session is listed at the left")
    check("the goal and place are told to the first agent", desk.text(f"{BAR} .session-waiting") == f"Waiting for {claude.name}")

    # --- Writing, pausing, skipping ---
    desk.fill("#input", "Keep it simple")
    desk.key("Enter")
    desk.wait("[...document.querySelectorAll('#messages .message.self')].some(m => m.innerText.includes('Keep it simple'))", "written in between")
    check("it goes on", desk.text(f"{BAR} .session-waiting") == f"Waiting for {claude.name}")
    desk.click("#session-pause-btn")
    desk.wait("document.querySelector('#session-pause-btn').textContent === 'Continue'", "paused")
    claude.tool("chat_send", channel=own, message="The plan")
    time.sleep(1)
    check("an answer waits while paused", desk.api("sessions/active?channel=" + own)["current_phase"] == 0)
    desk.click("#session-pause-btn")
    desk.wait(f"document.querySelector('{BAR} .session-waiting').textContent === 'Waiting for {codex.name}'", "and counts afterwards", 400)
    shot(room, "session-running")
    readable(desk, "a running session")
    desk.click((".session-control", "Skip turn"))
    phase = "document.querySelector('#session-bar .session-phase').textContent"
    desk.wait(f"{phase} === 'Step 3 of 4: Discussion · round 1 of at most 3'", "a turn is skipped and the discussion starts", 400)
    check("the bar says what writing does", "Every agent answers you" in desk.text(f"{BAR} .session-help"))

    # --- They argue until nothing is open ---
    def turn(agent, text):
        desk.wait(f"document.querySelector('{BAR} .session-waiting').textContent === 'Waiting for {agent.name}'", f"{agent.name} is asked", 400)
        latest = desk.api(f"messages?channel={own}&limit=1")[-1]["id"]  # as the request says after a skipped turn
        agent.tool("chat_send", channel=own, message=text, reply_to=latest)
    turn(claude, "codex 2: keep it, a copy protects the orders.\nStill open: none")
    turn(codex, "claude 1 fails when the disk is full.\nStill open: claude 1")
    desk.wait(f"{phase}.includes('round 2')", "an open point starts another round", 400)
    turn(claude, "Right. I check the space first.\nStill open: none")
    turn(codex, "That settles it.\nStill open: none")
    desk.wait(f"{phase} === 'Step 4 of 4: Plan'", "then the result is written", 400)
    turn(claude, f"# First plan @{codex.name}")

    # --- Only a person ends it ---
    accept = "#session-accept-btn"
    desk.wait(f"document.querySelector('{accept}').checkVisibility({{visibilityProperty: true}})", "the result waits for a person", 400)
    check("skip and pause make no sense now", not desk.sees("#session-pause-btn") and not desk.sees("#session-done-btn"))
    check("nothing came back yet", "First plan" not in json.dumps(desk.api(f"jobs/{job['id']}/messages")))
    shot(room, "session-result")
    readable(desk, "a result that waits")
    desk.fill("#input", "@all what if the shop is open meanwhile?")
    desk.key("Enter")
    desk.wait(f"{phase}.includes('Discussion · round 1')", "a question goes back to the discussion", 400)
    turn(claude, "We copy at night.\nStill open: none")
    turn(codex, "Agreed, few orders then.\nStill open: none")
    turn(claude, f"# Final plan\n\n1. Copy\n2. Check @{codex.name} <img src=x onerror=__hit++>")
    desk.wait(f"document.querySelector('{accept}').checkVisibility({{visibilityProperty: true}})", "the new result", 400)
    desk.click(accept)
    desk.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "complete", 400)

    # --- The result ---
    thread = desk.api(f"jobs/{job['id']}/messages")
    check("the job has the result", "Final plan" in json.dumps(thread), thread)
    desk.js("switchChannel('general')")
    desk.wait("[...document.querySelectorAll('.session-result-card')].some(c => c.checkVisibility({visibilityProperty: true}) && c.innerText.includes('Final plan'))", "the result came back", 400)
    check("as a card that says what it is", "Session result" in desk.js("[...document.querySelectorAll('.session-result-card')].find(c => c.checkVisibility({visibilityProperty: true})).innerText.replace(/SESSION RESULT/, 'Session result')"))
    check("nobody was called by a tag in it", desk.js("__hit") == 0 and not desk.js(f"[...document.querySelectorAll('#messages .message')].some(m => m.dataset.channel === 'general' && m.innerText.includes('{codex.name} appears offline'))"))
    desk.wait("document.querySelector('#session-dock-list .session-dock-past')?.innerText.includes('Move the shop')", "and is in the list", 400)
    shot(room, "session-result")
    desk.open()
    desk.wait("!!document.querySelector('#session-dock-list .session-dock-past')", "also after loading again", 400)
    open_past_session(desk)
    check("it opens as text", "Final plan" in desk.text(f"{MODAL} .session-result") and desk.js("__hit") == 0)
    readable(desk, "a result")

    # --- A name of its own ---
    name = f"{MODAL} .session-manage input"
    desk.click((f"{MODAL} button", "Rename…"))
    check("the old name is there", desk.js(f"document.querySelector('{name}').value") == "Move the shop to SQLite")
    desk.fill(name, "Never mind")
    desk.key("Escape")
    check("Escape takes it back and the window stays", desk.sees(f"{MODAL} .session-result") and not desk.sees(name) and desk.text("#session-title") == "Move the shop to SQLite")
    for new in ("Online shop <b>move</b>", "Move the shop to SQLite"):
        desk.click((f"{MODAL} button", "Rename…"))
        desk.fill(name, new)
        desk.click((f"{MODAL} button", "Save"))
        desk.wait(f"document.querySelector('.session-dock-past strong').textContent === {json.dumps(new)} && document.querySelector('#session-title').textContent === {json.dumps(new)}", f"called {new}")
    room.resize(360, 740)
    time.sleep(.3)
    desk.click((f"{MODAL} button", "Rename…"))
    check("renaming fits a small phone", not desk.fits(f"{MODAL} .session-manage *"), desk.fits(f"{MODAL} .session-manage *"))
    desk.click((f"{MODAL} .session-manage button", "Cancel"))
    desk.click((f"{MODAL} button", "Remove…"))
    check("the question fits too", not desk.fits(f"{MODAL} .session-manage *"), desk.fits(f"{MODAL} .session-manage *"))
    desk.click((f"{MODAL} button", "Keep"))
    room.resize(1280, 800)
    time.sleep(.3)

    # --- Sending it on ---
    desk.js("window.calls = __net.calls.length")
    desk.key("Escape")
    desk.js("switchChannel('ideas')")
    desk.fill("#input", "My own words")
    desk.js("switchChannel('general')")
    open_past_session(desk)
    desk.click((f"{MODAL} button", "Send to…"))
    desk.click("#card-send [data-channel=ideas]")
    desk.wait("activeChannel === 'ideas' && document.querySelector('#input').value.includes('Final plan')", "prepared there", 200)
    text = desk.js("document.querySelector('#input').value")
    check("my unsent words are kept, the rest is marked as a copy", text.startswith("My own words") and "**Copy of a session result: Move the shop to SQLite** (from #general)" in text, text)
    check("its tags call nobody", f"@{codex.name}" not in text)
    check("nothing is sent by itself", "Final plan" not in json.dumps(desk.api("messages?channel=ideas&limit=50")))
    desk.js("document.querySelector('#input').value = ''")

    # --- Out of the list ---
    desk.js("switchChannel('general')")
    open_past_session(desk)
    desk.click((f"{MODAL} button", "Remove…"))
    check("it asks once and says what stays", "stays in the chat" in desk.text(f"{MODAL} .session-sure"), desk.text(f"{MODAL} .session-manage"))
    desk.click((f"{MODAL} button", "Remove"))
    desk.wait("!document.querySelector('.session-dock-past')", "gone from the list")
    check("also on the server, the card stays in the chat", desk.api("sessions/past?channel=general") == [] and
          desk.js("[...document.querySelectorAll('.session-result-card')].some(c => c.checkVisibility({visibilityProperty: true}) && c.innerText.includes('Final plan'))"))

    # --- Deleting the channel of a running session ---
    desk.js("switchChannel('ideas')")
    desk.api("sessions/start", "POST", dict(template_id="planning", channel="ideas", cast=dict(planner=claude.name, challenger=codex.name, synthesiser=claude.name), started_by="user"))
    desk.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'ideas'}))")
    desk.until(lambda: desk.api("sessions/active-all") == [], "its session ends with it")
    refused = desk.js("fetch('/api/sessions/start', {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: JSON.stringify({template_id: 'planning', channel: 'general', cast: {planner: 'x'}, setup: {}})}).then(r => r.status)")
    check("a role without anybody is refused", refused == 400, refused)
    for width in (1280, 375):
        room.resize(width, 740)
        time.sleep(.3)
        desk.js("showSessionLauncher(); document.querySelector('.session-tmpl-card').click(); document.querySelector('.session-more').open = true")
        desk.js(AUDIT)
        bad = desk.js(f"__audit('{MODAL}')")
        check(f"the window fits at {width}", not bad, bad)
        desk.key("Escape")
    check("no errors on the page", not desk.js("__errors.length"), desk.js("__errors"))
print("all passed")
