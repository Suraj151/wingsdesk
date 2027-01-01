"""Sessions and scheduled messages of maya's channel, used by ben, who holds Full system access to maya's computer: he sees and
does what maya does there, both pages show the same, and everything goes away with the access.

Two real installations. Run: python co_owner_work.py [--shots FOLDER]
"""
import json
from urllib.request import Request, urlopen

from layout_matrix import AUDIT
from live_harness import LiveRoom
from system_rooms import api, begin, card, chat, click, give, ok, panel, put, says, shot, workspace

BAR, MODAL, STRIP = "document.querySelector('#session-bar')", "document.querySelector('#session-launcher-modal')", "document.querySelector('#schedules-bar')"
POPOVER, ASKED = "document.querySelector('#schedule-popover')", "document.querySelector('dialog.schedule-dialog[open]')"
ERRORS = "window.addEventListener('error', e => (window.__errors ||= []).push(e.message)); window.addEventListener('unhandledrejection', e => (window.__errors ||= []).push(String(e.reason)))"


def seen(where):
    return f"!!document.querySelector({json.dumps(where)})?.checkVisibility({{visibilityProperty: true}})"


def press(page, where):
    page.wait(seen(where), where, 400)
    x, y = page.js(f"(() => {{ const b = document.querySelector({json.dumps(where)}); b.scrollIntoView({{block:'center'}}); const r = b.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()")
    for event in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)


def write(page, text):
    page.js(f"(i => {{ i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); i.focus(); }})(document.querySelector('#input'))")


def gone(page, where, what):
    page.wait(f"!({seen(where)})", what, 600)
    print("ok:", what, flush=True)


