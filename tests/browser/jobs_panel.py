"""The Jobs panel as a person uses it: the real server, real clicks, keys and drags, and an agent with the real tools.

Run: ../../.tools/desktop-qt/bin/python jobs_panel.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

HTML = "<img src=x onerror=__hit++> \"'<b>bold</b>"
CARD = "#jobs-list .job-card"
TITLES = CARD + " .job-title"
INPUT = "#jobs-conv-input-text"
GROUPS = "#jobs-list .jobs-group-header"


def card(job):
    return f'{CARD}[data-id="{job}"]'


def move(job, label):
    return f"{card(job)} .job-controls button", label


def group(status):
    return f'{GROUPS}.{status}'


def stored(desk, job):
    return next((j for j in desk.api("jobs") if j["id"] == job), None)


def make(desk, title, status="done", channel="general", **more):
    """A job somebody else made."""
    job = desk.api("jobs", "POST", {"title": title, "channel": channel, "created_by": "asha", **more})["id"]
    if status != "done":
        desk.api(f"jobs/{job}", "PATCH", {"status": status})
    desk.wait(f"localBoard.jobs.some(j => j.id === {job} && j.status === '{status}')", title)
    return job


def open_job(desk, job):
    desk.click(card(job) + " .job-title")
    desk.wait("document.querySelector('#jobs-conversation-view').checkVisibility()", "job open")


def back(desk):
    desk.click(".jobs-back-btn")
    desk.wait("document.querySelector('#jobs-list-view').checkVisibility()", "list again")


def creating(desk):
    desk.click("#jobs-toggle")
    check("an empty panel invites to a first job", desk.text("#jobs-list .sb-ghost-title") == "Create your first job")
    desk.click("#jobs-list .sb-ghost-card")
    check("the form opens with the cursor in the title", desk.js("document.activeElement.className") == "job-create-title")
    desk.click(("#jobs-list .create-btn", "Create"))
    check("without a title nothing is made", desk.sees("#jobs-list .job-create-form") and desk.js("document.activeElement.className") == "job-create-title" and not desk.api("jobs"))
    desk.type("   ")
    desk.click(("#jobs-list .create-btn", "Create"))
    check("nor with spaces only", desk.api("jobs") == [])
    desk.key("Escape")
    check("Escape closes the form", not desk.sees("#jobs-list .job-create-form"))
    desk.click("#jobs-panel .jobs-create-btn")
    desk.click("#jobs-panel .jobs-create-btn")
    check("+ opens it and closes it", not desk.sees("#jobs-list .job-create-form"))
    desk.click("#jobs-panel .jobs-create-btn")
    desk.click(("#jobs-list .cancel-btn", "Cancel"))
    check("Cancel closes it", not desk.sees("#jobs-list .job-create-form"))
    desk.click("#jobs-panel .jobs-create-btn")
    desk.type("Title")
    desk.key("Enter")
    check("Enter goes on to the description", desk.js("document.activeElement.className") == "job-create-body")
    desk.key("Escape")
    check("Escape closes it from there too", not desk.sees("#jobs-list .job-create-form"))

    desk.click("#jobs-panel .jobs-create-btn")
    desk.type("x" * 119 + HTML)
    check("a title stops at 120 characters", desk.js("document.activeElement.value.length") == 120)
    desk.fill("#jobs-list .job-create-title", HTML)
    desk.click("#jobs-list .job-create-body")
    before = desk.js("document.activeElement.offsetHeight")
    desk.type("\n".join(["**Check** it", HTML, "3", "4", "5", "6", "7"]))
    check("the description grows with its text", desk.js("document.activeElement.offsetHeight") > before + 30)
    desk.net("(m, p) => m === 'POST' && p === '/api/jobs' ? [500, {error: 'The disk is full.'}] : null")
    desk.click(("#jobs-list .create-btn", "Create"))
    desk.told("The disk is full.")
    desk.net("(m, p) => m === 'POST' && p === '/api/jobs' ? 'offline' : null")
    desk.click(("#jobs-list .create-btn", "Create"))
    desk.told("The job was not created. Please try again.")
    check("what was typed is still there after a failure", desk.js("document.querySelector('.job-create-title').value") == HTML)
    desk.net(None)
    desk.clear_notices()
    desk.click("#jobs-list .job-create-body")
    other = make(desk, "From somebody else")
    check("the form survives a list that changes under it", desk.js("document.querySelector('.job-create-title').value") == HTML
          and desk.js("document.activeElement.className") == "job-create-body")
    desk.net("(m, p) => m === 'POST' && p === '/api/jobs' ? new Promise(done => setTimeout(done, 400)) : null")
    desk.click(("#jobs-list .create-btn", "Create"), times=2)
    desk.wait("!document.querySelector('.job-create-form')", "form gone after saving")
    time.sleep(.6)
    desk.net(None)
    mine = [j for j in desk.api("jobs") if j["id"] != other]
    check("a double click on Create makes one job", len(mine) == 1, len(mine))
    job = mine[0]
    check("the server has what was typed", job["title"] == HTML and job["body"].startswith("**Check** it\n<img") and job["created_by"] == desk.js("username") and job["status"] == "done", job)
    check("a title shows as it was typed", HTML in desk.texts(TITLES), desk.texts(TITLES))
    open_job(desk, job["id"])
    check("also in the open job, with its description", desk.text("#jobs-conv-title") == HTML and "<b>bold</b>" in desk.text(".job-brief-text") and desk.js("!!document.querySelector('.job-brief-text strong')"))
    check("without agents there is nobody to send to", not desk.sees("#job-reply-target-row"))
    back(desk)
    desk.api(f"jobs/{job['id']}?permanent=true", "DELETE")
    return other


def editing(desk, job):
    open_job(desk, job)
    check("a job without messages says so", "No messages yet" in desk.text("#jobs-conv-messages"))
    title = "#jobs-conv-title input"
    desk.click("#jobs-conv-title")
    check("a click on the title edits it", desk.js("document.activeElement.value") == "From somebody else")
    desk.click(title)
    check("a click in the field keeps it open", desk.js("document.querySelectorAll('#jobs-conv-title input').length") == 1)
    desk.fill(title, "Never mind")
    desk.key("Escape")
    check("Escape takes the edit back", desk.text("#jobs-conv-title") == "From somebody else" and stored(desk, job)["title"] == "From somebody else")
    desk.click("#jobs-conv-title")
    desk.fill(title, "   ")
    desk.key("Enter")
    check("an empty title is not saved", desk.text("#jobs-conv-title") == "From somebody else")
    desk.click("#jobs-conv-title")
    desk.fill(title, "y" * 200)
    desk.key("Enter")
    desk.until(lambda: stored(desk, job)["title"] == "y" * 120, "a long title is cut to 120")
    desk.wait("document.querySelector('#jobs-conv-title').textContent === 'y'.repeat(120)", "and shown so")
    desk.click("#jobs-conv-title")
    desk.fill(title, HTML)
    desk.click("#jobs-conv-messages")
    desk.until(lambda: stored(desk, job)["title"] == HTML, "clicking elsewhere saves")
    desk.wait(f"document.querySelector('#jobs-conv-title').textContent === {json.dumps(HTML)}", "the new title")
    for how, answer in (("refused", "[403, {error: 'Not allowed here.'}]"), ("offline", "'offline'")):
        desk.net(f"(m, p) => m === 'PATCH' ? {answer} : null")
        desk.clear_notices()
        desk.click("#jobs-conv-title")
        desk.fill(title, "Not saved")
        desk.key("Enter")
        desk.told("Not allowed here." if how == "refused" else "The title was not changed. Please try again.", f"{how} title is said")
        desk.wait(f"document.querySelector('#jobs-conv-title').textContent === {json.dumps(HTML)}", f"{how}: the old title is back")
    desk.net(None)
    desk.api(f"jobs/{job}", "PATCH", {"title": "Renamed by asha"})
    desk.wait("document.querySelector('#jobs-conv-title').textContent === 'Renamed by asha'", "another person's new title appears in the open job")
    desk.click("#jobs-conv-title")
    check("and is the one to edit", desk.js("document.activeElement.value") == "Renamed by asha")
    desk.key("Escape")


def statuses(desk, job):
    on = lambda: desk.js("document.querySelector('#job-state-row').dataset.status")
    check("the open job shows its state", on() == "done")
    desk.click(("#job-state-row button", "Move to To do"))
    desk.wait("document.querySelector('.job-state').textContent === 'To do'", "to do")
    check("to do is stored", stored(desk, job)["status"] == "open" and on() == "open")
    desk.net("(m, p) => m === 'PATCH' ? [500, {detail: 'No.'}] : null")
    desk.click(("#job-state-row button", "Close job"))
    desk.told("No.")
    check("a refused state is not shown", on() == "open" and desk.sees("#jobs-conversation-view"))
    desk.net(None)
    desk.api(f"jobs/{job}", "PATCH", {"status": "done"})
    desk.wait("document.querySelector('.job-state').textContent === 'Active'", "another person's move shows in the open job")
    desk.click(("#job-state-row button", "Close job"))
    desk.wait("document.querySelector('.job-state').textContent === 'Closed'", "a closed job stays open and says so")
    desk.click(("#job-state-row button", "Open again"))
    desk.wait("document.querySelector('.job-state').textContent === 'Active'", "one click takes it back")
    desk.click(("#job-state-row button", "Close job"))
    desk.wait("document.querySelector('.job-state').textContent === 'Closed'", "closed again")
    desk.click(".jobs-back-btn")
    check("closed is stored", stored(desk, job)["status"] == "archived")
    folded = lambda: desk.js(f"document.querySelector('{group('archived')}').nextElementSibling.offsetHeight") < 5
    check("a closed group is folded", folded())
    desk.click(group("archived"))
    desk.until(lambda: not folded(), "unfolded")
    desk.click(group("archived"))
    desk.until(folded, "folded again")
    desk.click(group("archived"))
    time.sleep(.4)
    desk.click(move(job, "Move to To do"))
    desk.until(lambda: stored(desk, job)["status"] == "open", "a button moves it")
    desk.net("(m, p) => m === 'PATCH' ? new Promise(done => setTimeout(done, 300)) : null")
    time.sleep(.4)
    desk.click(move(job, "Make active"), times=2)
    desk.until(lambda: stored(desk, job)["status"] == "done", "another button")
    check("a double click moves it once", desk.calls("PATCH") == 1, desk.calls("PATCH"))
    for answer in ("[500, {}]", "'offline'", f"[200, {{id: {job}, status: 'open'}}]"):
        desk.clear_notices()
        desk.net(f"(m, p) => m === 'PATCH' ? {answer} : null")
        desk.click(move(job, "Close job"))
        desk.told("Could not move the job. Please try again.")
        check(f"it stays after {answer}", desk.js(f"document.querySelector('{card(job)}').closest('.jobs-group-items').previousElementSibling.dataset.status") == "done")
    desk.net(None)
    desk.clear_notices()


def ordering(desk):
    for j in desk.api("jobs"):
        desk.api(f"jobs/{j['id']}?permanent=true", "DELETE")
    a, b, c = (make(desk, t) for t in "ABC")
    order = lambda: "".join(desk.texts(TITLES))
    saved = lambda: "".join(j["title"] for j in sorted(desk.api("jobs"), key=lambda j: -j["sort_order"]))
    check("the newest is on top", order() == "CBA", order())
    desk.drag(card(c) + " .job-title", card(a), part=.8)
    desk.until(lambda: saved() == "BAC", "dragged below the last one")
    check("the list shows it", order() == "BAC", order())
    time.sleep(.5)
    desk.drag(card(c) + " .job-title", card(b), part=.2)
    desk.until(lambda: saved() == "CBA", "dragged above the first")
    check("the list shows that", order() == "CBA", order())
    time.sleep(.5)
    desk.drag(card(b) + " .job-title", card(b))
    check("dropped on itself nothing changes", saved() == order() == "CBA")
    check("no mark is left behind", not desk.js("document.querySelectorAll('.reorder-target-before, .reorder-target-after, .reorder-dragging, .job-reorder-active').length"))
    desk.net("(m, p) => p.endsWith('/reorder') ? [500, {}] : null")
    desk.drag(card(c) + " .job-title", card(a), part=.8)
    desk.told("Could not save the order. Please try again.")
    desk.wait("[...document.querySelectorAll('.job-title')].map(t => t.textContent).join('') === 'CBA'", "an order that wasn't saved is taken back")
    desk.net("(m, p) => p.startsWith('/api/jobs') ? 'offline' : null")
    desk.clear_notices()
    desk.drag(card(c) + " .job-title", card(a), part=.8)
    desk.told("Could not save the order. Please try again.")
    desk.net(None)
    desk.js("ws.close(); 0")
    desk.wait("ws.readyState === 1 && [...document.querySelectorAll('.job-title')].map(t => t.textContent).join('') === 'CBA'", "right again after connecting again", 400)
    time.sleep(.7)

    desk.drag(card(c) + " .job-title", group("open"))
    desk.until(lambda: stored(desk, c)["status"] == "open", "dragged to TO DO")
    time.sleep(.5)
    desk.drag(card(c) + " .job-title", group("open"), over=group("done"))
    time.sleep(.3)
    check("dropped on its own heading nothing changes", stored(desk, c)["status"] == "open" and not desk.js("document.querySelectorAll('.drop-target').length"))
    desk.drag(card(b) + " .job-title", group("archived"), over=group("open"))
    desk.until(lambda: stored(desk, b)["status"] == "archived", "dragged to CLOSED")
    return a, b, c


def deleting(desk):
    for j in desk.api("jobs"):
        desk.api(f"jobs/{j['id']}?permanent=true", "DELETE")
    ids = [make(desk, f"Old {n}", "archived") for n in range(1, 6)]
    trash = "#jobs-list .archive-trash-zone"
    if desk.js(f"document.querySelector('{group('archived')}').classList.contains('collapsed')"):
        desk.click(group("archived"))
    time.sleep(.5)
    desk.click(trash)
    check("the bin alone deletes nothing", len(desk.api("jobs")) == 5)
    desk.click(card(ids[0]) + " .job-title", shift=True)
    desk.click(card(ids[1]) + " .job-title", shift=True)
    check("Shift and click select", desk.text(trash) == "Delete 2 selected", desk.text(trash))
    desk.click(card(ids[1]) + " .job-title", shift=True)
    desk.click(card(ids[0]) + " .job-title", shift=True)
    check("and unselect", desk.text(trash) == "Drag here to delete")
    desk.click(card(ids[0]) + " .job-title", shift=True)
    desk.click(card(ids[1]) + " .job-title", shift=True)
    desk.net("(m, p) => m === 'DELETE' ? [500, {error: 'The disk is full.'}] : null")
    desk.click(trash)
    desk.sure("Delete", "Delete 2 jobs?", "Old 1")
    desk.told("The disk is full.")
    time.sleep(.5)
    check("jobs that were not deleted are still to be seen", desk.sees(card(ids[0])) and desk.sees(card(ids[1])))
    desk.net("(m, p) => m === 'DELETE' ? 'offline' : null")
    desk.clear_notices()
    if not desk.text(trash).startswith("Delete 2"):
        desk.click(card(ids[0]) + " .job-title", shift=True)
        desk.click(card(ids[1]) + " .job-title", shift=True)
    desk.click(trash)
    desk.sure("Delete", "Delete 2 jobs?", "Old 1")
    desk.told("not deleted")
    desk.net(None)
    time.sleep(.3)
    if not desk.text(trash).startswith("Delete 2"):
        desk.click(card(ids[0]) + " .job-title", shift=True)
        desk.click(card(ids[1]) + " .job-title", shift=True)
    desk.click(trash)
    desk.sure("Delete", "Delete 2 jobs?", "Old 1")
    desk.until(lambda: [j["id"] for j in desk.api("jobs")] == ids[2:], "two deleted at once")
    desk.wait(f"!document.querySelector('{card(ids[0])}') && !document.querySelector('{card(ids[1])}')", "gone from the list")
    time.sleep(.6)
    desk.drag(card(ids[2]) + " .job-title", trash)
    desk.sure("Cancel", "Delete this job?", "Old 3")
    check("Cancel keeps it", len(desk.api("jobs")) == 3)
    time.sleep(.4)
    desk.drag(card(ids[2]) + " .job-title", trash)
    desk.sure("Delete")
    desk.until(lambda: [j["id"] for j in desk.api("jobs")] == ids[3:], "one dragged to the bin")
    time.sleep(.6)
    desk.click(card(ids[3]) + " .job-title", shift=True)
    desk.click(card(ids[4]) + " .job-title", shift=True)
    desk.drag(card(ids[4]) + " .job-title", trash)
    desk.sure("Delete", "Delete 2 jobs?")
    desk.until(lambda: not desk.api("jobs"), "a selection dragged to the bin")
    desk.wait("!!document.querySelector('#jobs-list .sb-ghost-card') && !document.querySelector('.archive-trash-zone')", "an empty list again")
    check("text can be selected again", not desk.js("document.body.classList.contains('archive-no-select')"))

    # --- The buttons, without knowing about the bin ---
    ids = [make(desk, f"Old {n}", "archived") for n in range(1, 3)]
    time.sleep(.5)
    desk.click((card(ids[0]) + " .job-controls button", "Delete…"))
    desk.sure("Delete", "Old 1", "can’t be undone")
    desk.until(lambda: [j["id"] for j in desk.api("jobs")] == ids[1:], "deleted with the button in the list")
    time.sleep(.4)
    open_job(desk, ids[1])
    desk.click(("#job-state-row button", "Delete…"))
    desk.sure("Cancel")
    desk.click(("#job-state-row button", "Rename…"))
    desk.fill("#jobs-conv-title input", "Old and renamed")
    desk.key("Enter")
    desk.until(lambda: stored(desk, ids[1])["title"] == "Old and renamed", "renamed with the button")
    desk.click(("#job-state-row button", "Open again"))
    desk.wait("document.querySelector('.job-state').textContent === 'Active'", "open again")
    check("an open job is closed first", "Delete…" not in desk.texts("#job-state-row button") and "Rename…" in desk.texts("#job-state-row button"))
    desk.click(("#job-state-row button", "Close job"))
    desk.click(("#job-state-row button", "Delete…"))
    desk.sure("Delete")
    desk.until(lambda: not desk.api("jobs"), "deleted from the open job")
    desk.wait("document.querySelector('#jobs-list-view').checkVisibility()", "back in the list")


NOBODY = "Nobody, only a note"


def talking(desk, claude, codex):
    job, other = make(desk, "Talk"), make(desk, "Other")
    msgs = "#jobs-conv-messages .job-msg"
    open_job(desk, job)
    check("nobody is chosen at first", desk.js("document.querySelector('#job-reply-target').selectedOptions[0].textContent") == NOBODY)
    desk.click("#job-send")
    desk.click(INPUT)
    desk.type("   ")
    desk.key("Enter")
    check("an empty message is not sent", stored(desk, job)["messages"] == [])
    desk.fill(INPUT, "first line")
    desk.key("Enter", shift=True)
    desk.type(HTML)
    desk.key("Enter")
    desk.wait(f"document.querySelectorAll('{msgs}').length === 1", "a message, once")
    check("Shift+Enter is a new line and nothing runs", stored(desk, job)["messages"][0]["text"] == "first line\n" + HTML and "<b>bold</b>" in desk.text(msgs))
    desk.wait(f"document.querySelector('{INPUT}').value === ''", "the field is empty again")
    desk.net("(m, p) => m === 'POST' ? new Promise(done => setTimeout(done, 500)) : null")
    desk.type("only once")
    desk.key("Enter", times=2)
    desk.type("the next thought")
    time.sleep(1)
    desk.net(None)
    check("Enter twice sends one message", [m["text"] for m in stored(desk, job)["messages"]].count("only once") == 1, [m["text"] for m in stored(desk, job)["messages"]])
    for answer, words in (("[413, {error: 'Too long.'}]", "Too long."), ("'offline'", "The message was not sent. Please try again."), ("[502, '<html>']", "The message was not sent. Please try again.")):
        desk.clear_notices()
        desk.net(f"(m, p) => m === 'POST' ? {answer} : null")
        desk.fill(INPUT, "keep me")
        desk.click("#job-send")
        desk.told(words)
        check(f"text is kept after {answer}", desk.js(f"document.querySelector('{INPUT}').value") == "keep me")
    desk.net(None)
    desk.fill(INPUT, "z\n" * 40)
    check("the field grows up to a limit", 60 < desk.js(f"document.querySelector('{INPUT}').offsetHeight") <= 130)
    desk.fill(INPUT, "w" * 20000)
    desk.key("Enter")
    desk.until(lambda: len(stored(desk, job)["messages"][-1]["text"]) == 20000, "a very long message is stored whole")
    check("and doesn't stretch the panel", not desk.fits("#jobs-panel, #jobs-panel .job-msg"))

    # --- Who gets it ---
    name = lambda: desk.js("document.querySelector('#job-reply-target').selectedOptions[0].textContent")
    choose = lambda agent: desk.js(f"(l => {{ l.value = {json.dumps(agent)}; l.dispatchEvent(new Event('change', {{bubbles: true}})); }})(document.querySelector('#job-reply-target'))")
    shown = desk.js("[...document.querySelectorAll('#job-reply-target option')].map(o => o.value)")
    check("every agent is in the list, and nobody", {claude.name, codex.name, ""} <= set(shown), shown)
    desk.click(INPUT)
    before = name()
    desk.key("Tab")
    check("Tab only moves on", name() == before and desk.js(f"document.activeElement !== document.querySelector('{INPUT}')"))
    choose("")
    check("nobody can be chosen", name() == NOBODY and desk.js("board.replyTargets[board.openId]") is None)
    desk.fill(INPUT, f"only a note about @{codex.name}")
    check("a typed name shows before Send that this agent answers", codex.name in name().lower() and "named in your message" in name(), name())
    desk.fill(INPUT, "")
    check("without it nobody is asked again", name() == NOBODY, name())
    choose(codex.name)
    check("the choice is shown by name", codex.name in name().lower(), name())
    target = desk.js("board.replyTargets[board.openId]")
    desk.type("hello")
    desk.key("Enter")
    desk.until(lambda: stored(desk, job)["messages"][-1]["text"] == f"@{target} hello", "it goes to the chosen agent")
    desk.wait(f"document.querySelector('{INPUT}').value === ''", "sent")
    desk.type("@all agents listen")
    desk.key("Escape")
    desk.key("Enter")
    desk.until(lambda: stored(desk, job)["messages"][-1]["text"] == "@all agents listen", "a message to all names nobody else")

    # --- The @ list ---
    menu = "#job-mention-menu .mention-item"
    desk.wait(f"document.querySelector('{INPUT}').value === ''", "sent")
    desk.type("mail a@b")
    check("no list inside an address", not desk.sees("#job-mention-menu"))
    desk.fill(INPUT, "ask @")
    items = desk.texts(menu)
    check("@ lists the agents", any(codex.name in i.lower() for i in items) and "all agents" in items, items)
    on = lambda: desk.js(f"[...document.querySelectorAll('{menu}')].findIndex(i => i.classList.contains('active'))")
    desk.key("ArrowDown")
    down = on()
    desk.key("ArrowUp", times=2)
    check("the arrows go round", down == 1 and on() == len(items) - 1, (down, on()))
    desk.key("ArrowDown", times=2)
    want = desk.js(f"document.querySelectorAll('{menu}')[1].dataset.name")
    desk.key("Enter")
    check("Enter puts the name in and doesn't send", desk.js(f"document.querySelector('{INPUT}').value") == f"ask @{want} " and not desk.sees("#job-mention-menu"))
    desk.type("and @")
    check("a new list starts at the top", on() == 0, on())
    desk.type("zzz")
    check("no match, no list", not desk.sees("#job-mention-menu"))
    desk.fill(INPUT, "@" + codex.name[:4])
    desk.click(menu)
    check("a click picks too", desk.js(f"document.querySelector('{INPUT}').value") == f"@{codex.name} ", desk.js(f"document.querySelector('{INPUT}').value"))
    desk.type("please @x" + "y" * 40)
    desk.fill(INPUT, f"@{codex.name} look")
    desk.key("Escape")
    desk.key("Enter")
    desk.until(lambda: stored(desk, job)["messages"][-1]["text"] == f"@{codex.name} look", "a named agent gets it as written")
    desk.wait(f"document.querySelector('#job-reply-target').selectedOptions[0].textContent.toLowerCase().includes({json.dumps(codex.name)})", "and is the next receiver too")

    # --- Answers ---
    count = desk.js(f"document.querySelectorAll('{msgs}').length")
    claude.tool("chat_send", job_id=job, message="I can do it " + HTML)
    desk.wait(f"document.querySelectorAll('{msgs}').length === {count + 1}", "an answer arrives in the open job")
    check("the answer's writer is the next receiver", claude.name in name().lower(), name())
    check("nothing is unread while it is open", not desk.sees("#jobs-badge"))
    desk.fill(INPUT, "half a thought")
    back(desk)
    claude.tool("chat_send", job_id=other, message="news")
    desk.wait(f"document.querySelector('{card(other)} .job-unread-dot')?.textContent === '1'", "unread is counted on the card")
    check("and on the button", desk.text("#jobs-badge") == "1")
    open_job(desk, other)
    check("opening reads it", not desk.sees("#jobs-badge"))
    check("a half written message stays with its own job", desk.js(f"document.querySelector('{INPUT}').value") == "", desk.js(f"document.querySelector('{INPUT}').value"))
    check("the writer of the last answer is asked next", claude.name in name().lower())
    back(desk)
    open_job(desk, job)
    check("and is there again", desk.js(f"document.querySelector('{INPUT}').value") == "half a thought")
    desk.fill(INPUT, "")
    back(desk)
    count = len(stored(desk, job)["messages"])
    desk.net("(m, p) => p.endsWith('/messages') ? new Promise(done => setTimeout(done, 300)) : null")
    desk.click(card(job) + " .job-title", times=2)
    time.sleep(.9)
    desk.net(None)
    check("a double click on a job shows each message once", desk.js(f"document.querySelectorAll('{msgs}').length") == count, (desk.js(f"document.querySelectorAll('{msgs}').length"), count))
    back(desk)
    desk.net("(m, p) => p.endsWith('/messages') ? [500, {}] : null")
    open_job(desk, job)
    check("messages that can't be read are said", "Failed to load messages" in desk.text("#jobs-conv-messages"))
    desk.net(None)
    back(desk)
    desk.js(f"board.unread[{other}] = 120; updateJobsBadge(); renderJobsList()")
    check("more than 99 stays short", desk.text("#jobs-badge") == "99+" and desk.text(card(other) + " .job-unread-dot") == "99+")
    desk.click("#jobs-toggle")
    claude.tool("chat_send", job_id=job, message="while closed")
    desk.wait(f"board.unread[{job}] === 1", "counted with the panel closed")
    desk.click("#jobs-toggle")
    open_job(desk, other)
    back(desk)
    return job, other


def message_deleting(desk, claude, job):
    open_job(desk, job)
    ids = [m["id"] for m in stored(desk, job)["messages"] if not m.get("deleted")][-3:]
    row = lambda i: f'#jobs-conv-messages .job-msg[data-msg-id="{i}"]'
    gone = lambda i: stored(desk, job)["messages"][i].get("deleted", False)
    desk.click(row(ids[0]) + " .job-msg-del-btn")
    check("a message is asked about first", desk.texts(row(ids[0]) + " .job-msg-actions") == ["Delete?\nYes\nNo"] or "Yes" in desk.text(row(ids[0]) + " .job-msg-actions"))
    desk.click(row(ids[1]) + " .job-msg-del-btn")
    check("one question at a time", "Yes" not in desk.text(row(ids[0]) + " .job-msg-actions"))
    desk.click((row(ids[1]) + " button", "No"))
    check("No keeps it", desk.text(row(ids[1]) + " .job-msg-actions") == "DEL" and not gone(ids[1]))
    desk.click(row(ids[1]) + " .job-msg-del-btn")
    desk.wait(f"document.querySelector('{row(ids[1])} .job-msg-actions').innerText === 'DEL'", "the question goes away by itself", 120)
    for answer in ("[500, {error: 'The disk is full.'}]", "'offline'"):
        desk.clear_notices()
        desk.net(f"(m, p) => m === 'DELETE' ? {answer} : null")
        desk.click(row(ids[1]) + " .job-msg-del-btn")
        desk.click((row(ids[1]) + " button", "Yes"))
        desk.told("The disk is full." if "full" in answer else "The message was not deleted. Please try again.")
        check("a message that wasn't deleted stays", desk.text(row(ids[1]) + " .job-msg-actions") == "DEL")
    desk.net(None)
    desk.click(row(ids[1]) + " .job-msg-del-btn")
    desk.click((row(ids[1]) + " button", "Yes"))
    desk.until(lambda: gone(ids[1]), "Yes deletes it")
    desk.wait(f"!document.querySelector('{row(ids[1])}')", "gone from the page")
    desk.api(f"jobs/{job}/messages/{ids[0]}", "DELETE")
    desk.wait(f"!document.querySelector('{row(ids[0])}')", "one deleted by somebody else goes too")

    # --- Suggestions ---
    claude.tool("chat_send", job_id=job, message="[suggestion] Use a list " + HTML)
    claude.tool("chat_send", job_id=job, message="[suggestion] Use a table")
    claude.tool("chat_send", job_id=job, message="[suggestion] Use nothing")
    desk.wait("document.querySelectorAll('.job-suggestion').length === 3", "suggestions arrive")
    for answer in ("[409, {error: 'Message no longer available'}]", "'offline'"):
        desk.clear_notices()
        desk.net(f"(m, p) => p.endsWith('/resolve') ? {answer} : null")
        desk.click((".job-suggestion button", "Accept"))
        desk.told("Message no longer available" if "409" in answer else "Please try again.")
        desk.clear_notices()
        desk.click((".job-suggestion button", "Dismiss"))
        desk.told("Message no longer available" if "409" in answer else "Please try again.")
        desk.wait("document.querySelectorAll('.suggestion-accept').length === 3", "not settled")
    desk.net(None)
    desk.click((".job-suggestion button", "Accept"))
    desk.wait("document.querySelector('.suggestion-resolved')?.textContent === 'accepted'", "accepted")
    desk.click((".job-suggestion button", "Dismiss"))
    desk.wait("[...document.querySelectorAll('.suggestion-resolved')].map(s => s.textContent).join() === 'accepted,dismissed'", "dismissed")
    check("the server has both", [m.get("resolved") for m in stored(desk, job)["messages"] if m.get("type") == "suggestion"] == ["accepted", "dismissed", None])
    back(desk)


def files(desk, claude, job, other):
    open_job(desk, job)
    folder = desk.room.tmp / "pick"
    folder.mkdir()
    note, picture = folder / "a <b>note<b>'.txt", folder / "dot.png"
    note.write_text("hello")
    picture.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63fcffff3f030005fe02fea7352f810000000049454e44ae426082"))
    call = desk.room.call

    def pick(*paths):
        desk.click("#job-attach-btn")
        node = call("DOM.querySelector", nodeId=call("DOM.getDocument")["root"]["nodeId"], selector="#attach-file")["nodeId"]
        call("DOM.setFileInputFiles", files=[str(p) for p in paths], nodeId=node)
    call("Page.setInterceptFileChooserDialog", enabled=True)
    shown = "document.querySelectorAll('#job-attachments .attachment-preview').length"
    desk.net("(m, p) => p.includes('upload') ? [413, {error: 'This file is too large.'}] : null")
    pick(note)
    desk.wait("document.querySelector('#job-attachment-status').textContent.includes('This file is too large.')", "a refused file is said")
    check("and not attached, and Send works", desk.js(shown) == 0 and not desk.js("document.querySelector('#job-send').disabled"))
    desk.net("(m, p) => p.includes('upload') ? new Promise(done => setTimeout(done, 400)) : null")
    pick(note)
    desk.wait("document.querySelector('#job-attachment-status').textContent.startsWith('Uploading')", "progress")
    check("Send waits for the file", desk.js("document.querySelector('#job-send').disabled"))
    desk.click(INPUT)
    desk.key("Enter")
    desk.wait(f"{shown} === 1", "attached")
    back(desk)
    desk.wait("document.querySelector('#jobs-list-view').checkVisibility()", "list")
    open_job(desk, job)
    pick(note)
    desk.wait("document.querySelector('#job-attachment-status').textContent.startsWith('Uploading')", "progress")
    back(desk)
    open_job(desk, other)
    time.sleep(.7)
    check("a file never lands in another job", desk.js(shown) == 0 and "job changed" in desk.text("#job-attachment-status").lower(), desk.text("#job-attachment-status"))
    desk.net(None)
    back(desk)
    open_job(desk, job)
    pick(note, picture)
    desk.wait(f"{shown} === 2", "two files")
    desk.click("#job-attachments .attachment-remove")
    check("× takes one away", desk.js(shown) == 1 and desk.js("!!document.querySelector('#job-attachments img')"))
    pick(note)
    desk.wait(f"{shown} === 2", "again two")
    desk.net("(m, p) => p.endsWith('/messages') && m === 'POST' ? 'offline' : null")
    desk.click("#job-send")
    desk.told("The message was not sent. Please try again.")
    check("files are kept when sending fails", desk.js(shown) == 2)
    desk.net(None)
    desk.click("#job-send")
    desk.wait("document.querySelectorAll('#jobs-conv-messages .job-msg-attachments img, #jobs-conv-messages .job-msg-attachments a').length === 2", "a message with files only")
    sent = stored(desk, job)["messages"][-1]["attachments"]
    check("the server has both files", sorted(f["name"] for f in sent) == sorted([note.name, picture.name]), sent)
    check("and the row is empty again", desk.js(shown) == 0)
    back(desk)


def timeline(desk, claude):
    claude.tool("chat_send", channel="general", message="A line between")
    time.sleep(.3)
    first = make(desk, "One " + HTML)
    crumb = "#messages .job-breadcrumb-link"
    desk.wait(f"[...document.querySelectorAll('{crumb}')].at(-1)?.textContent.includes('One')", "a line in the chat")
    check("its title is text", HTML in desk.texts(crumb)[-1])
    second, third = make(desk, "Two"), make(desk, "Three")
    last = "[...document.querySelectorAll('#messages .job-group')].at(-1)"
    desk.wait(f"{last}?.querySelector('.job-group-summary').textContent.includes('3 jobs were added')", "three in a row become one line")
    desk.js(f"{last}.id = 'lastgroup'")
    desk.click("#lastgroup .job-group-summary")
    names = [t.removeprefix("New job: ") for t in desk.texts("#lastgroup .job-breadcrumb-link")]
    check("they open in the order they were made", [n.strip() for n in names] == ["One " + HTML, "Two", "Three"], names)
    desk.click(("#lastgroup .job-breadcrumb-link em", "Two"))
    desk.wait("document.querySelector('#jobs-conv-title')?.checkVisibility() && document.querySelector('#jobs-conv-title').textContent === 'Two'", "a line opens its job")
    desk.click("#jobs-toggle")
    desk.click(("#lastgroup .job-breadcrumb-link em", "Three"))
    desk.wait("document.querySelector('#jobs-conv-title').checkVisibility() && document.querySelector('#jobs-conv-title').textContent === 'Three'", "also with the panel closed")
    desk.api(f"jobs/{third}?permanent=true", "DELETE")
    desk.wait("document.querySelector('#jobs-list-view').checkVisibility()", "a job deleted by somebody else closes")
    check("its line goes, the count is right", desk.text("#lastgroup .job-group-summary") == "2 jobs were added")
    desk.api(f"jobs/{second}?permanent=true", "DELETE")
    desk.wait("!document.querySelector('#lastgroup')", "one line needs no group")
    check("the one left is still there", any("One" in t for t in desk.texts(crumb)))
    desk.open()
    groups = "[...document.querySelectorAll('#messages .job-group')]"
    desk.wait(f"{groups}.length > 0", "lines after loading the page again")
    for n in range(desk.js(f"{groups}.length")):
        if desk.js(f"{groups}[{n}].checkVisibility()"):
            desk.js(f"{groups}[{n}].classList.add('expanded')")
            said, seen = desk.js(f"[parseInt({groups}[{n}].innerText), [...{groups}[{n}].querySelectorAll('.job-breadcrumb')].filter(c => c.checkVisibility()).length]")
            check("a group counts only the jobs that still exist", said == seen, (said, seen))
    desk.wait(f"[...document.querySelectorAll('{crumb}')].some(c => c.textContent.includes('One') && c.checkVisibility())", "there after loading the page again")
    check("no line of a deleted job", not any(t.endswith(("Two", "Three")) for t in desk.texts(crumb)), desk.texts(crumb))

    # --- Lines of another channel ---
    claude.tool("chat_send", channel="general", message="A line after")
    desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'side'}))")
    desk.wait("channelList.includes('side')", "a channel")
    make(desk, "Here 1"), make(desk, "Side 1", channel="side"), make(desk, "Side 2", channel="side"), make(desk, "Side 3", channel="side")
    time.sleep(.3)
    open_groups = "document.querySelectorAll('#messages .job-group').forEach(g => g.classList.add('expanded')); 0"
    desk.js(open_groups)
    check("another channel's jobs are not among this one's", "Here 1" in " ".join(desk.texts(crumb)) and not any("added" in t for t in desk.texts("#messages .job-group-summary")[-1:] if t.startswith("3")),
          desk.texts("#messages .job-group-summary") + desk.texts(crumb))
    make(desk, "Here 2")
    desk.wait("[...document.querySelectorAll('#messages .job-group')].some(g => ['Here 1', 'Here 2'].every(t => g.textContent.includes(t)) && !g.textContent.includes('Side'))",
              "and they don't cut this one's line in two")
    claude.tool("chat_send", channel="general", message="Between two jobs")
    make(desk, "Here 3")
    desk.wait("[...document.querySelectorAll('#messages > .job-breadcrumb')].some(e => e.textContent.includes('Here 3'))", "a message starts a new line")
    desk.js("ws.send(JSON.stringify({type: 'delete', ids: [Number([...document.querySelectorAll('#messages > .message')].find(e => e.textContent.includes('Between two jobs')).dataset.id)]}))")
    desk.wait("[...document.querySelectorAll('#messages > .job-group')].some(g => ['Here 1', 'Here 2', 'Here 3'].every(t => g.textContent.includes(t)) && g.textContent.includes('3 jobs'))",
              "the message between them is deleted: one line again")
    desk.go('side')
    desk.js(open_groups)
    check("they are in their own channel", desk.texts("#messages .job-group-summary") == ["3 jobs were added"] and len(desk.texts(crumb)) == 3, desk.texts("#messages .job-group-summary") + desk.texts(crumb))
    desk.go('general')
    check("a line of a deleted job never comes back", not any(t.strip().endswith(("Two", "Three")) for t in desk.texts(crumb)), desk.texts(crumb))
    desk.click("#jobs-toggle")
    return first


def proposals(desk, claude):
    for j in desk.api("jobs"):
        desk.api(f"jobs/{j['id']}?permanent=true", "DELETE")
    claude.tool("chat_propose_job", title=HTML, body="Do **this** " + HTML)
    desk.wait("document.querySelectorAll('#messages .proposal-accept').length === 1", "a proposal")
    check("as text", HTML in desk.text("#messages .proposal-title") and desk.js("!!document.querySelector('.proposal-body strong')"))
    for answer, words in (("[500, {error: 'The disk is full.'}]", "The disk is full."), ("'offline'", "Please try again.")):
        for button in ("Accept", "Dismiss", "Request Changes"):
            desk.clear_notices()
            desk.net(f"(m, p) => m === 'POST' ? {answer} : null")
            desk.click(("#messages .proposal-actions button", button))
            desk.told(words, f"{button} that failed is said ({answer})")
            check(f"{button} that failed leaves the proposal", len(desk.texts("#messages .proposal-actions")) == 1)
    time.sleep(.3)
    check("no reply to a proposal that is still one", not desk.js("!!document.querySelector('#reply-preview, .reply-preview')?.checkVisibility()"))
    desk.net("(m, p) => m === 'POST' ? new Promise(done => setTimeout(done, 400)) : null")
    desk.click("#jobs-toggle")
    desk.click(("#messages .proposal-actions button", "Accept"), times=2)
    desk.wait("document.querySelector('#jobs-conversation-view').checkVisibility()", "accepting opens the job")
    time.sleep(.5)
    desk.net(None)
    jobs = desk.api("jobs")
    check("accepted twice by a double click is one job", len(jobs) == 1, len(jobs))
    check("made by the agent, with its text", jobs[0]["title"] == HTML and jobs[0]["created_by"] == claude.name and jobs[0]["body"].startswith("Do **this**"))
    check("the agent is the receiver", claude.name in desk.js("document.querySelector('#job-reply-target').selectedOptions[0].textContent").lower())
    desk.wait("document.querySelector('#messages .proposal-status-resolved')?.textContent === 'Accepted'", "the card says so")
    claude.tool("chat_propose_job", title="Second", body="")
    desk.wait("document.querySelectorAll('#messages .proposal-actions').length === 1", "another")
    desk.click(("#messages .proposal-actions button", "Dismiss"))
    desk.wait("!document.querySelector('#messages .proposal-actions')", "dismissed")
    check("its text stays in the chat", any("Second" in t for t in desk.texts("#messages .msg-text")) and len(desk.api("jobs")) == 1)
    claude.tool("chat_propose_job", title="Third", body="x")
    desk.wait("document.querySelectorAll('#messages .proposal-actions').length === 1", "a third")
    desk.click(("#messages .proposal-actions button", "Request Changes"))
    desk.wait("!document.querySelector('#messages .proposal-actions') && document.querySelector('#reply-preview, .reply-preview')?.checkVisibility()", "a reply to it starts")
    desk.click("#jobs-toggle")


def edges(desk):
    desk.click("#jobs-toggle")
    # --- Channels ---
    here, there = make(desk, "Here"), make(desk, "There", channel="side")
    desk.go('side')
    check("a channel shows its own jobs", desk.texts(TITLES)[0] == "There" and "Here" not in desk.texts(TITLES), desk.texts(TITLES))
    desk.click("#jobs-all input")
    check("or all", {"Here", "There"} <= set(desk.texts(TITLES)))
    desk.click("#jobs-all input")
    desk.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'side', new_name: 'aside'}))")
    desk.wait("channelList.includes('aside')", "renamed")
    desk.go('aside')
    desk.wait("[...document.querySelectorAll('.job-title')].some(t => t.textContent === 'There')", "a renamed channel keeps its jobs")
    desk.go('general')
    # --- A deleted channel ---
    shut = make(desk, "Shut there", "archived", channel="aside")
    desk.click(".channel-sidebar-row[data-channel=aside] button[title=Delete]")
    desk.sure("Delete channel", "Its 2 jobs move to #general.")
    desk.until(lambda: {stored(desk, j)["channel"] for j in (there, shut)} == {"general"}, "its jobs move to #general")
    check("as they were", stored(desk, there)["status"] == "done" and stored(desk, shut)["status"] == "archived")
    desk.wait("[...document.querySelectorAll('.job-title')].some(t => t.textContent === 'There')", "and are seen there at once")
    desk.api(f"jobs/{there}?permanent=true", "DELETE")
    desk.api(f"jobs/{shut}?permanent=true", "DELETE")

    # --- A phone ---
    desk.api(f"jobs/{here}", "PATCH", {"title": "W" * 120})
    desk.api(f"jobs/{here}/messages", "POST", {"text": "L" * 400, "sender": "asha"})
    desk.room.resize(375, 740)
    time.sleep(.6)
    if not desk.sees("#jobs-list"):
        desk.js("toggleJobsPanel()")
    time.sleep(.4)
    check("the list fits a phone", not desk.fits("#jobs-panel, #jobs-panel .job-card, #jobs-panel button"), desk.fits("#jobs-panel, #jobs-panel .job-card, #jobs-panel button"))
    desk.click("#jobs-panel .jobs-create-btn")
    check("the form fits too", not desk.fits("#jobs-panel .job-create-form *"))
    desk.click(("#jobs-list .cancel-btn", "Cancel"))
    open_job(desk, here)
    time.sleep(.3)
    check("an open job fits", not desk.fits("#jobs-conversation-view, #jobs-conversation-view *"), desk.fits("#jobs-conversation-view, #jobs-conversation-view *"))
    desk.api(f"jobs/{here}", "PATCH", {"status": "archived"})
    desk.wait("document.querySelector('.job-state').textContent === 'Closed'", "closed")
    check("also with all buttons of a closed one", "Delete…" in desk.texts("#job-state-row button") and not desk.fits("#job-state-row *"), desk.fits("#job-state-row *"))
    desk.api(f"jobs/{here}", "PATCH", {"status": "done"})
    desk.fill(INPUT, "from a phone")
    desk.click("#job-send")
    desk.until(lambda: stored(desk, here)["messages"][-1]["text"].endswith("from a phone"), "a message from a phone")
    back(desk)
    desk.room.resize(1280, 800)
    time.sleep(.3)


def shared(desk, claude):
    """A shared channel of this computer: its jobs live in the host's store and can be taken back after Remove."""
    js = desk.js
    desk.share("launch", claude.name)
    desk.wait("board.channel === 'launch' && board.loaded", "its own board")
    if not desk.sees("#jobs-list"):
        desk.click("#jobs-toggle")
    check("named after the channel", desk.text("#jobs-title") == "Jobs in #launch" and not desk.sees("#jobs-all"))
    rows = lambda: desk.api("channel-work/launch")["jobs"]
    desk.click("#jobs-panel .jobs-create-btn")
    desk.type("Shared job")
    desk.key("Enter")
    desk.type("Body ![x](http://evil.example/p.png)")
    desk.click(("#jobs-list .create-btn", "Create"))
    desk.wait(f"document.querySelector('{TITLES}')?.textContent === 'Shared job'", "made")
    job = rows()[0]["id"]
    desk.click(move(job, "Remove"))
    desk.until(lambda: rows()[0]["status"] == "archived", "removed")
    desk.wait(f"document.querySelector('{group('archived')}').textContent.includes('(1)')", "waits among the closed")
    check("there is no bin here", not js("!!document.querySelector('.archive-trash-zone')"))
    time.sleep(.5)
    desk.click(move(job, "Undo"))
    desk.until(lambda: rows()[0]["status"] == "done", "and comes back where it was")
    desk.wait(f"document.querySelector('{group('done')}').textContent.includes('(1)')", "shown there")
    time.sleep(.4)
    open_job(desk, job)
    check("no picture from the web", js("!document.querySelector('.job-brief-card img')"))
    desk.fill(INPUT, "hello")
    desk.key("Enter")
    desk.wait("document.querySelectorAll('#jobs-conv-messages .job-msg').length === 1", "a message")
    check("sent once, with the member's name", len(rows()[0]["messages"]) == 1, rows()[0]["messages"])
    claude.tool("chat_channel_work", channel="launch", kind="job", action="edit", item_id=job, text="Renamed by the agent")
    desk.wait("document.querySelector('#jobs-conv-title').textContent === 'Renamed by the agent'", "an agent's new title shows in the open job")
    desk.api(f"channel-work/launch/jobs/{job}/messages/0", "DELETE")
    desk.wait("!document.querySelector('#jobs-conv-messages .job-msg')", "a message deleted elsewhere goes")
    back(desk)
    desk.go('general')
    check("own jobs again", desk.text("#jobs-title") == "Jobs")
    low, high = make(desk, "Low"), make(desk, "High")
    time.sleep(.3)
    desk.net("(m, p) => p.endsWith('/reorder') ? new Promise(done => setTimeout(() => done([500, {}]), 500)) : null")
    desk.drag(card(high) + " .job-title", card(low), part=.8)
    desk.go('launch')
    desk.told("Could not save the order. Please try again.")
    time.sleep(.5)
    desk.net(None)
    # + right after a start, while the jobs of the channel are still on their way: the click isn't lost.
    js("window.__b = JobBoard.of('launch'); __b.loaded = false; showCreateJob(); 1")
    check("no form before the jobs are here", not js("!!document.querySelector('#jobs-list .job-create-form')"))
    js("syncBoard('launch', __b.jobs); 1")
    check("then it opens, ready to type", js("document.activeElement.className") == "job-create-title")
    desk.key("Escape")
    check("a late answer never puts own jobs into a shared channel", desk.texts(TITLES) == ["Renamed by the agent"], desk.texts(TITLES))
    desk.go('general')
    # The real order is asked for again after the failure; on a busy computer that answer takes longer than the pause above.
    desk.until(lambda: desk.texts(TITLES)[:2] == ["High", "Low"], "and the own ones are right")


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        # The chat stays in reach beside the page here. Pages over the chat: side_lists.py.
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('wingsdesk-page-beside', '1')")
        desk.open()
        job = creating(desk)
        editing(desk, job)
        statuses(desk, job)
        ordering(desk)
        deleting(desk)
        claude, codex = Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        job, other = talking(desk, claude, codex)
        message_deleting(desk, claude, job)
        files(desk, claude, job, other)
        timeline(desk, claude)
        proposals(desk, claude)
        edges(desk)
        shared(desk, claude)
        check("no markup ran", desk.js("__hit") == 0)
        check("no error in the page", not desk.js("__errors.length"), desk.js("__errors"))
        claude.on = codex.on = False
    print("jobs_panel: all passed")


if __name__ == "__main__":
    main()
