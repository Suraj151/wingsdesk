"""A double click, or Enter held down a moment, does a thing once. On every control of every page.

People double-click buttons out of habit, and keys repeat while they are held. The page must not create two jobs, send
a message twice or delete two rows for that. What leaves the page (requests that change something, and what is said on
the socket) is counted: the same thing twice is a fault. A switch that is turned on and off again is not.
Run: ../../.tools/desktop-qt/bin/python once_only.py [page,page] [--narrow]
"""
import collections
import json
import sys
import time

from every_page import Faults, House

NOT_HERE = ("Export history", "Import history", "iframe", "select|", "a||")


def twice(sent):
    return [s for s, n in collections.Counter(sent).items() if n > 1]


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    faults = Faults("once only")
    with House(*((390, 800) if "--narrow" in sys.argv else (1280, 900))) as house:
        js = lambda text: house.desk.js(text)
        for page in names[0].split(",") if names else house.pages:
            start, before = time.time(), faults.tried
            house.anew()
            house.go(page)
            for c in house.controls():
                if any(w in c["key"] for w in NOT_HERE) or c["key"].startswith(("textarea", "input|", "label")) and "checkbox" not in c["key"]:
                    continue
                for way in ("double click", "Enter held"):
                    with faults.case(page):
                        house.go(page)
                        js("__sent.length = 0")
                        if way == "double click":
                            at = house.at(c)
                            if not at:
                                continue
                            house.desk.mouse("mouseMoved", *at)
                            for n in (1, 2):
                                house.desk.mouse("mousePressed", *at, button="left", buttons=1, clickCount=n)
                                house.desk.mouse("mouseReleased", *at, button="left", clickCount=n)
                        else:
                            if not js(f"(e => {{ if (!e || e.disabled || e.matches('input')) return false; e.focus(); return document.activeElement === e; }})(__find({json.dumps(c['key'])}, {c['n']}))"):
                                continue
                            for repeat in (False, True, True):
                                house.room.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r", autoRepeat=repeat)
                            house.room.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
                        time.sleep(.5)
                        again = twice(js("__sent"))
                        if again:
                            faults.add(page, f"{way} on {c['key']} did it twice: {again[0][:200]}")
            for error in house.errors():
                faults.add(page, "error in the page: " + error)
            print(f"{page}: {faults.tried - before} ({time.time() - start:.0f} s)", flush=True)
    faults.finish(0 if names else 600)


if __name__ == "__main__":
    main()
