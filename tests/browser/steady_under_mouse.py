"""Nothing moves away under the mouse, and a click beside the buttons does nothing. On every page, with every list and menu.

A person presses the mouse on what they see. If that press closes an open list or takes the cursor out of a field, the page
may get shorter, and the button is gone before the mouse is let go: the click is lost, or hits something else.
1. Every control, pressed for as long as a finger takes, still gets the click.
2. The same while any list, menu or field on that page is open: whatever moves is pressed for real.
3. A click on plain text or on an empty place sends nothing, opens nothing and leaves the page.
4. While nothing happens, nothing is drawn anew: a button that is replaced by a copy of itself loses the press that is
   on it and the keyboard that is in it. Timers that update a clock or a countdown must change only their words.
Run: ../../.tools/desktop-qt/bin/python steady_under_mouse.py [page,page] [--narrow]
"""
import json
import sys
import time

from every_page import Faults, House

IDLE = ("chat", "job", "workspace", "agents", "approvals", "team chat", "team members")
HOLD = .13  # a usual click: 100 to 150 ms between down and up
# While armed, a click is written down and goes no further: the test can press "Delete" as well.
ARM = r"""
window.__arm = on => {
  window.__got = null;
  if (window.__catch) removeEventListener('click', __catch, true);
  window.__catch = null;
  if (on) addEventListener('click', window.__catch = e => { window.__got = e.target; e.preventDefault(); e.stopImmediatePropagation(); }, true);
};
window.__aim = (key, n) => { const e = __find(key, n); window.__aimed = e; window.__got = null; return e && __point(e); };
window.__landed = () => !__got ? 'no click at all' : __aimed === __got || __aimed.contains(__got) ? '' :
  `the click went to ${__got.tagName.toLowerCase()}${__got.id ? '#' + __got.id : ''} "${(__got.innerText || '').trim().slice(0, 30)}"`;
// Every control with its place, to see what moved.
window.__places = () => { window.__were = [...document.querySelectorAll(CONTROL)].map(e => [e, __point(e)]).filter(p => p[1]); return __were.length; };
window.__moved = () => __were.filter(([e, [x, y]]) => {
  if (__layerOf(e)) return false;  // it belongs to the list that closed
  const top = e.isConnected && document.elementFromPoint(x, y);
  return !top || !(e === top || e.contains(top));
}).map(([e]) => __key(e));
window.__plain = (x, y) => {  // what looks like nothing to press there, or null
  const e = document.elementFromPoint(x, y), c = e?.closest(CONTROL);
  return !e || c && (c.tabIndex !== -1 || c.matches('label') && c.control) || getComputedStyle(e).cursor === 'pointer' ? null : e;
};
window.__layerOf = e => e.closest('[role=menu], [role=listbox], [role=dialog], .pill-popover, .schedule-popover, .bubble-role-picker, .help-menu, .mention-menu, #slash-menu, #mention-menu, #tag-menu');
"""
# What is in front of the person, to compare before and after a click beside everything.
STATE = r"""JSON.stringify([__open(), __sent.length, [...document.querySelectorAll('input, textarea, select')].filter(e => e.checkVisibility({visibilityProperty: true})).map(e => e.type === 'checkbox' ? e.checked : e.value),
  [...document.querySelectorAll('[aria-expanded=true], [aria-selected=true], [aria-pressed=true]')].filter(e => e.checkVisibility({visibilityProperty: true})).map(__key)])"""
PLAIN = r"""(() => {
  // A grid of places that look like nothing: no control, and the mouse is an arrow or a text cursor there.
  const out = [], seen = {};
  for (let y = 14; y < innerHeight - 4; y += 23) for (let x = 10; x < innerWidth - 4; x += 37) {
    const e = __plain(x, y);
    if (!e) continue;
    if (e.matches('dialog') && e.matches(':modal')) { const r = e.getBoundingClientRect(); if (x < r.left || x > r.right || y < r.top || y > r.bottom) continue; }
    const kind = e.tagName + '#' + e.id + '.' + e.className;
    if ((seen[kind] = (seen[kind] || 0) + 1) > 2) continue;
    out.push([x, y, kind + ' "' + (e.children.length ? '' : e.textContent.trim().slice(0, 30)) + '"']);
  }
  return out; })()"""


