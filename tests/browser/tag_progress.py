"""Every place that adds or removes a channel tag shows that it is waiting (owner #4483), with a slow server (3 s),
an error (500 / 409) and double clicks. Pattern: Slack / GitHub labels for tags, VS Code for Save buttons.

Each step reads the page 100 ms and 1 s after the click and after the answer. WD_SHOTS=<folder> keeps a picture of each frame.
Run: <desktop-qt python> tag_progress.py
"""
import base64
import os
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk, check
from workspace_channels import MOCK, EDIT, FIELD, SAVE

SLOW = "new Promise(done => setTimeout(done, 3000))"
RESULTS = []


def shot(desk, name):
    if where := os.environ.get("WD_SHOTS"):
        Path(where, f"tag-{name}.png").write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png")["data"]))


def picture(desk, selector, name):
    """WD_DOCS=<docs/images>: the waiting state as the docs show it, cut to one card."""
    if not (where := os.environ.get("WD_DOCS")):
        return
    r = desk.js(f"(() => {{ const b = document.querySelector({selector!r}).getBoundingClientRect(); return [b.x, b.y, b.width, b.height]; }})()")
    clip = {"x": r[0] - 8, "y": r[1] - 8, "width": r[2] + 16, "height": r[3] + 16, "scale": 1}
    Path(where, name).write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png", clip=clip)["data"]))


def frames(desk, name, read, want_busy, after):
    """read(): JS giving the state; checked at 100 ms and 1 s (busy) and after the answer (after(state) is True)."""
    seen = []
    time.sleep(.1)
    seen.append(desk.js(read))
    shot(desk, name + "-100ms")
    time.sleep(.9)
    seen.append(desk.js(read))
    shot(desk, name + "-1s")
    if name.startswith("rule field Enter"):
        picture(desk, "#rules-list .rule-card:has(.channel-picker)", "rule-channels-saving.png")
    ok = all(want_busy(s) for s in seen)
    deadline = time.time() + 8
    while time.time() < deadline and not after(desk.js(read)):
        time.sleep(.1)
    final = desk.js(read)
    shot(desk, name + "-after")
    ok = ok and after(final)
    RESULTS.append((name, ok, seen + [final]))
    check(name, ok, seen + [final])


