"""Keyboard navigation audit against a real, throwaway server (live_harness: temp data and HOME, never the user's room).

At 1280px and 375px: from the top of a fresh page, press Tab up to 300 times and record each focused element.
  - every element reached by Tab has an accessible name (Chrome's computed AX name: aria-label, title, label, text),
  - focus is visible (outline or box-shadow on the element, or on a near ancestor via :focus-within),
  - focus lands on something visible,
  - no focus trap: Tab never sticks on one element, and focus never cycles in a subset that cuts off the rest of
    the page (an open modal dialog trapping focus is correct and allowed).
Then each header panel/dialog (Agents, Approvals, Settings, Help menu, Help guide, Changes, Members) is opened from its
header button and closed with Escape (or the close control if Escape does nothing); focus must return to a sensible
place (the opener, or the composer) without JS errors.

Usage:  ../../.tools/desktop-qt/bin/python keyboard_nav.py
"""
import json
import time

from live_harness import LiveRoom
from monkey import INSTRUMENT

PRESSES = 300

FOCUS_INFO = r"""
(() => {
  const el = document.activeElement;
  if (!el || el === document.body || el === document.documentElement) return {key: 'BODY', tag: 'BODY'};
  const path = [];
  for (let e = el; e && e !== document.body && path.length < 4; e = e.parentElement)
    path.unshift(e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (e.classList.length ? '.' + [...e.classList].slice(0, 2).join('.') : ''));
  const sel = path.join(' > ');
  const r = el.getBoundingClientRect();
  const visible = r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden' && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  const shown = (s) => (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || (s.boxShadow && s.boxShadow !== 'none');
  let ring = shown(getComputedStyle(el)) || shown(getComputedStyle(el, '::after')) || shown(getComputedStyle(el, '::before'));
  // A focus ring drawn by a wrapper (:focus-within) also counts.
  for (let e = el.parentElement, i = 0; !ring && e && i < 2; e = e.parentElement, i++)
    if (e.matches(':focus-within') && shown(getComputedStyle(e))) ring = true;
  const modal = el.closest('dialog');
  if (!el.__kn) el.__kn = ++window.__knSeq;
  return {
    key: String(el.__kn), sel, tag: el.tagName, id: el.id, role: el.getAttribute('role') || '',
    text: (el.getAttribute('aria-label') || el.title || el.textContent || el.value || el.placeholder || '').trim().replace(/\s+/g, ' ').slice(0, 40),
    visible, ring, focusVisible: el.matches(':focus-visible'),
    inModal: !!(modal && modal.open && modal.matches(':modal')),
  };
})()
"""


def key(room, k, vk, shift=False):
    for t in ("keyDown", "keyUp"):
        # Without its text, a synthetic Enter never activates the focused button as a real one does.
        text = {"text": "\r"} if k == "Enter" and t == "keyDown" else {}
        room.call("Input.dispatchKeyEvent", type=t, key=k, code=k, windowsVirtualKeyCode=vk,
                  modifiers=8 if shift else 0, **text)


def ax_name(room):
    """Chrome's own accessible name and role for the focused element."""
    r = room.call("Runtime.evaluate", expression="document.activeElement")
    oid = r["result"].get("objectId")
    if not oid:
        return "", ""
    try:
        nodes = room.call("Accessibility.getPartialAXTree", objectId=oid, fetchRelatives=False)["nodes"]
    finally:
        room.call("Runtime.releaseObject", objectId=oid)
    for n in nodes:
        if not n.get("ignored"):
            return (n.get("name", {}).get("value") or "").strip(), n.get("role", {}).get("value", "")
    return "", ""


def fresh(room):
    room.call("Page.reload", ignoreCache=False)
    room.wait("typeof ws !== 'undefined' && ws && ws.readyState === 1 && !!document.querySelector('#input') && !!window.__monkey",
              "page ready")
    time.sleep(.3)
    room.js("window.__knSeq = 0; document.activeElement && document.activeElement.blur && document.activeElement.blur();"
            " window.scrollTo(0, 0)")


