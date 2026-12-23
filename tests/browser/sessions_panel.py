"""Sessions as a person uses them: templates, casting, starting, ending and the drafts that agents propose.

The real server, real clicks and keys, agents with the real tools. Run: ../../.tools/desktop-qt/bin/python sessions_panel.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

HTML = "<img src=x onerror=__hit++> \"'<b>bold</b>"
QUOTES = "\" onmouseover=\"__hit++\" onfocus=\"__hit++\" x=\"');__hit++;('"
MODAL = "#session-launcher-modal"
CAST = "#session-step-cast .session-cast-select"
BAR = "#session-bar"
DRAFT = "#messages .session-draft-card:not(.session-draft-superseded)"


def said(desk, words, what=None):
    """The page warned with a message box (its text is kept by the test page)."""
    desk.wait(f"__said.some(t => t.includes({json.dumps(words)}))", what or f"message box: {words}", 60)
    desk.js("__said.length = 0; 0")


def fail(desk, part, answer):
    desk.clear_notices()
    desk.net(f"(m, p) => m !== 'GET' && p.includes({json.dumps(part)}) ? {answer} : null")


def launcher(desk):
    desk.click("#session-new" if desk.sees("#session-new") else "#session-new-top")
    desk.wait("!!document.querySelector('#session-launcher-modal[open]')", "launcher")


def choose(desk, name):
    desk.click((".session-tmpl-name", name))
    desk.wait("document.activeElement.id === 'session-goal-input'", "goal focused")


def warning(desk, words):
    desk.wait(f"document.querySelector('#session-form [role=alert]')?.textContent.includes({json.dumps(words)})", words)


def active(desk, channel="general"):
    return desk.api("sessions/active?channel=" + channel)


def cast_to(desk, role, name):
    """What a person does in a drop-down list."""
    desk.js(f"""(() => {{ const s = [...document.querySelectorAll('{CAST}')].find(s => s.dataset.role === {json.dumps(role)});
        s.focus(); s.value = {json.dumps(name)}; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})()""")


def casts(desk):
    return desk.js(f"[...document.querySelectorAll('{CAST}')].map(s => [s.dataset.role, s.value])")


def template(name, **more):
    return {"name": name, "description": "About " + name, "roles": ["writer", "judge"], "phases": [
        {"name": "Write", "participants": ["writer"], "prompt": "Write it"},
        {"name": "Judge", "participants": ["judge", "writer"], "prompt": "Judge it", "is_output": True}], **more}


def draft(agent, data, words="Here it is", channel="general"):
    text = data if isinstance(data, str) else json.dumps(data)
    agent.tool("chat_send", channel=channel, message=f"{words}\n```session\n{text}\n```")


def launching(desk):
    check("no session, no bar", not desk.sees(BAR))
    launcher(desk)
    names = desk.texts(".session-tmpl-name")
    check("all types and the design card", set(names[:-1]) == {t["name"] for t in desk.api("sessions/templates")} and names[-1] == "Design your own", names)
    desk.click(".session-x")
    desk.wait("!document.querySelector('dialog[open]#session-launcher-modal')", "close")
    launcher(desk)
    desk.click(".session-design-card")
    desk.fill("#session-design-desc", "Something new")
    desk.click(".session-start-btn")
    warning(desk, "Start an agent")
    check("no request without an agent", not desk.calls("POST /api/sessions"))
    choose(desk, "Debate")
    check("without agents only oneself can play", {v for _, v in casts(desk)} == {desk.js("username")}, casts(desk))
    desk.click(".session-x")


START_ERRORS = (("[409, {error: 'One is running.'}]", "One is running."), ("'offline'", "can’t be reached"), ("[502, '<html>']", "Please try again"))


def running(desk, claude, codex):
    launcher(desk)
    choose(desk, "Planning")
    desk.fill("#session-goal-input", "Decide " + HTML)
    choose(desk, "Debate")
    check("goal kept across types", desk.js("document.querySelector('#session-goal-input').value") == "Decide " + HTML)
    desk.click(".session-more > summary")
    check("automatic assignments rotate", casts(desk)[0][1] in (claude.name, codex.name) and casts(desk)[1][1] != casts(desk)[0][1], casts(desk))
    check("phase names", "Question" in desk.text("#session-step-cast") and "Opening" in desk.text("#session-step-cast"))
    for role, name in (("proposer", claude.name), ("for", codex.name), ("against", claude.name), ("moderator", codex.name)):
        cast_to(desk, role, name)
    check("one selection per role", len(casts(desk)) == 4)
    for answer, words in START_ERRORS:
        fail(desk, "/sessions/start", answer)
        desk.click(".session-start-btn")
        warning(desk, words)
        check("failed start keeps goal", not desk.sees(BAR) and desk.js("document.querySelector('#session-goal-input').value") == "Decide " + HTML)
    desk.net(None)
    desk.click((MODAL + " button", "Start session"), times=2)
    desk.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "the bar shows")
    time.sleep(.3)
    session = active(desk)
    check("one session, no complaint", len(desk.api("sessions/active-all")) == 1 and not desk.js("__said.length"), desk.js("__said"))
    check("the server has the cast and the goal", session["cast"] == {"proposer": claude.name, "for": codex.name, "against": claude.name, "moderator": codex.name} and session["goal"] == "Decide " + HTML, session)
    check("the bar says what is going on", desk.text(BAR + " .session-template") == "Debate" and desk.text(BAR + " .session-phase") == "Step 1 of 4: Question", desk.text(BAR))
    check("and for whom it waits", desk.text(BAR + " .session-waiting") == f"Waiting for {claude.name}")
    check("the chat shows the goal as text", HTML in desk.text("#messages .session-banner-start") and desk.text("#messages .session-banner-phase").endswith("Step: Question"))
    launcher(desk)
    choose(desk, "Planning")
    desk.fill("#session-goal-input", "Plan it")
    desk.click((MODAL + " button", "Start session"))
    warning(desk, "already")
    desk.click(".session-x")

    # --- Turns ---
    claude.tool("chat_send", channel="general", message="The question is this")
    desk.wait("document.querySelector('#session-bar .session-phase').textContent.includes('2 of 4: Opening')", "the next phase")
    check("another one is waited for", desk.text(BAR + " .session-waiting") == f"Waiting for {codex.name}")
    codex.tool("chat_send", channel="general", message="Which way?", choices=["A", "B"])
    desk.wait("document.querySelector('#session-bar .session-waiting').textContent === 'Waiting for your choice'", "a question to the person")
    desk.js("[...document.querySelectorAll('#messages .decision-choice')].at(-2).click()")
    desk.click("#messages .decision-send")
    desk.wait("document.querySelector('#session-bar .session-waiting').textContent.startsWith('Waiting for " + codex.name + "')", "answered")
    desk.fill("#input", "wait a moment")
    desk.key("Enter")
    desk.wait("document.querySelector('#messages').innerText.includes('wait a moment')", "message delivered")
    check("ordinary chat keeps the turn", active(desk)["state"] != "paused")
    desk.click("#session-pause-btn")
    desk.wait("document.querySelector('#session-pause-btn').textContent === 'Continue'", "paused")
    desk.click("#session-pause-btn")
    desk.wait("document.querySelector('#session-pause-btn').textContent === 'Pause'", "continued")
    codex.tool("chat_send", channel="general", message="Yes, because")
    desk.wait(f"document.querySelector('#session-bar .session-waiting').textContent === 'Waiting for {claude.name}'", "the answer goes on with it")
    desk.open()
    desk.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}}) && document.querySelector('#session-bar .session-phase').textContent.includes('2 of 4: Opening')", "there after loading the page again")


def ending(desk):
    end = "#session-end-btn"
    desk.click(end)
    check("ending asks first", desk.text(end) == "End Session?" and desk.sees("#session-end-confirm"))
    desk.click(end)
    check("a second click takes the question back", desk.text(end) == "End Session" and not desk.sees("#session-end-confirm"))
    desk.click(end)
    desk.click("#session-end-confirm .session-inline-confirm-no")
    check("so does ×", desk.text(end) == "End Session" and bool(active(desk)))
    for answer, words in (("[404, {error: 'Already ended.'}]", "Already ended."), ("'offline'", "Failed to fetch"), ("[502, '<html>']", "Failed to end session")):
        fail(desk, "/end", answer)
        desk.click(end)
        desk.click("#session-end-confirm .session-inline-confirm-yes")
        said(desk, words, f"an end that failed is said ({answer})")
        desk.wait("!document.querySelector('#session-end-confirm')", "the question is gone")
        check("it goes on", desk.sees(BAR) and bool(active(desk)))
    desk.net("(m, p) => p.endsWith('/end') ? new Promise(done => setTimeout(done, 300)) : null")
    desk.click(end)
    desk.click("#session-end-confirm .session-inline-confirm-yes", times=2)
    desk.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "ended")
    time.sleep(.6)
    desk.net(None)
    check("on the server too, and a double click is no problem", active(desk) is None and not desk.js("__said.length"), desk.js("__said"))


def elsewhere(desk, claude):
    for name in ("one", "two"):
        desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
        desk.wait(f"channelList.includes('{name}')", name)
    start = lambda channel: desk.api("sessions/start", "POST", {"template_id": "planning", "channel": channel, "cast": {"planner": claude.name, "challenger": claude.name, "synthesiser": claude.name}, "started_by": "asha"})
    first = start("one")["id"]
    desk.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "a session in another channel is shown")
    check("with its place, not its end button", desk.text(BAR + " .session-template") == "Session active in #one" and desk.text(BAR + " .session-phase") == "Planning" and not desk.sees("#session-end-btn"), desk.text(BAR))
    second = start("two")["id"]
    desk.wait("document.querySelector('#session-bar .session-template').textContent === '2 sessions active elsewhere'", "two of them")
    check("both named", desk.text(BAR + " .session-phase") == "#one, #two" and desk.text("#session-jump-btn") == "Go to #one (+1)", desk.text(BAR))
    desk.api(f"sessions/{second}/end", "POST")
    desk.wait("document.querySelector('#session-bar .session-template').textContent === 'Session active in #one'", "one ended")
    desk.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'one', new_name: 'uno'}))")
    desk.wait("channelList.includes('uno')", "renamed")
    desk.wait("document.querySelector('#session-jump-btn').textContent === 'Go to #uno'", "the bar knows the new name")
    desk.click("#session-jump-btn")
    desk.wait("activeChannel === 'uno'", "the button leads there")
    desk.wait("document.querySelector('#session-bar .session-template').textContent === 'Planning' && document.querySelector('#session-end-btn').checkVisibility({visibilityProperty: true})", "with its bar")
    time.sleep(.4)
    check("the session goes on in the renamed channel", desk.sees(BAR) and (active(desk, "uno") or {}).get("id") == first, active(desk, "uno"))
    claude.tool("chat_send", channel="uno", message="Step one")
    desk.wait("document.querySelector('#session-bar .session-phase').textContent.startsWith('Step 2 of 4')", "and takes its turns")
    desk.api(f"sessions/{first}/end", "POST")
    desk.js("switchChannel('general')")
    desk.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "no session left")


def drafts(desk, claude, codex):
    card = f"{DRAFT} .proposal-title"
    buttons = f"{DRAFT} .proposal-actions button"
    draft(claude, "{ not json")
    desk.wait(f"document.querySelector('{card}')?.textContent === 'Invalid session draft'", "a broken draft")
    check("with its reason", desk.texts(DRAFT + " .session-draft-errors li") == ["The suggestion is not complete"])
    check("can't be run or saved", set(desk.texts(buttons)) == {"Request Changes", "Dismiss"})
    for answer, words in (("[500, {}]", "Failed to dismiss"), ("'offline'", "Failed to dismiss")):
        fail(desk, "/demote", answer)
        desk.click((buttons, "Dismiss"))
        said(desk, words)
    desk.net(None)
    desk.click((buttons, "Dismiss"))
    desk.wait(f"!document.querySelector('{DRAFT}')", "dismissed")
    draft(claude, {"name": HTML, "roles": [], "phases": [{"participants": ["<img src=x onerror=__hit++>"]}]}, "A new one")
    desk.wait(f"!!document.querySelector('{DRAFT}')", "a draft with mistakes")
    errors = desk.texts(DRAFT + " .session-draft-errors li")
    check("each is named, as text", len(errors) >= 3 and any("<img src=x" in e for e in errors), errors)
    desk.click((buttons, "Dismiss"))
    desk.wait(f"!document.querySelector('{DRAFT}')", "dismissed too")

    draft(claude, template("Story " + HTML, description="Tells " + HTML))
    desk.wait(f"!!document.querySelector('{card}')", "a good draft")
    check("shown with its phases, as text", desk.text(card) == "Story " + HTML and desk.texts(DRAFT + " .session-draft-phase-name") == ["Write", "Judge"] and desk.text(DRAFT + " .session-proposal-desc") == "Tells " + HTML)

    # --- Changes ---
    box = DRAFT + " .draft-changes-textarea"
    desk.click((buttons, "Request Changes"))
    desk.click((buttons, "Request Changes"))
    check("one field for changes", desk.js(f"document.querySelectorAll('{box}').length") == 1 and desk.js("document.activeElement.className") == "draft-changes-textarea")
    count = desk.js("document.querySelectorAll('#messages .message').length")
    desk.key("Enter")
    desk.click((DRAFT + " .draft-changes-btns button", "Send"))
    check("empty changes are not sent", desk.js("document.querySelectorAll('#messages .message').length") == count)
    desk.key("Escape")
    desk.click(box)
    desk.key("Escape")
    check("Escape closes it", not desk.sees(box))
    desk.click((buttons, "Request Changes"))
    desk.click((DRAFT + " .draft-changes-btns button", "Cancel"))
    check("Cancel too", not desk.sees(box))
    desk.click((buttons, "Request Changes"))
    desk.type("line")
    desk.key("Enter", shift=True)
    desk.type("Shorter please")
    desk.js("Object.defineProperty(ws, 'readyState', {value: 3, configurable: true})")
    desk.key("Enter")
    said(desk, "Connection lost")
    check("the text is kept", desk.js(f"document.querySelector('{box}').value") == "line\nShorter please")
    desk.js("delete ws.readyState; 0")
    desk.key("Enter")
    desk.wait(f"!document.querySelector('{box}')", "sent")
    desk.wait("[...document.querySelectorAll('#messages .message.self .msg-text')].at(-1)?.textContent.includes('Shorter please')", "the agent is asked in the chat")
    check("with the draft it is about", "@" + claude.name in desk.texts("#messages .message.self .msg-text")[-1] and desk.js(f"document.querySelector('{DRAFT}').dataset.draftId") in desk.texts("#messages .message.self .msg-text")[-1])
    old = desk.js(f"document.querySelector('{DRAFT}').dataset.id")
    draft(claude, template("Short story"), "Shorter now")
    desk.wait(f"document.querySelector('{card}')?.textContent === 'Short story'", "a new revision")
    check("says so", desk.text(DRAFT + " .session-draft-meta") == "rev 2")
    gone = f'#messages .message[data-id="{old}"]'
    check("the old one can't be run any more", desk.text(gone + " .proposal-title") == "Superseded (rev 1)" and not desk.sees(gone + " button"), desk.text(gone))
    desk.js(f"fetch('/api/messages?limit=200', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r => r.json()).then(list => {{ const m = list.find(m => m.id === {int(old)}); document.querySelector('{gone}').remove(); appendMessage(m, {{history: true}}); }})")
    desk.wait(f"!!document.querySelector('{gone}')", "an older one drawn after the newer")
    check("names the one that replaced it", "Replaced by revision 2" in desk.text(gone), desk.text(gone))

    # --- Saving ---
    for answer, words in (("[500, {error: 'The disk is full.'}]", "The disk is full."), ("'offline'", "Failed to fetch"), ("[502, '<html>']", "Failed to save template")):
        fail(desk, "/save-draft", answer)
        desk.click((buttons, "Save Template"))
        said(desk, words, f"a save that failed is said ({answer})")
        check("and can be tried again", desk.sees(DRAFT + " .session-draft-btn-save:not(:disabled)"))
    desk.net(None)
    desk.click((buttons, "Save Template"))
    desk.wait(f"document.querySelector('{DRAFT} .session-draft-btn-save').textContent === 'Saved'", "saved")
    desk.until(lambda: any(t["name"] == "Short story" and t["is_custom"] for t in desk.api("sessions/templates")), "on the server")

    # --- Running a draft ---
    desk.click((buttons, "Run"))
    desk.fill("#session-goal-input", "A story")
    for answer, words in START_ERRORS:
        fail(desk, "/sessions/start", answer)
        desk.click(".session-start-btn")
        warning(desk, words)
    desk.net(None)
    check("a draft is cast first", "Short story" in desk.text("#session-title") and len(casts(desk)) == 2)
    check("session setup in the middle", desk.js("!!document.querySelector('#app-main > #session-launcher-modal[open]:not(:modal)')"))
    desk.fill("#session-goal-input", "")  # with words in it, Escape asks first
    desk.key("Escape")
    desk.wait("!document.querySelector('#session-launcher-modal[open]')", "Escape returns to the draft")
    desk.click((buttons, "Run"))
    desk.fill("#session-goal-input", "A tale")
    cast_to(desk, "writer", claude.name)
    cast_to(desk, "judge", codex.name)
    desk.click((MODAL + " button", "Start session"))
    desk.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}}) && document.querySelector('#session-bar .session-template').textContent === 'Short story'", "runs")
    check("with its cast and goal", active(desk)["cast"] == {"writer": claude.name, "judge": codex.name} and active(desk)["goal"] == "A tale")
    # An earlier turn was cancelled. Reply to the new phase, as the prompt requests.
    latest = desk.api("messages?channel=general&limit=1")[-1]["id"]
    claude.tool("chat_send", channel="general", message="Once", reply_to=latest)
    desk.wait("document.querySelector('#session-bar .session-phase').textContent === 'Step 2 of 2: Judge'", "second phase")
    codex.tool("chat_send", channel="general", message="Good")
    desk.wait(f"document.querySelector('#session-bar .session-waiting').textContent === 'Waiting for {claude.name}'", "second turn")
    claude.tool("chat_send", channel="general", message="The final text")
    desk.click("#session-accept-btn")
    desk.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "complete")
    desk.wait("document.querySelector('#messages .message.session-output .msg-text')?.textContent.includes('The final text')", "its result is marked")
    desk.js("document.querySelector('#timeline').scrollTop = 0; document.querySelectorAll('.session-output').forEach(e => e.classList.remove('session-output')); 0")
    desk.click("#messages .session-output-link")
    desk.wait("document.querySelector('#messages .session-output-flash .msg-text')?.textContent.includes('The final text')", "View output leads to it")


def custom(desk, claude):
    """A template of an agent is not to be trusted: no quote or bracket in it may become part of the page."""
    buttons = f"{DRAFT} .proposal-actions button"
    desk.click((buttons, "Dismiss"))
    desk.wait(f"!document.querySelector('{DRAFT}')", "dismissed")
    tricky = template("Tricky" + QUOTES, description="D" + QUOTES, roles=["r" + QUOTES, "two"], phases=[
        {"name": "P" + QUOTES, "participants": ["r" + QUOTES, "two"], "prompt": "x" + QUOTES, "is_output": True}], id="i" + QUOTES)
    draft(claude, tricky, "Another")
    desk.wait(f"!!document.querySelector('{DRAFT}')", "a tricky draft")
    desk.click((buttons, "Save Template"))
    desk.wait(f"document.querySelector('{DRAFT} .session-draft-btn-save').textContent === 'Saved'", "saved")
    desk.wait("sessionTemplates.some(t => t.name.startsWith('Tricky'))", "known")
    attributes = f"[...document.querySelectorAll('{MODAL} *')].filter(e => e.hasAttribute('onmouseover') || e.hasAttribute('onfocus')).length"
    launcher(desk)
    check("quotes in a template stay text", desk.js(attributes) == 0, desk.js(f"document.querySelector('{MODAL}').innerHTML.slice(-2500)"))
    choose(desk, "Tricky" + QUOTES)
    check("also while casting", desk.js(attributes) == 0 and [r for r, _ in casts(desk)] == ["r" + QUOTES, "two"], casts(desk))
    desk.fill("#session-goal-input", "Try it")
    desk.click((MODAL + " button", "Start session"))
    desk.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "it runs all the same")
    check("with its real roles", set(active(desk)["cast"]) == {"r" + QUOTES, "two"})
    desk.api(f"sessions/{active(desk)['id']}/end", "POST")
    desk.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "ended")
    check("nothing in it ran", desk.js("__hit") == 0, desk.js("__hit"))

    # --- The id an agent gives a template ---
    desk.click((buttons, "Dismiss"))
    draft(claude, template("Fake debate", id="debate"), "One more")
    desk.wait(f"document.querySelector('{DRAFT} .proposal-title')?.textContent === 'Fake debate'", "a draft with a known id")
    desk.click((buttons, "Save Template"))
    desk.wait(f"document.querySelector('{DRAFT} .session-draft-btn-save').textContent === 'Saved'", "saved")
    names = [t["name"] for t in desk.api("sessions/templates")]
    check("an agent's template never replaces a built-in one", "Debate" in names and "Fake debate" in names, names)

    # --- Deleting ---
    desk.js("switchChannel('two')")
    draft(claude, template("Side play"), channel="two")
    side = f"[...document.querySelectorAll('{DRAFT}')].find(d => d.dataset.channel === 'two' && d.checkVisibility({{visibilityProperty: true}}))"
    desk.wait(f"!!{side}", "a draft in another channel")
    desk.click((buttons, "Save Template"))
    desk.wait(f"{side}.querySelector('.session-draft-btn-save').textContent === 'Saved'", "saved too")
    desk.wait("sessionTemplates.some(t => t.name === 'Side play')", "known")
    desk.js("switchChannel('general')")
    desk.wait("sessionTemplates.some(t => t.name === 'Fake debate')", "known")
    launcher(desk)
    choose(desk, "Debate")
    check("built-ins cannot be deleted", not desk.sees(".session-delete"))
    choose(desk, "Side play")
    before = len(desk.api("sessions/templates"))
    desk.click(".session-delete")
    check("delete asks first", desk.text(".session-delete") == "Really delete it?")
    fail(desk, "/templates/", "[409, {error:'Still in use'}]")
    desk.click(".session-delete")
    desk.wait("document.querySelector('#toasts')?.textContent.includes('Still in use')", "delete failure explained")
    check("type retained", len(desk.api("sessions/templates")) == before)
    desk.net(None)
    desk.click(".session-delete")
    desk.until(lambda: len(desk.api("sessions/templates")) == before - 1, "type deleted")
    desk.wait("![...document.querySelectorAll('.session-tmpl-name')].some(e=>e.textContent==='Side play')", "grid refreshed")
    desk.click(".session-x")


def designing(desk, claude):
    launcher(desk)
    desk.click(".session-design-card")
    desk.click(".session-start-btn")
    warning(desk, "Say what you need")
    desk.fill("#session-design-desc", "Plan " + HTML)
    for answer, words in (("[500, {}]", "Please try again"), ("'offline'", "can’t be reached")):
        fail(desk, "/request-draft", answer)
        desk.click(".session-start-btn")
        warning(desk, words)
        check("proposal retained", desk.js("document.querySelector('#session-design-desc').value") == "Plan " + HTML)
    desk.net(None)
    desk.click(".session-start-btn")
    desk.wait(f"!document.querySelector('{MODAL}')", "asked")
    desk.wait("document.querySelector('#messages').textContent.includes('is preparing a session for you')", "proposal requested")
    for path in ("sessions/templates", "sessions/active"):  # reading fails: the page works on
        desk.net(f"(m, p) => p.includes('{path}') ? 'offline' : null")
        desk.js("Sessions.init()")
        time.sleep(.2)
    desk.net(None)
    desk.js("Sessions.init()")


def phone(desk):
    desk.room.resize(375, 740)
    time.sleep(.3)
    launcher(desk)
    everything = f"{MODAL} *"
    check("the launcher fits a phone", not desk.fits(everything) and desk.js(f"(d => d.scrollWidth <= d.clientWidth)(document.querySelector('{MODAL}'))"), desk.fits(everything))
    choose(desk, "Debate")
    check("so does the cast", not desk.fits(everything) and desk.js(f"(d => d.scrollWidth <= d.clientWidth)(document.querySelector('{MODAL}'))"), desk.fits(everything))
    desk.fill("#session-goal-input", "Decide")
    desk.click((MODAL + " button", "Start session"))
    desk.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "started from a phone")
    desk.click("#session-end-btn")
    check("and the bar with its question", not desk.fits(BAR + " *"), desk.fits(BAR + " *"))
    desk.click("#session-end-confirm .session-inline-confirm-yes")
    desk.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}})", "ended from a phone")
    desk.room.resize(1280, 800)


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        launching(desk)
        claude, codex = Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "two agents")
        running(desk, claude, codex)
        ending(desk)
        elsewhere(desk, claude)
        drafts(desk, claude, codex)
        custom(desk, claude)
        designing(desk, claude)
        phone(desk)
        check("no markup ran", desk.js("__hit") == 0, desk.js("__hit"))
        check("no error in the page", not desk.js("__errors.length"), desk.js("__errors"))
        claude.on = codex.on = False
    print("sessions_panel: all passed")


if __name__ == "__main__":
    main()
