"""What the workflow tests share: cases that go on after a failure, and what a person sees in each list.

A case is one way to do one thing. A failed case is written down with a picture, the page is opened again, and the next
case runs, so that one run tells everything that is wrong: in this version, or in another one these files are copied to.
"""
import base64
import contextlib
import json
import sys
import time
import traceback
from pathlib import Path

from panel_tools import Desk

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
ONLY = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
PAGES = {"job": ("jobs-panel", "#jobs-toggle"), "rule": ("rules-panel", "#rules-toggle"), "workspace": ("changes-panel", "#changes-toggle")}
SIDE = "#side-{} .side-item"
SEND = "#send"
TAGS = "#tag-menu:not(.hidden) .tag-item"


def same(what, got, want):
    assert got == want, f"{what}: expected {want!r}, got {got!r}"


# What moved the page in the last 3 s (the browser's layout-shift entries): which parts, from where to where.
SHIFTS = """new Promise(done => { const seen = []; const o = new PerformanceObserver(l => seen.push(...l.getEntries()));
    o.observe({type: 'layout-shift', buffered: true}); setTimeout(() => { o.disconnect(); const now = performance.now();
    const name = n => !n ? '?' : n.nodeType !== 1 ? n.nodeName : n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + (typeof n.className === 'string' && n.className ? '.' + n.className.trim().split(/\\s+/).slice(0, 3).join('.') : '');
    done('; moved in the last 3 s: ' + JSON.stringify(seen.filter(e => now - e.startTime < 3000).map(e => ({at: Math.round(e.startTime), parts: e.sources.map(s => `${name(s.node)} ${Math.round(s.previousRect.y)}->${Math.round(s.currentRect.y)} h${Math.round(s.previousRect.height)}->${Math.round(s.currentRect.height)}`)})))); }, 50); })"""

