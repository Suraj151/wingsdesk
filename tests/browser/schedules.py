"""Scheduled messages: once, in a while, repeating; pause, delete, limits and failing answers.

Run: ../../.tools/desktop-qt/bin/python schedules.py
"""
import time

from live_harness import LiveRoom
from page_tools import (Answer, api, check, click, finish, fits, key, one, ready, soon, stored, write)

ERROR = "document.querySelector('#sched-pop-error')"
SUBMIT = "document.querySelector('.sched-pop-submit')"


def text(page, message):
    click(page, "#input")
    write(page, message, over=True)


def number(page, box, value):
    click(page, "#" + box)
    write(page, str(value), over=True)
    key(page, "Tab")


def pick(page, box, value):
    """Choose in a list, as the browser does after a choice."""
    page.js(f"(() => {{ const s = document.getElementById('{box}'); if (![...s.options].some(o => o.value === '{value}')) throw new Error('no {value}'); s.value = '{value}'; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")


def bar(page):
    return page.js("document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true}) ? document.querySelector('#schedules-count').textContent + ' | ' + document.querySelector('#schedules-next').textContent : null")


def rows(page):
    return page.js("[...document.querySelectorAll('.schedule-row')].map(r => r.querySelector('.schedule-interval').textContent)")


def press(button):
    click(room, button)
    if "delete" in button:  # it asks first
        click(room, ".schedule-dialog .review-main")


def schedules(page):
    return api(page, "/api/schedules")


def clear(page):
    for s in schedules(page):
        api(page, f"/api/schedules/{s['id']}", method="DELETE")
    soon(page, "schedulesList.length === 0", "all schedules gone")