def tab_walk(room, width, report):
    fresh(room)
    seq = []
    for i in range(PRESSES):
        key(room, "Tab", 9)
        info = room.js(FOCUS_INFO)
        if info["tag"] != "BODY":
            info["name"], info["axrole"] = ax_name(room)
        seq.append(info)
    errors = room.js("__monkey.errors.splice(0)")
    reached = {}
    for s in seq:
        if s["tag"] != "BODY":
            reached.setdefault(s["key"], s)
    unnamed = [s for s in reached.values() if not s["name"]]
    no_ring = [s for s in reached.values() if not s["ring"]]
    invisible = [s for s in reached.values() if not s["visible"]]
    traps = []
    run = 1
    for a, b in zip(seq, seq[1:]):
        run = run + 1 if (a["key"] == b["key"] and a["tag"] != "BODY") else 1
        if run == 3 and not b["inModal"]:
            traps.append(f"Tab stuck on {b['sel']} ({b['text']!r})")
    # Cycle check: the first repeat defines a cycle; it must come back to elements seen before it (a full wrap).
    first_idx = {}
    for i, s in enumerate(seq):
        if s["key"] in first_idx and s["tag"] != "BODY":
            start = first_idx[s["key"]]
            cycle = {x["key"] for x in seq[start:i]}
            before = [x for x in seq[:start] if x["tag"] != "BODY" and x["key"] not in cycle]
            if before and not s["inModal"] and i - start < len(reached):
                traps.append(f"focus cycles among {len(cycle)} elements from {seq[start]['sel']} and never returns to "
                             f"{before[0]['sel']}")
            break
        first_idx.setdefault(s["key"], i)
    wrapped = any(s["tag"] == "BODY" for s in seq[1:])
    report[width] = dict(presses=PRESSES, reached=len(reached), wrapped=wrapped, errors=errors,
                         unnamed=[f"{s['sel']} [{s['axrole'] or s['tag'].lower()}] text={s['text']!r}" for s in unnamed],
                         no_ring=[f"{s['sel']} ({s['text']!r})" for s in no_ring],
                         invisible=[f"{s['sel']} ({s['text']!r})" for s in invisible],
                         traps=traps)
    return report[width]


PANELS = [
    # name, opener selector (focused, then activated), how to open, JS: is it open?
    ("Agents", "#overview-toggle", "key", "!!document.querySelector('#agent-overview[open]')"),
    ("Approvals", "#approvals-toggle", "key", "!!document.querySelector('#approvals-dialog[open]')"),
    ("Settings", "#settings-toggle", "key", "[...document.querySelectorAll('dialog[open]')].some(d => d.querySelector('#settings-search'))"),
    ("Help menu", "#help-btn", "key", "!!document.querySelector('#help-menu:not([hidden])')"),
    ("Help guide", "#help-btn", "toggleHelp()", "!!document.querySelector('#help-guide')"),
    ("Changes", "#side-workspace .side-more", "key", "!!document.querySelector('#changes-panel:not(.hidden)')"),
    ("Members", "#members-btn", "key", "!!document.querySelector('#members-dialog[open]')"),
]
CLOSE_CONTROL = r"""
(open => {
  const roots = [...document.querySelectorAll('dialog[open], aside:not(.hidden), #help-guide, #help-menu:not([hidden])')];
  for (const r of roots.reverse()) {
    const c = [...r.querySelectorAll('button, [role=button]')].find(b => /close|dismiss|done|^\s*[×✕✖x]\s*$/i.test(
      (b.getAttribute('aria-label') || '') + ' ' + (b.title || '') + ' ' + (b.textContent || '')) && b.getClientRects().length);
    if (c) { c.focus(); return (c.getAttribute('aria-label') || c.title || c.textContent).trim().slice(0, 30); }
  }
  return null;
})()
"""
WHERE = r"""
(() => { const e = document.activeElement;
  if (!e || e === document.body) return 'BODY';
  return e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (e.className && typeof e.className === 'string' ? '.' + e.className.split(/\s+/)[0] : ''); })()
"""