def rules(desk):
    rule = desk.api("rules/book", "POST", {"text": "Short sentences", "all": False, "channels": ["general", "launch"]})
    rid = rule.get("id") or rule.get("rule", {}).get("id")
    desk.js("toggleRulesPanel()")
    key = f".rule-card[data-key='{rid}']"
    desk.wait(f"!!document.querySelector(\"{key} [aria-label='Remove from #launch']\")", "rule card with #launch")
    x = f"{key} [aria-label='Remove from #launch']"
    state = f"""(() => {{ const b = document.querySelector("{x}");
        return b ? [b.disabled, b.classList.contains('is-pending'), b.closest('.channel-tag').getAttribute('aria-busy'),
                    getComputedStyle(b, '::before').animationName] : 'gone'; }})()"""
    path = f"/api/rules/book/{rid}/channels"
    busy = lambda s: s != 'gone' and s[0] and s[1] and s[2] == 'true' and s[3] == 'spin'

    # 0. an immediate error: the × is usable at once and the chip stays
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? [500, {{error: 'Disk is full'}}] : null")
    desk.click(x)
    time.sleep(.3)
    now = desk.js(state)
    ok = now != 'gone' and not now[0] and not now[1] and now[2] is None
    RESULTS.append(("rule chip x immediate 500: chip stays, × usable at once", ok, now))
    check("immediate error leaves the × usable", ok, now)
    desk.told("Disk is full")
    # 1. chip × with a slow error
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? new Promise(d => setTimeout(() => d([500, {{error: 'Disk is full'}}]), 1500)) : null")
    desk.click(x)
    frames(desk, "rule chip x error 500 (chip stays, toast, ready again)", state, busy,
           lambda s: s != 'gone' and not s[0] and not s[1] and s[2] is None)
    desk.told("Disk is full")
    # 2. redraw while it waits, then error, then retry
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? new Promise(d => setTimeout(() => d([500, {{error: 'Busy'}}]), 1500)) : null")
    desk.click(x)
    time.sleep(.2)
    desk.js("renderRulesPanel()")
    check("rule list drawn again while waiting: new × still waiting", busy(desk.js(state)), desk.js(state))
    desk.until(lambda: desk.js(state) != 'gone' and not desk.js(state)[0], "after redraw + error the × is usable")
    RESULTS.append(("rule chip x: redraw while waiting, then error -> usable", True, desk.js(state)))
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? {SLOW} : null")
    desk.click(x)
    desk.click(x)  # double click while it waits
    frames(desk, "rule chip x slow 3 s + double click (retry after error)", state, busy, lambda s: s == 'gone')
    check("one request for the double click", desk.calls("POST " + path) == 1, desk.calls("POST " + path))
    RESULTS[-1] = (RESULTS[-1][0] + f"; requests={desk.calls('POST ' + path)}", RESULTS[-1][1] and desk.calls("POST " + path) == 1, RESULTS[-1][2])

    # 3. Edit channels field: Enter on the list, slow
    desk.click(f"{key} [aria-label='Edit channels']")
    inp = f"{key} ~ .channel-picker input[role=combobox], {key} .channel-picker input[role=combobox]"
    desk.wait(f"!!document.querySelector(\"{inp}\")", "rule channel field")
    desk.click(inp)
    desk.type("study")
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? {SLOW} : null")
    desk.key("Enter")
    desk.key("Enter")
    pstate = """(() => { const f = document.querySelector('.channel-picker[aria-busy], .rule-card .channel-picker, #rules-list .channel-picker');
        const h = f?.querySelector('.channel-picker-hint');
        return f ? [f.getAttribute('aria-busy'), h.textContent, h.classList.contains('is-pending'), getComputedStyle(h, '::before').animationName] : 'none'; })()"""
    frames(desk, "rule field Enter adds #study slow 3 s + Enter twice", pstate,
           lambda s: s != 'none' and s[0] == 'true' and s[1] == 'Adding #study…' and s[2] and s[3] == 'spin',
           lambda s: s != 'none' and s[0] is None and not s[2])
    check("one request for Enter twice", desk.calls("POST " + path) == 1, desk.calls("POST " + path))
    desk.wait(f"!!document.querySelector(\"{key} [aria-label='Remove from #study']\")", "#study tag on the card")
    # 4. pick with the mouse, error
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? new Promise(d => setTimeout(() => d([500, {{error: 'Disk is full'}}]), 1500)) : null")
    inp2 = "#rules-list .channel-picker input[role=combobox]"
    desk.wait(f"!!document.querySelector('{inp2}')", "field still open")
    desk.click(inp2)
    desk.type("launch")
    desk.click(("#rules-list .channel-picker-options button", "#launch"))
    frames(desk, "rule field click adds #launch, error 500 -> 'Not saved. Try again.'", pstate,
           lambda s: s != 'none' and s[0] == 'true' and s[1] == 'Adding #launch…',
           lambda s: s != 'none' and s[0] is None and s[1] == 'Not saved. Try again.')
    # 5. All my channels tick, slow
    desk.net(f"(m, p) => m === 'POST' && p.endsWith('{path}') ? {SLOW} : null")
    desk.js("document.activeElement.blur()")
    desk.click("#rules-list .channel-picker input[type=checkbox]")
    frames(desk, "rule field tick 'All my channels' slow 3 s", pstate,
           lambda s: s != 'none' and s[0] == 'true' and s[1] == 'Saving…',
           lambda s: s != 'none' and s[0] is None)
    desk.net(None)
    desk.js("toggleRulesPanel()")


def workspaces(desk):
    desk.js(MOCK)
    desk.js("switchChannel('general'); PageStart['changes-panel'].show()")
    desk.wait(f"!!document.querySelector('{EDIT}')", "own channel editor")
    wstate = """(() => { const p = document.querySelector('.workspace-picker'); if (!p) return 'closed';
        const s = [...p.querySelectorAll('button')].find(b => ['Save', 'Confirm removal'].includes(b.textContent));
        return [s?.classList.contains('is-pending'), s?.disabled, p.querySelector('.channel-picker').getAttribute('aria-busy'),
                p.querySelector('.review-warn-text').textContent, s && getComputedStyle(s, '::before').animationName]; })()"""
    # add, slow, double click
    desk.click(EDIT)
    desk.click(FIELD)
    desk.type("study")
    desk.key("Enter")
    desk.js("fixture.pause = true")
    desk.click(SAVE)
    desk.click(SAVE)
    time.sleep(.1)
    s1 = desk.js(wstate)
    shot(desk, "workspace-add-100ms")
    time.sleep(.9)
    s2 = desk.js(wstate)
    shot(desk, "workspace-add-1s")
    picture(desk, "#workspace-list .workspace:has(.workspace-picker)", "workspace-channels-saving.png")
    desk.js("fixture.pause = false; fixture.resume()")
    desk.wait("!document.querySelector('.workspace-picker')", "saved")
    ok = all(s != 'closed' and s[0] and s[1] and s[2] == 'true' and s[3] == 'Adding to #study…' and s[4] == 'spin' for s in (s1, s2))
    ok = ok and desk.js("fixture.writes.length") == 1
    RESULTS.append(("workspace Edit channels: add #study, Save, slow + double click", ok, [s1, s2, desk.js("fixture.writes.length")]))
    check("workspace add waits visibly, one write", ok, [s1, s2])
    # removal with confirmation, error 409
    desk.click(EDIT)
    desk.click('.workspace-picker [aria-label="Remove from #launch"]')
    desk.click(SAVE)
    desk.js("fixture.pause = true; fixture.stale = true")
    desk.click((".workspace-picker button", "Confirm removal"))
    time.sleep(.1)
    s1 = desk.js(wstate)
    shot(desk, "workspace-remove-100ms")
    desk.js("fixture.pause = false; fixture.resume()")
    time.sleep(.5)
    s3 = desk.js(wstate)
    shot(desk, "workspace-remove-409-after")
    ok = s1 != 'closed' and s1[0] and s1[2] == 'true' and s1[3] == 'Removing from #launch…' and s3 != 'closed' and not s3[0] and not s3[1] and s3[2] is None \
        and 'Changed meanwhile' in s3[3]
    RESULTS.append(("workspace Confirm removal of #launch, 409 -> ring gone, message, Save usable", ok, [s1, s3]))
    check("workspace removal error", ok, [s1, s3])
    desk.js("fixture.stale = false")
    desk.key("Escape")


