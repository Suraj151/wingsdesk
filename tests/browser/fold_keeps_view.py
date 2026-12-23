"""Folding or opening the left panel never changes what is open in the middle.

Reported on 21 December 2026: the Fold panel button closed the page that was open. Every view, folded and opened again with the
button (at both places), with Ctrl+B and by dragging the edge, by mouse and keyboard.
"""
import json
import sys

from live_harness import LiveRoom, ROOT
from panel_tools import Desk, check
from side_lists import call

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

FOLDED = "document.body.classList.contains('side-folded')"


def ctrl_b(room):
    room.js("document.activeElement?.blur()")
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="b", code="KeyB", windowsVirtualKeyCode=66, modifiers=2)


# Everything that says what the middle shows: open pages, windows, the job, the file, the channel, what is typed.
VIEW = """JSON.stringify([activeChannel, [...document.querySelectorAll('#app-main > :is(aside, dialog)')].filter(e => !e.classList.contains('hidden') && e.checkVisibility({visibilityProperty: true})).map(e => e.id || e.className.replace(/\\s*with-chat/, '')),
    [...document.querySelectorAll('dialog[open]')].map(d => d.id || d.className), board.openId, document.querySelector('.workspace-tab.active')?.textContent || '',
    document.querySelector('.workspace-views:not(.workspace-modes) [aria-pressed=true]')?.textContent || '', document.querySelector('.skill-field input')?.value || '', document.querySelector('#input').value])"""


def main():
    with LiveRoom(1366, 900) as room:
        d = Desk(room)
        d.open()
        js, wait = d.js, d.wait
        folder = nested(room.tmp)
        (folder / "README.md").write_text("# Shop\n\n" + "Words\n\n" * 80)
        made = call(d, "/api/workspaces?channel=general", {"name": "shop"})
        workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
        call(d, "/api/jobs", {"title": "Paint the door", "channel": "general", "created_by": "maya"})
        js("Tags.load('general')")
        wait("tagWorkspaces().some(w => w.linked) && !!document.querySelector('#side-workspace .side-name') && !!document.querySelector('#side-job .side-name')", "the left lists")

        def file(view):
            js("window.WorkspaceUse.enter(String(tagWorkspaces()[0].id), 'me')")
            row = "document.querySelector('[aria-label=Files] [data-path=\"README.md\"]')"
            wait(f"!!{row}", "files", 400)
            js(f"{row}.click()")
            wait(f"[...document.querySelectorAll('.workspace-views button')].some(b => b.textContent === '{view}')", view, 400)
            js(f"[...document.querySelectorAll('.workspace-views button')].find(b => b.textContent === '{view}').click()")
        shown = lambda selector: wait(f"!!document.querySelector({json.dumps(selector)})?.checkVisibility({{visibilityProperty: true}})", selector, 300)
        places = {
            "chat": lambda: None,
            "chat with a message begun": lambda: js("document.querySelector('#input').value = 'half a sent'"),
            "rules": lambda: (js("pageButton('rules-panel', true)"), shown("#rules-panel")),
            "approvals": lambda: (js("document.querySelector('#approvals-toggle').click()"), shown("#approvals-page")),
            "agents": lambda: (js("document.querySelector('#overview-toggle').click()"), shown("#agents-page")),
            "settings": lambda: (js("document.querySelector('#settings-toggle').click()"), shown("#settings-page")),
            "all jobs": lambda: (js("showAllJobs()"), shown("#jobs-panel")),
            "one job": lambda: (js("document.querySelector('#side-job .side-name').click()"), wait("board.openId != null", "job")),
            "all workspaces": lambda: (js("pageButton('changes-panel', true)"), shown("#changes-panel")),
            "a file": lambda: file("File"),
            "a preview": lambda: file("Preview"),
            "a file over the jobs page": lambda: (js("showAllJobs()"), shown("#jobs-panel"), file("File")),
            "a file over settings": lambda: (js("document.querySelector('#settings-toggle').click()"), shown("#settings-page"), file("File")),
            "all channels": lambda: (js("AllChannels.open()"), shown("#all-channels-page[open]")),
            "all skills": lambda: (js("Skills.open()"), shown("#skills-page[open]")),
            "a new skill, half written": lambda: (js("Skills.edit(null)"), shown(".skill-field input"), js("(i => { i.value = 'half'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('.skill-field input'))")),
        }

        def key():
            js("document.querySelector('#side-rail-toggle').focus()")
            d.key("Enter")
        ways = {"button": lambda: d.click("#side-rail-toggle"), "Enter": key, "Ctrl+B": lambda: ctrl_b(room),
                "edge": lambda: d.pull("#channel-sidebar-grip", 200 if js(FOLDED) else -170)}
        # The check itself: it has to notice each kind of page closing.
        for name in ("rules", "all jobs", "one job", "all workspaces", "settings", "agents", "approvals"):
            js("closeReader(); closePages()")
            places[name]()
            before = js(VIEW)
            js("closePages()")
            check(f"the test sees that {name} has closed", js(VIEW) != before, before)
        wrong, runs = [], 0
        for low in (False, True):
            js(f"(s => {{ s.value = '{'bottom' if low else 'top'}'; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})(document.querySelector('#setting-fold-place'))")
            for name, go in places.items():
                js("window.confirm = () => true; closeReader(); closePages(); document.querySelector('#input').value = ''")
                wait("!document.querySelector('#app-main > dialog[open]')", f"nothing open before {name}")
                go()
                d.settle() if hasattr(d, "settle") else None
                before = js(VIEW)
                for way, act in ways.items():
                    if low and way != "button":
                        continue
                    for state in ("folded", "opened"):
                        act()
                        wait(FOLDED if state == "folded" else f"!{FOLDED}", f"{name}: {state} with {way}")
                        js("new Promise(ok => requestAnimationFrame(() => setTimeout(ok, 60)))")
                        runs += 1
                        if (after := js(VIEW)) != before:
                            wrong.append((name, way, state, before, after))
                            before = after
        for w in wrong:
            print("CHANGED", *w)
        check("folding and opening never changes the middle", not wrong, f"{len(wrong)} of {runs}")
        assert not js("__errors"), js("__errors")
        print(f"PASS {len(places)} views, {runs} folds and openings, the view stays")


if __name__ == "__main__":
    main()
