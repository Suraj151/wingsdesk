"""Every way one person can start and finish the everyday things, from a window where nothing is open yet.

Real clicks and keys only. Two channels of this computer are used at once, so that mix-ups show. What another window or
an agent does must appear by itself wherever it is listed. A failed way does not stop the others (see workflow_tools).
Run: ../../.tools/desktop-qt/bin/python workflows.py [--only WORDS,WORDS] [--shots FOLDER]
"""
import json
import time
from types import SimpleNamespace

from job_review import verify_job
from live_harness import LiveRoom
from panel_tools import Agent
from workflow_tools import User, run, same, way

MESSAGE, START, WORK, RULE, SESSION, SCHEDULE, FIND, SETTINGS = ("Send a message to an agent", "Start a job", "Work on a job", "Rules",
                                                                 "Sessions", "Schedules", "Find something", "Settings")
INJOB = "#jobs-conv-input-text"
MENU = "#mention-menu:not(.hidden) .mention-item"


# --- what the tests need to know about the other side ---

def asked(w, name):
    """How often an agent's terminal was told to look."""
    queue = w.room.tmp / "data" / f"{name}_queue.jsonl"
    return len(queue.read_text().splitlines()) if queue.exists() else 0


def is_asked(w, names, act):
    """`act` asks exactly these agents."""
    before = {n: asked(w, n) for n in ("claude", "codex")}
    act()
    for _ in range(60):
        now = {n for n in before if asked(w, n) > before[n]}
        if now == set(names):
            break
        time.sleep(.05)
    time.sleep(.3)
    same("agents asked", {n for n in before if asked(w, n) > before[n]}, set(names))


def job_by_other(w, title, channel="general", status="done"):
    """A job made in another window."""
    job = w.user.api("jobs", "POST", {"title": title, "channel": channel, "created_by": "asha"})["id"]
    if status != "done":
        w.user.api(f"jobs/{job}", "PATCH", {"status": status})
    return job


def rule_by_other(w, text, channel="general", *moves):
    rule = w.user.api("rules", "POST", {"action": "propose", "text": text, "channel": channel})["id"]
    for action in moves:
        w.user.api("rules", "POST", {"action": action, "id": rule})
    return rule


def listed_job(w, title, what="job"):
    """In the left panel and in the # list, without a click or a reload."""
    u = w.user
    u.shows("job", title, what)
    assert ("Job", title) in u.tags(title.split()[0]), f"# list: {what}"


def message_to(w, text):
    """The newest message of this person, as the server has it."""
    for _ in range(60):
        found = [m for m in w.user.api("messages?limit=200") if text in m["text"] and m["sender"] == w.user.js("username")]
        if found:
            return found[-1]
        time.sleep(.05)
    raise AssertionError(f"not sent: {text}")


def everyone(u):
    """A message without a name goes to all again."""
    same("who gets it", u.to(), "Everyone")


# --- Send a message to an agent ---

@way(MESSAGE, "type @, pick with the keyboard, send with Enter")
def _(w):
    u = w.user
    u.write("@cl")
    u.wait(f"document.querySelectorAll('{MENU}').length === 1", "the @ list")
    u.key("Tab")
    u.type("by the keyboard")
    same("To", u.to(), "Claude")
    is_asked(w, ["claude"], lambda: u.key("Enter"))
    u.chat("by the keyboard")
    same("the box is empty", u.js("document.querySelector('#input').value"), "")


@way(MESSAGE, "type @, click a name, send with the button")
def _(w):
    u = w.user
    u.write("@")
    u.wait(f"document.querySelectorAll('{MENU}').length >= 2", "the @ list")
    u.click((MENU, "Codex"))
    u.type("by the mouse")
    is_asked(w, ["codex"], lambda: u.click("#send"))
    u.chat("by the mouse")


@way(MESSAGE, "reply to an agent, and Escape takes the reply back")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="Shall I go on?")
    u.chat("Shall I go on?")
    row = u.message("Shall I go on?")
    u.hover(row)
    u.click(row + " .reply-btn")
    same("To", u.to(), "Codex")
    u.key("Escape")
    same("Escape: To", u.to(), "Everyone")
    u.hover(row)
    u.click(row + " .reply-btn")
    u.type("yes go on")
    is_asked(w, ["codex"], lambda: u.key("Enter"))
    assert message_to(w, "yes go on").get("reply_to") is not None, "the reply belongs to its message"
    same("the next message is for", u.to(), "Everyone")


@way(MESSAGE, "nobody chosen: everyone is asked")
def _(w):
    is_asked(w, ["claude", "codex"], lambda: w.user.send("hello all of you"))


@way(MESSAGE, "what is typed for one channel stays there")
def _(w):
    u = w.user
    u.write("for general only")
    u.switch("side")
    same("an empty box in the other channel", u.js("document.querySelector('#input').value"), "")
    u.send("this is for side")
    u.chat("this is for side")
    u.switch("general")
    same("the draft waits", u.js("document.querySelector('#input').value"), "for general only")
    assert "this is for side" not in " ".join(u.rows()), "a message of the other channel"
    u.start()
    same("the draft survives loading the page again", u.js("document.querySelector('#input').value"), "for general only")
    u.clear_box()


@way(MESSAGE, "the server is away and comes back")
def _(w):
    u = w.user
    def meanwhile():
        u.write("written while away")
        u.key("Enter")
        u.wait("document.querySelector('#attachment-status').textContent.includes('not been sent')", "it says that nothing was sent")
        assert u.sees("#connection-notice"), "the lost connection is said"
        same("the text is kept", u.js("document.querySelector('#input').value"), "written while away")
    u.drop_line(meanwhile)
    u.wait("!document.querySelector('#connection-notice').checkVisibility({visibilityProperty: true})", "the notice goes away")
    is_asked(w, ["claude", "codex"], lambda: u.key("Enter"))
    u.chat("written while away")
    same("“Press Send” goes away once it was sent", u.text("#attachment-status") or "", "")


@way(MESSAGE, "the agents stop, a message reaches nobody, the Ask button when one is back")
def _(w):
    u = w.user
    everyone(u)
    for agent in (w.claude, w.codex):
        agent.on = False
        w.room.post(f"/api/deregister/{agent.name}", {}, agent.token)
    u.wait("!Recipients.current('').names.length && document.querySelector('#recipients-note').hidden", "no default recipient label after agents stop")
    u.send("who can look at this")
    u.chat("who can look at this")
    row = u.message("who can look at this")
    u.wait(f"document.querySelector(\"{row}\").innerText.includes('No agent was asked. None is running.')", "it says so")
    time.sleep(30.5)  # an agent's name is kept for it this long
    w.mend()
    u.wait("Recipients.current('').names.length === 2", "they are offered again by themselves")
    is_asked(w, ["codex"], lambda: u.click((row + " .ask-btn", "Ask Codex")))
    u.wait(f"document.querySelector(\"{row}\").innerText.includes('Asked Codex')", "the line changes")
    everyone(u)