def skills(desk):
    desk.click("#side-head-skill .channel-sidebar-header-add")
    desk.wait("!!document.querySelector('#skills-page input[name=name]')", "new skill form")
    desk.fill("#skills-page input[name=name]", "wiring")
    desk.fill("#skills-page input[name=description]", "Wiring rules")
    desk.fill("#skills-page textarea[name=body]", "Use 5 V")
    sstate = """(() => { const s = document.querySelector('#skills-page [data-action=save]'); if (!s) return 'gone';
        return [s.classList.contains('is-pending'), s.disabled, document.querySelector('#skills-page .skill-channels')?.getAttribute('aria-busy'),
                getComputedStyle(s, '::before').animationName, document.querySelector('#skills-page .skill-problem:not([hidden])')?.textContent || '']; })()"""
    desk.net("(m, p) => m === 'POST' && p.startsWith('/api/skills') ? new Promise(d => setTimeout(() => d([500, {error: 'Disk is full'}]), 1500)) : null")
    desk.click("#skills-page [data-action=save]")
    desk.click("#skills-page [data-action=save]")
    frames(desk, "skill Make skill with channels, error 500 + double click", sstate,
           lambda s: s != 'gone' and s[0] and s[1] and s[2] == 'true' and s[3] == 'spin',
           lambda s: s != 'gone' and not s[0] and not s[1] and s[2] is None and 'Disk is full' in s[4])
    check("one request for the double click", desk.calls("POST /api/skills") == 1, desk.calls("POST /api/skills"))
    desk.net(f"(m, p) => m === 'POST' && p.startsWith('/api/skills') ? {SLOW} : null")
    desk.click("#skills-page [data-action=save]")
    frames(desk, "skill Make skill slow 3 s (retry after error)", sstate,
           lambda s: s != 'gone' and s[0] and s[2] == 'true',
           lambda s: s == 'gone' or not s[0])
    desk.net(None)


def restore(desk):
    """A failed save shows the server's state again (Codex #4493): All ticked with before=[general], untick, save fails."""
    got = desk.js("""(async () => {
        let n = 0, ok = false;
        const f = ChannelPicker.make({all: true, channels: [], before: ['general'], names: () => ['general', 'launch'],
            save: async () => { n++; return ok; }});
        document.body.append(f);
        const tick = f.querySelector('input[type=checkbox]');
        tick.click();
        await new Promise(r => setTimeout(r, 50));
        const failed = [JSON.stringify(f.selection()), tick.checked, f.querySelector('.channel-picker-hint').textContent, n];
        ok = true;
        tick.click();
        await new Promise(r => setTimeout(r, 50));
        const retried = [JSON.stringify(f.selection()), tick.checked, n];
        f.remove();
        return [failed, retried];
    })()""")
    ok = got[0][0] == '{"all":true,"channels":[]}' and got[0][1] and got[0][2] == 'Not saved. Try again.' and got[1][1] is False and got[1][2] == 2
    RESULTS.append(("failed untick of All channels shows the server state again, retry saves", ok, got))
    check("failed save restores the tick", ok, got)


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('wingsdesk-page-beside', '1')")
        desk.open()
        for name in ("launch", "study"):
            desk.js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{name}'}}))")
            desk.wait(f"channelList.includes('{name}')", name)
        restore(desk)
        rules(desk)
        skills(desk)
        workspaces(desk)
        check("no error in the page", not desk.js("__errors.length"), desk.js("__errors"))
    for name, ok, seen in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + "  " + str(seen))
    print("tag_progress: all passed")


if __name__ == "__main__":
    main()
