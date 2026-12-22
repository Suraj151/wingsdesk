"""Seeded UI monkey test against a real, throwaway server (live_harness: temp data and HOME, never the user's room).

Each step picks a random visible control (button, menu item, tab, checkbox, select, link inside the app) or a
random key / composer action / resize, while synthetic agents post messages and activity in the background.
After every step: no uncaught JS error or unhandled rejection, at most one open modal dialog, and the page is
still the app. Every 50 steps: Escape x3 must close every dialog and leave the composer usable.
Every 250 steps: record heap, nodes and listeners after GC. Check listener growth outside normal message controls.

Usage:  ../../.tools/desktop-qt/bin/python monkey.py [steps] [seed]
A failure prints the seed and step so the run replays exactly.
"""
import json
import random
import sys
import threading
import time

from live_harness import LiveRoom

STEPS = int(sys.argv[1]) if len(sys.argv) > 1 else 600
SEED = int(sys.argv[2]) if len(sys.argv) > 2 else int(time.time()) % 100000

# Controls that would end the run or leave the app (not bugs): skipped by text or selector.
SKIP_TEXT = ("quit", "stop server", "restart server", "sign out", "log out", "download", "export")
INSTRUMENT = r"""
(() => {
  if (window.__monkey) return;
  window.__monkey = {errors: []};
  addEventListener('error', e => __monkey.errors.push('error: ' + (e.message || e.type) + ' @' + (e.filename || '') + ':' + (e.lineno || '')));
  addEventListener('unhandledrejection', e => __monkey.errors.push('rejection: ' + String(e.reason && (e.reason.stack || e.reason))));
  window.confirm = () => Math.random() < .5;
  window.prompt = () => null;
  window.alert = () => {};
  window.open = () => null;
})();
"""
CANDIDATES = r"""
(() => {
  const sel = 'button, [role=button], [role=menuitem], [role=tab], [role=option], a[href], input[type=checkbox], input[type=radio], select, summary, .activity-chip, .channel-tab, .ov-pickitem';
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    if (el.disabled || el.closest('[inert]')) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.pointerEvents === 'none' || +s.opacity === 0) continue;
    const text = (el.getAttribute('aria-label') || el.title || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 60);
    if (el.tagName === 'A' && (el.target === '_blank' || !el.href.startsWith(location.origin))) continue;
    // Only what is on top: a dialog's backdrop or another layer covering it is not clickable.
    const cx = r.left + Math.min(r.width / 2, innerWidth - r.left - 1), cy = r.top + Math.min(r.height / 2, innerHeight - r.top - 1);
    const top = document.elementFromPoint(Math.max(0, cx), Math.max(0, cy));
    if (top !== el && !el.contains(top)) continue;
    out.push({i: out.length, tag: el.tagName, id: el.id, text, x: cx, y: cy});
  }
  window.__cands = out;
  return out;
})()
"""
STATE = r"""
(() => {
  const open = [...document.querySelectorAll('dialog[open]')];
  return {
    errors: __monkey.errors.splice(0),
    modals: open.filter(d => d.matches(':modal')).map(d => d.id || d.className),
    dialogs: open.map(d => d.id || d.className),
    href: location.href,
    input: !!document.querySelector('#input'),
    overflowX: document.documentElement.scrollWidth > innerWidth + 1,
  };
})()
"""
WORDS = ["hello", "@claude", "@codex", "@all", "run the tests", "/status", "/usage", "/help", "**bold**", "`code`",
         "a" * 300, "line1\nline2", "emoji 🎉", "<b>x</b>", "/compact @claude", "/switch", "/stop", "# heading"]


def agent_traffic(room, agents, stop, rng):
    """Background: agents post messages and change activity, as a live room would."""
    verbs = ["thinking", "tool:read", "tool:edit", "tool:command", "tool:search", "waiting:approval", ""]
    n = 0
    while not stop.is_set():
        name, token = rng.choice(agents)
        try:
            if rng.random() < .5:
                room.post(f"/api/heartbeat/{name}", {"active": True, "detail": rng.choice(verbs)}, token)
            else:
                n += 1
                room.post("/api/send", {"sender": name, "text": f"agent message {n} " + rng.choice(WORDS),
                                        "channel": rng.choice(["general", "general", "dev"])}, token)
        except Exception:
            pass
        stop.wait(rng.uniform(.05, .4))


def heap(room):
    room.call("HeapProfiler.collectGarbage")
    m = {x["name"]: x["value"] for x in room.call("Performance.getMetrics")["metrics"]}
    return round(m["JSHeapUsedSize"] / 1e6, 2), int(m["Nodes"]), int(m.get("JSEventListeners", 0))


# Live traffic adds up to six inline click handlers per message (chat.js
# addMessageTools), even on a fresh page. Count each control once per ID,
# including parked history. Duplicate callbacks and discarded rows still count
# against the listener budget.
MESSAGE_CONTROLS = """
(() => {
  const ids = new Set();
  const controls = ['convert-job-pill', 'bubble-copy', 'reply-btn', 'save-decision', 'todo-hint', 'delete-btn'];
  let total = 0;
  for (const row of messageRows()) {
    const id = row.dataset.id;
    if (!id || ids.has(id)) continue;
    ids.add(id);
    for (const name of controls) {
      if (row.querySelector('button.' + name + '[onclick]')) total++;
    }
  }
  return total;
})()
"""