@way(MESSAGE, "in a narrow window")
def _(w):
    u = w.user
    u.phone()
    u.write("@cl")
    u.wait(f"document.querySelectorAll('{MENU}').length === 1", "the @ list")
    u.click(MENU)
    u.type("from a phone")
    is_asked(w, ["claude"], lambda: u.click("#send"))
    u.chat("from a phone")
    same("nothing sticks out", u.fits("footer *, #messages .message *"), [])
    u.desktop()


# --- Start a job ---

def create_form(u, title, body=""):
    u.wait("document.activeElement.className === 'job-create-title'", "the form, ready to type")
    u.type(title)
    if body:
        u.key("Enter")
        u.type(body)
    u.click(("#jobs-list .create-btn", "Create"))
    u.wait("!document.querySelector('#jobs-list .job-create-form')", "created")


@way(START, "the + in the left panel")
def _(w):
    u = w.user
    u.plus("job")
    create_form(u, "Plus job", "From the left")
    u.leave()
    listed_job(w, "Plus job")
    u.switch("side")
    u.hides("job", "Plus job", "not in the other channel")
    assert ("Job", "Plus job") not in u.tags("Plus"), "nor in its # list"
    u.switch("general")
    u.start()
    listed_job(w, "Plus job", "after loading the page again")


@way(START, "All jobs, + New job")
def _(w):
    u = w.user
    u.switch("side")
    u.page("job")
    u.click("#jobs-panel .jobs-create-btn")
    create_form(u, "Page job")
    u.wait("[...document.querySelectorAll('#jobs-list .job-title')].some(e => e.textContent.trim() === 'Page job')", "on the page")
    u.leave()
    listed_job(w, "Page job")
    u.switch("general")
    u.hides("job", "Page job", "not in the other channel")


@way(START, "cancelled, and refused by the server")
def _(w):
    u = w.user
    before = len(u.api("jobs"))
    u.plus("job")
    u.type("Never")
    u.click(("#jobs-list .cancel-btn", "Cancel"))
    u.leave()
    u.plus("job")
    u.type("Kept words")
    u.net("(m, p) => m === 'POST' && p === '/api/jobs' ? [500, {error: 'The disk is full.'}] : null")
    u.click(("#jobs-list .create-btn", "Create"))
    u.told("The disk is full.")
    same("the words stay", u.js("document.querySelector('#jobs-list .job-create-title').value"), "Kept words")
    u.net(None)
    u.click(("#jobs-list .create-btn", "Create"))
    u.wait("!document.querySelector('#jobs-list .job-create-form')", "created the second time")
    u.leave()
    same("one job more", len(u.api("jobs")), before + 1)
    u.clear_notices()


@way(START, "an agent proposes one: Accept")
def _(w):
    u = w.user
    w.claude.tool("chat_propose_job", title="Proposed job", body="As discussed", channel="general")
    u.chat("Proposed job")
    card = u.message("Proposed job")
    u.click((card + " button", "Accept"))
    u.wait("document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true}) && document.querySelector('#jobs-conv-title').textContent === 'Proposed job'", "the job opens")
    u.leave()
    assert "Accepted" in u.text(card), u.text(card)
    listed_job(w, "Proposed job")
    u.start()
    assert "Accepted" in u.text(u.message("Proposed job").replace("data-id", "data-id")) or "New job" in u.text(u.message("Proposed job")), "still accepted after loading again"
    buttons = u.js("[...document.querySelectorAll('#messages .proposal-accept')].filter(b => b.checkVisibility({visibilityProperty: true}) && b.closest('.message').innerText.includes('Proposed job')).length")
    same("no second Accept", buttons, 0)


@way(START, "an agent proposes one: Request changes and Dismiss")
def _(w):
    u = w.user
    w.claude.tool("chat_propose_job", title="Vague job", body="Something", channel="general")
    u.chat("Vague job")
    u.click((u.message("Vague job") + " button", "Request Changes"))
    u.wait("document.querySelector('#recipients-names').textContent === 'Claude'", "a reply to the agent")
    u.type("what exactly")
    is_asked(w, ["claude"], lambda: u.key("Enter"))
    w.claude.tool("chat_propose_job", title="Useless job", body="Nothing", channel="general")
    u.chat("Useless job")
    u.click((u.message("Useless job") + " button", "Dismiss"))
    u.wait("![...document.querySelectorAll('#messages .proposal-accept')].some(b => b.checkVisibility({visibilityProperty: true}) && b.closest('.message').innerText.includes('Useless job'))", "dismissed")
    assert not any(j["title"] in ("Vague job", "Useless job") for j in u.api("jobs")), "no job was made"


@way(START, "all buttons of a proposal can be reached in a narrow window")
def _(w):
    u = w.user
    w.claude.tool("chat_propose_job", title="Narrow job", body="Small screen", channel="general")
    u.chat("Narrow job")
    u.phone()
    card = u.message("Narrow job")
    over = u.js(f"(() => {{ const c = document.querySelector(\"{card} .proposal-card\").getBoundingClientRect(); return [...document.querySelectorAll(\"{card} button\")].filter(b => b.getBoundingClientRect().right > c.right + 1).map(b => b.textContent); }})()")
    same("buttons past the edge of the card", over, [])
    u.click((card + " button", "Dismiss"))
    u.desktop()


@way(START, "Convert to job on a message")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="The login button does nothing")
    u.chat("The login button does nothing")
    row = u.message("The login button does nothing")
    u.hover(row)
    u.click(row + " .convert-job-pill")
    u.click((".convert-job-dialog button", "Cancel"))
    u.wait("!document.querySelector('.convert-job-dialog').checkVisibility({visibilityProperty: true})", "cancelled")
    u.hover(row)
    u.click(row + " .convert-job-pill")
    is_asked(w, ["codex"], lambda: u.click((".convert-job-dialog button", "Convert")))
    u.chat("to create a job card")


@way(START, "Convert to job when the agent can't be asked")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="The logout button as well")
    u.chat("The logout button as well")
    row = u.message("The logout button as well")
    for answer in ("[500, {error: 'The agent could not be asked.'}]", "'offline'"):
        u.clear_notices()
        u.hover(row)
        u.click(row + " .convert-job-pill")
        u.net(f"(m, p) => p.includes('trigger-agent') ? {answer} : null")
        u.click((".convert-job-dialog button", "Convert"))
        u.wait("document.querySelectorAll('.toast--error').length > 0", f"the failure is said ({answer})", 60)
        u.net(None)
    u.clear_notices()


