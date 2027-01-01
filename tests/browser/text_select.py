"""In the desktop app everything one reads can be marked and copied, and the chrome around it can't, as in VS Code.

Every page of every_page.py is looked at, so a new page is covered by itself. Real drags on the texts people ask for.
"""
import json
import sys
import time

from diff_marks import as_in_app, copied, drag, mouse
from every_page import House
from live_harness import open_file
from panel_tools import check

# Buttons, tabs, headings, menus and rows of lists. Everything else is text to read.
CHROME = ("header, button, select, summary, #channel-sidebar, #channel-bar, .tool-head, .wt-pane, .job-card, .ov-row, .person-avatar, .xterm, .schedules-bar-summary, "
          ".jobs-group-header, .rules-group-header, .job-group-summary, [role=tab], [role=menu], [role=listbox]")
FIXED = f"""(() => {{ const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
    while ((n = w.nextNode())) {{ const p = n.parentElement; if (!n.data.trim() || p.closest('script, style, svg') || p.closest({CHROME!r}) || !p.checkVisibility({{visibilityProperty: true, opacityProperty: true}})) continue;
        if (getComputedStyle(p).userSelect === 'none') out.push(`${{p.tagName}}.${{p.className}}: ${{n.data.trim().slice(0, 40)}}`); }} return out; }})()"""
LOOSE = """(() => [...document.querySelectorAll('button, [role=tab], [role=treeitem], #channel-sidebar *')].filter(e => e.checkVisibility({visibilityProperty: true}) && e.textContent.trim() && !e.matches('input, textarea')
    && getComputedStyle(e).userSelect !== 'none').map(e => e.tagName + '.' + e.className).slice(0, 5))()"""


def read(room, selector, words, what):
    """A drag over these words of the first visible match copies exactly them."""
    room.wait(f"[...document.querySelectorAll({selector!r})].some(e => e.checkVisibility({{visibilityProperty: true}}) && e.textContent.includes({json.dumps(words)}))", what)
    ends = room.js(f"""(async () => {{ const box = [...document.querySelectorAll({selector!r})].find(e => e.checkVisibility({{visibilityProperty: true}}) && e.textContent.includes({json.dumps(words)}));
        box.scrollIntoView({{block: 'center'}});
        await new Promise(r => setTimeout(r, 300));  // the chat draws its rows when they come into view
        const w = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), r = document.createRange(); let n; while (!(n = w.nextNode()).data.includes({json.dumps(words)}));
        const from = n.data.indexOf({json.dumps(words)});
        return [from, from + {len(words)}].map(i => {{ r.setStart(n, i); r.collapse(true); const b = r.getBoundingClientRect(); return [b.x, b.y + b.height / 2]; }}); }})()""")
    drag(room, *ends)
    got = copied(room)
    check(f"copied: {what}", got == words, got)


def nothing_marked(room, what):
    got = room.js("getSelection().toString()")
    check(f"nothing is marked: {what}", not got.strip(), got)


with House(1440, 900) as h:
    room, desk, js = h.room, h.desk, h.desk.js
    for page in h.pages:
        h.go(page)
        as_in_app(room)
        fixed, loose = js(FIXED), js(LOOSE)
        check(f"{page}: text can be marked, chrome can't", not fixed and not loose, (fixed[:12], loose))

    for page, selector, words in (
            ("job", "#jobs-conv-title", "Export the report"), ("job", ".job-brief-text", "Please look at this."), ("job", ".job-msg-text", "I looked at the report."),
            ("rules", ".rule-text", "Round to the nearest cent"), ("chat", ".proposal-body", "They use the same total."), ("chat", ".msg-sender", "claude"),
            ("members", ".member-name", "Claude"), ("settings about", "dd", "0."), ("workspace", ".changes-head strong", "shop"), ("workspaces", ".workspace-title h3", "online-shop")):
        h.go(page)
        as_in_app(room)
        read(room, selector, words, f"{page}: {words}")

    # --- The strip for an update: its words, and it covers nothing ---
    h.go("workspace")
    desk.net("(m, url) => url.startsWith('/api/version_check') && [200, {state: 'update_available', available: true, current: '0.6.0', latest: '9.9.9', steps: []}]")
    js("HelpMenu.backgroundCheck()")
    read(room, "#update-notice", "9.9.9", "the version of an update")
    check("the strip stands below the page", js("document.querySelector('#app-body').getBoundingClientRect().bottom <= document.querySelector('#update-notice').getBoundingClientRect().top + 1"))
    desk.click(".update-notice-close")
    h.reset()

    # --- A review: its explanation and its path ---
    h.agents[0].tool("chat_show_changes", title="Round the total", problem="One cent was missing", fix="It is rounded now", tests=["Ran: 3 of 3 passed"], questions=[], channel="general",
                     workspace=str(h.space["id"]), steps=[{"title": "Rounded here", "path": "src/cart.py", "side": "new", "start": 5, "end": 5, "note": "The law wants whole cents."}])
    desk.wait("!document.querySelector('#review-card').hidden", "the card")
    desk.click("#review-card .review-main")
    read(room, ".review-note:not([hidden]) p", "The law wants whole cents.", "an explanation in a review")
    read(room, ".review-file strong", "src/cart.py", "the path in a review")
    desk.click((".review-head button", "Details"))
    read(room, ".review-fact", "One cent was missing", "the problem a review solves")

    # --- The files window: preview, discussion, rows, lines ---
    h.go("files")
    as_in_app(room)
    open_file(room, "README.md")
    desk.click((".workspace-views button", "Preview"))
    read(room, ".workspace-preview", "A small shop.", "the Markdown preview")
    desk.click((".workspace-views button", "Discussion"))
    desk.fill(".ff-input", "Please name the owner")
    desk.click(".ff-submit")
    read(room, ".ff-text", "Please name the owner", "a message in a file's discussion")
    js("getSelection().removeAllRanges()")
    for selector in (".wt-row[data-path='README.md']", ".workspace-tab-name", "#side-workspace .side-item", ".workspace-tree-divider", ".wt-split"):
        desk.click(selector, times=2)
        nothing_marked(room, f"two clicks on {selector}")
    for selector, move in ((".workspace-tree-divider", (90, 0)), (".wt-split", (0, -60)), (".wt-row[data-path='README.md']", (400, 60)), ("#channel-sidebar-grip", (60, 0))):
        js("getSelection().removeAllRanges()")
        x, y = desk.spot(selector)
        was = js(f"(b => [b.x, b.y])(document.querySelector({json.dumps(selector)}).getBoundingClientRect())")
        drag(room, (x, y), (x + move[0], y + move[1]))
        time.sleep(.1)
        nothing_marked(room, f"a drag on {selector}")
        now = js(f"(b => [b.x, b.y])(document.querySelector({json.dumps(selector)}).getBoundingClientRect())")
        check(f"{selector} {'stays' if 'wt-row' in selector else 'moves'}", ("wt-row" in selector) == (abs(now[0] - was[0]) + abs(now[1] - was[1]) < 20), (was, now))
    errors = js("window.__errors || []")
    check("no page errors", not errors, errors)
print("text_select: all passed")