with LiveRoom() as maya, LiveRoom() as ben:
    agent, token = begin(maya, {"ben": ben})[maya]

    def answer(text):
        """maya's agent says something in the channel, with its real tool."""
        body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="chat_send", arguments=dict(sender=agent, channel="launch", message=text)))
        with urlopen(Request(maya.mcp_url, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                                       "Accept": "application/json, text/event-stream"}), timeout=15) as got:
            said = got.read().decode()
        assert "Sent (id=" in said, said

    workspace(maya, "shop")
    for page in (maya, ben):
        page.js(ERRORS)
    chat(ben)
    chat(maya)
    for where in ("#session-new", "#session-new-top", "#schedule-btn"):
        ok(f"a plain member has no {where}", not ben.js(seen(where)))

    panel(ben)
    click(ben, "Ask for access", card("shop"))
    says(maya, "ben wants to use", "maya sees the request", "document.querySelector('#workspace-asks')")
    give(maya)
    chat(ben)
    chat(maya)
    ben.wait("!!CoOwner.now()", "the host's list arrives with the access", 600)
    ok("the note no longer says that sessions are off", "work only in your own channels" not in ben.js("document.querySelector('#shared-note').innerText"))

    # --- A session ---
    press(ben, "#session-new")
    says(ben, "#launch", "the window names the channel as people do", MODAL)
    says(ben, "ends when your Full system access ends", "and says how long it lasts", MODAL)
    ok("no agent proposes steps here", "Design your own" not in ben.js(MODAL + ".innerText"))
    press(ben, ".session-tmpl-card")
    put(ben, "#session-goal-input", "A name for the shop")
    press(ben, ".session-more > summary")
    ok("no other channel of maya is offered", not ben.js("!!document.querySelector('#session-read, #session-own-channel')") and "general" not in ben.js(MODAL + ".innerText"))
    cast = ben.js("[...document.querySelector('.session-cast-select').options].map(o => o.textContent)")
    ok("only maya's agent and maya", cast == ["claude", "maya (owner)"], cast)
    ok("maya's workspace can be chosen", "shop" in ben.js("[...document.querySelector('#session-workspace').options].map(o => o.textContent)"))
    shot(ben, "co-session-form")
    click(ben, "Start session", MODAL)
    for page, name in ((ben, "ben"), (maya, "maya")):
        says(page, "Waiting for claude", f"{name} sees the running session", BAR)
    ben.wait(f"!{MODAL}", "the window closes")
    ok("maya's list says who started it", maya.js("activeSessionNow().started_by") == "ben")
    ok("it works in maya's channel", maya.js("activeSessionNow().channel") == "launch")
    ben.js(AUDIT)
    for size in ((1280, 800), (800, 600), (480, 800)):
        ben.resize(*size)
        for theme in ("default", "light"):
            ben.js(f"document.documentElement.dataset.theme = {json.dumps(theme)}; new Promise(r => setTimeout(r, 300))")
            found = ben.js("window.__audit('#session-bar')")
            ok(f"readable {size} {theme}", not found, found)
            shot(ben, f"co-session-{size[0]}-{theme}")
    ben.resize(1280, 800)
    press(ben, "#session-pause-btn")
    for page in (ben, maya):
        says(page, "Paused", "paused on both", BAR)
    press(maya, "#session-pause-btn")
    says(ben, "Waiting for claude", "what maya does comes to ben without a reload", BAR)
    step = ben.js("activeSessionNow().current_phase * 100 + activeSessionNow().current_turn")
    click(ben, "Skip turn", BAR)
    maya.wait(f"activeSessionNow()?.current_phase * 100 + activeSessionNow()?.current_turn !== {step}", "ben's skip counts at maya's", 400)
    ben.wait("activeSessionNow()?.current_phase * 100 + activeSessionNow()?.current_turn === " + str(maya.js("activeSessionNow().current_phase * 100 + activeSessionNow().current_turn")), "the same step on both", 400)
    for n in range(60):  # the agent takes its turns until its result waits
        if maya.js("activeSessionNow()?.state") == "review":
            break
        answer(f"Answer {n}: call it The Corner. AGREE")
        maya.js("new Promise(r => setTimeout(r, 250))")
    for page in (maya, ben):
        says(page, "Result ready", "the result waits for a decision", BAR)
    ok("ben is told what he can do", "Discuss more" in ben.js(BAR + ".innerText") and "Write it here" not in ben.js(BAR + ".innerText"))
    shot(ben, "co-result")
    click(ben, "Discuss more", BAR)
    maya.wait("activeSessionNow()?.state !== 'review'", "ben wants more discussion", 400)
    for n in range(60):
        if maya.js("activeSessionNow()?.state") == "review":
            break
        answer(f"Second answer {n}: The Corner it is. AGREE")
        maya.js("new Promise(r => setTimeout(r, 250))")
    says(ben, "Result ready", "the second result", BAR)
    click(ben, "Accept result", BAR)
    gone(maya, "#session-bar:not(.session-elsewhere)", "accepted for maya too")
    for page, name in ((maya, "maya"), (ben, "ben")):
        says(page, "Results in #launch", f"{name} finds the result in the list", "document.querySelector('#session-dock-list')")
    press(ben, "#session-dock-list .session-dock-past")
    says(ben, "The Corner", "ben reads the result", MODAL)
    ok("it is maya's list: no Rename or Remove for ben", not ben.js(f"[...{MODAL}.querySelectorAll('button')].some(b => /^(Rename|Remove)/.test(b.textContent))"))
    ok("and nobody says the channel was deleted", "was deleted" not in ben.js(MODAL + ".innerText"))
    press(ben, ".session-x")

    press(ben, "#session-new")
    press(ben, ".session-tmpl-card")
    put(ben, "#session-goal-input", "One that is ended")
    click(ben, "Start session", MODAL)
    ben.wait(f"!{MODAL} && !!activeSessionNow()", "a session to end", 400)
    press(ben, "#session-end-btn")
    press(ben, "#session-end-confirm .session-inline-confirm-yes")
    gone(maya, "#session-bar:not(.session-elsewhere)", "ben ended it for maya too")
    gone(ben, "#session-bar:not(.session-elsewhere)", "and for himself")

    # --- Scheduled messages ---
    write(ben, "@ben/codex look at it")
    press(ben, "#schedule-btn")
    says(ben, "is no agent of maya", "ben's own agent is refused, in words", POPOVER)
    write(ben, "@maya/claude look at the shop")
    ben.js("updateSchedulePopoverState()")
    press(ben, ".sched-pop-submit")
    for page, name in ((ben, "ben"), (maya, "maya")):
        says(page, "look at the shop", f"{name} sees the scheduled message", STRIP)
    row = api(maya, "/api/schedules")[0]
    ok("it is for maya's agent, in this channel, by ben", (row["targets"], row["channel"], row["created_by"]) == (["claude"], "launch", "ben"), row)
    ok("the text box is empty again", not ben.js("document.querySelector('#input').value"))
    shot(ben, "co-schedule")
    press(ben, ".schedule-toggle-inline")
    for page in (ben, maya):
        says(page, "(paused)", "paused on both", STRIP)
    press(ben, ".schedule-edit-inline")
    says(ben, "#launch", "the edit window names the channel", ASKED)
    put(ben, "dialog.schedule-dialog textarea", "look at the whole shop")
    click(ben, "Save", ASKED)
    says(maya, "look at the whole shop", "maya sees ben's change", STRIP)
    press(ben, ".schedule-delete-inline")
    click(ben, "Delete", ASKED)
    for page in (ben, maya):
        gone(page, "#schedules-bar", "deleted on both")

    # --- With the access everything goes, on the open page too ---
    press(ben, "#session-new")
    press(ben, ".session-tmpl-card")
    put(ben, "#session-goal-input", "A second one")
    click(ben, "Start session", MODAL)
    says(maya, "Waiting for claude", "ben's second session runs", BAR)
    ben.wait(f"!{MODAL}", "ben's window closes")
    write(ben, "@maya/claude good morning")
    press(ben, "#schedule-btn")
    press(ben, ".sched-pop-submit")
    says(maya, "good morning", "and a message waits", STRIP)
    panel(maya)
    click(maya, "End access")
    for where in ("#session-new", "#schedule-btn", "#schedules-bar", "#session-bar"):
        gone(ben, where, f"ben's page has no {where} after the end")
    gone(ben, "#session-dock-list .session-dock-past", "nor maya's results")
    chat(maya)
    gone(maya, "#session-bar:not(.session-elsewhere)", "his session ended")
    gone(maya, "#schedules-bar", "his scheduled message is gone")
    key = ben.js("activeChannel")
    for action, data in (("look", {}), ("session-start", {"template_id": "x", "goal": "x"}), ("schedule-add", {"prompt": "x", "targets": ["claude"], "spec": "every 1h"})):
        status = ben.js(f"fetch('/api/shared/{key}/own', {{method: 'POST', headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}}, body: JSON.stringify({json.dumps(dict(action=action, data=data))})}}).then(r => r.status)")
        ok(f"{action} is refused after the end", status == 403, status)
    for page, name in ((maya, "maya"), (ben, "ben")):
        ok(f"no error on {name}'s page", not page.js("window.__errors || []"), page.js("window.__errors || []"))
print("all passed")