@way(START, "made in another window, while another channel is open here")
def _(w):
    u = w.user
    u.switch("side")
    job_by_other(w, "Distant job", "general")
    u.hides("job", "Distant job", "not here")
    u.switch("general")
    u.closed()
    listed_job(w, "Distant job")
    job_by_other(w, "Near job", "general")
    listed_job(w, "Near job", "while looking at the channel")
    u.closed()


@way(START, "in a narrow window")
def _(w):
    u = w.user
    u.phone()
    u.page("job")
    u.click("#jobs-panel .jobs-create-btn")
    create_form(u, "Phone job")
    same("nothing sticks out", u.fits("#jobs-panel *"), [])
    u.leave()
    u.desktop()
    listed_job(w, "Phone job")


@way(START, "made elsewhere while the window is narrow, then the window is made wide")
def _(w):
    u = w.user
    u.phone()
    job_by_other(w, "Widened job")
    rule_by_other(w, "Widened rule", "general", "activate")
    u.wait("board.jobs.some(j => j.title === 'Widened job') && ruleBook.here().some(r => r.text === 'Widened rule')", "the page knows them")
    time.sleep(1)  # nothing else is on its way that could draw the panel
    u.desktop()
    u.shows("job", "Widened job", "job")
    u.shows("rule", "Widened rule", "rule")


# --- Work on a job ---

def job_open(u, title):
    u.wait(f"document.querySelector('#jobs-conversation-view').checkVisibility({{visibilityProperty: true}}) && document.querySelector('#jobs-conv-title').textContent === {json.dumps(title)}", f"{title} opens")


@way(WORK, "open it from the left panel, ask the agent to start, it reports, close it")
def _(w):
    u = w.user
    job = job_by_other(w, "Left work")
    u.shows("job", "Left work", "listed")
    u.click(("#side-job .side-name > span", "Left work"))
    job_open(u, "Left work")
    is_asked(w, ["claude"], lambda: u.click(("#job-next button", "Ask Claude to start")))
    u.wait("document.querySelector('#job-next').innerText.includes('Claude was asked')", "it says who works")
    u.shows("job", "being worked on", "the state in the left panel")
    u.leave()
    said = w.claude.tool("chat_read", job_id=job)
    verify_job(w.claude, w.codex, job, "Please start this job.")
    said = w.claude.tool("chat_send", job_id=job, message="[done] All finished and tested")
    u.shows("job", "Left work ready to check", "ready: " + said)
    same("the number beside Jobs", u.count("job"), "1 to check")
    u.switch("side")
    u.wait("!!document.querySelector('#channel-sidebar-list [data-channel=general] .channel-needs')", "a dot on the channel")
    u.switch("general")
    u.click(("#side-job .side-name > span", "Left work"))
    job_open(u, "Left work")
    u.click(("#job-state-row button", "Close job"))
    u.hides("job", "Left work", "closed jobs leave the left panel")
    u.leave()
    assert ("Job", "Left work") not in u.tags("Left"), "and the # list"


@way(WORK, "open it from the line and the card in the chat")
def _(w):
    u = w.user
    job = job_by_other(w, "Card work")
    u.chat("New job: Card work")
    u.click(u.message("New job: Card work") + " .job-breadcrumb-link")
    job_open(u, "Card work")
    u.click(INJOB)
    u.type("a note in the job")
    u.key("Enter")
    u.wait("document.querySelector('#jobs-conv-messages').innerText.includes('a note in the job')", "written in the job")
    u.leave()
    w.claude.tool("chat_read", job_id=job)
    w.claude.tool("chat_send", job_id=job, message="[done] Look at the card")
    u.chat("Look at the card")
    card = u.message("Look at the card")
    u.click((card + " button", "Not finished…"))
    u.type("the second half")
    is_asked(w, ["claude"], lambda: u.key("Enter"))
    u.wait(f"document.querySelector(\"{card}\").innerText.includes('Continued') || document.querySelector(\"{card}\").innerText.includes('CONTINUED')", "the old card says what became of it")
    w.claude.tool("chat_read", job_id=job)
    verify_job(w.claude, w.codex, job, "the second half")
    w.claude.tool("chat_send", job_id=job, message="[done] Now both halves")
    u.chat("Now both halves")
    u.click((u.message("Now both halves") + " button", "Close job"))
    u.hides("job", "Card work", "closed from the card")


@way(WORK, "through # in a message")
def _(w):
    u = w.user
    job = job_by_other(w, "Tagged work")
    u.shows("job", "Tagged work", "listed")
    u.write("@claude what about #Tagg")
    u.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'Tagged work')", "the # list")
    u.key("Tab")
    u.key("Enter")
    u.chat("what about")
    same("it travels as a tag", [r["id"] for r in message_to(w, "what about")["metadata"]["refs"]], [str(job)])
    tag = u.message("what about") + " .msg-tag"
    assert "active" in u.text(tag), u.text(tag)
    u.api(f"jobs/{job}", "PATCH", {"status": "archived"})
    u.wait(f"document.querySelector(\"{tag}\").innerText.includes('closed')", "the tag follows the job's state")
    u.click(tag)
    job_open(u, "Tagged work")
    u.click(("#job-state-row button", "Open again"))
    u.shows("job", "Tagged work", "opened again")
    u.leave()


@way(WORK, "the # beside a job in the left panel")
def _(w):
    u = w.user
    job = job_by_other(w, "Hash work")
    u.shows("job", "Hash work", "listed")
    u.write("@codex look at")
    u.click("#side-job .side-hash[aria-label='Put Hash work into your message']")
    same("the box", u.js("document.querySelector('#input').value"), "@codex look at #Hash-work ")
    is_asked(w, ["codex"], lambda: u.key("Enter"))
    same("it travels as a tag", [r["id"] for r in message_to(w, "look at")["metadata"]["refs"]], [str(job)])


@way(WORK, "new words from somebody else, with the page closed and open")
def _(w):
    u = w.user
    job = job_by_other(w, "Busy work")
    u.shows("job", "Busy work", "listed")
    w.claude.tool("chat_send", job_id=job, message="First news")
    u.wait("""!!document.querySelector('#side-job .side-name[aria-label="Busy work, active, 1 unread"]')""", "one unread")
    same("the number beside Jobs", u.count("job"), "1 new")
    u.click(("#side-job .side-name > span", "Busy work"))
    job_open(u, "Busy work")
    u.wait("document.querySelector('#jobs-conv-messages').innerText.includes('First news')", "the words")
    u.wait("""!!document.querySelector('#side-job .side-name[aria-label="Busy work, active"]')""", "read now")
    w.claude.tool("chat_send", job_id=job, message="Second news")
    u.wait("document.querySelector('#jobs-conv-messages').innerText.includes('Second news')", "comes by itself")
    u.leave()


