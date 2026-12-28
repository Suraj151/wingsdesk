"""The Rules panel as a person uses it: the real server, real clicks, keys and buttons, and an agent with the real tools.

Run: ../../.tools/desktop-qt/bin/python rules_panel.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

HTML = "<img src=x onerror=__hit++> \"'<b>bold</b>"
CARD = "#rules-list .rule-card"
TEXTS = CARD + " .rule-text"
FORM = "#rules-list .job-create-form"
FIELD = "#rules-list .rule-create-text"


def card(rule):
    return f'{CARD}[data-id="{rule}"]'


def button(rule, label):
    return f"{card(rule)} .rule-controls button", label


def heading(key):
    return f"#rules-list .rules-group-header.{key}"


def stored(desk, rule):
    return next((r for r in desk.api("rules") if r["id"] == rule), None)


def make(desk, text, *moves):
    """A rule somebody else wrote: a draft, then moved by `moves`."""
    rule = desk.api("rules", "POST", {"action": "propose", "text": text, "channel": "general"})["id"]
    for action in moves:
        desk.api("rules", "POST", {"action": action, "id": rule})
    want = stored(desk, rule)["status"]
    desk.wait(f"rules.some(r => r.id === {rule} && r.status === '{want}')", text)
    return rule


def group_of(desk, rule):
    return desk.js(f"document.querySelector('{card(rule)}').closest('.rules-group-items').previousElementSibling.classList[1]")


def unfold(desk):
    desk.wait(f"!!document.querySelector('{heading('archived')}')", "the archived group is drawn")
    if desk.js(f"document.querySelector('{heading('archived')}').classList.contains('collapsed')"):
        desk.click(heading("archived"))
        time.sleep(.4)


def clean(desk):
    for rule in desk.api("rules"):
        desk.api("rules", "POST", {"action": "delete", "id": rule["id"]})
    desk.wait("rules.length === 0", "no rules")


def creating(desk):
    desk.click("#rules-toggle")
    desk.wait("!!document.querySelector('#rules-list .sb-ghost-title')", "book loaded")
    check("an empty panel invites to a first rule", desk.text("#rules-list .sb-ghost-title") == "Write your first rule" and desk.text("#rules-counter") == "0 active")
    check("there is nothing to remind of", desk.js("document.querySelector('.rules-remind-btn').disabled"))
    desk.click("#rules-list .sb-ghost-card")
    check("the form opens with the cursor in it", desk.js("document.activeElement.className") == "rule-create-text")
    desk.key("Enter")
    desk.type("   ")
    desk.click((".create-btn", "Save draft"))
    check("an empty rule is not saved", desk.sees(FORM) and desk.api("rules") == [])
    desk.key("Escape")
    check("Escape closes the form", not desk.sees(FORM))
    desk.click("#rules-panel .jobs-create-btn")
    desk.click("#rules-panel .jobs-create-btn")
    check("+ opens it and closes it", not desk.sees(FORM))
    desk.click("#rules-panel .jobs-create-btn")
    desk.click((FORM + " .cancel-btn", "Cancel"))
    check("Cancel closes it", not desk.sees(FORM))

    desk.click("#rules-panel .jobs-create-btn")
    desk.fill(FIELD, "r" * 998)
    desk.type("rrrr")
    check("a rule that is too long is not cut", desk.js(f"document.querySelector('{FIELD}').value.length") == 1002)
    desk.key("Enter")
    check("and is not sent while it is too long", desk.sees(FORM) and desk.api("rules") == [] and "This one has 1,002." in desk.text(FORM + " .field-wrong"))
    desk.fill(FIELD, "r" * 1000)
    desk.net("(m, p) => m === 'POST' && p === '/api/rules/book' ? [500, {error: 'The disk is full.'}] : null")
    desk.key("Enter")
    desk.told("The disk is full.")
    for answer in ("[500, '<html>']", "'offline'"):
        desk.clear_notices()
        desk.net(f"(m, p) => m === 'POST' && p === '/api/rules/book' ? {answer} : null")
        desk.click((".create-btn", "Save draft"))
        desk.told("Could not change the rule. Please try again.")
    desk.net(None)
    check("the text is kept after a failure", desk.js(f"document.querySelector('{FIELD}').value.length") == 1000)
    desk.fill(FIELD, "short")
    other = make(desk, "Somebody else's")
    check("the form survives a list that changes under it", desk.js(f"document.querySelector('{FIELD}').value") == "short" and desk.js("document.activeElement.className") == "rule-create-text")
    desk.api("rules", "POST", {"action": "delete", "id": other})
    desk.wait("rules.length === 0", "deleted again")
    check("also an empty one", desk.js(f"document.querySelector('{FIELD}').value") == "short" and desk.js("document.activeElement.className") == "rule-create-text")
    desk.fill(FIELD, "r" * 1000)
    desk.net("(m, p) => m === 'POST' && p === '/api/rules/book' ? new Promise(done => setTimeout(done, 300)) : null")
    desk.key("Enter", times=2)
    desk.wait(f"!document.querySelector('{FORM}')", "form gone after saving")
    time.sleep(.5)
    check("Enter twice makes one rule", [r["text"] for r in desk.api("rules")] == ["r" * 1000], [r["text"] for r in desk.api("rules")])
    desk.net("(m, p) => m === 'POST' && p === '/api/rules/book' ? new Promise(done => setTimeout(done, 300)) : null")
    desk.click("#rules-panel .jobs-create-btn")
    desk.type(HTML)
    desk.click((".create-btn", "Save draft"), times=2)
    desk.wait("document.querySelectorAll('.rule-card').length === 2 && !document.querySelector('#rules-list .job-create-form')", "both saved cards rendered")
    desk.net(None)
    rules = desk.api("rules")
    check("a double click makes one rule", len(rules) == 2, len(rules))
    check("the server has what was typed, as a draft", rules[-1]["text"] == HTML and rules[-1]["status"] == "draft" and rules[-1]["author"] == desk.js("username"), rules[-1])
    check("a rule shows as it was typed", HTML in desk.texts(TEXTS), desk.js("[...document.querySelectorAll('.rule-card')].map(c=>[c.className,c.innerText])"))
    check("the panel explains drafts", "Click Activate" in desk.text("#rules-guide") and desk.text(heading("draft")) == "DRAFTS (2)")
    return rules[-1]["id"]


def moving(desk, rule):
    desk.click(button(rule, "Activate"))
    desk.until(lambda: stored(desk, rule)["status"] == "active", "activated")
    desk.wait("document.querySelector('#rules-counter').textContent === '1 active'", "counted")
    check("and shown there", group_of(desk, rule) == "active" and "active rules for #general" in desk.text("#rules-guide"))
    desk.click(button(rule, "Move to drafts"))
    desk.until(lambda: stored(desk, rule)["status"] == "draft", "back to drafts")
    desk.wait("document.querySelector('#rules-counter').textContent === '0 active'", "not counted")
    for answer, words in (("[500, {detail: 'Not now.'}]", "Not now."), ("'offline'", "Please try again.")):
        desk.clear_notices()
        desk.net(f"(m, p) => m === 'POST' ? {answer} : null")
        desk.click(button(rule, "Archive"))
        desk.told(words)
        check(f"it stays after {answer}", group_of(desk, rule) == "draft")
    desk.net(None)
    desk.click(button(rule, "Archive"))
    desk.until(lambda: stored(desk, rule)["status"] == "archived", "archived")
    desk.wait(f"document.querySelector('{heading('archived')}')?.textContent === 'ARCHIVE (1)'", "in the archive")
    height = lambda: desk.js(f"document.querySelector('{heading('archived')}').nextElementSibling.offsetHeight")
    check("the archive is folded", height() < 5)
    desk.click(heading("archived"))
    desk.until(lambda: height() > 20, "unfolds")
    desk.click(heading("archived"))
    desk.until(lambda: height() < 5, "and folds")
    unfold(desk)
    desk.click(button(rule, "Reactivate"))
    desk.until(lambda: stored(desk, rule)["status"] == "active", "active again")

    # --- Remind ---
    remind = ("#rules-panel .rules-remind-btn", "Remind agents")
    epoch = lambda: desk.api("rules/freshness")["epoch"]
    desk.wait("!document.querySelector('.rules-remind-btn').disabled", "can be reminded of")
    before = epoch()
    desk.net("(m, p) => m === 'POST' ? new Promise(done => setTimeout(done, 300)) : null")
    desk.click(remind, times=2)
    desk.told("Agents get the active rules the next time they work.")
    check("a double click reminds once", epoch() == before + 1, epoch() - before)
    desk.net("(m, p) => m === 'POST' ? [503, {error: 'Not ready.'}] : null")
    desk.clear_notices()
    desk.click(remind)
    desk.told("Not ready.")
    desk.net(None)
    check("a failed one can be tried again", not desk.js("document.querySelector('.rules-remind-btn').disabled"))


def editing(desk, rule):
    area = card(rule) + " textarea"
    counter = lambda: desk.text(card(rule) + " .char-counter")
    desk.click(card(rule) + " .rule-text")
    check("a click on the words opens nothing", not desk.js("!!document.querySelector('.rule-edit-field')"))
    desk.click((card(rule) + " .rule-controls button", "Edit"))
    check("Edit opens them", desk.js("document.activeElement.value") == HTML and counter() == f"{len(HTML)}/1000", counter())
    desk.click(area)
    check("a click in the field doesn't open a second one", desk.js(f"document.querySelectorAll('{area}').length") == 1)
    desk.fill(area, "e" * 999)
    check("999 is within the limit", counter() == "999/1000" and not desk.js(f"document.querySelector('{card(rule)} .char-counter').classList.contains('over')"))
    desk.type("e")
    check("1000 is the limit and marked", counter() == "1000/1000" and desk.js(f"document.querySelector('{card(rule)} .char-counter').classList.contains('over')"))
    desk.click((card(rule) + " .rule-edit-area button", "Cancel"))
    check("Cancel keeps the rule", not desk.sees(area) and stored(desk, rule)["text"] == HTML and desk.text(card(rule) + " .rule-text") == HTML)
    desk.click(button(rule, "Edit"))
    desk.fill(area, "   ")
    desk.click((card(rule) + " .rule-edit-area button", "Save"))
    time.sleep(.2)
    check("an empty text is not saved", desk.sees(area) and stored(desk, rule)["text"] == HTML)
    for answer, words in (("[422, {detail: 'Invalid text'}]", "Invalid text"), ("'offline'", "Please try again.")):
        desk.clear_notices()
        desk.net(f"(m, p) => m === 'POST' ? {answer} : null")
        desk.fill(area, "Changed " + HTML)
        desk.click((card(rule) + " .rule-edit-area button", "Save"))
        desk.told(words)
        check(f"the edit stays open after {answer}", desk.js(f"document.querySelector('{area}')?.value") == "Changed " + HTML)
    desk.net(None)
    desk.click(area)
    other = make(desk, "Meanwhile")
    check("an edit survives a list that changes under it", desk.js(f"document.querySelector('{area}')?.value") == "Changed " + HTML and desk.js("document.activeElement.className") == "rule-edit-field")
    if not desk.sees(area):
        desk.click(button(rule, "Edit"))
        desk.fill(area, "Changed " + HTML)
    desk.click((card(rule) + " .rule-edit-area button", "Save"))
    desk.until(lambda: stored(desk, rule)["text"] == "Changed " + HTML, "saved")
    desk.wait(f"!document.querySelector('{area}')", "closed")
    # The card is drawn again when the list's news comes, a moment after the answer to Save: wait for it, don't race it.
    desk.until(lambda: desk.text(card(rule) + " .rule-text") == "Changed " + HTML, "the card shows the new text")
    check("still active, with the new text", stored(desk, rule)["status"] == "active" and desk.text(card(rule) + " .rule-text") == "Changed " + HTML)
    desk.click(button(rule, "Edit"))
    desk.click((card(rule) + " .rule-edit-area button", "Save"))
    desk.wait(f"!document.querySelector('{area}')", "saving without a change closes too")
    desk.click(button(other, "Edit"))
    desk.api("rules", "POST", {"action": "delete", "id": other})
    desk.wait(f"!document.querySelector('{card(other)}')", "a rule deleted by somebody else goes, also while it is edited")

    # --- Delete ---
    desk.click(button(rule, "Edit"))
    desk.click((card(rule) + " .rule-edit-area button", "Delete…"))
    check("archiving comes first", desk.js("document.querySelector('#ask-once .review-main').textContent") == "Archive instead")
    desk.sure("Cancel", "can’t be brought back")
    desk.click((card(rule) + " .rule-edit-area button", "Delete…"))
    desk.sure("Archive instead")
    desk.until(lambda: stored(desk, rule)["status"] == "archived", "archived instead")
    unfold(desk)
    time.sleep(.3)
    desk.click(button(rule, "Reactivate"))
    desk.until(lambda: stored(desk, rule)["status"] == "active", "and used again")
    time.sleep(.3)
    desk.click(button(rule, "Edit"))
    desk.net("(m, p) => m === 'POST' ? [500, {error: 'The disk is full.'}] : null")
    desk.clear_notices()
    desk.click((card(rule) + " .rule-edit-area button", "Delete…"))
    desk.sure("Delete", "Archive")
    desk.told("The disk is full.")
    check("not deleted, still there", desk.sees(card(rule)) and bool(stored(desk, rule)))
    desk.net(None)
    desk.click((card(rule) + " .rule-edit-area button", "Delete…"))
    desk.sure("Delete", "Archive")
    desk.until(lambda: stored(desk, rule) is None, "deleted")
    desk.wait(f"!document.querySelector('{card(rule)}')", "gone")
    check("one's own rule needs no explanation in the chat", desk.js("document.querySelector('#input').value") == "")


def cards(desk):
    clean(desk)
    a, b = make(desk, "A"), make(desk, "B")
    desk.wait("document.querySelectorAll('.rule-card').length === 2", "two separate cards")
    check("no drag controls", not desk.js("document.querySelector('.rule-card[draggable], .rule-grip, #rules-list .archive-trash-zone') !== null"))
    check("only headings with rules", desk.texts('.rules-group-header') == ['DRAFTS (2)'])
    check("tags and actions inside each card", desk.js("[...document.querySelectorAll('.rule-card')].every(c => c.querySelector('.rule-tags') && c.querySelector('.rule-controls') && parseFloat(getComputedStyle(c).borderWidth) > 0)"))
    desk.click(button(a, "Archive"))
    desk.wait("!!document.querySelector('.rules-group-header.archived')", "archive shown")
    unfold(desk)
    desk.net("(m, p) => m === 'POST' ? [500, {error: 'The disk is full.'}] : null")
    desk.clear_notices()
    desk.click(button(a, "Delete…"))
    desk.sure("Delete", "Delete this rule?")
    desk.told("The disk is full.")
    check("failed deletion keeps the card", desk.sees(card(a)))
    desk.net(None)
    desk.click(button(a, "Delete…"))
    desk.sure("Delete", "Delete this rule?")
    desk.until(lambda: stored(desk, a) is None, "deleted by button")
    desk.wait("!document.querySelector('.rules-group-header.archived')", "empty archive hidden")
    desk.api("rules", "POST", {"action": "delete", "id": b})


def proposals(desk, claude):
    clean(desk)
    desk.click("#rules-toggle")
    make(desk, "Seen later")
    check("a new draft is counted on the button", desk.text("#rules-badge") == "1")
    desk.click("#rules-toggle")
    desk.wait("!document.querySelector('#rules-badge').checkVisibility({visibilityProperty: true})", "opening reads it")
    claude.tool("chat_rules", action="propose", rule="First " + HTML, reason="Because " + HTML)
    claude.tool("chat_rules", action="propose", rule="Second")
    claude.tool("chat_rules", action="propose", rule="Third")
    buttons = "#messages .rule-proposal-card .proposal-actions"
    desk.wait(f"document.querySelectorAll('{buttons}').length === 3", "three proposals in the chat")
    check("as text", desk.texts("#messages .rule-proposal-text")[0] == "First " + HTML)
    desk.wait("document.querySelectorAll('#rules-list .rule-card').length === 4", "the three pending proposals and the draft")
    for answer, words in (("[409, {error: 'Rule no longer exists.'}]", "Rule no longer exists."), ("[500, '<html>']", "Please try again."), ("'offline'", "Failed to fetch")):
        for label, text in (("Activate", "Could not update rule"), ("Dismiss", "Could not dismiss rule")):
            desk.clear_notices()
            desk.net(f"(m, p) => m === 'POST' ? {answer} : null")
            desk.click((buttons + " button", label))
            desk.told(f"{text}: {words}")
    desk.net(None)
    check("none settled", desk.js(f"document.querySelectorAll('{buttons}').length") == 3)
    desk.click((buttons + " button", "Activate"))
    desk.wait(f"document.querySelectorAll('{buttons}').length === 2", "activated")
    first = next(r for r in desk.api("rules") if r["text"].startswith("First"))
    check("active, by the agent", first["status"] == "active" and first["author"] == claude.name and desk.text("#rules-counter") == "1 active")
    desk.click((buttons + " button", "Add to drafts"))
    desk.wait(f"document.querySelectorAll('{buttons}').length === 1", "to the drafts")
    second = next(r for r in desk.api("rules") if r["text"] == "Second")
    check("a draft", second["status"] == "draft" and "Second" in desk.texts(TEXTS))
    desk.click((buttons + " button", "Dismiss"))
    desk.wait(f"document.querySelectorAll('{buttons}').length === 0", "dismissed")
    check("no rule, its text stays in the chat", not any(r["text"] == "Third" for r in desk.api("rules")) and "Third" in desk.texts("#messages .msg-text"))

    # --- Deleting an agent's rule starts an answer to it ---
    box = "document.querySelector('#input').value"
    desk.fill("#input", "a message I am writing")
    desk.click(button(second["id"], "Edit"))
    desk.click((card(second["id"]) + " .rule-edit-area button", "Delete…"))
    desk.sure("Delete", "Archive")
    desk.until(lambda: stored(desk, second["id"]) is None, "deleted")
    check("a message being written is not overwritten", desk.js(box) == "a message I am writing", desk.js(box))
    desk.fill("#input", "")
    desk.click(button(first["id"], "Edit"))
    desk.net("(m, p) => m === 'POST' ? [500, {error: 'The disk is full.'}] : null")
    desk.clear_notices()
    desk.click((card(first["id"]) + " .rule-edit-area button", "Delete…"))
    desk.sure("Delete", "Archive")
    desk.told("The disk is full.")
    time.sleep(.2)
    check("nobody is told of a deletion that failed", desk.js(box) == "", desk.js(box))
    desk.net(None)
    desk.fill("#input", "")
    desk.click((card(first["id"]) + " .rule-edit-area button", "Delete…"))
    desk.sure("Delete", "Archive")
    desk.wait(f"{box}.startsWith('@{claude.name} Rule rejected: \"First')", "an answer to the agent is started")
    check("with its reason, not sent", "(reason: Because" in desk.js(box) and not any("Rule rejected" in t for t in desk.texts("#messages .msg-text")))
    desk.fill("#input", "")


def edges(desk):
    long = make(desk, "W" * 1000, "activate")
    desk.room.resize(375, 740)
    time.sleep(.4)
    everything = "#rules-panel, #rules-panel *"
    check("it fits a phone", not desk.fits(everything), desk.fits(everything))
    desk.click("#rules-panel .jobs-create-btn")
    check("the form too", not desk.fits(everything), desk.fits(everything))
    desk.key("Escape")
    desk.click(button(long, "Edit"))
    check("and an edit", not desk.fits(everything), desk.fits(everything))
    desk.fill(card(long) + " textarea", "from a phone")
    desk.click((card(long) + " .rule-edit-area button", "Save"))
    desk.until(lambda: stored(desk, long)["text"] == "from a phone", "saved from a phone")
    desk.room.resize(1280, 800)
    time.sleep(.3)


def shared(desk, claude):
    clean(desk)
    desk.share("launch", claude.name)
    if not desk.sees("#rules-list"):
        desk.click("#rules-toggle")
    desk.wait("ruleBook.channel === 'launch' && ruleBook.rules.length === 0", "its own rules")
    desk.wait("document.querySelector('#rules-title').textContent === 'Rules' && document.querySelector('#rules-guide').textContent.includes('All agents in this channel')", "global page with team guidance")
    rows = lambda: desk.api("channel-work/launch")["rules"]
    texts = lambda: [t.split("\n")[0] for t in desk.texts(TEXTS)]
    desk.api("channel-work/launch/rules", "POST", {"action": "add", "text": HTML})
    desk.wait("document.querySelector('#rules-counter').textContent === '1 active'", "team rule added")
    mine = rows()[0]["id"]
    check("with who wrote it", desk.texts(CARD + " .rule-by") == ["by maya"])
    desk.click(button(mine, "Edit"))
    check("here it is Remove", (card(mine) + " .rule-edit-area button", "Remove") and "Remove" in desk.texts(card(mine) + " .rule-edit-area button"))
    desk.click((card(mine) + " .rule-edit-area button", "Remove"))
    desk.until(lambda: rows()[0]["status"] == "archived", "removed")
    check("no answer is started here", desk.js("document.querySelector('#input').value") == "")
    desk.wait(f"!!document.querySelector('{heading('archived')}:not(.empty-group)')", "kept in the archive")
    unfold(desk)
    check("without a bin", not desk.js("!!document.querySelector('#rules-list .archive-trash-zone')"))
    desk.click(button(mine, "Undo"))
    desk.until(lambda: rows()[0]["status"] == "active", "taken back")
    desk.wait("document.querySelector('#rules-counter').textContent === '1 active'", "shown")

    desk.click("#rules-toggle")
    claude.tool("chat_channel_work", channel="launch", kind="rule", action="add", text="Agent's " + HTML)
    desk.wait("document.querySelector('#rules-badge:not(.hidden)')?.checkVisibility({visibilityProperty: true})", "a proposal is counted on the button")
    desk.click("#rules-toggle")
    desk.wait("document.querySelector('.rules-group-header.pending')?.textContent.includes('(1)')", "pending team rule visible")
    check("it waits for approval", desk.text(heading("pending")) == "WAITING FOR APPROVAL (1)" and texts()[0] == "Agent's " + HTML)
    new = rows()[1]["id"]
    desk.click(button(new, "Approve"))
    desk.until(lambda: rows()[1]["status"] == "active", "approved")
    claude.tool("chat_channel_work", channel="launch", kind="rule", action="edit", item_id=mine, text="Better")
    desk.wait(f"document.querySelector('{heading('pending')}')?.textContent.includes('(1)')", "a proposed change")
    change = rows()[2]["id"]
    check("says what it replaces", "Replace rule #" in desk.text(card(change) + " .rule-text") and "→ Better" in desk.text(card(change) + " .rule-text"), desk.text(card(change)))
    desk.click(button(change, "Approve"))
    desk.until(lambda: rows()[0]["text"] == "Better", "applied")
    claude.tool("chat_channel_work", channel="launch", kind="rule", action="remove", item_id=mine)
    desk.wait(f"document.querySelector('{heading('pending')}')?.textContent.includes('(1)')", "a proposed removal")
    desk.click(button(rows()[3]["id"], "Decline"))
    desk.until(lambda: rows()[3]["status"] == "archived" and rows()[0]["status"] == "active", "declined")
    claude.tool("chat_channel_work", channel="launch", kind="rule", action="add", text="Nope")
    desk.wait(f"document.querySelector('{heading('pending')}')?.textContent.includes('(1)')", "one more")
    desk.click(button(rows()[4]["id"], "Decline"))
    desk.wait(f"!document.querySelector('{heading('pending')}')", "none waits")
    desk.clear_notices()
    desk.click(("#rules-panel .rules-remind-btn", "Remind agents"))
    desk.told("Agents get the active rules")
    desk.go('general')
    desk.wait("document.querySelector('#rules-list .rule-tags')?.textContent.includes('#launch')", "team rules are labelled in other channels")
    own = make(desk, "Own")
    desk.click(button(own, "Edit"))
    desk.go('launch')
    desk.wait("document.querySelector('#rules-list .rule-edit-field')?.value === 'Own'", "edit stays with the original rule")
    desk.click((card(own) + " .rule-edit-area button", "Cancel"))
    desk.click("#rules-panel .jobs-create-btn")
    desk.type("Ask first")
    desk.click((".create-btn", "Suggest rule"))
    approve = ".rule-tags [aria-label='Approve in #launch']"
    desk.click(approve)
    desk.until(lambda: any(r['text'] == 'Ask first' and r['status'] == 'active' for r in rows()), "team approval")
    desk.wait("document.querySelectorAll('.rule-tags .current').length > 0", "current channel marked")
    linked = next(r for r in desk.api('rules/book')['rules'] if r['text'] == 'Ask first')
    key = f".rule-card[data-key='{linked['id']}']"
    desk.click(key + " [aria-label='Edit channels']")
    desk.click(key + " .channel-picker input[type=checkbox]")
    desk.wait(f"document.querySelector(\"{key} .rule-tags\")?.textContent.includes('All my channels')", "all selected")
    after = next(r for r in desk.api('rules/book')['rules'] if r['id'] == linked['id'])
    check("All my channels preserves approved team tags", after['all'] and after['teams'][0]['rule'] == linked['teams'][0]['rule'] and after['teams'][0]['status'] == 'active')
    desk.click((key + " .rule-controls button", "Edit"))
    desk.fill(key + " .rule-edit-field", "Ask twice")
    desk.click(key + " .save-btn")
    desk.wait("document.querySelector('.rule-tags [aria-label=\"Approve in #launch\"]')?.parentNode.textContent.includes('Ask first → Ask twice')", "both versions visible before approval")
    desk.click(approve)
    desk.until(lambda: any(r['text'] == 'Ask twice' and r['status'] == 'active' for r in rows()), 'new version approved')
    desk.click((key + " .rule-controls button", "Archive"))
    desk.sure("Cancel", "#launch")
    desk.click((key + " .rule-controls button", "Archive"))
    desk.sure("Archive", "everyone there")
    desk.until(lambda: not any(r['text'] == 'Ask twice' and r['status'] == 'active' for r in rows()), 'removed from team too')
    unfold(desk)
    desk.click((key + " .rule-controls button", "Reactivate"))
    desk.click(approve)
    desk.until(lambda: any(r['text'] == 'Ask twice' and r['status'] == 'active' for r in rows()), 'team asked again')
    desk.click((key + " .rule-controls button", "Edit"))
    desk.click(key + " .delete-inline-btn")
    desk.sure("Delete", "everyone there")
    desk.until(lambda: stored(desk, linked['id']) is None and not any(r['text'] == 'Ask twice' and r['status'] == 'active' for r in rows()), 'deleted from both')
    desk.go('general')


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        # The chat stays in reach beside the page here. Pages over the chat: side_lists.py.
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('wingsdesk-page-beside', '1')")
        desk.open()
        rule = creating(desk)
        moving(desk, rule)
        editing(desk, rule)
        cards(desk)
        claude = Agent(room, "claude")
        desk.wait("Object.keys(agentConfig).length >= 1", "an agent")
        proposals(desk, claude)
        edges(desk)
        shared(desk, claude)
        check("no markup ran", desk.js("__hit") == 0)
        check("no error in the page", not desk.js("__errors.length"), desk.js("__errors"))
        claude.on = False
    print("rules_panel: all passed")


if __name__ == "__main__":
    main()