class User(Desk):
    """Somebody at one WingsDesk window. Everything here that acts uses the mouse or the keyboard."""

    def __init__(self, room, name="user"):
        super().__init__(room)
        self.name = name

    def start(self):
        """The page as somebody finds it in the morning: nothing open."""
        self.open()
        self.wait("!document.querySelector('#app-main > aside:not(.hidden)')", "pages closed at first")

    def shot(self, name):
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            (SHOTS / f"{name}.png").write_bytes(base64.b64decode(self.room.call("Page.captureScreenshot", format="png")["data"]))

    # --- reading ---
    def side(self, kind):
        """The rows of a list in the left panel: name, and what stands behind it."""
        return self.js(f"[...document.querySelectorAll('{SIDE.format(kind)}')].map(e => e.querySelector('.side-name').innerText.replace(/\\s+/g, ' ').trim())")

    def rule_state(self, words, what, tries=100, absent=False):
        """Rules shown to agents in the current channel, independent of the all-channel page."""
        pending = words.endswith(" Needs you")
        status = "r.status === 'pending'" if pending else "['active','approved','pending'].includes(r.status)"
        expr = f"ruleBook.here().some(r => r.text === {json.dumps(words.removesuffix(' Needs you'))} && {status})"
        self.wait(("!" if absent else "") + expr, what, tries)

    def shows(self, kind, words, what, tries=100):
        if kind == "rule":
            return self.rule_state(words, what, tries)
        self.wait(f"[...document.querySelectorAll('{SIDE.format(kind)} .side-name')].some(e => e.innerText.replace(/\\s+/g, ' ').includes({json.dumps(words)}))", f"left panel, {what}", tries)

    def hides(self, kind, words, what, tries=100):
        if kind == "rule":
            return self.rule_state(words, what, tries, absent=True)
        self.wait(f"![...document.querySelectorAll('{SIDE.format(kind)} .side-name')].some(e => e.innerText.replace(/\\s+/g, ' ').includes({json.dumps(words)}))", f"left panel, {what}", tries)

    def count(self, kind):
        return " ".join((self.text(f"#side-{kind}-count") or "").split())  # the number and its words can stand on two lines

    def closed(self):
        assert not self.sees("#app-main > aside:not(.hidden)"), "a page is open that nobody opened"

    def chat(self, words, what=None, tries=200):
        self.wait(f"[...document.querySelectorAll('#messages > .message')].some(e => e.checkVisibility({{visibilityProperty: true}}) && (e.innerText || e.textContent).includes({json.dumps(words)}))", what or f"in the chat: {words}", tries)

    def rows(self):
        return self.js("[...document.querySelectorAll('#messages > .message')].filter(e => e.checkVisibility({visibilityProperty: true})).map(e => e.innerText || e.textContent)")

    def to(self):
        return self.text("#recipients-names")

    # --- acting ---
    def write(self, text):
        """Into the message box, letter by letter at its end, as the lists that open while typing need it."""
        self.clear_box()
        for letter in text:
            self.type(letter)

    def clear_box(self):
        before = self.js("document.querySelector('#input').getBoundingClientRect().top")
        self.click("#input")
        assert self.js("document.activeElement.id") == "input", "the click into the message box went elsewhere: " + self.js(
            f"`${{document.activeElement.tagName}}.${{document.activeElement.className}}, the box was at {before}, is at ${{document.querySelector('#input').getBoundingClientRect().top}}`") + self.js(SHIFTS)
        self.js("document.activeElement.select()")
        self.key("Backspace")
        if self.js("!!document.querySelector('#tag-menu:not(.hidden), #mention-menu:not(.hidden), #slash-menu:not(.hidden)')"):
            self.key("Escape")

    def send(self, text, button=False):
        self.write(text)
        self.click(SEND) if button else self.key("Enter")

    def tags(self, letters, tries=40):
        """What the # list offers for these letters. The box is empty again afterwards."""
        self.write("look at #" + letters)
        found = []
        for _ in range(tries):
            found = self.js(f"[...document.querySelectorAll('{TAGS}')].map(e => [e.querySelector('.tag-kind').textContent, e.querySelector('.mention-name').textContent])")
            if any(letters.lower() in name.lower().replace(" ", "-") or letters.lower() in name.lower() for _, name in found):
                break
            time.sleep(.05)
        self.clear_box()
        return [tuple(f) for f in found]

    def switch(self, channel):
        """A click on the channel: in the left panel, or on its tab when the window is narrow."""
        row = f"#channel-sidebar-list [data-channel='{channel}'] .channel-sidebar-row-label" if self.sees("#channel-sidebar-list") else f"#channel-tabs [data-channel='{channel}'] .channel-tab-label"
        self.click(row)
        self.wait(f"activeChannel === '{channel}'", "in #" + channel)

    def new_channel(self, name):
        self.click("#channel-sidebar-add" if self.sees("#channel-sidebar-add") else "#channel-add-btn")
        if not self.sees("#channel-add-menu"):  # right after the start the menu has one entry only and is skipped
            time.sleep(.2)
        if self.sees("#channel-add-menu"):
            self.click("#channel-add-menu button")
        self.wait("!!document.querySelector('.channel-inline-create input')", "a box for the name")
        self.type(name)
        self.key("Enter")
        self.wait(f"activeChannel === '{name}'", "the new channel opens")

    def plus(self, kind):
        if kind == "rule":
            self.page(kind)
            self.click("#rules-panel .jobs-create-btn")
            return
        self.click(f"#side-head-{kind} .channel-sidebar-header-add")

    def page(self, kind):
        """The whole list: "All jobs" in the left panel, or the button above the chat in a narrow window."""
        panel, button = PAGES[kind]
        if self.js(f"document.querySelector('#{panel}').classList.contains('hidden')"):
            self.click(f"#side-{kind} .side-more" if self.sees(f"#side-{kind} .side-more") else button)
        self.wait(f"document.querySelector('#{panel}').checkVisibility({{visibilityProperty: true}})", f"the page with every {kind}")

    def leave(self):
        """Back to chat."""
        if self.sees("#app-main > aside:not(.hidden)"):
            back = "#app-main > aside:not(.hidden) .page-back"
            self.click(back if self.sees(back) else "#app-main > aside:not(.hidden) .page-close")
            self.wait("!document.querySelector('#app-main > aside:not(.hidden)')", "back in the chat")

    def hover(self, selector):
        self.mouse("mouseMoved", *self.spot(selector))

    def message(self, words):
        """The selector of the newest message with these words."""
        number = self.js(f"[...document.querySelectorAll('#messages > .message')].filter(e => e.checkVisibility({{visibilityProperty: true}}) && (e.innerText || e.textContent).includes({json.dumps(words)})).at(-1)?.dataset.id ?? null")
        assert number is not None, f"no message with {words!r}"
        return f"#messages > .message[data-id='{number}']"

    def escape(self):
        """Closes the dialog. In a search field the browser's first Escape only empties the field."""
        self.key("Escape")
        if self.js("!!document.querySelector('dialog[open]')"):
            self.key("Escape")
        self.wait("!document.querySelector('dialog[open]')", "closed by Escape")

    def chord(self, key, code, ctrl=True, shift=False):
        for kind in ("rawKeyDown", "keyUp"):
            self.room.call("Input.dispatchKeyEvent", type=kind, key=key, windowsVirtualKeyCode=code, modifiers=(2 if ctrl else 0) + (8 if shift else 0))

    def choose(self, selector, value):
        """In a drop-down list, with the keyboard: its first letters, as the browser's own list can't be clicked here."""
        self.js(f"document.querySelector({json.dumps(selector)}).focus()")
        options = self.js(f"[...document.querySelector({json.dumps(selector)}).options].map(o => o.value)")
        here = self.js(f"document.querySelector({json.dumps(selector)}).selectedIndex")
        assert value in options, f"{selector} has no {value!r}: {options}"
        step = options.index(value) - here
        self.key("ArrowDown" if step > 0 else "ArrowUp", times=abs(step))
        same(f"chosen in {selector}", self.js(f"document.querySelector({json.dumps(selector)}).value"), value)

    def phone(self):
        self.room.resize(375, 740)
        time.sleep(.3)

    def desktop(self):
        self.room.resize(1280, 800)
        time.sleep(.3)

    def drop_line(self, meanwhile):
        """The connection breaks for a moment without the page being loaded again, as after sleep. Not a click: it happens."""
        self.js("window.__back = false; ws.addEventListener('close', () => { __back = true; }); ws.close(); 0")
        self.wait("__back && ws.readyState !== 1", "connection lost")
        meanwhile()
        self.wait("ws.readyState === 1 && !historyLoading", "connected again", 200)