@way(WORK, "renamed and deleted in another window while it is open here")
def _(w):
    u = w.user
    job = job_by_other(w, "Old name")
    u.shows("job", "Old name", "listed")
    u.click(("#side-job .side-name > span", "Old name"))
    job_open(u, "Old name")
    u.api(f"jobs/{job}", "PATCH", {"title": "Fresh name"})
    job_open(u, "Fresh name")
    u.shows("job", "Fresh name", "left panel")
    u.api(f"jobs/{job}", "PATCH", {"status": "archived"})
    u.api(f"jobs/{job}?permanent=true", "DELETE")
    u.hides("job", "Fresh name", "gone")
    u.wait("!document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true})", "the open job closes")
    u.leave()


@way(WORK, "after the server was started again")
def _(w):
    u = w.user
    job_by_other(w, "Lasting work", "side")
    w.claude.on = w.codex.on = False  # first: an agent that still runs is taken back by the new server, and would be there twice
    w.room.restart_server()
    u.start()
    w.mend()
    u.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "agents")
    u.switch("side")
    u.closed()
    listed_job(w, "Lasting work")
    u.switch("general")


# --- Rules ---

def listed_rule(w, text, what="rule"):
    u = w.user
    u.shows("rule", text, what)
    assert any(kind == "Rule" and text in name for kind, name in u.tags(text.split()[0])), f"# list: {what}"


@way(RULE, "New rule, a draft, Activate")
def _(w):
    u = w.user
    u.plus("rule")
    u.wait("document.activeElement.className === 'rule-create-text'", "the form, ready to type")
    u.type("Plus rule first")
    u.click((".create-btn", "Save draft"))
    u.wait("[...document.querySelectorAll('#rules-list .rule-text')].some(e => e.innerText.includes('Plus rule first'))", "on the page")
    assert not u.js("tagRules().some(r => r.text === 'Plus rule first')"), "a draft isn't an active rule"
    u.click(("#rules-list .rule-controls button", "Activate"))
    u.leave()
    listed_rule(w, "Plus rule first")
    u.switch("side")
    u.hides("rule", "Plus rule first", "not in the other channel")
    u.switch("general")
    u.start()
    listed_rule(w, "Plus rule first", "after loading the page again")


@way(RULE, "for all channels, then only for one")
def _(w):
    u = w.user
    u.switch("side")
    rule_by_other(w, "Everywhere rule", "", "activate")
    listed_rule(w, "Everywhere rule", "in this channel")
    u.switch("general")
    listed_rule(w, "Everywhere rule", "and in the other")
    u.page("rule")
    number = next(r["id"] for r in u.api("rules") if r["text"] == "Everywhere rule")
    card = f"#rules-list .rule-card[data-id='{number}']"
    u.click(card + " .rule-tags [aria-label='Edit channels']")
    assert not u.sees(card + " .channel-picker-lookup input")
    u.click(card + " .channel-picker input[type=checkbox]")
    u.type("gen")
    u.click((card + " .channel-picker-options button", "#general"))
    u.wait(f"!!document.querySelector(\"{card} .rule-tags [aria-label='Remove from #general']\")", "channel saved")
    u.click((card + " .channel-picker button", "Done"))
    u.leave()
    u.switch("side")
    u.hides("rule", "Everywhere rule", "only in general now")
    u.switch("general")


@way(RULE, "an agent proposes one: Activate, Add to drafts, Dismiss")
def _(w):
    u = w.user
    for text, button, status in (("Agent rule one", "Activate", "active"), ("Agent rule two", "Add to drafts", "draft"), ("Agent rule three", "Dismiss", None)):
        w.claude.tool("chat_rules", action="propose", rule=text, reason="because", channel="general")
        u.shows("rule", text + " Needs you", "waits for an answer")
        u.wait("document.querySelector('#rules-badge').checkVisibility({visibilityProperty: true})", "a pending rule on the button")
        u.chat(text)
        u.click((u.message(text) + " button", button))
        u.wait(f"!document.querySelector(\"{u.message(text)} .proposal-accept\")", f"{button}: answered")
        u.hides("rule", text + " Needs you", f"{button}: no longer waiting")
        now = next((r["status"] for r in u.api("rules") if r["text"] == text), None)
        same(button, now, status)
    listed_rule(w, "Agent rule one")
    u.closed()


@way(RULE, "a proposal is found from the left panel")
def _(w):
    u = w.user
    w.codex.tool("chat_rules", action="propose", rule="Find me rule", reason="because", channel="general")
    u.shows("rule", "Find me rule", "waits")
    for n in range(30):
        w.codex.tool("chat_send", channel="general", message=f"filler {n}\n\nmore")
    u.chat("filler 29")
    u.page("rule")
    u.click(("#rules-list .rule-controls button", "View in chat"))
    time.sleep(.5)
    can = u.js("[...document.querySelectorAll('button')].some(b => ['Approve', 'Activate'].includes(b.textContent.trim()) && b.checkVisibility({visibilityProperty: true}) && (b.closest('.message, .rule-card')?.innerText || '').includes('Find me rule') && (r => r.top >= 0 && r.bottom <= innerHeight)(b.getBoundingClientRect()))")
    u.shot("rule-from-left")
    assert can, "“View in chat” was clicked, but nothing on the screen answers it"
    u.leave()


@way(RULE, "edit, archive and use again, delete")
def _(w):
    u = w.user
    number = rule_by_other(w, "Edit me rule", "general", "activate")
    u.shows("rule", "Edit me rule", "listed")
    u.page("rule")
    card = f"#rules-list .rule-card[data-id='{number}']"
    u.click((card + " .rule-controls button", "Edit"))
    u.js("document.activeElement.select()")
    u.type("Edited rule")
    u.click((card + " .save-btn", "Save"))
    u.shows("rule", "Edited rule", "the new words")
    u.click((card + " .rule-controls button", "Archive"))
    u.hides("rule", "Edited rule", "stopped")
    if u.js("document.querySelector('#rules-list .rules-group-header.archived').classList.contains('collapsed')"):
        u.click("#rules-list .rules-group-header.archived")
        time.sleep(.5)  # it unfolds
    u.click((card + " .rule-controls button", "Reactivate"))
    u.shows("rule", "Edited rule", "in use again")
    u.click((card + " .rule-controls button", "Archive"))
    u.hides("rule", "Edited rule", "stopped again")
    u.click((card + " .rule-controls button", "Delete…"))
    u.click(("#ask-once button", "Delete"))
    u.wait(f"!document.querySelector(\"{card}\")", "deleted")
    u.leave()