def idle_listeners(room):
    # Compare the same view after transient menus and traffic have settled.
    # Keep the document alive so leaked listeners survive the comparison.
    room.resize(1280, 800)
    room.js("switchChannel('general'); scrollToBottom(true)")
    time.sleep(1)
    total = heap(room)[2]
    controls = room.js(MESSAGE_CONTROLS)
    print(f"  idle listeners {total}, message controls {controls}", flush=True)
    return total - controls


def main():
    rng = random.Random(SEED)
    print(f"monkey: seed={SEED} steps={STEPS}", flush=True)
    log = []
    with LiveRoom() as room:
        room.call("Performance.enable")
        room.call("Page.setInterceptFileChooserDialog", enabled=True)
        room.call("Page.addScriptToEvaluateOnNewDocument", source=INSTRUMENT)
        room.open_page()
        room.js(INSTRUMENT)
        agents = [room.register("claude"), room.register("codex"), room.register("claude")]
        stop = threading.Event()
        # The CDP socket is single-threaded; agents use HTTP only.
        traffic = threading.Thread(target=agent_traffic, args=(room, agents, stop, random.Random(SEED + 1)), daemon=True)
        first = idle_listeners(room)
        traffic.start()
        samples = []
        try:
            for step in range(1, STEPS + 1):
                roll = rng.random()
                if roll < .62:
                    cands = room.js(CANDIDATES)
                    action = "idle"
                    if cands:
                        c = rng.choice(cands)
                        if any(s in c["text"].lower() for s in SKIP_TEXT):
                            action = f"skip {c['text']!r}"
                        else:
                            action = f"click {c['tag']}#{c['id']} {c['text']!r}"
                            for kind in ("mousePressed", "mouseReleased"):
                                room.call("Input.dispatchMouseEvent", type=kind, x=c["x"], y=c["y"], button="left",
                                          clickCount=1)
                elif roll < .78:
                    text = rng.choice(WORDS)
                    send = rng.random() < .5
                    action = f"type {text[:30]!r}{' + send' if send else ''}"
                    room.js(f"(() => {{ const i = document.querySelector('#input'); if (!i) return;"
                            f" i.focus(); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
                    if send:
                        room.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter",
                                  windowsVirtualKeyCode=13)
                        room.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter",
                                  windowsVirtualKeyCode=13)
                elif roll < .92:
                    key, code, vk = rng.choice([("Escape", "Escape", 27), ("Tab", "Tab", 9), ("ArrowDown", "ArrowDown", 40),
                                                ("ArrowUp", "ArrowUp", 38), ("Enter", "Enter", 13), ("1", "Digit1", 49)])
                    action = f"key {key}"
                    room.call("Input.dispatchKeyEvent", type="keyDown", key=key, code=code, windowsVirtualKeyCode=vk)
                    room.call("Input.dispatchKeyEvent", type="keyUp", key=key, code=code, windowsVirtualKeyCode=vk)
                elif roll < .96:
                    w, h = rng.choice([(1280, 800), (375, 740), (900, 700), (1600, 900)])
                    action = f"resize {w}x{h}"
                    room.resize(w, h)
                else:
                    action = "scroll"
                    room.js("(() => { const t = document.querySelector('#timeline'); if (t) t.scrollTop = Math.random() * t.scrollHeight; })()")
                log.append(f"{step}: {action}")
                time.sleep(.04)
                st = room.js(STATE)
                if not st["href"].startswith(room.base):
                    log.append(f"{step}: left the app ({st['href']}), going back")
                    room.open_page()
                    room.js(INSTRUMENT)
                    continue
                problems = []
                if st["errors"]:
                    problems.append("JS errors: " + "; ".join(st["errors"][:3]))
                # The app's question ("Remove …?") is asked on top of the dialog that it belongs to. Nothing else is.
                if len([m for m in st["modals"] if m != "ask-once"]) > 1:
                    problems.append("several modal dialogs open: " + ", ".join(st["modals"]))
                if not st["input"]:
                    problems.append("composer missing")
                if problems:
                    raise AssertionError(f"seed={SEED} step={step}: " + " | ".join(problems) + "\nlast actions:\n  " +
                                         "\n  ".join(log[-12:]))
                if step % 50 == 0:
                    for _ in range(3):
                        room.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
                        room.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
                        time.sleep(.05)
                    st = room.js(STATE)
                    if st["modals"]:
                        raise AssertionError(f"seed={SEED} step={step}: Escape x3 left modal open: {st['modals']}\n  " +
                                             "\n  ".join(log[-12:]))
                if step % 250 == 0:
                    samples.append((step,) + heap(room) + (room.js(MESSAGE_CONTROLS),))
                    print(f"  step {step}: heap {samples[-1][1]} MB, nodes {samples[-1][2]}, listeners {samples[-1][3]} "
                          f"({samples[-1][4]} message controls)",
                          flush=True)
        finally:
            stop.set()
            traffic.join(timeout=5)
        if len(samples) >= 3:
            last = idle_listeners(room)
            assert last <= first * 1.5 + 50, f"non-control listeners grew {first} -> {last} (seed {SEED})"
        clicked = sum(1 for line in log if ": click " in line)
        print(f"monkey passed: seed={SEED}, {STEPS} steps, {clicked} clicks", flush=True)


if __name__ == "__main__":
    main()
