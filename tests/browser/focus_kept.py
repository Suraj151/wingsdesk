"""Somebody who works without a mouse never loses their place: every control on every page, used with the keyboard.

After Enter or Space the cursor is somewhere that a next Tab continues from. It never falls back to the top of the page
because the list was drawn again, the button went away, or a window closed. Each control starts from its page as new.
Run: ../../.tools/desktop-qt/bin/python focus_kept.py [page,page] [--narrow]
"""
import json
import sys
import time

from every_page import Faults, House

# These leave the page, or the person, somewhere else on purpose.
NOT_HERE = ("Export history", "Import history", "a|", "iframe", "Download")
LOST = """(() => { const a = document.activeElement;
    if (!a || a === document.body || a === document.documentElement) return 'nowhere, at the top of the page';
    if (!a.checkVisibility({visibilityProperty: true})) return 'on something that is not seen: ' + __key(a);
    return ''; })()"""


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    faults = Faults("focus kept")
    with House(*((390, 800) if "--narrow" in sys.argv else (1280, 900))) as house:
        js = lambda text: house.desk.js(text)  # the house may be a new one after a press

        def settle(what):
            """The answer of the server has come and the page was drawn again."""
            lost = ""
            # A button waits for its answer switched off, so the browser takes the focus from it; core.js gives it back when the
            # answer has come. How long that takes is the server's time (a busy computer), so up to 6 s are allowed here.
            for _ in range(120):
                time.sleep(.05)
                lost = js(LOST)
                if not lost and _ > 4:
                    return
            faults.add(what[0], f"after {what[1]} the keyboard is {lost}")

        for page in names[0].split(",") if names else house.pages:
            start, before = time.time(), faults.tried
            house.anew()
            house.go(page)
            controls = [c for c in house.controls() if not any(w in c["key"] for w in NOT_HERE)]
            for c in controls:
                with faults.case(page):
                    house.go(page)
                    if not js(f"(e => {{ if (!e || e.disabled || e.tabIndex < 0) return false; e.focus(); return document.activeElement === e; }})(__find({json.dumps(c['key'])}, {c['n']}))"):
                        continue
                    if js("document.activeElement.matches('textarea, select, input:not([type=checkbox], [type=radio])')"):
                        continue  # typing is tested elsewhere
                    opened = js("JSON.stringify(__open())")
                    if js("document.activeElement.matches('input')"):  # a box to tick: Space
                        for kind in ("keyDown", "keyUp"):
                            house.room.call("Input.dispatchKeyEvent", type=kind, key=" ", code="Space", windowsVirtualKeyCode=32, **({"text": " "} if kind == "keyDown" else {}))
                    else:
                        house.desk.key("Enter")
                    settle((page, f"Enter on {c['key']}"))
                    # What it opened closes again with Escape, and the person is back where they were.
                    if js("__open().dialogs") != json.loads(opened)["dialogs"] or js("__layers()"):
                        house.desk.key("Escape")
                        settle((page, f"Enter on {c['key']}, then Escape"))
            for error in house.errors():
                faults.add(page, "error in the page: " + error)
            print(f"{page}: {faults.tried - before} ({time.time() - start:.0f} s)", flush=True)
    faults.finish(0 if names else 400)


if __name__ == "__main__":
    main()