def panels(room, width):
    out = []
    for name, opener, how, is_open in PANELS:
        if name == "Changes" and width == 375:
            opener = "#changes-toggle"
        fresh(room)
        if not room.js(f"!!document.querySelector({json.dumps(opener)}) && document.querySelector({json.dumps(opener)}).getClientRects().length > 0"):
            # At phone widths some header buttons live in an overflow menu; open programmatically then.
            if how == "key":
                if name == "Changes":
                    raise AssertionError(f"Workspaces unreachable at {width}px")
                out.append(dict(panel=name, result="skip", note=f"{opener} not visible at {width}px"))
                continue
        room.js(f"document.querySelector({json.dumps(opener)})?.focus()")
        if how == "key":
            key(room, "Enter", 13)
        else:
            room.js(how)
        time.sleep(.35)
        opened = room.js(is_open)
        on_open = room.js(WHERE)
        key(room, "Escape", 27)
        time.sleep(.25)
        via = "Escape"
        if room.js(is_open):
            ctl = room.js(CLOSE_CONTROL)
            if ctl:
                via = f"close control {ctl!r}"
                key(room, "Enter", 13)
                time.sleep(.25)
        still = room.js(is_open)
        after = room.js(WHERE)
        errors = room.js("__monkey.errors.splice(0)")
        problems = []
        if not opened:
            problems.append("did not open")
        if still:
            problems.append("still open after Escape and close control")
        opener_id = opener.lstrip("#")
        sensible = after in ("textarea#input", "input#input") or after.split(".")[0].endswith("#" + opener_id) or room.js(f"!!document.activeElement.closest({json.dumps(opener)})")
        if opened and not still and not sensible:
            problems.append(f"focus went to {after} after close (expected {opener} or the composer)")
        if errors:
            problems.append("JS errors: " + "; ".join(errors[:3]))
        out.append(dict(panel=name, result="FAIL" if problems else "ok", focus_on_open=on_open, closed_via=via,
                        focus_after=after, problems=problems))
    return out


def main():
    report, panel_report = {}, {}
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument",
                  source=INSTRUMENT.replace("Math.random() < .5", "false"))
        room.call("Accessibility.enable")
        room.open_page()
        agents = [room.register("claude"), room.register("codex")]
        for name, token in agents:
            room.post("/api/send", {"sender": name, "text": f"hello @user from {name}", "channel": "general"}, token)
            room.post(f"/api/heartbeat/{name}", {"active": True, "detail": "tool:edit"}, token)
        for width, height in ((1280, 800), (375, 740)):
            room.resize(width, height)
            r = tab_walk(room, width, report)
            print(f"\n== {width}px: {r['reached']} focusable elements reached in {PRESSES} Tabs (wrapped: {r['wrapped']})", flush=True)
            for k in ("unnamed", "no_ring", "invisible", "traps", "errors"):
                print(f"  {k}: {len(r[k])}")
                for line in r[k]:
                    print(f"    - {line}")
            panel_report[width] = panels(room, width)
            print(f"  panels at {width}px:")
            for p in panel_report[width]:
                print(f"    {p['panel']:<11} {p['result']:<4} " + (p.get("note") or
                      f"open->{p['focus_on_open']} close via {p['closed_via']} -> {p['focus_after']}"
                      + (" | " + "; ".join(p["problems"]) if p["problems"] else "")), flush=True)
    fails = sum(len(r["unnamed"]) + len(r["no_ring"]) + len(r["invisible"]) + len(r["traps"]) + len(r["errors"])
                for r in report.values())
    fails += sum(p["result"] == "FAIL" for ps in panel_report.values() for p in ps)
    unnamed = sorted({u for r in report.values() for u in r["unnamed"]})
    print("\nUnnamed controls (all widths):" + ("".join(f"\n  - {u}" for u in unnamed) if unnamed else " none"))
    print(json.dumps({w: {k: (len(v) if isinstance(v, list) else v) for k, v in r.items()} for w, r in report.items()}))
    if fails:
        raise SystemExit(f"keyboard_nav: {fails} problems")
    print("keyboard_nav passed")


if __name__ == "__main__":
    main()
