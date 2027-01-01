"""Marking and copying the code of a changes view like a person: real drags and Ctrl+C. No test of its own."""
import os
import time
from importlib.util import find_spec
from pathlib import Path

for name in ("DISPLAY", "WAYLAND_DISPLAY"):
    os.environ.pop(name, None)  # never the clipboard of the person at this computer
ROWS = "[...document.querySelectorAll('.changes-lines .changes-line:not(.hunk, .meta)')].filter(r => r.checkVisibility())"


def as_in_app(page, on=True):
    """The desktop app's window (pywebview) lets no text be marked unless a style of ours allows it: its own rule, as it adds it.
    Says whether the page was like that already."""
    script = (Path(find_spec("webview").origin).parent / "js/customize.js").read_text()
    rule = script.split("disableTextCss = '", 1)[1].split("'", 1)[0]
    assert "user-select: none" in rule, rule
    page.call("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"])
    return page.js(f"""(() => {{ const was = document.querySelector('#in-app'); document.documentElement.classList.toggle('desktop', {str(on).lower()}); was?.remove();
        if ({str(on).lower()}) {{ const s = document.createElement('style'); s.id = 'in-app'; s.textContent = {rule!r}; document.head.append(s); }} return !!was; }})()""")


def spot(page, text, at=0, part="tx", rows=ROWS):
    """The place of a letter of the first row whose code is `text`, or of its number or sign."""
    found = page.js(f"""(() => {{ const r = {rows}.find(r => r.lastChild.textContent.slice(1) === {text!r}); if (!r) return null;
        r.scrollIntoView({{block: 'nearest'}});
        if ({part!r} !== 'tx') {{ const b = r.querySelector({'.' + part!r}).getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; }}
        const range = document.createRange(), walk = document.createTreeWalker(r.lastChild, NodeFilter.SHOW_TEXT);
        let left = {at} + 1, n; while ((n = walk.nextNode()) && n.length < left) left -= n.length;
        range.setStart(n, left); range.collapse(true); const b = range.getBoundingClientRect(), box = r.getBoundingClientRect(); return [b.x, box.y + box.height / 2]; }})()""")
    assert found, f"no row {text!r}"
    return found


def mouse(page, kind, at, **more):
    page.call("Input.dispatchMouseEvent", type=kind, x=at[0], y=at[1], **{"button": "left", "clickCount": 1, **more})


def drag(page, start, end):
    mouse(page, "mousePressed", start, buttons=1)
    for step in range(1, 7):
        mouse(page, "mouseMoved", [a + (b - a) * step / 6 for a, b in zip(start, end)], buttons=1)
    mouse(page, "mouseReleased", end)


def copied(page):
    """What Ctrl+C puts on the clipboard."""
    page.js("navigator.clipboard.writeText('old')")
    for kind in ("rawKeyDown", "keyUp"):
        page.call("Input.dispatchKeyEvent", type=kind, key="c", code="KeyC", windowsVirtualKeyCode=67, modifiers=2, **({"commands": ["Copy"]} if kind == "rawKeyDown" else {}))
    time.sleep(.1)
    return page.js("navigator.clipboard.readText()")


def marks(page, first, last, want, rows=ROWS):
    """A drag from the start of one line to the end of another copies `want`, also from the numbers and the sign. Two clicks mark a word."""
    was = as_in_app(page)
    for part in ("tx", "ln", "review-sign"):
        spot(page, last, len(last), rows=rows)
        start = spot(page, first, 0, part, rows)
        drag(page, start, spot(page, last, len(last), rows=rows))
        got = copied(page)
        assert got == want, f"from {part}: {got!r} instead of {want!r}"
    at = spot(page, last, len(last) - len(last.lstrip()) + 1, rows=rows)
    for n in (1, 2):
        mouse(page, "mousePressed", at, clickCount=n)
        mouse(page, "mouseReleased", at, clickCount=n)
    word = copied(page).strip()
    assert word and word in last and " " not in word, f"two clicks: {word!r}"
    as_in_app(page, was)
    print("ok: marked and copied:", repr(want[:60]), flush=True)