@way(RULE, "changed in another window, page closed")
def _(w):
    u = w.user
    number = rule_by_other(w, "Far rule", "general", "activate")
    listed_rule(w, "Far rule")
    u.api("rules", "POST", {"action": "edit", "id": number, "text": "Farther rule"})
    listed_rule(w, "Farther rule", "edited there")
    u.api("rules", "POST", {"action": "deactivate", "id": number})
    u.hides("rule", "Farther rule", "stopped there")
    assert not any("Farther" in name for _, name in u.tags("Farther")), "and gone from the # list"
    u.closed()


@way(RULE, "cancelled, and refused by the server")
def _(w):
    u = w.user
    u.plus("rule")
    u.type("Never a rule")
    u.key("Escape")
    u.leave()
    u.plus("rule")
    u.type("Kept rule")
    u.net("(m, p) => m === 'POST' && p === '/api/rules/book' ? 'offline' : null")
    u.key("Enter")
    u.told("Could not change the rule")
    same("the words stay", u.js("document.querySelector('#rules-list .rule-create-text').value"), "Kept rule")
    u.net(None)
    u.key("Escape")
    u.leave()
    assert not any(r["text"] in ("Never a rule", "Kept rule") for r in u.api("rules")), "nothing was saved"
    u.clear_notices()


@way(RULE, "in a narrow window")
def _(w):
    u = w.user
    u.phone()
    u.page("rule")
    u.click("#rules-panel .jobs-create-btn")
    u.type("Phone rule here")
    u.key("Enter")
    u.wait("[...document.querySelectorAll('#rules-list .rule-text')].some(e => e.innerText.includes('Phone rule here'))", "on the page")
    same("nothing sticks out", u.fits("#rules-panel *"), [])
    u.leave()
    u.desktop()


# --- Sessions ---

BAR = "#session-bar"


def begin(u, name, goal, button="#session-new"):
    u.click(button)
    u.click((".session-tmpl-name", name))
    u.wait("document.activeElement.id === 'session-goal-input'", "ready for the goal")
    u.type(goal)
    u.click(("#session-launcher-modal button", "Start session"))
    u.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}}) && !document.querySelector('#session-launcher-modal')", "it runs")


def stop(u):
    u.click("#session-end-btn")
    u.click("#session-end-confirm .session-inline-confirm-yes")
    u.wait("!activeSession", "ended")


@way(SESSION, "the + in the left panel, pause, go on, end")
def _(w):
    u = w.user
    begin(u, "Planning", "Plan a holiday")
    u.wait("document.querySelector('#session-dock-list').innerText.includes('Planning')", "in the left panel")
    u.click(("#session-bar button", "Pause"))
    u.wait("document.querySelector('#session-dock-list').innerText.includes('Paused')", "paused, also on the left")
    u.click(("#session-bar button", "Continue"))
    u.wait("document.querySelector('#session-dock-list').innerText.includes('Waiting for')", "goes on")
    u.switch("side")
    u.wait("document.querySelector('#session-bar').innerText.includes('Session active in #general')", "seen from the other channel")
    u.wait("document.querySelector('#session-dock-list').innerText.includes('No session is running')", "the left panel lists this channel only")
    u.click("#session-jump-btn")
    u.wait("activeChannel === 'general'", "led there")
    u.click("#session-end-btn")
    u.click("#session-end-confirm .session-inline-confirm-no")
    assert u.js("!!activeSession"), "not ended by No"
    stop(u)
    u.wait("document.querySelector('#session-dock-list').innerText.includes('No session is running')", "gone on the left")


@way(SESSION, "ended while the next agent is being asked")
def _(w):
    u = w.user
    for n in range(3):
        begin(u, "Planning", f"Race {n}")
        first = u.js("activeSession.current_agent")
        agent = {"claude": w.claude, "codex": w.codex}[first]
        import threading
        answer = threading.Thread(target=lambda: agent.tool("chat_send", channel="general", message=f"answer {n}"))
        u.click("#session-end-btn")
        answer.start()
        u.click("#session-end-confirm .session-inline-confirm-yes")
        answer.join()
        u.wait("!activeSession", "ended")
        time.sleep(.6)
        assert not u.js("!!activeSession") and not u.sees(BAR), "it came back to life"
        same("the server agrees", u.api("sessions/active?channel=general"), None)


def finish_session(w, goal):
    """A short session of an agent's own design, from its card to its result."""
    u = w.user
    plan = {"name": "Two lines", "description": "One answer", "roles": ["writer"], "phases": [{"name": "Write", "participants": ["writer"], "prompt": "Write it", "is_output": True}]}
    w.claude.tool("chat_send", channel="general", message="A plan\n```session\n" + json.dumps(plan) + "\n```")
    card = "#messages .session-draft-card:not(.session-draft-superseded)"
    u.wait(f"[...document.querySelectorAll('{card} button')].some(b => b.textContent === 'Run' && b.checkVisibility({{visibilityProperty: true}}))", "the card")
    u.click((card + " button", "Run"))
    u.wait("document.activeElement.id === 'session-goal-input'", "ready for the goal")
    u.type(goal)
    u.click(("#session-launcher-modal button", "Start session"))
    u.wait("!!activeSession", "it runs")
    agent = {"claude": w.claude, "codex": w.codex}[u.js("activeSession.current_agent")]
    agent.tool("chat_send", channel="general", message=f"The result about {goal}", reply_to=u.api("messages?channel=general&limit=1")[-1]["id"])
    u.wait("document.querySelector('#session-accept-btn').checkVisibility({visibilityProperty: true})", "the result is ready")
    assert "needs you" in u.text("#session-dock-count"), u.text("#session-dock-count")
    u.click("#session-accept-btn")
    u.wait("!activeSession", "accepted")
    u.click((card + " button", "Dismiss"))


@way(SESSION, "an agent's plan: Run, result, make it a job")
def _(w):
    u = w.user
    finish_session(w, "two socks")
    u.wait("document.querySelector('#session-dock-list').innerText.includes('two socks')", "the result is listed by itself on the left")
    found = u.tags("two")
    assert any(kind == "Result" for kind, _ in found), f"# list: {found}"
    if u.js("document.querySelector('#session-dock-list').hidden"):  # folded to make room: its heading opens it
        u.click("#channel-sidebar .side-fold[aria-controls='session-dock-list']")
    u.click(("#session-dock-list .session-dock-past strong", "two socks"))
    u.click(("#session-launcher-modal button", "Make it a job"))
    is_asked(w, [u.js("document.querySelector('.convert-job-agent').value")], lambda: u.click((".convert-job-dialog button", "Convert")))
    u.switch("side")
    u.wait("!document.querySelector('#session-dock-list').innerText.includes('two socks')", "not in the other channel")
    u.switch("general")
    u.wait("document.querySelector('#session-dock-list').innerText.includes('two socks')", "still there after coming back")