class Steady:
    def __init__(self, house, faults):
        self.h, self.faults = house, faults

    def js(self, text):
        return self.h.desk.js(text)


    def click(self, c, where):
        """One real click on this control. True when there was something to click."""
        at = self.js(f"__aim({json.dumps(c['key'])}, {c['n']})")
        if not at:
            return False
        self.h.press(*at)
        time.sleep(HOLD)
        self.h.release(*at)
        missed = self.js("__landed()")
        self.faults.tried += 1
        if missed:
            self.faults.add(where, f"{c['key']}: {missed}")
        return True

    def plain(self, page):
        self.h.go(page)
        for x, y, what in self.js(PLAIN):
            self.h.desk.mouse("mouseMoved", x, y)
            before = self.js(STATE)
            if not self.js(f"!!__plain({x}, {y})"):
                continue  # a button shows up when the mouse comes near: the person sees it
            self.h.press(x, y)
            self.h.release(x, y)
            time.sleep(.03)
            after = self.js(STATE)
            self.faults.tried += 1
            if after != before:
                was, now = json.loads(before), json.loads(after)
                sent = self.js(f"__sent.slice({was[1]})")
                self.faults.add(page, f"a click beside the buttons, on {what} at {x},{y}, did something: " + str(sent or [(a, b) for a, b in zip(was, now) if a != b])[:300])
                self.h.go(page)

    def idle(self, page, seconds=11):
        """Pages whose content is refreshed on a timer, watched for longer than the timers run."""
        self.h.go(page)
        self.js("window.__idle = [...document.querySelectorAll(CONTROL)].filter(e => __point(e)).map(e => [e, __key(e)])")
        time.sleep(seconds)
        self.faults.tried += 1
        again = self.js("__idle.filter(([e, key]) => !e.isConnected && [...document.querySelectorAll(CONTROL)].some(n => __key(n) === key && __point(n))).map(p => p[1])")
        if again:
            self.faults.add(page, f"drawn anew while nothing changed, in {seconds} s: {again[:5]}")

    def alone(self, page):
        self.h.go(page)
        self.js("__arm(true)")
        for c in self.h.controls():
            if c["key"].startswith(("iframe", "select")):
                continue  # the browser's own windows
            if self.js("JSON.stringify(__open())") != self.js("window.__home = window.__home || JSON.stringify(__open())"):
                self.h.go(page)
            self.click(c, page)
        self.js("__arm(false); __home = null")

    def openers(self, page):
        """What opens something that closes by itself: fields, and buttons that say so."""
        self.h.go(page)
        found, met = [], set()
        for c in self.h.controls():
            if c["key"] in met:
                continue  # the same button on the next message
            met.add(c["key"])
            kind = self.js(f"""(e => !e ? '' : e.matches('textarea, input:not([type]), input[type=text], input[type=search]') && !e.readOnly ? 'field' :
                e.matches('[aria-haspopup], [aria-expanded], .status-pill, .todo-hint, summary') && !e.matches('.side-fold') ? 'button' : '')(__find({json.dumps(c['key'])}, {c['n']}))""")
            if kind == "field":
                found += [(c, ""), (c, "#"), (c, "@")] if c["key"].startswith("textarea") else [(c, "")]
            elif kind:
                found.append((c, None))
        return found

    def open(self, page, c, text):
        """Opens it. False when nothing lies open then, so that nothing can close."""
        at = self.h.at(c)
        if not at:
            return False
        self.h.press(*at)
        self.h.release(*at)
        if text:
            self.js("document.activeElement.select?.()")
            self.h.desk.type(text)
        self.h.calm(tries=15)
        self.js("__places()")
        return text is not None or bool(self.js("__layers()"))

    def while_open(self, page):
        home = None
        for c, text in self.openers(page):
            where = f"{page}, while {c['key']} " + (f"has “{text}”" if text else "has the cursor" if text is not None else "is open")
            if text or self.js("__layers()") or self.js("JSON.stringify(__open())") != home:
                self.h.go(page)
            home = self.js("JSON.stringify(__open())")
            if not self.open(page, c, text) or self.js("JSON.stringify(__open())") != home:
                continue  # it opens a page or a window that stays: those have their own turn
            # Press on a place that is nothing, and see what moves before the mouse is up again.
            spot = next(iter(self.js(PLAIN)), None)
            if not spot:
                continue
            self.h.press(*spot[:2])
            time.sleep(HOLD)
            moved = self.js("__moved()")
            self.h.release(*spot[:2])
            self.faults.tried += 1
            # What moved is now pressed itself, with the list open again. And always a few others, as they may close it in their own way.
            others = [o["key"] for o in self.h.controls()]
            for key in dict.fromkeys(moved[:5] + others[::max(1, len(others) // 2)][:2]):
                if key == c["key"]:
                    continue
                if text or self.js("__layers()") or self.js("JSON.stringify(__open())") != home:
                    self.h.go(page)
                if self.open(page, c, text):
                    self.js("__arm(true)")
                    self.click({"key": key, "n": 0}, where)
                    self.js("__arm(false)")


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    faults = Faults("steady under the mouse")
    with House(*((390, 800) if "--narrow" in sys.argv else (1280, 900)), scripts=[ARM]) as house:
        steady = Steady(house, faults)
        for page in names[0].split(",") if names else house.pages:
            start, before = time.time(), faults.tried
            with faults.case(page):
                steady.alone(page)
                steady.while_open(page)
                steady.plain(page)
                if page in IDLE:
                    steady.idle(page)
            for error in house.errors():
                faults.add(page, "error in the page: " + error)
            print(f"{page}: {faults.tried - before} ({time.time() - start:.0f} s)", flush=True)
    faults.finish(0 if names else 900)


if __name__ == "__main__":
    main()
