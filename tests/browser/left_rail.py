"""The left panel folds to a rail of icons: by its button, by Ctrl+B and by dragging its edge; it opens again the same ways.

Folded, the counts stay in sight, a message in another channel shows on the rail, the icons open their pages and the rail
stays folded, the middle gets the width, and the choice is kept after a reload. Keyboard only, dark and light, 1280 and 375.
"""
import json
import time

from layout_matrix import AUDIT, theme
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check
from side_lists import call

FOLDED = "document.body.classList.contains('side-folded')"
WIDTH = "Math.round(document.querySelector('#channel-sidebar').getBoundingClientRect().width)"
MIDDLE = "Math.round(document.querySelector('#app-main').getBoundingClientRect().width)"


def ctrl_b(room, focus="document.body"):
    room.js(f"(e => {{ document.activeElement?.blur(); e?.focus?.(); }})({focus})")
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="b", code="KeyB", windowsVirtualKeyCode=66, modifiers=2)


def visible(desk, selector):
    return desk.js(f"!!document.querySelector({json.dumps(selector)})?.checkVisibility({{visibilityProperty: true}})")


with LiveRoom(1280, 800) as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    claude = Agent(room, "claude")
    wait("!!agentConfig.claude", "agent online")
    for name in ("shop", "quiet"):
        js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
        wait(f"channelList.includes('{name}')", name)
    call(d, "/api/jobs", {"title": "job-general", "channel": "general", "created_by": "maya"})
    d.go("general")
    wait("document.querySelector('#side-job-count').textContent.trim() !== ''", "job count")

    wide, middle = js(WIDTH), js(MIDDLE)
    check("open panel is wide", wide >= 180, wide)
    check("fold button says what it does", js("document.querySelector('#side-rail-toggle').getAttribute('aria-expanded')") == "true")

    # The button is above Channels; Settings puts it at the bottom, and that is remembered.
    order = "(b => [b.nextElementSibling?.querySelector('[aria-controls=channel-sidebar-list]') ? 'top' : '', b.previousElementSibling?.id].join())(document.querySelector('#side-rail-toggle'))"
    check("the fold button is above Channels", js(order).startswith("top,") and js("document.querySelector('#side-rail-toggle').getBoundingClientRect().bottom <= document.querySelector('[aria-controls=channel-sidebar-list]').getBoundingClientRect().top + 1"), js(order))
    js("(s => { s.value = 'bottom'; s.dispatchEvent(new Event('change', {bubbles: true})); })(document.querySelector('#setting-fold-place'))")
    check("Settings: at the bottom", js(order) == ",side-foot", js(order))
    d.open()
    wait("document.querySelector('#side-rail-toggle').previousElementSibling?.id === 'side-foot'", "still at the bottom after a reload")
    check("the setting says so", js("document.querySelector('#setting-fold-place').value") == "bottom")
    d.click("#side-rail-toggle")
    wait(FOLDED, "folds from the bottom too")
    check("in sight at the bottom", js("document.querySelector('#side-rail-toggle').getBoundingClientRect().bottom <= innerHeight"))
    d.click("#side-rail-toggle")
    js("(s => { s.value = 'top'; s.dispatchEvent(new Event('change', {bubbles: true})); })(document.querySelector('#setting-fold-place'))")
    wait(f"!{FOLDED} && document.querySelector('#side-job-count').textContent.trim() !== ''", "open again, button on top")
    # 1. The button
    d.click("#side-rail-toggle")
    wait(FOLDED, "folded by the button")
    rail = js(WIDTH)
    check("rail is narrow", 44 <= rail <= 60, rail)
    check("the middle got wider", js(MIDDLE) >= middle + wide - rail - 2, (js(MIDDLE), middle))
    check("aria-expanded false when folded", js("document.querySelector('#side-rail-toggle').getAttribute('aria-expanded')") == "false")
    check("words are hidden", not visible(d, ".channel-sidebar-row-label") and not visible(d, "#side-all-channels") and not visible(d, "#side-job .side-name span"))
    check("job count still visible on the rail", visible(d, "#side-job-count"), d.text("#side-job-count"))
    check("open channel shown as initials", visible(d, ".channel-sidebar-row.active") and js("getComputedStyle(document.querySelector('.channel-sidebar-row.active'), '::before').content") in ('"#G"', '"#" "G"', '"#" attr(data-initial)'))
    check("quiet channels are on the rail too", visible(d, ".channel-sidebar-row[data-channel=quiet]"))
    check("a quiet channel has its first letter and its name as tip", js("(r => r.dataset.initial + r.title)(document.querySelector('.channel-sidebar-row[data-channel=quiet]'))") == "Q#quiet")
    job = "#side-job .side-name"
    check("the job is on the rail", visible(d, job) and js(f"document.querySelector('{job}').dataset.initial") == "J" and "job-general" in js(f"document.querySelector('{job}').title"))
    d.click(job)
    wait("!document.querySelector('#jobs-panel').classList.contains('hidden') && document.body.innerText.includes('job-general')", "a click on a job opens it")
    check("still folded after a job", js(FOLDED))
    js("closePages()")
    d.click(".channel-sidebar-row[data-channel=quiet]")
    wait("activeChannel === 'quiet'", "a click on a quiet channel opens it")
    d.click(".channel-sidebar-row[data-channel=general]")
    wait("activeChannel === 'general'", "back in general")
    check("nothing sticks out", not d.fits("#channel-sidebar, #channel-sidebar *"), d.fits("#channel-sidebar, #channel-sidebar *"))
    for tool in ("#rules-toggle", "#approvals-toggle", "#overview-toggle", "#settings-toggle"):
        r = js(f"(r => [r.width, r.left])(document.querySelector('{tool}').getBoundingClientRect())")
        check(f"{tool} is an icon inside the rail", visible(d, tool) and r[0] <= rail and r[1] >= 0, r)

    # Every icon stands in the middle of the rail, also with a dot or a number on it.
    js("""document.querySelector('#approvals-toggle').classList.add('ov-unpaired');
        const badge = document.querySelector('#rules-badge'); badge.classList.remove('hidden'); badge.textContent = '12'""")
    off = js("""(() => { const rail = document.querySelector('#channel-sidebar').getBoundingClientRect(), mid = rail.left + rail.width / 2, out = [];
        for (const e of document.querySelectorAll('#side-foot svg, #side-rail-toggle svg, .side-fold, .channel-sidebar-row, .side-list .side-name, #side-foot button')) {
            if (!e.checkVisibility({visibilityProperty: true})) continue;
            const r = e.getBoundingClientRect(), by = r.left + r.width / 2 - mid;
            if (Math.abs(by) > 1) out.push([e.id || e.getAttribute('aria-controls') || e.parentElement.id || e.className, by]);
        }
        // Drawn with ::before and ::after: nothing else in the button may take room beside the icon.
        for (const id of ['approvals-toggle', 'overview-toggle']) {
            const s = getComputedStyle(document.getElementById(id), '::after');
            if (s.content !== 'none' && s.position !== 'absolute') out.push([id, 'its dot takes room']);
        }
        return out; })()""")
    check("every icon is in the middle of the rail", not off, off)
    js("document.querySelector('#rules-badge').classList.add('hidden')")
    silent = js("""[...document.querySelectorAll('#channel-sidebar button')].filter(b => b.checkVisibility({visibilityProperty: true}) && (b.dispatchEvent(new PointerEvent('pointerover', {bubbles: true})), !b.title.trim())).map(b => b.id || b.className)""")
    check("every icon says what it is when the mouse is on it", not silent, silent)
    named = js("['rules', 'approvals', 'overview', 'settings'].map(n => document.getElementById(n + '-toggle').title.split(/[ :]/)[0]).join()")
    check("the tips have the names of the open panel", named == "Rules,Approvals,Agents,Settings", named)

    # Sizes fit the window, and the mark of the open channel is as large as its button. A shared channel's icon stays away.
    sizes = js("""(() => { const px = (s, e, p) => parseFloat(getComputedStyle(document.querySelector(s), e)[p]), row = '.channel-sidebar-row.active';
        const mark = document.createElement('span'); mark.innerHTML = '<svg width=14 height=14></svg>'; document.querySelector(row).append(mark);
        const seen = mark.checkVisibility({visibilityProperty: true}); mark.remove();
        return {letter: px(row, '::before', 'fontSize'), icon: px('.side-fold', '::before', 'width'), tool: Math.min(...[...document.querySelectorAll('#side-foot #app-tools button svg')].filter(e => e.checkVisibility({visibilityProperty: true})).map(e => e.getBoundingClientRect().width), px('#approvals-toggle', '::before', 'width'), px('#overview-toggle', '::before', 'width')),
                ring: px(row, null, 'outlineOffset') + px(row, null, 'outlineWidth'), seen}; })()""")
    check("letters and icons are as large as the rest of the window", sizes["letter"] >= 14 and sizes["icon"] >= 22 and sizes["tool"] >= 20, sizes)
    check("the ring is not larger than its button", sizes["ring"] <= 0, sizes)
    check("no other icon pushes the letter away", not sizes["seen"], sizes)

    # A low window: every group keeps a row that can be clicked, the rail scrolls, its last buttons stay in sight.
    call(d, "/api/workspaces?channel=general", {"name": "space"})
    js("Tags.load('general')")
    wait("!!document.querySelector('#side-workspace .side-name')?.checkVisibility({visibilityProperty: true})", "a workspace on the rail")
    for height in (560, 480):
        room.resize(1280, height)
        wait(f"innerHeight === {height}", "low window")
        time.sleep(.3)
        rows = js("['#channel-sidebar-list', '#side-job .side-rows', '#side-workspace .side-rows'].map(s => document.querySelector(s).clientHeight)")
        check(f"{height}: every group has room for a round button", min(rows) >= 34, rows)
        check(f"{height}: Settings and the fold button are in sight", js("['#settings-toggle', '#side-rail-toggle'].every(s => (r => r.top >= 0 && r.bottom <= innerHeight)(document.querySelector(s).getBoundingClientRect()))"))
        js("document.querySelector('#side-workspace .side-name').scrollIntoView({block: 'center'})")
        check(f"{height}: the workspace can be reached", js("(e => { const r = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); })(document.querySelector('#side-workspace .side-name'))"))
    room.resize(1280, 800)

    # 2. A message in another channel shows on the rail with its count and name
    claude.tool("chat_send", channel="shop", message="@maya the shop page is ready", choices=[])
    wait("!!document.querySelector('.channel-sidebar-row[data-channel=shop] .channel-sidebar-row-unread')?.checkVisibility({visibilityProperty: true})", "shop shows on the rail with a badge")
    check("its tooltip names it with the count", "unread" in js("document.querySelector('.channel-sidebar-row[data-channel=shop]').title"), js("document.querySelector('.channel-sidebar-row[data-channel=shop]').title"))

    # 3. Icons open their pages and the rail stays folded
    d.click("[aria-controls=side-job].side-fold")
    wait("!document.querySelector('#jobs-panel').classList.contains('hidden')", "jobs page from the rail")
    check("still folded after Jobs", js(FOLDED))
    check("Jobs icon has a tooltip with its count", js("document.querySelector('[aria-controls=side-job].side-fold').title").startswith("Jobs"), js("document.querySelector('[aria-controls=side-job].side-fold').title"))
    d.click("[aria-controls=side-workspace].side-fold")
    wait("!document.querySelector('#changes-panel').classList.contains('hidden')", "workspaces page from the rail")
    d.click("[aria-controls=channel-sidebar-list].side-fold")
    wait("!!document.querySelector('#all-channels-page[open]')", "All channels from the rail")
    check("still folded after All channels", js(FOLDED))
    d.click(".all-channels-back")
    wait("!document.querySelector('#all-channels-page')", "All channels closed")
    d.click("[aria-controls=session-dock-list].side-fold")
    wait("document.querySelector('#session-dock-list').classList.contains('rail-flyout')", "sessions beside the rail")
    d.key("Escape")
    wait("!document.querySelector('#session-dock-list').classList.contains('rail-flyout')", "Escape closes the sessions list")
    d.click(".channel-sidebar-row[data-channel=shop]")
    wait("activeChannel === 'shop'", "channel from the rail")
    check("still folded after a channel", js(FOLDED))
    d.click("#settings-toggle")
    wait("!document.querySelector('#settings-page').classList.contains('hidden')", "settings from the rail")
    js("closePages()")

    # 4. Remembered after a reload
    d.open()
    wait(FOLDED, "still folded after reload")
    check("rail width after reload", 44 <= js(WIDTH) <= 60, js(WIDTH))

    # 5. Ctrl+B, not while writing (there it makes text bold)
    ctrl_b(room)
    wait(f"!{FOLDED}", "Ctrl+B opens")
    check("same width as before", abs(js(WIDTH) - wide) <= 2, (js(WIDTH), wide))
    ctrl_b(room, "document.querySelector('#input')")
    time.sleep(.2)
    check("Ctrl+B in the message box leaves the panel", not js(FOLDED))
    ctrl_b(room)
    wait(FOLDED, "Ctrl+B folds")
    ctrl_b(room)
    wait(f"!{FOLDED}", "Ctrl+B opens again")

    # 6. Dragging the edge
    d.pull("#channel-sidebar-grip", -(wide - 90))
    wait(FOLDED, "dragged narrower than the threshold folds")
    check("folding by drag is remembered", js("localStorage.getItem('wingsdesk-channel-sidebar-folded')") == "1")
    check("the width before is kept", js("localStorage.getItem('wingsdesk-channel-sidebar-w')") in (None, str(wide)), js("localStorage.getItem('wingsdesk-channel-sidebar-w')"))
    d.pull("#channel-sidebar-grip", 200)
    wait(f"!{FOLDED}", "dragging the rail wider opens it")
    w = js(WIDTH)
    check("opened at the dragged width", 200 <= w <= 270, w)
    d.pull("#channel-sidebar-grip", -30)
    check("a small drag only resizes", not js(FOLDED) and abs(js(WIDTH) - (w - 30)) <= 3, js(WIDTH))

    # 7. Keyboard only: reach the button with Tab, Enter folds, Enter opens, focus stays on it
    js("document.querySelector('#side-rail-toggle').focus()")
    d.key("Enter")
    wait(FOLDED, "Enter folds")
    check("focus stays on the button", js("document.activeElement.id") == "side-rail-toggle")
    js("document.querySelector('[aria-controls=side-job].side-fold').focus()")
    d.key("Enter")
    wait("!document.querySelector('#jobs-panel').classList.contains('hidden')", "Enter on the Jobs icon opens jobs")
    js("closePages(); document.querySelector('#side-rail-toggle').focus()")
    d.key("Enter")
    wait(f"!{FOLDED}", "Enter opens")
    tabs = js("""(() => { const b = document.querySelector('#side-rail-toggle'); return b.tabIndex >= 0 && !b.disabled && b.checkVisibility({visibilityProperty: true}); })()""")
    check("button is in the Tab order", tabs)

    # 8. Dark and light: the rail's icons and badges are readable
    for name in ("default", "light"):
        theme(room, name)
        d.open()
        js("document.body.classList.contains('side-folded') || document.querySelector('#side-rail-toggle').click()")
        wait(FOLDED, "folded")
        fg, bg = js("(s => [s.color, getComputedStyle(document.querySelector('#channel-sidebar')).backgroundColor])(getComputedStyle(document.querySelector('[aria-controls=side-job].side-fold')))")
        check(f"{name}: icon colour differs from the panel", fg != bg, (fg, bg))
        audit = [p for p in js("__audit()") if "channel-sidebar" in p or "side-" in p or "app-tools" in p]
        check(f"{name}: layout audit of the rail is clean", not audit, audit)

    # 9. 375 px: the phone layout as before (channels in the top bar, no rail)
    room.resize(375, 740)
    d.open()
    check("375: the left panel is not shown", not visible(d, "#channel-sidebar"))
    check("375: channels in the top bar", visible(d, "#channel-tabs"))
    check("375: nothing sticks out", not d.fits("header, header *"), d.fits("header, header *"))
    ctrl_b(room)
    time.sleep(.2)
    check("375: Ctrl+B does nothing without the panel", visible(d, "#channel-tabs"))
    room.resize(1280, 800)
    wait("document.querySelector('#channel-sidebar').checkVisibility({visibilityProperty: true})", "panel back at 1280")

    assert not js("__errors"), js("__errors")
    print("PASS left rail: button, Ctrl+B, drag, badges, pages, reload, keyboard, themes, 1280 and 375")