@way(SESSION, "an agent starts it because a person asked in the chat, while another channel is open")
def _(w):
    u = w.user
    u.switch("side")
    u.send("@claude start a planning session about the summer party")
    number = message_to(w, "summer party")["id"]
    u.switch("general")
    said = w.claude.tool("chat_start_session", request_id=number, kind="planning", goal="Plan the summer party")
    assert "started" in said, said
    u.wait("document.querySelector('#session-bar').innerText.includes('Session active in #side')", "said in the other channel")
    u.switch("side")
    u.wait("document.querySelector('#session-dock-list').innerText.includes('Planning')", "in the left panel of its own")
    stop(u)
    u.switch("general")


@way(SESSION, "started and ended in another window while the connection was lost")
def _(w):
    u = w.user
    body = {"template_id": "planning", "channel": "general", "started_by": "asha", "goal": "From elsewhere",
            "cast": {"planner": "claude", "challenger": "codex", "synthesiser": "claude"}}
    made = {}
    u.drop_line(lambda: made.update(u.api("sessions/start", "POST", body)))
    assert made.get("id"), made
    u.wait(f"document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}}) && document.querySelector('#session-dock-list').innerText.includes('Planning')", "the new session is shown after reconnecting", 60)
    u.drop_line(lambda: u.api(f"sessions/{made['id']}/end", "POST"))
    u.wait(f"!document.querySelector('{BAR}').checkVisibility({{visibilityProperty: true}}) && document.querySelector('#session-dock-list').innerText.includes('No session is running')", "the ended one is gone after reconnecting", 60)


@way(SESSION, "the button above the chat in a narrow window")
def _(w):
    u = w.user
    u.phone()
    begin(u, "Planning", "Small plan", "#session-new-top")
    same("nothing sticks out", u.fits("#session-bar *"), [])
    stop(u)
    u.desktop()


# --- Schedules ---

def schedule_bar(u):
    return u.js("document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true}) ? document.querySelector('#schedules-count').textContent : null")


def clean_schedules(u):
    for s in u.api("schedules"):
        u.api(f"schedules/{s['id']}", "DELETE")
    u.wait("schedulesList.length === 0", "no schedules")


@way(SCHEDULE, "the clock beside Send, in two channels, edit, pause, delete")
def _(w):
    u = w.user
    u.write("@claude look at the build")
    u.click("#schedule-btn")
    u.click("#sched-relative")
    u.click(".sched-pop-submit")
    u.wait("document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true})", "it stands above the box")
    same("the box is empty", u.js("document.querySelector('#input').value"), "")
    same("words", schedule_bar(u), '@claude "look at the build"')
    u.switch("side")
    same("not in the other channel", schedule_bar(u), None)
    u.switch("general")
    u.click(".schedule-edit-inline")
    u.js("document.activeElement.select()")
    u.type("look at the tests")
    u.click((".schedule-dialog button", "Save"))
    u.wait("document.querySelector('#schedules-count').textContent.includes('look at the tests')", "the new words")
    u.click(".schedule-toggle-inline")
    u.wait("document.querySelector('#schedules-count').textContent.endsWith('(paused)')", "paused")
    u.start()
    same("after loading the page again", schedule_bar(u), '@claude "look at the tests" (paused)')
    u.click(".schedule-delete-inline")
    u.click((".schedule-dialog button", "Cancel"))
    assert schedule_bar(u), "Cancel keeps it"
    u.click(".schedule-delete-inline")
    u.click((".schedule-dialog button", "Delete"))
    u.wait("!document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true})", "deleted")


@way(SCHEDULE, "with a # tag: the agent gets the tag")
def _(w):
    u = w.user
    clean_schedules(u)
    job_by_other(w, "Timed work")
    u.shows("job", "Timed work", "listed")
    u.write("@claude go on with #Timed")
    u.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'Timed work')", "the # list")
    u.key("Tab")
    u.click("#schedule-btn")
    u.click("#sched-relative")
    u.click(".sched-pop-submit")
    u.wait("schedulesList.length === 1", "scheduled")
    made = u.api("schedules")[0]
    due = u.api(f"schedules/{made['id']}", "PATCH", {"prompt": made["prompt"], "send_at": time.time() + 1})
    u.chat("go on with", "it is sent", 900)
    refs = (message_to(w, "go on with").get("metadata") or {}).get("refs")
    assert refs, "the message was sent without its tag"


@way(SCHEDULE, "an address in the words is no agent")
def _(w):
    u = w.user
    clean_schedules(u)
    u.write("@claude write to bob@example.com")
    u.click("#schedule-btn")
    u.click("#sched-relative")
    u.click(".sched-pop-submit")
    u.wait("schedulesList.length === 1 || !document.querySelector('#sched-pop-error').classList.contains('hidden')", "an answer")
    made = u.api("schedules")
    same("for whom, and the words", [(s["targets"], s["prompt"]) for s in made], [(["claude"], "write to bob@example.com")])
    clean_schedules(u)


@way(SCHEDULE, "sent on time; due while WingsDesk was closed")
def _(w):
    u = w.user
    clean_schedules(u)
    body = {"targets": ["claude"], "channel": "side", "spec": "in 1m", "one_shot": True, "created_by": "user"}
    u.api("schedules", "POST", {**body, "prompt": "late but sent", "send_at": time.time() + 4})
    w.room.call("Page.navigate", url="about:blank")
    w.room.server.terminate()
    w.room.server.wait(timeout=10)
    time.sleep(4)
    key = w.room._start_server()
    w.room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
    w.claude.on = w.codex.on = False
    w.claude.on = w.codex.on = False
    u.start()
    w.mend()
    u.switch("side")
    u.chat("late but sent", "sent after the start", 900)
    u.wait("!document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true})", "and the bar is empty")  # the next event
    u.switch("general")


@way(SCHEDULE, "in a narrow window, refused and cancelled")
def _(w):
    u = w.user
    clean_schedules(u)
    u.phone()
    u.write("@codex from a phone later")
    u.click("#schedule-btn")
    u.click("#sched-relative")
    u.net("(m, p) => m === 'POST' && p === '/api/schedules' ? [500, {error: 'The disk is full.'}] : null")
    u.click(".sched-pop-submit")
    u.wait("document.querySelector('#sched-pop-error').textContent === 'The disk is full.'", "the reason")
    same("nothing sticks out", u.fits("#schedule-popover *"), [])
    u.net(None)
    u.click(".sched-pop-cancel")
    same("the words stay", u.js("document.querySelector('#input').value"), "@codex from a phone later")
    same("nothing was saved", u.api("schedules"), [])
    u.clear_box()
    u.desktop()


