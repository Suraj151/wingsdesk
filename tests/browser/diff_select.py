"""The code of a changes view can be marked and copied as in VS Code, in the desktop app: without numbers and signs,
in an own workspace and a teammate's, over blank lines, while the page refreshes, and across the drawn part of a long file."""
import json
import sys
import time

from diff_marks import as_in_app, copied, drag, marks, mouse, spot
from live_harness import LiveRoom, ROOT, type_text
from panel_tools import check
from system_rooms import begin, workspace, api, pick, click, panel, card, says, DIALOG

sys.path.insert(0, str(ROOT / "tests"))
from submodule_fixture import git

LONG = [f"value_{i} = {i}" for i in range(20000)]
SMALL = [f"int value_{i} = {i};" for i in range(60)]


def choose(page, group, path):
    row = f"document.querySelector('.wt-row[data-group=\"{group}\"][data-path=\"{path}\"]')"
    page.wait(f"!!{row}", f"{path} in {group}", 600)
    at = page.js(f"(b => [b.x + 60, b.y + b.height / 2])({row}.getBoundingClientRect())")
    for kind in ("mousePressed", "mouseReleased"):
        mouse(page, kind, at)
    words = "Staged file → Working file" if group == "unstaged" else "Last commit → Staged file"
    page.wait(f"document.querySelector('.workspace-file:not([hidden]) .workspace-view')?.textContent.includes('{words}') && !!document.querySelector('.workspace-file[data-path=\"{path}\"]:not([hidden]) .changes-line')", f"{path}: {group}", 600)


def both_sides(page, who):
    choose(page, "unstaged", "a.cpp")
    marks(page, "int value_9 = 9;", "    return added;", "int value_9 = 9;\nint value_10 = 10;\nint value_11 = 11;\n    bool added = true;\n\n    return added;")
    kept = page.js("getSelection().toString()")
    time.sleep(11)  # the window asks for news every 8 and 10 seconds
    check(f"{who}: the selection stays while the page refreshes", kept and page.js("getSelection().toString()") == kept)
    choose(page, "staged", "a.cpp")
    marks(page, "int value_29 = 29;", "int staged = 1;", "int value_29 = 29;\nint value_30 = 30;\nint staged = 1;")
    check(f"{who}: Unstaged and Staged", True)


