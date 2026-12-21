"""Every-control sweep: each clickable control in each screen state, clicked once from a fresh page.

States are discovered, not listed: the base page plus every state reached by clicking one base control that opens
something (a dialog, panel, menu or popover). In each state, every visible clickable control becomes one case:
fresh reload -> reach the state -> click the control -> check invariants -> Escape x3 -> check again.
Invariants: no uncaught JS error or unhandled rejection, at most one modal dialog, composer present, still in the
app, no horizontal overflow (phone), and Escape closes every modal. Runs on a throwaway server (live_harness).

Usage: ../../.tools/desktop-qt/bin/python sweep.py [width] [max_cases]
"""
import json
import sys
import time

from live_harness import LiveRoom
from monkey import CANDIDATES, INSTRUMENT, SKIP_TEXT, STATE

WIDTH = int(sys.argv[1]) if len(sys.argv) > 1 else 1280
MAX = int(sys.argv[2]) if len(sys.argv) > 2 else 5000
HEIGHT = 800 if WIDTH > 600 else 740
SKIP = SKIP_TEXT + ("delete", "clear", "remove", "leave", "reset", "revoke", "unpair")
OPEN_SIG = r"""
(() => ({
  dialogs: [...document.querySelectorAll('dialog[open], [role=dialog]:not([hidden]), [role=menu]:not([hidden])')].filter(e => e.getClientRects().length).length,
  panels: [...document.querySelectorAll('aside:not(.hidden)')].map(a => a.id).sort().join(','),
}))()
"""


def key(c):
    return f"{c['tag']}#{c['id']}|{c['text']}"


def click_at(room, c):
    for kind in ("mousePressed", "mouseReleased"):
        room.call("Input.dispatchMouseEvent", type=kind, x=c["x"], y=c["y"], button="left", clickCount=1)


def escape(room, n=3):
    for _ in range(n):
        room.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        room.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        time.sleep(.03)


def fresh(room):
    room.call("Page.reload", ignoreCache=False)
    room.wait("typeof ws !== 'undefined' && ws && ws.readyState === 1 && !!document.querySelector('#input') && !!window.__monkey",
              "page ready")
    time.sleep(.15)


def find(room, k):
    for c in room.js(CANDIDATES) or []:
        if key(c) == k:
            return c
    return None


def problems(room, phone):
    st = room.js(STATE)
    out = []
    if st["errors"]:
        out.append("JS errors: " + "; ".join(st["errors"][:3]))
    if len(st["modals"]) > 1:
        out.append("several modals: " + ", ".join(st["modals"]))
    if not st["input"]:
        out.append("composer missing")
    if phone and st["overflowX"]:
        out.append("horizontal overflow")
    if not st["href"].startswith(room.base):
        out.append("left the app: " + st["href"])
    return out, st


def main():
    phone = WIDTH < 600
    failures, cases, skipped = [], 0, 0
    with LiveRoom(WIDTH, HEIGHT) as room:
        room.call("Page.setInterceptFileChooserDialog", enabled=True)
        room.call("Page.addScriptToEvaluateOnNewDocument", source=INSTRUMENT.replace("Math.random() < .5", "true"))
        room.open_page()
        agents = [room.register("claude"), room.register("codex")]
        for i, (name, token) in enumerate(agents):
            room.post("/api/send", {"sender": name, "text": f"hello @user from {name}\n```js\nconsole.log({i})\n```",
                                    "channel": "general"}, token)
            room.post(f"/api/heartbeat/{name}", {"active": True, "detail": "tool:edit"}, token)
        fresh(room)
        base = room.js(CANDIDATES)
        base_sig = room.js(OPEN_SIG)
        # Discover openers: base controls whose click opens something.
        states = [("base", None)]
        for c in base:
            if any(s in c["text"].lower() for s in SKIP):
                continue
            fresh(room)
            cc = find(room, key(c))
            if not cc:
                continue
            click_at(room, cc)
            time.sleep(.2)
            sig = room.js(OPEN_SIG)
            if sig != base_sig and (sig["dialogs"] > base_sig["dialogs"] or sig["panels"] != base_sig["panels"]):
                states.append((key(c), c))
        print(f"sweep {WIDTH}px: {len(base)} base controls, {len(states)} states", flush=True)

        for sname, opener in states:
            fresh(room)
            if opener:
                o = find(room, sname)
                if not o:
                    continue
                click_at(room, o)
                time.sleep(.2)
            targets = [c for c in room.js(CANDIDATES) or []]
            for t in targets:
                if cases >= MAX:
                    break
                if any(s in t["text"].lower() for s in SKIP):
                    skipped += 1
                    continue
                k = key(t)
                fresh(room)
                if opener:
                    o = find(room, sname)
                    if not o:
                        continue
                    click_at(room, o)
                    time.sleep(.2)
                c = find(room, k)
                if not c:
                    continue
                cases += 1
                click_at(room, c)
                time.sleep(.2)
                bad, st = problems(room, phone)
                if not st["href"].startswith(room.base):
                    room.open_page()
                escape(room)
                bad2, st2 = problems(room, phone)
                if st2["modals"]:
                    bad2.append("Escape left modal open: " + ", ".join(st2["modals"]))
                allbad = bad + [b for b in bad2 if b not in bad]
                if allbad:
                    failures.append({"state": sname, "control": k, "problems": allbad})
                    print(f"  FAIL [{sname}] {k}: {' | '.join(allbad)}", flush=True)
                if cases % 50 == 0:
                    print(f"  {cases} cases, {len(failures)} failures", flush=True)
    print(json.dumps({"width": WIDTH, "states": len(states), "cases": cases, "skipped": skipped,
                      "failures": len(failures)}), flush=True)
    if failures:
        raise SystemExit(f"sweep failed: {len(failures)} of {cases} cases")
    print(f"Sweep passed at {WIDTH}px: {cases} cases across {len(states)} states", flush=True)


if __name__ == "__main__":
    main()