WAYS = []


def way(workflow, how):
    """One way to do one thing. `workflow`: the row of the list of workflows."""
    def add(test):
        WAYS.append((workflow, how, test))
        return test
    return add


def tell(error):
    """A failed check in one line; anything else with the place where it broke."""
    if isinstance(error, AssertionError):
        where = [f for f in traceback.extract_tb(error.__traceback__) if f.name not in ("until", "wait", "same", "spot", "click")]
        return f"{error}".split("\n")[0][:400] + f" (line {where[-1].lineno if where else '?'})"
    return "".join(traceback.format_exception(error)[-3:])


def run(name, world, users):
    """Every way once. `users`: name -> User, for the pictures, the errors in their pages and the fresh start after a failure."""
    found, began = [], time.time()
    for workflow, how, test in WAYS:
        if ONLY and not any(o in f"{workflow}: {how}" for o in ONLY):
            continue
        start, said = time.time(), ""
        try:
            test(world)
            bad = {n: e for n, u in users.items() if (e := u.js("__errors.splice(0)"))}
            assert not bad, f"errors in the page: {bad}"
        except Exception as error:
            said = tell(error)
            for n, user in users.items():
                with contextlib.suppress(Exception):
                    user.shot(f"fail-{len(found) + 1}-{n}")
            for user in users.values():  # the next one starts from a clean page
                for step in (lambda: user.net(None), lambda: user.js("sessionStorage.clear(); localStorage.clear(); document.querySelector('#input').value = ''; 0"), user.desktop, user.start):
                    with contextlib.suppress(Exception):
                        step()
            with contextlib.suppress(Exception):
                world.mend()
        found.append((workflow, how, said))
        print(f"{'FAIL' if said else 'ok'}: {workflow}: {how} ({time.time() - start:.1f} s)" + (f"\n      {said}" if said else ""), flush=True)
    bad = [f for f in found if f[2]]
    print(f"{name}: {len(found)} run, {len(found) - len(bad)} passed, {len(bad)} failed, {time.time() - began:.0f} s", flush=True)
    for workflow, how, said in bad:
        print(f"  F  {workflow}: {how}\n     {said}")
    sys.exit(1 if bad else 0)