with LiveRoom() as room:
    room.register("codex")
    room.call("Emulation.setTimezoneOverride", timezoneId="Asia/Kolkata")
    ready(room)
    room.js("window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason)))")
    check("no bar without schedules", bar(room) is None)

    # --- who and what ---
    click(room, "#schedule-btn")
    check("the window opens", room.js(f"!!{one('#schedule-popover')}"))
    check("seven days to choose, today first", room.js("[...document.querySelectorAll('#sched-date option')].map(o => o.textContent).slice(0, 2).concat(document.querySelectorAll('#sched-date option').length)") == ["Today", "Tomorrow", 7])
    check("the suggested time is still to come, also late in the evening", room.js("getScheduleSendAtMs() > Date.now()"))
    click(room, ".sched-pop-submit")
    check("nothing typed is said in words", room.js(f"{ERROR}.textContent") == "Type a message first", room.js(f"{ERROR}.textContent"))
    click(room, ".sched-pop-close")
    check("the cross closes it", not room.js(one("#schedule-popover") + " != null"))
    click(room, "#schedule-btn")
    click(room, ".sched-pop-cancel")
    check("so does Cancel", not room.js(one("#schedule-popover") + " != null"))
    click(room, "#schedule-btn")
    click(room, "#timeline")
    check("and a click outside", not room.js(one("#schedule-popover") + " != null"))
    check("nothing was stored", schedules(room) == [])

    # --- once, at a time ---
    text(room, "@codex check <b>the build</b> <img src=x onerror=window.__ran=1>")
    click(room, "#schedule-btn")
    pick(room, "sched-date", room.js("document.getElementById('sched-date').options[0].value"))
    pick(room, "sched-hour", "12")
    pick(room, "sched-minute", "0")
    pick(room, "sched-ampm", "AM")
    check("a time that has passed is refused before sending", room.js(f"[{ERROR}.textContent, {SUBMIT}.disabled]") == ["That time has already passed", True], room.js(f"{ERROR}.textContent"))
    pick(room, "sched-date", room.js("document.querySelectorAll('#sched-date option')[1].value"))
    check("tomorrow midnight is fine", room.js(f"!{SUBMIT}.disabled && !{ERROR}.checkVisibility({{visibilityProperty: true}})"))
    click(room, ".sched-pop-submit", count=2)
    soon(room, "schedulesList.length === 1", "a double click makes one schedule")
    time.sleep(.4)
    made = schedules(room)
    midnight = room.js("new Date(new Date().getFullYear(), new Date().getMonth(), new Date().getDate() + 1).getTime() / 1000")
    check("the moment the person chose is stored", len(made) == 1 and made[0]["next_run"] == midnight and made[0]["one_shot"] and made[0]["targets"] == ["codex"], made)
    check("without the name in front", made[0]["prompt"] == "check <b>the build</b> <img src=x onerror=window.__ran=1>", made[0]["prompt"])
    check("it says tomorrow and shows the text as text", bar(room).startswith('@codex "check <b>the build</b> <img') and any(f"once tomorrow at {at}" in bar(room) for at in ("00:00", "12:00")), bar(room))
    check("the box is empty again", room.js("document.querySelector('#input').value") == "")

    # --- pause, go on, delete, with one schedule ---
    click(room, ".schedule-toggle-inline")
    soon(room, "document.querySelector('#schedules-count').textContent.endsWith('(paused)')", "paused")
    check("the server knows", schedules(room)[0]["active"] is False)
    click(room, ".schedule-toggle-inline[title=Resume]")
    soon(room, "document.querySelector('#schedules-next').textContent.includes('next in')", "goes on")
    click(room, ".schedule-delete-inline")
    click(room, ".schedule-dialog .review-main")
    soon(room, "!document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true})", "deleted, and the bar is gone")
    check("the server deleted it", schedules(room) == [])

    # --- in a while ---
    text(room, "@codex look again")
    click(room, "#schedule-btn")
    click(room, "#sched-relative")
    check("the date is dimmed", room.js("document.querySelectorAll('.sched-dimmed').length") == 2)
    number(room, "sched-rel-h", 0)
    number(room, "sched-rel-m", 0)
    check("no time at all is refused", room.js(f"[{ERROR}.textContent, {SUBMIT}.disabled]") == ["Set how long from now", True])
    number(room, "sched-rel-h", 999)
    number(room, "sched-rel-m", -7)
    check("numbers past the limits are brought back and shown", room.js("['sched-rel-h', 'sched-rel-m'].map(i => document.getElementById(i).value)") == ["72", "0"])
    click(room, "#sched-relative-fields .sched-num-btns button", "▲")
    check("the arrow stops at the limit", room.js("document.querySelector('#sched-rel-h').value") == "72")
    click(room, "#sched-relative-fields .sched-num-btns button", "▼")
    check("and goes down", room.js("document.querySelector('#sched-rel-h').value") == "71")
    number(room, "sched-rel-h", "")
    number(room, "sched-rel-m", 45)
    before = time.time()
    click(room, ".sched-pop-submit")
    soon(room, "schedulesList.length === 1", "scheduled in a while")
    made = schedules(room)[0]
    check("45 minutes from now", abs(made["next_run"] - before - 2700) < 5 and made["one_shot"], made["next_run"] - before)
    soon(room, f"!{one('#schedule-popover')}", "the window closes")
    click(room, "#schedule-btn")
    check("it opens on a date again", not room.js("document.querySelector('#sched-relative').checked"))
    key(room, "Escape")
    click(room, ".sched-pop-close") if room.js(f"!!{one('#schedule-popover')}") else None
    clear(room)

    # --- times in words ---
    def shown(seconds, **more):
        made = api(room, "/api/schedules", {"prompt": "x", "targets": ["codex"], "spec": "in 1m", "one_shot": True, "send_at": time.time() + seconds, **more})
        soon(room, f"schedulesList.some(s => s.id === '{made['id']}')", f"a schedule {seconds} s from now")
        said = bar(room)
        api(room, f"/api/schedules/{made['id']}", method="DELETE")
        room.wait("!schedulesList.length", "deleted")
        return said.split("next in ")[-1]
    check("less than a minute", shown(40) == "<1m")
    check("minutes", shown(600 - 5) == "10m")
    check("an hour is never 60 minutes", (said := shown(3590)) == "1h", said)
    check("hours and minutes", (said := shown(5400 - 5)) == "1h 30m", said)
    check("two hours are never 1h 60m", (said := shown(7190)) == "2h", said)
    check("days as a date", any(m in shown(3 * 86400) for m in "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()))
    later = api(room, "/api/schedules", {"prompt": "x", "targets": ["codex"], "spec": "in 1m", "one_shot": True, "send_at": time.time() + 3 * 86400})
    soon(room, "/^once on \\w+/.test(document.querySelector('#schedules-next').textContent)", "a later day is named")
    clear(room)

    # --- repeating ---
    def repeat(every, unit):
        text(room, f"@codex every {unit}")
        click(room, "#schedule-btn")
        if not room.js("document.querySelector('#sched-recurring').checked"):
            click(room, "#sched-recurring")
        number(room, "sched-interval-val", every)
        pick(room, "sched-interval-unit", unit)
        click(room, ".sched-pop-submit")
        soon(room, f"!{one('#schedule-popover')}", f"every {every} {unit} is taken")
        if room.js(f"!!{one('#schedule-popover')}"):
            print("   says:", room.js(f"{ERROR}.textContent"))
            click(room, ".sched-pop-close")
            return None
        return schedules(room)[-1]
    made = repeat(90, "minutes")
    check("every 90 minutes is stored", made and made["interval_seconds"] == 5400 and not made["one_shot"], made)
    check("and shown as that", "every 90m" in bar(room), bar(room))
    made = repeat(36, "hours")
    check("every 36 hours is stored", made and made["interval_seconds"] == 129600, made)
    repeat(2, "days")
    soon(room, "schedulesList.length === 3", "three schedules")
    check("the bar counts them", bar(room).startswith("3 active | next in"), bar(room))
    click(room, ".schedules-see-all")
    time.sleep(.4)  # the list slides
    check("each with its own interval", rows(room) == ["every 90m", "every 36h", "every 2d"], rows(room))
    click(room, ".schedule-row:nth-child(2) .schedule-toggle")
    soon(room, "document.querySelector('#schedules-count').textContent === '2 active, 1 paused'", "one paused")
    check("the server paused that one", [s["active"] for s in schedules(room)] == [True, False, True])
    click(room, ".schedule-row:nth-child(1) .schedule-toggle")
    soon(room, "document.querySelectorAll('.schedule-row.paused').length === 2", "another paused")
    click(room, ".schedule-row:nth-child(3) .schedule-toggle")
    soon(room, "document.querySelector('#schedules-count').textContent === '3 paused schedules'", "all paused")
    click(room, ".schedule-row:nth-child(1) .schedule-toggle")
    soon(room, "document.querySelector('#schedules-count').textContent === '1 active, 2 paused'", "one goes on")
    click(room, ".schedules-see-all")
    time.sleep(.4)  # the list slides
    soon(room, "document.querySelector('.schedules-see-all').textContent === 'See all' && !document.querySelector('#schedules-list').offsetHeight", "the list closes again")
    time.sleep(.3)
    check("its buttons are out of reach of the Tab key", room.js("(() => { const b = document.querySelector('.schedule-toggle'); b.focus(); return document.activeElement !== b; })()"))
    click(room, ".schedules-see-all")
    time.sleep(.4)  # the list slides
    room.resize(375, 740)
    time.sleep(.3)
    fits(room, "#schedules-bar, .schedule-row, .schedule-row button", "the list fits a phone")
    room.resize(1280, 800)
    click(room, ".schedule-row:nth-child(2) .schedule-delete")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList.length === 2", "one deleted")
    check("the right one", [s["interval_seconds"] for s in schedules(room)] == [5400, 172800])
    click(room, ".schedule-row:nth-child(1) .schedule-delete")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList.length === 1 && !document.querySelector('#schedules-list').offsetHeight", "with one left the list closes")
    clear(room)

    # --- limits of the number ---
    made = repeat(5000, "hours")
    check("no more than the box allows", made and made["interval_seconds"] == 99 * 3600, made)
    made = repeat(-4, "hours")
    check("nothing below one", made and made["interval_seconds"] == 3600, made)
    clear(room)
    api(room, "/api/schedules", {"prompt": "morning", "targets": ["codex"], "spec": "daily at 09:05"})
    soon(room, "document.querySelector('#schedules-next').textContent.startsWith('daily at 09:05')", "a daily one says its time")

    # --- answers that fail ---
    text(room, "@codex keep me")
    click(room, "#schedule-btn")
    if room.js("document.querySelector('#sched-recurring').checked"):
        click(room, "#sched-recurring")
    click(room, "#sched-relative")
    with Answer(room, "*/api/schedules", 500, {"error": "Disk is full"}) as server:
        click(room, ".sched-pop-submit")
        server.serve()
        soon(room, f"{ERROR}.textContent === 'Disk is full'", "the server's reason is shown")
    check("the window and the text stay", room.js(f"!!{one('#schedule-popover')} && document.querySelector('#input').value === '@codex keep me' && !{SUBMIT}.disabled"))
    with Answer(room, "*/api/schedules") as server:
        click(room, ".sched-pop-submit")
        server.serve()
        soon(room, f"{ERROR}.textContent === 'Failed to schedule'", "no answer is said as well")
    with Answer(room, "*/api/schedules", 502, "not what was expected") as server:
        click(room, ".sched-pop-submit")
        server.serve()
        soon(room, f"{ERROR}.textContent === 'Failed to schedule'", "an answer without a reason too")
    click(room, ".sched-pop-cancel")
    for button, what in ((".schedule-toggle-inline", "pausing"), (".schedule-delete-inline", "deleting")):
        with Answer(room, "*/api/schedules/*", 500, {"error": "no"}) as server:
            press(button)
            server.serve()
            soon(room, "!!document.querySelector('.toast--error, .schedule-dialog .review-warn-text:not(:empty)')", f"{what} that fails is said")
            if "delete" in button:
                key(room, "Escape")
            room.wait("!document.querySelector('.toast, .schedule-dialog')", "notice gone")
        with Answer(room, "*/api/schedules/*") as server:
            press(button)
            server.serve()
            soon(room, "!!document.querySelector('.toast--error, .schedule-dialog .review-warn-text:not(:empty)')", f"{what} without an answer is said")
            if "delete" in button:
                key(room, "Escape")
            room.wait("!document.querySelector('.toast, .schedule-dialog')", "notice gone")
    check("it is still there and active", schedules(room)[0]["active"] is True and bar(room).startswith('@codex "morning"'))

    # --- edit: other words keep the time, a paused one stays paused, Cancel changes nothing ---
    before = schedules(room)[0]
    click(room, ".schedule-edit-inline")
    room.js("(() => { const t = document.querySelector('.schedule-dialog textarea'); t.value = 'evening'; t.dispatchEvent(new Event('input')); })()")
    key(room, "Escape")
    check("Cancel changes nothing", schedules(room)[0] == before)
    click(room, ".schedule-toggle-inline")
    soon(room, "schedulesList[0].active === false", "paused")
    click(room, ".schedule-edit-inline")
    room.js("(() => { const t = document.querySelector('.schedule-dialog textarea'); t.value = 'evening'; t.dispatchEvent(new Event('input')); })()")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList[0].prompt === 'evening'", "other words")
    now = schedules(room)[0]
    check("same time, still paused", (now["next_run"], now["active"], now["id"]) == (before["next_run"], False, before["id"]), now)
    click(room, ".schedule-edit-inline")
    room.js("(() => { const d = document.querySelector('.schedule-dialog'), k = d.querySelector('select'); k.value = 'every'; k.dispatchEvent(new Event('change')); d.querySelector('input[type=number]').value = 3; d.querySelectorAll('select')[1].value = '3600'; })()")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList[0].interval_seconds === 10800", "another time")
    check("one schedule as before", len(schedules(room)) == 1 and schedules(room)[0]["daily_at"] is None)
    click(room, ".schedule-toggle-inline")
    soon(room, "schedulesList[0].active === true", "goes on")

    # --- # tags while editing: the same list as in the message box, which keeps its own draft and tags ---
    room.js("""fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
        body: JSON.stringify({title: 'Fix the cart', type: 'job', channel: 'general', created_by: 'user'})}).then(r => r.status)""")
    room.wait("(window.tagJobs?.() || []).length === 1", "the job is known")
    room.js("(() => { const i = document.querySelector('#input'); i.value = 'my draft'; i.dispatchEvent(new Event('input')); })()")
    click(room, ".schedule-edit-inline")
    room.js("document.querySelector('.schedule-dialog textarea').select()")
    room.call("Input.insertText", text="look at #fix")
    soon(room, "!!document.querySelector('.schedule-dialog #tag-menu:not(.hidden) .tag-item')", "the list opens in the dialog")
    fits(room, ".schedule-dialog #tag-menu, .schedule-dialog .review-main", "it can be read and the buttons stay")
    key(room, "Escape")
    check("Escape closes only the list", room.js("!!document.querySelector('.schedule-dialog') && document.querySelector('#tag-menu').classList.contains('hidden')"))
    room.call("Input.insertText", text=" #fix")
    soon(room, "!!document.querySelector('.schedule-dialog #tag-menu:not(.hidden) .tag-item')", "another # opens it again")
    key(room, "Tab")
    soon(room, "document.querySelector('.schedule-dialog textarea').value.includes('#Fix-the-cart')", "picked with Tab")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList[0].refs?.length === 1", "the tag is saved")
    check("with its kind and name", [(r["type"], r["name"]) for r in schedules(room)[0]["refs"]] == [("job", "Fix the cart")], schedules(room)[0])
    check("the list is back at the message box", room.js("!document.querySelector('.schedule-dialog') && document.querySelector('#tag-menu').parentNode.contains(document.querySelector('#input'))"))
    check("the draft is untouched", room.js("document.querySelector('#input').value") == "my draft")
    click(room, ".schedule-edit-inline")
    room.js("(() => { const t = document.querySelector('.schedule-dialog textarea'); t.value = t.value.replace('look', 'Look'); t.dispatchEvent(new Event('input')); })()")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList[0].prompt.startsWith('Look')", "other words")
    check("a tag that stays in the text stays a tag", len(schedules(room)[0].get("refs", [])) == 1)
    click(room, ".schedule-edit-inline")
    room.js("(() => { const t = document.querySelector('.schedule-dialog textarea'); t.value = 'evening'; t.dispatchEvent(new Event('input')); })()")
    click(room, ".schedule-dialog .review-main")
    soon(room, "schedulesList[0].prompt === 'evening'", "without the tag")
    check("a tag that was taken out is gone", not schedules(room)[0].get("refs"))
    room.js("(() => { const i = document.querySelector('#input'); i.focus(); i.value = '#fix'; i.setSelectionRange(4, 4); i.dispatchEvent(new Event('input')); })()")
    soon(room, "!!document.querySelector('#tag-menu:not(.hidden) .tag-item')", "the list works in the message box again")
    room.js("(() => { const i = document.querySelector('#input'); i.value = ''; i.dispatchEvent(new Event('input')); })()")

    # --- a phone, the keyboard ---
    room.resize(375, 740)
    time.sleep(.3)
    click(room, "#schedule-btn")
    fits(room, "#schedule-popover, #schedule-popover button, #schedule-popover select", "the window fits a phone")
    key(room, "Escape")
    check("Escape closes the window", not room.js(f"!!{one('#schedule-popover')}"))
    check("and the clock button has the focus", room.js("document.activeElement.id") == "schedule-btn", room.js("document.activeElement.id"))
    # A name inside a sentence stays, and a long message is kept whole.
    clear(room)
    long = "@codex ask @claude to check " + "every page " * 120 + "END"
    text(room, long)
    click(room, "#schedule-btn")
    click(room, "#sched-relative")
    room.js(f"{SUBMIT}.click()")
    soon(room, "schedulesList.length === 1", "the long one is stored")
    made = schedules(room)
    check("a long message is kept whole, with the name in the sentence", len(made) == 1 and made[0]["prompt"] == long.removeprefix("@codex ") and sorted(made[0]["targets"]) == ["claude", "codex"], made and (len(made[0]["prompt"]), made[0]["targets"]))
    # owner/agent: never a part of the name, and never somebody else's agent.
    clear(room)
    text(room, "@suraj/codex review the cart")
    click(room, "#schedule-btn")
    check("somebody else's agent is refused in words", room.js(f"[{ERROR}.textContent, {SUBMIT}.disabled]") == ["@suraj/codex belongs to somebody else. Only your own agents can get a scheduled message.", True], room.js(f"{ERROR}.textContent"))
    # Not typed: a reply to that agent. The host's page offers asha's Codex in the channel.
    text(room, "review")
    reply = room.js("""(() => { const usable = Shared.usable; Shared.usable = c => [...usable(c), 'asha/codex']; Recipients.replyTo('asha/codex');
        const seen = [scheduleNobody('review'), [...scheduleTargets('review')]]; updateSchedulePopoverState();
        seen.push(document.querySelector('.sched-pop-submit').disabled); Recipients.replyTo(null); Shared.usable = usable; return seen; })()""")
    check("a reply to somebody else's agent is refused too", reply == ["@asha/codex belongs to somebody else. Only your own agents can get a scheduled message.", [], True], reply)
    text(room, "@suraj/codex review the cart")
    room.js("window.__me = Shared.me; Shared.me = () => 'Suraj'; updateSchedulePopoverState(); 1")
    check("my own agent with my name is that agent", room.js("[...scheduleTargets('@suraj/codex review the cart')]") == ["codex"])
    room.js("document.querySelector('#sched-relative').click()")
    room.js(f"{SUBMIT}.click()")
    soon(room, "schedulesList.length === 1", "it is stored")
    made = schedules(room)
    check("with the whole text", (made[0]["targets"], made[0]["prompt"]) == (["codex"], "review the cart"), made)
    room.js("Shared.me = window.__me; 1")
    check("no page errors, nothing ran from a message", room.js("[__errors, window.__ran ?? null]") == [[], None], room.js("__errors"))
finish("schedules")
