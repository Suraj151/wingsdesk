"""An invite while the computer has no network for a moment, as when the router starts again: the window says why, the button
works again, and when the network is back the same button in the same window makes the code.

The channel is not shared yet the first time, and shared the second time. A small hook takes the network addresses away while a
file is there (no code of the app is changed for it). Run: python invite_no_network.py
"""
import json
import os
import tempfile
import threading
import time
from pathlib import Path

HOOK = Path(tempfile.mkdtemp(prefix="wd-hook-"))
AWAY = HOOK / "away"
(HOOK / "sitecustomize.py").write_text(f'''
import os, sys, threading, time
def hook():
    while not hasattr(sys.modules.get("wingsdesk.sharing.network"), "interfaces"):
        time.sleep(.01)
    network = sys.modules["wingsdesk.sharing.network"]
    real = network.interfaces
    network.interfaces = lambda: [] if os.path.exists({str(AWAY)!r}) else real()
threading.Thread(target=hook, daemon=True).start()
''')
os.environ["PYTHONPATH"] = os.pathsep.join([str(HOOK), *filter(None, [os.environ.get("PYTHONPATH")])])

from live_harness import LiveRoom  # noqa: E402

wrong = []
BOX = "document.querySelector('#invite-dialog')"
COPY = BOX + ".querySelector('.help-actions .primary')"
ERROR = BOX + ".querySelector('.shared-error[role=alert]:not(:empty)')"
SAID = "Connect to a private IPv4 network before inviting people."


def ok(what, good, more=""):
    print("ok:" if good else "WRONG:", what, "" if good else more, flush=True)
    if not good:
        wrong.append(what)


def fill(page, where, text):
    page.js(f"(() => {{ const i = document.querySelector('{where}'); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


def without_network(page, what):
    """Pressed with the mouse. What is there half a second after the answer is what the person sees."""
    AWAY.touch()
    page.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }; 0")
    was, still = None, 0  # the list of open invites moves the button when it arrives; a person presses what stands still
    end = time.time() + 15
    while still < 5 and time.time() < end:
        now = page.js(f"(() => {{ const r = {COPY}.getBoundingClientRect(); return [r.x, r.y]; }})()")
        was, still = now, still + 1 if now == was else 0
        time.sleep(.1)
    ok(f"{what}: the window stands still", still >= 5)
    for turn in ("", ", pressed again"):
        at = page.js(f"(() => {{ const b = {COPY}; b.scrollIntoView({{block: 'center'}}); const r = b.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()")
        for kind in ("mousePressed", "mouseReleased"):
            page.call("Input.dispatchMouseEvent", type=kind, x=at[0], y=at[1], button="left", clickCount=1)
        end = time.time() + 15
        while time.time() < end and not page.js(f"!!{ERROR} && !{COPY}.disabled"):
            time.sleep(.1)
        time.sleep(.5)
        seen = page.js(f"""(() => {{ const e = {ERROR}, b = {COPY}; if (!e) return {{text: '', button: b.textContent, off: b.disabled}};
            const r = e.getBoundingClientRect(), top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            return {{text: e.textContent, seen: r.height > 0 && r.top >= 0 && r.bottom <= innerHeight && e.contains(top), button: b.textContent, off: b.disabled || b.getAttribute('aria-disabled') === 'true'}}; }})()""")
        ok(f"{what}{turn}: the window says why", seen["text"] == SAID, seen)
        ok(f"{what}{turn}: the words are in sight", seen.get("seen"), seen)
        ok(f"{what}{turn}: the button can be pressed again", not seen["off"] and seen["button"] == "Copy invite code", seen)
        ok(f"{what}{turn}: no code is offered", page.js("!window.__copied"))
    AWAY.unlink()
    page.js(f"{COPY}.click()")
    page.wait("!!window.__copied", f"{what}: the code, once the network is back", 400)
    ok(f"{what}: the same button makes the code when the network is back", True)
    ok(f"{what}: the reason is gone", page.js(f"!{ERROR}"))


with LiveRoom() as maya:
    agent, key = maya.register("claude")

    def alive():
        """A real agent reports all the time. Without it the invite is refused for the agent, not for the network."""
        while True:
            time.sleep(3)
            try:
                maya.post(f"/api/heartbeat/{agent}", {"active": False}, key)
            except Exception:
                pass  # a slow answer; the thread ends with the test

    threading.Thread(target=alive, daemon=True).start()
    maya.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
    maya.open_page()
    maya.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history loaded", 600)
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()")
    maya.js("document.querySelectorAll('#channel-add-menu button')[2].click()")
    fill(maya, "#new-shared-dialog input", "launch")
    maya.js(f"document.querySelector('#new-shared-dialog input[value={json.dumps(agent)}]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait(f"!!{BOX}", "invite window", 400)
    fill(maya, "#invite-dialog input", "maya")
    without_network(maya, "first invite")
    maya.wait("!!Shared.host('launch')", "shared", 400)
    kept = maya.js("fetch('/api/sharing/launch/invites', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json()).then(r => r.invites.length)")
    ok("one code was made, not one for each press", kept == 1, kept)
    maya.js(f"{BOX}.close(); document.querySelector('#invite-btn').click()")
    maya.wait(f"!!{BOX}?.open", "invite window again", 400)
    maya.wait(f"{BOX}.innerText.includes('Open invites')", "the open invite in the list", 400)
    without_network(maya, "channel shared already")

if wrong:
    raise SystemExit(f"{len(wrong)} wrong")
print("Invite without a network passed")
