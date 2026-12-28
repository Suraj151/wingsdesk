"""A long text pasted into a form is never cut without a word: the field keeps all of it, says why it does not fit, and nothing is
sent until it does. Every form with a long text: new job, new rule, a rule's words, a skill, a scheduled message.

Pattern: GitHub's comment box. Run: ../../.tools/desktop-qt/bin/python whole_paste.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check


def words(length):
    return ("Put the newest change first. " * (length // 29 + 1))[:length - 6] + "THEEND"


def paste(desk, target, text):
    """Ctrl+V, as a person does."""
    desk.click(target)
    desk.js(f"navigator.clipboard.writeText({json.dumps(text)})")
    desk.js("(e => e.select())(document.activeElement)")
    desk.room.call("Input.dispatchKeyEvent", type="rawKeyDown", key="v", code="KeyV", windowsVirtualKeyCode=86, modifiers=2, commands=["paste"])
    desk.room.call("Input.dispatchKeyEvent", type="keyUp", key="v", code="KeyV", windowsVirtualKeyCode=86, modifiers=2)


def form(desk, name, field, most, sentence, send, saved):
    """Too long by a lot and by one: kept, said, not sent. Exactly the most: sent whole. `saved()` is what the server has."""
    note = f"document.getElementById(document.querySelector({json.dumps(field)}).getAttribute('aria-describedby'))"
    why = f"(e => e?.checkVisibility() ? e.textContent : '')({note})"
    before = saved()
    for length in (most + 4464, most + 1):
        text = words(length)
        paste(desk, field, text)
        desk.until(lambda: desk.js("document.activeElement.value.length") >= most, "pasted")
        got = desk.js("document.activeElement.value")
        check(f"{name}: all {length:,} characters are in the field", got == text, len(got))
        check(f"{name}: says why it does not fit", desk.js(why) == sentence.format(f"{most:,}", f"{length:,}"), desk.js(why))
        check(f"{name}: the reason is inside the window", desk.js(f"(r => r.top >= 0 && r.bottom <= innerHeight && r.right <= innerWidth)({note}.getBoundingClientRect())"))
        calls = desk.js("__net.calls.filter(c => !c.startsWith('GET')).length")
        send()
        time.sleep(.4)
        check(f"{name}: nothing is sent", saved() == before and desk.js("__net.calls.filter(c => !c.startsWith('GET')).length") == calls)
        check(f"{name}: the text stays, with the keyboard in it", desk.js(f"document.activeElement === document.querySelector({json.dumps(field)}) && document.activeElement.value") == text)
    text = words(most)
    paste(desk, field, text)
    desk.until(lambda: desk.js("document.activeElement.value.length") == most, "pasted")
    check(f"{name}: {most:,} characters fit", desk.js(why) == "", desk.js(why))
    send()
    desk.until(lambda: text in saved(), f"{name}: saved whole")


with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    room.call("Browser.grantPermissions", origin=room.base, permissions=["clipboardReadWrite", "clipboardSanitizedWrite"])
    codex = Agent(room, "codex")
    desk.wait("!!agentConfig.codex", "agent online")

    desk.click("#jobs-toggle")
    desk.wait("!!document.querySelector('#jobs-list .sb-ghost-card')", "no jobs yet")
    desk.click("#jobs-list .sb-ghost-card")
    desk.type("Long job")
    jobs = lambda: [j["body"] for j in desk.api("jobs")]
    form(desk, "new job", "#jobs-list .job-create-body", 65536, "A job description can have at most {} characters. This one has {}.",
         lambda: desk.click(("#jobs-list .create-btn", "Create")), jobs)
    # Closed and opened again: the text and the reason are there again
    desk.wait("!document.querySelector('.job-create-form')", "the form is closed")
    desk.js("showJobsListView(); showCreateJob()")
    paste(desk, "#jobs-list .job-create-body", words(70000))
    desk.js("showCreateJob(); showCreateJob()")
    check("new job: a long text comes back whole, with the reason", desk.js("(e => e.value.length + e.nextElementSibling.textContent)(document.querySelector('.job-create-body'))")
          == "70000A job description can have at most 65,536 characters. This one has 70,000.")
    # Whole characters count, as on the server: an emoji is one
    desk.js("(e => { e.value = String.fromCodePoint(0x1F600).repeat(65536); e.dispatchEvent(new Event('input')); })(document.querySelector('.job-create-body'))")
    check("new job: 65,536 emoji fit", desk.js("document.querySelector('.job-create-body').nextElementSibling.textContent") == "")
    desk.click(("#jobs-list .cancel-btn", "Cancel"))

    desk.js("closePages?.(); pageButton('rules-panel')")
    rules = lambda: [r["text"] for r in desk.api("rules")]
    desk.click("#rules-panel .jobs-create-btn")
    rule = "A rule can have at most {} characters. This one has {}."
    form(desk, "new rule", "#rules-list .rule-create-text", 1000, rule, lambda: desk.click((".create-btn", "Save draft")), rules)
    desk.wait("!!document.querySelector('.rule-card')", "the rule's card")
    desk.api("rules", "POST", {"action": "delete", "id": desk.api("rules")[0]["id"]})
    desk.wait("!document.querySelector('.rule-card')", "deleted")
    made = desk.api("rules", "POST", {"action": "propose", "text": "Short", "channel": "general"})
    desk.api("rules", "POST", {"action": "activate", "id": made["id"]})
    desk.click((".rule-card .rule-controls button", "Edit"))
    form(desk, "a rule's words", ".rule-card .rule-edit-field", 1000, rule, lambda: desk.click((".rule-edit-area button", "Save")), rules)

    desk.js("closePages?.()")
    desk.click("#side-head-skill .channel-sidebar-header-add")
    desk.wait("!!document.querySelector('#skills-page input[name=name]')", "new skill form")
    desk.fill("#skills-page input[name=name]", "long-skill")
    skills = lambda: [desk.api(f"skills/{s['id']}")["body"] for s in desk.api("skills")["skills"]]
    desk.fill("#skills-page textarea[name=body]", "x")
    paste(desk, "#skills-page input[name=description]", words(301))
    desk.click("#skills-page [data-action=save]")
    check("a skill's description: kept, said, not sent", desk.js("(e => [e.value.length, e.closest('label').nextElementSibling.textContent].join())(document.querySelector('#skills-page input[name=description]'))")
          == "301,The description can have at most 300 characters; this one has 301." and skills() == [])
    desk.fill("#skills-page input[name=description]", "Order of the notes")
    form(desk, "a skill", "#skills-page textarea[name=body]", 100000, "The instructions can have at most {} characters; these have {}.",
         lambda: desk.click("#skills-page [data-action=save]"), skills)

    desk.api("schedules", "POST", {"prompt": "Review the docs", "targets": ["codex"], "channel": "general", "spec": "every 2h", "created_by": "user"})
    desk.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); closePages?.()")
    desk.click(".schedule-edit-inline")
    form(desk, "a scheduled message", ".schedule-dialog textarea", 10000, "A scheduled message can have at most {} characters. This one has {}.",
         lambda: desk.click((".schedule-dialog button", "Save")), lambda: [s["prompt"] for s in desk.api("schedules")])
    check("no page errors", not desk.js("__errors"), desk.js("__errors"))
    codex.on = False
print("ALL OK")
