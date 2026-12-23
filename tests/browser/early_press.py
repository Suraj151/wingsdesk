"""A press before the page has loaded: no error, nothing lost for good, and every button works once it has loaded.

A reload over a slow connection (after "Session token rejected", an update, or a restart) draws the page before the
scripts at its end have run. Found by monkey_pages: onclick="pageButton(...)" then threw "pageButton is not defined".
Here chat.js is held back, so every script from it on is missing, and every button with an inline handler is pressed.
Run: ../../.tools/desktop-qt/bin/python early_press.py
"""
import sys
import time

from live_harness import LiveRoom

INLINE = "[onclick], [onchange], [oncontextmenu], [onmousedown]"
VISIBLE = f"""[...document.querySelectorAll('{INLINE}')].filter(e => {{
    const r = e.getBoundingClientRect(); if (!r.width || !r.height || !e.checkVisibility({{visibilityProperty: true}})) return false;
    const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return !!top && (top === e || e.contains(top)); }})"""
failed = []


def check(name, ok, detail=""):
    print(("ok: " if ok else "FAIL: ") + name + ("" if ok else f" ({detail})"), flush=True)
    if not ok:
        failed.append(name)


def press(room, x, y):
    for kind in ("mousePressed", "mouseReleased"):
        room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)


def errors(room):
    found = [e["params"]["exceptionDetails"] for e in room.events if e.get("method") == "Runtime.exceptionThrown"]
    room.events[:] = [e for e in room.events if e.get("method") != "Runtime.exceptionThrown"]
    return [(d.get("exception", {}).get("description") or d.get("text", "")).splitlines()[0] for d in found]


with LiveRoom() as room:
    room.open_page()
    room.call("Runtime.enable")
    room.call("Network.setCacheDisabled", cacheDisabled=True)  # from the cache chat.js would not wait to be held
    for width, height in ((1280, 800), (360, 740)):
        room.resize(width, height)
        room.events.clear()
        room.call("Fetch.enable", patterns=[{"urlPattern": "*/static/chat.js*", "requestStage": "Request"}])
        room.call("Page.navigate", url=room.base + "/")
        held = None
        for _ in range(200):
            held = next((e for e in room.events if e.get("method") == "Fetch.requestPaused"), None)
            if held:
                break
            room.js("1")
            time.sleep(.05)
        check(f"{width}px: chat.js is held back", bool(held))
        room.wait(f"document.readyState === 'loading' && {VISIBLE}.length > 5", "the buttons are drawn")
        places = room.js(f"{VISIBLE}.map(e => {{ const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2, e.id || e.getAttribute('onclick') || e.outerHTML.slice(0, 60)]; }})")
        for x, y, _ in places:
            press(room, x, y)
        still = room.js("document.readyState")
        early = errors(room)
        check(f"{width}px: {len(places)} buttons pressed before the scripts ran, no error", not early and still == "loading", f"{still}: {early[:5]}")
        room.call("Fetch.continueRequest", requestId=held["params"]["requestId"])
        room.call("Fetch.disable")
        room.wait("typeof ws !== 'undefined' && ws?.readyState === 1 && typeof pageButton === 'function'", "loaded", 400)
        # Every inline handler goes through a global function: count that the press reaches it once the page is there.
        room.js("""window.__reached = []; for (const name of ['toggleSettings', 'pageButton', 'togglePinsPanel']) {
            const f = window[name]; window[name] = (...a) => { __reached.push(name); return f(...a); }; }""")
        for sel in ("#settings-toggle", "#jobs-toggle", "#settings-toggle", "#jobs-toggle"):
            box = room.js(f"(() => {{ const e = document.querySelector('{sel}'); if (!e?.checkVisibility({{visibilityProperty: true}})) return null; const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()")
            if box:
                press(room, *box)
                time.sleep(.3)
        reached = room.js("__reached")
        check(f"{width}px: after loading, presses reach the buttons again", len(reached) >= 2 and not errors(room), reached)

print("early press: " + ("all passed" if not failed else f"{len(failed)} failed"))
sys.exit(1 if failed else 0)
