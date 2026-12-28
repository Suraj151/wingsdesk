"""The theme "VS Code dark": its colours, the accent it brings along, and the other themes staying as they were.

Usage: ../../.tools/desktop-qt/bin/python theme_vscode.py
"""
from live_harness import LiveRoom
from panel_tools import Desk

faults = []


def check(what, seen, wanted):
    print("ok " if seen == wanted else "BAD", what, "" if seen == wanted else f"{seen!r}, not {wanted!r}")
    if seen != wanted:
        faults.append(what)


with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    js = desk.js

    def choose(key, value):
        js(f"(e => {{ e.value = {value!r}; e.dispatchEvent(new Event('change')); }})(document.getElementById('appearance-{key}'))")

    def state(): return js("(p => [p.theme, p.accent, document.getElementById('appearance-accent').value])(WingsDeskAppearance.get())")
    def color(sel, what="backgroundColor"): return js(f"getComputedStyle(document.querySelector({sel!r})).{what}")
    def tokens(): return js("['--bg','--bg-header','--text','--accent','--accent-soft','--accent-hover'].map(n => getComputedStyle(document.body).getPropertyValue(n).trim())")

    js("document.head.append(Object.assign(document.createElement('style'), {textContent: '* { transition: none !important; }'}))")
    first = tokens()
    check("the default stays as it was", first, ["#0f0f17", "#14141f", "#b8b8c8", "#7c3aed", "rgba(124, 58, 237, 0.15)", "rgba(124, 58, 237, 0.2)"])
    choose("theme", "vscode")
    check("the theme brings its own accent, and the list of accents says so", state(), ["vscode", "vscode", "vscode"])
    check("left panel", color("#channel-sidebar"), "rgb(24, 24, 24)")
    check("middle", color("body"), "rgb(31, 31, 31)")
    check("normal text", color("body", "color"), "rgb(204, 204, 204)")
    check("the open channel is grey", color(".channel-sidebar-row.active"), "rgb(55, 55, 61)")
    check("and its name is bright", color(".channel-sidebar-row.active", "color"), "rgb(255, 255, 255)")
    choose("theme", "nord")
    check("another theme gets the usual accent back", state(), ["nord", "violet", "violet"])
    choose("theme", "default")
    check("and the default is the same as before", tokens(), first)
    choose("accent", "teal")
    choose("theme", "vscode")
    check("an accent that somebody picked stays", state(), ["vscode", "teal", "teal"])
    check("what is chosen is grey with it too", tokens()[4], "#37373d")
    choose("theme", "light")
    check("also on the way back", state(), ["light", "teal", "teal"])
    choose("theme", "vscode")
    choose("accent", "vscode")
    js("window.oldPage = true; location.reload()")
    desk.wait("!window.oldPage && document.readyState === 'complete' && !!window.WingsDeskAppearance && !!document.getElementById('appearance-theme')", "the page is back")
    check("the choice is kept", state(), ["vscode", "vscode", "vscode"])
    js("document.getElementById('appearance-reset').click()")
    check("Reset appearance", state(), ["default", "violet", "violet"])
print("theme_vscode:", f"{len(faults)} BAD: {faults}" if faults else "all good")
raise SystemExit(bool(faults))