# --- Find something ---

FIND_BAR = "document.querySelector('#local-search .local-find:not([hidden]) .find-bar')"


def search(u, words):
    """With the search engine the shared search bar answers (find-bar.js); without it the older search."""
    for _ in range(30):  # the first time the room is asked whether it has the engine
        if u.js(f"!!{FIND_BAR}"):
            break
        time.sleep(.05)
    u.type(words)
    if u.js(f"!!{FIND_BAR}"):
        u.js(f"(i => {{ i.value = {json.dumps(words)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({FIND_BAR}.querySelector('.fb-text'))")
        u.key("Enter")
        u.wait(f"!{FIND_BAR}.hasAttribute('aria-busy') && {FIND_BAR}.querySelector('.fb-text').value === {json.dumps(words)} && /result|No /.test({FIND_BAR}.innerText)", "an answer")
        return u.texts("#local-search .fb-row")
    u.key("Enter")
    u.wait("/found|No match|matches/.test(document.querySelector('#local-search [role=status]').textContent)", "an answer")
    return u.texts("#local-search section button")


def hit(u, extra=""):
    """The first result, in whichever search is shown."""
    return "#local-search .fb-row" if u.js(f"!!{FIND_BAR}") else "#local-search section button" + extra


@way(FIND, "the search field: a message in another channel, and a job")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="side", message="A needle in the haystack")
    job = job_by_other(w, "Needle job", "side")
    u.click("#local-search-toggle")
    found = search(u, "needle")
    assert any("haystack" in f for f in found) and any("Needle job" in f for f in found), found
    u.click(hit(u, ":has(span)"))
    u.wait("!document.querySelector('#local-search').open", "it leads there")
    u.wait("activeChannel === 'side'", "in the right channel")
    u.leave()
    u.switch("general")


@way(FIND, "Ctrl+Shift+F, then a message far up")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="The treasure is here")
    for n in range(40):
        w.codex.tool("chat_send", channel="general", message=f"sand {n}\n\nand more sand")
    u.chat("sand 39")
    u.chord("F", 70, shift=True)
    u.wait("document.querySelector('#local-search').open", "the search opens")
    found = search(u, "treasure")
    same("one hit", len(found), 1)
    u.click(hit(u))
    u.wait("(r => r.top >= 0 && r.bottom <= innerHeight)([...document.querySelectorAll('#messages > .message')].find(e => e.textContent.includes('The treasure is here')).getBoundingClientRect())", "the message is on the screen")
    u.chord("F", 70, shift=True)
    same("nothing found is said", search(u, "zzzz-nothing"), [])
    u.escape()


@way(FIND, "pin a message, find it from the other channel, tick it, unpin it")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="Remember the milk")
    u.chat("Remember the milk")
    row = u.message("Remember the milk")
    u.hover(row)
    u.click(row + " .todo-hint")
    u.wait(f"document.querySelector(\"{row}\").classList.contains('msg-todo')", "pinned")
    u.switch("side")
    u.click("#pins-toggle")
    u.wait("document.querySelector('#pins-list').innerText.includes('Remember the milk')", "in the list")
    u.click("#pins-list .todo-item .msg-text")
    u.wait("activeChannel === 'general'", "led to its channel")
    u.click("#pins-toggle")
    u.click("#pins-list .todo-check")
    u.wait("!!document.querySelector('#pins-list .todo-item.todo-done')", "done")
    u.click("#pins-list .dismiss-btn")
    u.wait("document.querySelector('#pins-list').innerText.includes('No pinned messages')", "unpinned, the list says it is empty")
    u.leave()


@way(FIND, "a pinned message goes away with its channel, and while the connection was lost")
def _(w):
    u = w.user
    u.new_channel("gone")
    w.codex.tool("chat_send", channel="gone", message="Pinned and gone")
    u.chat("Pinned and gone")
    row = u.message("Pinned and gone")
    u.hover(row)
    u.click(row + " .todo-hint")
    u.click("#pins-toggle")
    u.wait("document.querySelector('#pins-list').innerText.includes('Pinned and gone')", "in the list")
    u.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'gone'}))")  # in another window
    u.wait("activeChannel === 'general' && !document.querySelector('#pins-list').innerText.includes('Pinned and gone')", "gone from the list")
    u.wait("document.querySelector('#pins-list').innerText.includes('No pinned messages')", "and the list says that it is empty", 60)
    u.leave()  # the list covers the chat: the new message is read there, then the list is opened again
    w.codex.tool("chat_send", channel="general", message="Pinned elsewhere")
    u.chat("Pinned elsewhere")
    number = int(u.message("Pinned elsewhere").split("'")[1])
    u.click("#pins-toggle")
    u.wait("document.querySelector('#pins-list').innerText.includes('No pinned messages')", "the list again, still empty")
    from websockets.sync.client import connect
    def meanwhile():
        with connect(w.room.base.replace("http", "ws") + "/ws", subprotocols=["wingsdesk", "session." + u.js("SESSION_TOKEN")], max_size=None) as other:
            other.send(json.dumps({"type": "todo_add", "id": number}))
            time.sleep(.3)
    u.drop_line(meanwhile)
    u.wait("document.querySelector('#pins-list').innerText.includes('Pinned elsewhere')", "the open list shows what was pinned meanwhile", 60)
    u.click("#pins-list .dismiss-btn")
    u.leave()


@way(FIND, "a message deleted in another window while the connection was lost")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="A secret said by mistake")
    u.chat("A secret said by mistake")
    number = int(u.message("A secret said by mistake").split("'")[1])
    from websockets.sync.client import connect
    def meanwhile():
        with connect(w.room.base.replace("http", "ws") + "/ws", subprotocols=["wingsdesk", "session." + u.js("SESSION_TOKEN")], max_size=None) as other:
            other.send(json.dumps({"type": "delete", "ids": [number]}))
            time.sleep(.3)
    u.drop_line(meanwhile)
    u.wait("![...document.querySelectorAll('#messages > .message')].some(e => e.textContent.includes('A secret said by mistake'))", "it goes away here too", 60)


