"""Things to ask, beside the message box on a wide window.

Run: ../../.tools/desktop-qt/bin/python suggestions.py
"""
import json
import sys
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check
from side_lists import call

BOX = "document.querySelector('#input')"
SEEN = """(() => { const v = document.querySelector('.suggestions-view').getBoundingClientRect();
    return [...document.querySelectorAll('.suggestion')].filter(b => { const r = b.getBoundingClientRect(); return r.top >= v.top - 1 && r.bottom <= v.bottom + 1; })
        .map(b => b.querySelector('.suggestion-text').textContent); })()"""


def width(room, w, h=900):
    room.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
    time.sleep(.4)


def main():
    with LiveRoom(1920, 900) as room:
        desk = Desk(room)
        desk.open()
        Agent(room, "claude")
        job = call(desk, "/api/jobs", {"title": "Fix cart totals", "channel": "general", "created_by": "maya"})["id"]
        desk.wait("!!document.querySelector('.suggestion')", "suggestions")
        desk.wait("[...document.querySelectorAll('.suggestion-text')].some(e => e.textContent === 'What’s left on #Fix-cart-totals?')", "the job")
        desk.wait("!document.body.classList.contains('chat-empty')", "its message: an empty chat has no Clear chat")
        seen = desk.js(SEEN)
        check("three are visible", len(seen) == 3, seen)
        kinds = desk.js("[...document.querySelectorAll('.suggestion-kind')].map(e => e.textContent)")
        check("no workspace question without a workspace", "Workspace" not in kinds and {"Job", "Rule", "Session"} <= set(kinds), kinds)
        sizes = desk.js("""(() => { const r = q => document.querySelector(q).getBoundingClientRect(), i = r('#input-row'), s = r('#suggestions'), f = r('footer'), t = r('.ov-strip');
            return [i.width, s.left - i.right, f.right - s.right, s.bottom <= t.bottom + 1, s.top >= f.top,
            r('.suggestions-head').top - f.top, r('.suggestions-view').bottom <= s.bottom + 1]; })()""")
        check("the box is no wider than is comfortable and the rest is used", sizes[0] <= 1001 and 0 < sizes[1] < 40 and sizes[2] < 20 and sizes[3] and sizes[4], sizes)
        check("the list starts at the top and all of it fits", sizes[5] < 22 and sizes[6], sizes)
        level = desk.js("""(() => { const mid = e => { const r = e.getBoundingClientRect(); return (r.top + r.bottom) / 2; },
            b = [...document.querySelectorAll('footer button')].find(e => e.textContent.trim() === 'Clear chat' && e.checkVisibility());
            return b ? mid(document.querySelector('.suggestions-head')) - mid(b) : null; })()""")
        check("the title is level with Clear chat", level is not None and abs(level) <= 1, level)
        check("only one place with suggestions", not desk.sees("#question-example"))

        desk.js("document.querySelector('[aria-label=Next]').click()")
        time.sleep(.5)
        after = desk.js(SEEN)
        check("two stay, one is new", after[:2] == seen[1:] and after[2] not in seen, after)
        desk.js("document.querySelector('[aria-label=Previous]').click()")
        time.sleep(.5)
        check("and back", desk.js(SEEN) == seen)
        count = desk.js("document.querySelectorAll('.suggestion:not([aria-hidden])').length")
        for _ in range(count):
            desk.js("document.querySelector('[aria-label=Next]').click()")
            time.sleep(.4)
        check("the list goes round", desk.js(SEEN) == seen, desk.js(SEEN))

        desk.js("document.activeElement.blur()")
        until = time.time() + 14
        while desk.js(SEEN) == seen and time.time() < until:
            time.sleep(.3)
        check("it slides by itself", desk.js(SEEN) != seen)

        pick = lambda text: desk.js(f"[...document.querySelectorAll('.suggestion:not([aria-hidden])')].find(b => b.textContent.includes({json.dumps(text)})).click()")
        pick("What’s left on")
        check("a click writes it with its tag", desk.js(f"{BOX}.value") == "What’s left on #Fix-cart-totals?" and
              desk.js(f"Tags.refs({BOX}.value)[0]?.id") == str(job), desk.js(f"{BOX}.value"))
        pick("Make a rule")
        check("a text is kept", desk.js(f"{BOX}.value").startswith("What’s left on #Fix-cart-totals? Make a rule: run") and desk.js(f"Tags.refs({BOX}.value).length") == 1)
        check("the example part is selected", desk.js("getSelection().toString()") == "run the tests before you say it is done")
        check("nothing was sent", not desk.js("[...document.querySelectorAll('#messages > *')].some(m => m.textContent.includes('What’s left'))"))
        time.sleep(.6)
        still = desk.js(SEEN)
        time.sleep(7)
        check("it rests while there is a text", desk.js(SEEN) == still, [still, desk.js(SEEN)])

        if "--shot" in sys.argv:
            import base64
            from pathlib import Path
            desk.js("Tags.clear(); document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input', {bubbles: true}))")
            call(desk, "/api/workspaces?channel=general", {"name": "online-shop"})
            Path(sys.argv[-1]).write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
        for w, wide in ((1280, False), (760, False), (1600, True)):
            width(room, w)
            check(f"{w} px", desk.sees("#suggestions") == wide and desk.sees(".input-hint") and
                  desk.js("document.documentElement.scrollWidth <= innerWidth"), desk.js("document.body.className"))
    print("suggestions: all passed")


if __name__ == "__main__":
    main()