with LiveRoom(1440, 860) as maya, LiveRoom(1440, 860) as ben:
    begin(maya, {"ben": ben})
    folder = workspace(maya, "shop")
    git(folder, "init", "-q")
    for name, lines in (("a.cpp", SMALL), ("long.py", LONG)):
        (folder / name).write_text("\n".join(lines) + "\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "base")
    small = [*SMALL[:30], "int staged = 1;", *SMALL[31:]]
    (folder / "a.cpp").write_text("\n".join(small) + "\n")
    git(folder, "add", "a.cpp")
    (folder / "a.cpp").write_text("\n".join([*small[:10], "    bool added = true;", "", "    return added;", *small[12:]]) + "\n")
    (folder / "long.py").write_text("\n".join("new_" + l for l in LONG) + "\n")

    panel(ben)
    says(ben, "maya/shop", "ben sees the workspace")
    click(ben, "Ask for access", card("shop"))
    click(maya, "Choose access…", "document.querySelector('#workspace-asks')")
    maya.wait(f"!!{DIALOG}", "the access window")
    pick(maya, "Full system access")
    maya.js("document.querySelector('.workspace-danger input').click()")
    click(maya, "Allow", DIALOG)
    says(ben, "Permission given: Full system access", "ben has full system access")

    for page, who in ((maya, "own workspace"), (ben, "teammate's workspace")):
        page.wait("!!document.querySelector('#side-workspace .side-name')", "the workspace on the left", 600)
        page.js("document.querySelector('#side-workspace .side-name').click()")
        as_in_app(page)
        both_sides(page, who)

        # --- A long file: only some of its rows are drawn ---
        choose(page, "unstaged", "long.py")
        page.js("window.scroller = document.querySelector('.workspace-file:not([hidden]) .diff-scroll'); 0")
        total = page.js("document.querySelector('.workspace-file:not([hidden]) .changes-lines')._rows.length")
        shown = [l for l in page.js("document.querySelector('.workspace-file:not([hidden]) .changes-lines')._rows.map(r => r.line.slice(1))")]
        check("a long diff", total > 2000, total)
        to = total - 40
        start = spot(page, shown[3], 2)
        for kind in ("mousePressed", "mouseReleased"):
            mouse(page, kind, start)
        page.js(f"scroller.scrollTop = {to - 5} * 21")
        page.wait(f"[...scroller.querySelectorAll('.changes-line')].some(r => r._at === {to})", "the end is drawn")
        end = spot(page, shown[to], 5)
        for kind in ("mousePressed", "mouseReleased"):
            mouse(page, kind, end, modifiers=8)
        want = "\n".join([shown[3][2:], *shown[4:to], shown[to][:5]])
        got = copied(page)
        check("Shift+click far below copies everything in between", got == want, (len(got), len(want), got[:80], got[-80:]))
        page.js(f"scroller.scrollTop = {total // 2} * 21")
        page.wait(f"[...scroller.querySelectorAll('.changes-line')].some(r => r._at === {total // 2 + 5})", "the middle is drawn")
        check("also after scrolling on", copied(page) == want)
        drawn = page.js("scroller.querySelectorAll('.changes-line').length")
        check("few rows are drawn", drawn <= 502, drawn)
        check("every row stands at its place", page.js("""[...scroller.querySelectorAll('.changes-line')].every(r => Math.abs(r.getBoundingClientRect().top - scroller.getBoundingClientRect().top
            + scroller.scrollTop - r._at * 21) < 2) && Math.abs(scroller.querySelector('.changes-lines').offsetHeight - scroller.querySelector('.changes-lines')._rows.length * 21) < 2"""))
        # A drag held below the edge scrolls on, past the drawn rows.
        page.js("scroller.scrollTop = 0; getSelection().removeAllRanges()")
        page.wait("scroller.querySelector('.changes-line')._at === 0", "the top again")
        start = spot(page, shown[2], 0)
        mouse(page, "mousePressed", start, buttons=1)
        edge = page.js("(b => [b.x + 200, b.bottom - 3])(scroller.getBoundingClientRect())")
        mouse(page, "mouseMoved", edge, buttons=1)
        for _ in range(12):
            page.call("Input.dispatchMouseEvent", type="mouseWheel", x=edge[0], y=edge[1], deltaX=0, deltaY=2000, buttons=1)
            time.sleep(.05)
            mouse(page, "mouseMoved", [edge[0] + _ % 2, edge[1]], buttons=1)
        mouse(page, "mouseReleased", edge)
        got = copied(page).split("\n")
        check("a drag past the drawn rows copies all of them", len(got) > 700 and got[:-1] == shown[2:len(got) + 1], (len(got), got[:2], got[-2:]))

    # --- An earlier version, and code in a message ---
    def read(page, where, first, last, want, what):
        """A drag from the start of one text to the end of another."""
        ends = f"""(() => {{ const at = (s, end) => {{ const walk = document.createTreeWalker(document.querySelector({where!r}), NodeFilter.SHOW_TEXT); let n, seen = '';
            const r = document.createRange(), all = []; while ((n = walk.nextNode())) {{ all.push([n, seen.length]); seen += n.data; }}
            const i = seen.indexOf(s) + (end ? s.length : 0), [node, from] = all.findLast(a => a[1] < i || !end && a[1] <= i) || all[0];
            r.setStart(node, i - from); r.collapse(true); const b = r.getBoundingClientRect(); return [b.x, b.y + b.height / 2]; }}; return [at({first!r}), at({last!r}, true)]; }})()"""
        drag(page, *page.js(ends))
        got = copied(page)
        check(what, got == want, got)

    fence = chr(96) * 3
    maya.js(f"ws.send(JSON.stringify({{type: 'message', channel: activeChannel, sender: username, text: {json.dumps(fence + 'diff' + chr(10) + '-old_call()' + chr(10) * 2 + '+new_call()' + chr(10) + fence)}}}))")
    choose(maya, "unstaged", "a.cpp")
    for name in ("File", "Versions"):
        maya.js(f"[...document.querySelectorAll('.workspace-file:not([hidden]) .workspace-views button')].find(b => b.textContent === '{name}').click()")
        if name == "File":
            maya.wait("!!document.querySelector('.workspace-file:not([hidden]) .cm-content')", "the editor")
            type_text(maya, "typed = 1\ntyped = 2\n")
            time.sleep(3)
    maya.wait("document.querySelector('.workspace-version .cm-content')?.textContent.includes('typed') || document.querySelectorAll('.workspace-versions .review-item').length > 1", "versions")
    maya.js("[...document.querySelectorAll('.workspace-versions .review-item')].at(-1).click()")
    maya.wait("document.querySelector('.workspace-version .cm-content')?.textContent.includes('int value_3 = 3;')", "the earlier text")
    read(maya, ".workspace-version .cm-content", "int value_3 = 3;", "int value_5 = 5;", "\n".join(SMALL[3:6]), "an earlier version")
    maya.js("document.querySelector('.workspace-window .review-x')?.click(); closePages?.()")
    maya.wait("document.querySelector('.msg-text pre code')?.checkVisibility()", "the message")
    read(maya, ".msg-text pre code", "-old_call()", "+new_call()", "-old_call()\n\n+new_call()", "code in a message")
print("diff_select: all passed")