@way(FIND, "a proposal answered in another window while the connection was lost")
def _(w):
    u = w.user
    w.claude.tool("chat_propose_job", title="Answered there", body="Twice is once too often", channel="general")
    u.chat("Answered there")
    card = u.message("Answered there")
    u.drop_line(lambda: u.api(f"messages/{card.split(chr(39))[1]}/demote", "POST"))
    u.wait(f"!document.querySelector(\"{card} .proposal-accept\")", "no Accept button that was already answered", 60)


@way(FIND, "the line above a reply leads to its message")
def _(w):
    u = w.user
    w.claude.tool("chat_send", channel="general", message="The first question")
    u.chat("The first question")
    number = int(u.message("The first question").split("'")[1])
    for n in range(25):
        w.codex.tool("chat_send", channel="general", message=f"between {n}\n\nlines")
    w.codex.tool("chat_send", channel="general", message="The late answer", reply_to=number)
    u.chat("The late answer")
    u.click(u.message("The late answer") + " .reply-quote")
    u.wait(f"(r => r.top >= 0 && r.bottom <= innerHeight)(document.querySelector(\"#messages > .message[data-id='{number}']\").getBoundingClientRect())", "the question is on the screen")


@way(FIND, "search in a narrow window")
def _(w):
    u = w.user
    w.codex.tool("chat_send", channel="general", message="A lantern for small screens")
    u.phone()
    u.click("#local-search-toggle")
    assert search(u, "lantern"), "found"
    same("nothing sticks out", u.fits("#local-search *"), [])
    u.escape()
    u.desktop()


# --- Settings, themes, notifications ---

def settings(u):
    u.wait("[...document.querySelectorAll('dialog[open]')].some(d => d.innerText.includes('Settings'))", "Settings opens")


@way(SETTINGS, "the button and Ctrl+,; Escape closes it")
def _(w):
    u = w.user
    u.click("#settings-toggle")
    settings(u)
    u.key("Escape")
    u.wait("!document.querySelector('dialog[open]')", "closed")
    u.chord(",", 188)
    settings(u)
    u.key("Escape")
    u.wait("!document.querySelector('dialog[open]')", "closed")


@way(SETTINGS, "another theme at once, and after loading the page again")
def _(w):
    u = w.user
    u.click("#settings-toggle")
    settings(u)
    u.js("document.querySelector('#appearance-theme').scrollIntoView(); 0") if u.sees("#appearance-theme") else u.click(("dialog[open] .sd-nav button", "Appearance"))
    u.choose("#appearance-theme", "light")
    u.wait("document.documentElement.dataset.theme === 'light'", "light at once")
    u.key("Escape")
    u.start()
    same("kept", u.js("document.documentElement.dataset.theme"), "light")
    u.click("#settings-toggle")
    settings(u)
    if not u.sees("#appearance-theme"):
        u.click(("dialog[open] .sd-nav button", "Appearance"))
    u.click("#appearance-reset")
    u.wait("document.documentElement.dataset.theme === 'default'", "Reset brings the first look back")
    u.key("Escape")


@way(SETTINGS, "another name: it stands everywhere")
def _(w):
    u = w.user
    u.click("#settings-toggle")
    settings(u)
    u.click(("dialog[open] .sd-nav button", "General"))
    u.fill("#setting-username", "asha")
    u.key("Tab")
    u.key("Escape")
    u.wait("document.querySelector('#sender-label').textContent === 'asha'", "beside the box")
    u.send("signed by asha")
    u.chat("signed by asha")
    same("the server has it", message_to(w, "signed by asha")["sender"], "asha")
    u.start()
    same("after loading again", u.js("document.querySelector('#sender-label').textContent"), "asha")


@way(SETTINGS, "agent replies in a row: 100 at first, at most 1000")
def _(w):
    u = w.user
    def number():
        u.click("#settings-toggle")
        settings(u)
        u.click(("dialog[open] .sd-nav button", "Agents"))  # with "Messages without a name", since afdb75d
        return u.js("document.querySelector('#setting-hops').value")
    same("without a choice", number(), "100")
    for typed, kept in (("250", "250"), ("5000", "1000"), ("0", "1"), ("", "100")):
        u.fill("#setting-hops", typed)
        u.key("Tab")
        u.wait(f"document.querySelector('#setting-hops').value === '{kept}'", f"{typed!r} becomes {kept}")
        u.key("Escape")
        u.start()
        same(f"{typed!r} after loading again", number(), kept)
    u.key("Escape")


@way(SETTINGS, "the sound of one agent, kept after loading the page again")
def _(w):
    u = w.user
    for again in (False, True):
        u.click("#settings-toggle")
        settings(u)
        u.click(("dialog[open] .sd-nav button", "Notifications & sounds"))
        if not again:
            u.choose(".sound-select[data-agent=claude]", "none")
            u.wait("JSON.parse(localStorage.getItem('wingsdesk-sounds')).claude === 'none'", "saved")
        same("the sound for Claude", u.js("document.querySelector('.sound-select[data-agent=claude]').value"), "none")
        u.key("Escape")
        u.start()


@way(SETTINGS, "changed in another window")
def _(w):
    u = w.user
    from websockets.sync.client import connect
    with connect(w.room.base.replace("http", "ws") + "/ws", subprotocols=["wingsdesk", "session." + u.js("SESSION_TOKEN")], max_size=None) as other:
        other.send(json.dumps({"type": "update_settings", "data": {"username": "noor", "font": "serif"}}))
        u.wait("document.querySelector('#sender-label').textContent === 'noor' && document.body.classList.contains('font-serif')", "name and font follow")
        other.send(json.dumps({"type": "update_settings", "data": {"username": "", "font": "sans"}}))
        u.wait("document.querySelector('#sender-label').textContent === 'user'", "and back")


@way(SETTINGS, "in a narrow window")
def _(w):
    u = w.user
    u.phone()
    u.click("#settings-toggle")
    settings(u)
    same("nothing sticks out", u.fits("dialog[open] *"), [])
    u.key("Escape")
    u.desktop()


class World(SimpleNamespace):
    def mend(self):
        """Both agents are running and no session is, whatever happened to them."""
        for session in self.user.api("sessions/active-all"):
            self.user.api(f"sessions/{session['id']}/end", "POST")
        for name in ("claude", "codex"):
            agent = getattr(self, name, None)
            try:
                assert agent and agent.on
                self.room.post(f"/api/heartbeat/{agent.name}", {}, agent.token)
            except Exception:
                if agent:
                    agent.on = False
                setattr(self, name, Agent(self.room, name))


def main():
    with LiveRoom() as room:
        user = User(room)
        user.start()
        w = World(room=room, user=user)
        w.mend()
        user.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "two agents")
        user.new_channel("side")
        user.switch("general")
        run("workflows", w, {"user": user})


if __name__ == "__main__":
    main()
