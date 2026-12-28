"""Seeded monkey test over every page of the app, in one to three headless pages at once.

The room (every_page.House): two private channels (general, garden) and a team channel (launch) that this computer
hosts, two agents, jobs, rules, and the workspace online-shop tagged into general, garden and launch.

Each step is one random action on one page: a click, double click or right click on any control a person could hit,
random text (unicode, very long) in any field, keys and shortcuts, dragging split lines, window sizes down to 360 px,
back / forward / reload, closing and opening pages, switching channels while a request is under way, a slow
network, and restarting the server under the open pages. Agents post in the background (live updates).

After every step: no uncaught error or unhandled rejection, no HTTP 5xx, no spinner or busy mark seen for 10 s,
no main-thread task of 2 s or more. Every 10 steps with nothing open: no button of the main toolbars is covered
by another part or cut off. Every 250 steps (--leak keeps page 1 from reloading): JS heap, DOM nodes and
detached nodes after GC (older history parked on purpose is counted apart); steady growth over 2,000 actions fails.

A failure prints the seed, the last 120 actions, the console and saves a screenshot (WD_SHOTS or TMPDIR). The run
goes on and reports every kind of failure once. --min replays each failure in a fresh room and shrinks the actions.

Never runs against the real ~/.wingsdesk: the server, HOME and data are temporary (live_harness). Buttons that would
leave the app, quit, update, install, restart the server or open a terminal are never pressed; no field of a terminal
gets text.

Usage:  python monkey_pages.py [--steps N] [--seed S] [--pages 1-3] [--leak] [--min] [--no-restart]
"""
import argparse
import base64
import collections
import copy
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

from websockets.sync.client import connect

import live_harness

# Ports of this test: 19300 and up (laptop rule), never one that is taken.
_PORT_BASE = int(os.environ.get("WD_PORT_BASE", "19300"))


def _free_port():
    for port in range(_PORT_BASE, _PORT_BASE + 400):
        if live_harness.claim_port(port):  # also not one that a second run at the same time is about to start on
            return port
    raise RuntimeError("no free port")


live_harness.free_port = _free_port

from every_page import House, CLOSE, CONTROLS  # noqa: E402

STEP_LIMIT = float(os.environ.get("WD_STEP_LIMIT", "180"))  # seconds; the slowest step (a restart at 2.5 s latency) takes about 60


def stuck(step, action):
    """A step went on for STEP_LIMIT seconds: print the step, its action and where every thread waits, then stop."""
    import faulthandler
    print(f"FAIL step {step} did not end in {STEP_LIMIT:.0f} s: {json.dumps(action, ensure_ascii=False)[:300]}", flush=True)
    faulthandler.dump_traceback(file=sys.stdout, all_threads=True)
    sys.stdout.flush()
    import _thread
    _thread.interrupt_main()  # the normal way out: House closes its servers and Chrome
    time.sleep(30)
    for child in Path("/proc").glob("[0-9]*"):  # the main thread waits where nothing interrupts it: no server left behind
        try:
            if child.joinpath("stat").read_text().rsplit(")", 1)[1].split()[1] == str(os.getpid()):
                os.kill(int(child.name), 9)
        except (OSError, IndexError, ValueError):
            pass
    os._exit(3)


READY = "typeof ws !== 'undefined' && !!ws && ws.readyState === 1"
STALE = "!!document.querySelector('#connection-notice:not([hidden]) button') && /started again/.test(document.querySelector('#connection-notice').textContent)"
REAL_HOME = Path(os.path.expanduser("~")).resolve()

INSTRUMENT = r"""
(() => {
  if (window.__mk) return;
  const mk = window.__mk = {errors: [], long: [], seen: new Map(), stuck: [], cause: new WeakMap(), clicked: ''};
  addEventListener('click', e => {  // Enter on a button is a click too
    const b = e.target.closest?.('button, a, label, summary, [role]') || e.target, at = Math.round(performance.now() / 100) / 10;
    mk.clicked = `'${(b.title || b.getAttribute?.('aria-label') || b.textContent || b.tagName || '').trim().slice(0, 40)}' (${b.id || b.className || b.tagName}) at ${at} s of the page`;
  }, true);
  // A whole idle interval can fall between two samples, especially while testing another tab.
  // Only a transition from idle starts a new interval. Reasserting true cannot hide a stall, except on a find bar:
  // it sets aria-busy only when a new search starts (each with its own 10 s deadline), so a new search starts a new clock.
  new MutationObserver(changes => {
    for (const change of changes) if (change.oldValue !== 'true' || change.target.classList?.contains('find-bar')) mk.seen.delete(change.target);
  }).observe(document, {subtree: true, attributes: true, attributeFilter: ['aria-busy'], attributeOldValue: true});
  addEventListener('error', e => mk.errors.push('error: ' + (e.message || e.type) + ' @' + (e.filename || '').split('/').pop() + ':' + (e.lineno || '') + ':' + (e.colno || '')));
  addEventListener('unhandledrejection', e => mk.errors.push('rejection: ' + String(e.reason && (e.reason.stack || e.reason)).slice(0, 600)));
  try {
    // Not in the first 2 s after a navigation or reload: that is the page's first parse, reported late (buffered).
    new PerformanceObserver(l => l.getEntries().forEach(e => { if (e.duration >= 2000 && e.startTime >= 2000) mk.long.push(Math.round(e.duration) + ' ms at ' + Math.round(e.startTime)); }))
      .observe({type: 'longtask', buffered: true});
  } catch (e) {}
  window.confirm = () => Math.random() < .5;
  window.prompt = () => null;
  window.alert = () => {};
  window.open = () => null;
  window.print = () => {};
  localStorage.setItem('help_seen', '1');
})();
"""

# What is wrong on the page now. Busy marks: a spinner, aria-busy, or a lone "Loading…", each timed from when it was first seen.
PATIENCE, MOST_PATIENCE = 10, 20  # seconds


def patience(line, now):
    """How long a busy mark may turn: 10 s, and on a line the test itself made slow its delay for each request that waited ahead, 20 s at most."""
    return min(MOST_PATIENCE, PATIENCE + max((ahead * latency / 1000 for t, ahead, latency in line if now - t < MOST_PATIENCE + 5), default=0))


STATE = r"""
(() => {
  const mk = window.__mk;
  if (!mk) return {bare: true, href: location.href};
  const now = performance.now(), stuck = [];
  const busy = [...document.querySelectorAll('.loading-spinner, [aria-busy=true]')];
  for (const e of document.querySelectorAll('div, span, p, li')) if (e.childElementCount === 0 && /^Loading(…|\.\.\.)$/.test(e.textContent.trim())) busy.push(e);
  const still = new Map();  // only what is busy now keeps its start: busy again later starts a new count
  for (const e of busy) {
    if (!e.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
    still.set(e, mk.seen.get(e) ?? now);
    if (!mk.seen.has(e)) mk.cause.set(e, mk.clicked);
  }
  mk.seen = still;
  for (const [e] of still) {
    if (now - mk.seen.get(e) > 10000) stuck.push((e.id || e.className || e.tagName) + ' ' + (e.textContent || e.parentElement?.textContent || '').trim().slice(0, 40) + ' for ' + Math.round((now - mk.seen.get(e)) / 1000) + ' s' + ' in ' + (e.closest('[id]')?.id || '') + ', after the click on ' + (mk.cause.get(e) || 'nothing'));
  }
  return {errors: mk.errors.splice(0), long: mk.long.splice(0), stuck, href: location.href,
          ws: typeof ws === 'undefined' || !ws ? -1 : ws.readyState,
          stale: !!document.querySelector('#connection-notice:not([hidden]) button') && /started again/.test(document.querySelector('#connection-notice').textContent),
          open: !!document.querySelector('dialog[open], [role=menu], [role=listbox]:not(#ov-pick *)') || !!window.__layers?.()};
})()
"""

# The main toolbars: each button a person can see must be there for the mouse, not covered and not cut off.
TOOLBARS = r"""
(() => {
  const out = [];
  for (const b of document.querySelectorAll('#app-tools button, #channel-tools button, .composer-actions > button, #side-rail-toggle, #channel-sidebar-add')) {
    if (!b.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
    const r = b.getBoundingClientRect();
    if (r.width < 3 || r.height < 3) continue;
    const name = b.id || b.getAttribute('aria-label') || b.title || b.textContent.trim().slice(0, 20);
    if (r.right > innerWidth + 1 || r.left < -1 || r.bottom > innerHeight + 1 || r.top < -1) { out.push(name + ' cut off at ' + [r.left, r.top, r.right, r.bottom].map(Math.round)); continue; }
    const x = r.left + r.width / 2, y = r.top + r.height / 2, top = document.elementFromPoint(x, y);
    if (top && top !== b && !b.contains(top)) out.push(name + ' covered by ' + (top.id || top.className || top.tagName).toString().slice(0, 60));
  }
  return out;
})()
"""

# Text a person could put in a field: plain, unicode, very long, markup, and the special starts of the composer.
TEXTS = ["hello", "@claude look", "@all", "#online-shop", "#garden", "/help", "/status", "**bold** _it_", "`x`", "```\ncode\n```",
         "a" * 5000, "é" * 300, "ä½ å¥½ä¸–ç•Œ", "中文字符 测试", "مرحبا بالعالم", "שלום", "🎉🔥👩‍👩‍👧‍👦🏳️‍🌈", "\u202eevil\u202c", "\u200b\u200b",
         "<img src=x onerror=alert(1)>", "<script>alert(1)</script>", "'; DROP TABLE links; --", "../../etc/passwd", "%00%ff",
         "line1\nline2\nline3", " ", "", "\t", "x" * 70000, "${{7*7}}", "{{constructor.constructor('return 1')()}}",
         "https://example.com/" + "p" * 200, "online-shop", "launch", "general"]
KEYS = [("Escape", 27, 0), ("Escape", 27, 0), ("Tab", 9, 0), ("Tab", 9, 8), ("Enter", 13, 0), ("ArrowDown", 40, 0), ("ArrowUp", 38, 0),
        ("ArrowLeft", 37, 0), ("ArrowRight", 39, 0), ("Home", 36, 0), ("End", 35, 0), ("PageDown", 34, 0), ("Backspace", 8, 0),
        ("Delete", 46, 0), ("k", 75, 2), ("b", 66, 2), ("p", 80, 2), ("f", 70, 2), ("f", 70, 10), ("s", 83, 2), ("z", 90, 2),
        ("z", 90, 10), ("Enter", 13, 2), ("a", 65, 2), ("/", 191, 2), ("F2", 113, 0), ("F1", 112, 0), (" ", 32, 0), ("1", 49, 1)]
WIDTHS = [(360, 640), (360, 740), (375, 812), (480, 800), (768, 900), (1024, 768), (1280, 800), (1600, 900)]
# Never pressed: leaving or stopping the app, changing the computer, or a terminal (random keys would run there).
SKIP = re.compile(r"quit|restart|update|upgrade|install|sign out|log ?out|download|export|terminal|move (the )?data|reveal|show in folder|"
                  r"open in (vs ?code|editor|file manager)|open folder|choose (a )?folder|browse|discord|documentation|reset all|"
                  r"delete everything|uninstall|shut ?down|reboot|power|voice typing|dictat", re.I)
RARE = re.compile(r"^(delete|remove|leave|end|close channel|delete channel|stop sharing)", re.I)  # allowed, but seldom: they empty the room
FIELDS = r"""
(() => [...document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=hidden]):not([type=range]):not([type=color]), textarea, [contenteditable=true], .cm-content')]
  .filter(e => !e.closest('.xterm, .terminal, [inert]') && !e.disabled && !e.readOnly && __point(e)).map(e => ({key: __key(e), n: [...document.querySelectorAll(CONTROL + ', .cm-content')].filter(o => __key(o) === __key(e) && o.checkVisibility({visibilityProperty: true})).indexOf(e), at: __point(e)})))()
"""
SPLITS = r"""
(() => [...document.querySelectorAll('[role=separator], .drag-line, .resizer, .split-line, [class*=divider], [class*=splitter]')]
  .map(e => { const r = e.getBoundingClientRect(); return {e, r}; }).filter(({e, r}) => e.checkVisibility({visibilityProperty: true}) && r.width > 0 && r.height > 0 && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight)
  .map(({e, r}, i) => ({i, at: [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)], vertical: r.height > r.width, name: e.className || e.id})))()
"""


class Page:
    """One browser page (tab) of the room: its own CDP socket, its own log."""

    def __init__(self, room, ws, index):
        self.cdp = copy.copy(room)
        self.cdp.ws, self.cdp.events, self.cdp.seq = ws, [], 0
        self.index = index
        self.console = collections.deque(maxlen=60)
        self.ahead, self.line = 0, collections.deque(maxlen=400)  # most requests open at once since the last look; (when, how many, the test's delay)
        self.flight = {}  # requestId -> [method, path, seen at (monotonic), answer headers came]: what a stuck spinner waits on
        self.width, self.height = 1280, 800

    def call(self, method, **params):
        return self.cdp.call(method, **params)

    def js(self, expr):
        return self.cdp.js(expr)

    def drain(self, base):
        """Console lines, uncaught exceptions and server errors seen since the last look."""
        problems = []
        for e in self.cdp.events:
            m, p = e.get("method"), e.get("params", {})
            if m == "Runtime.consoleAPICalled":
                text = " ".join(str(a.get("value", a.get("description", a.get("type")))) for a in p.get("args", []))[:400]
                self.console.append(f"{p.get('type')}: {text}")
            elif m == "Runtime.exceptionThrown":
                d = p.get("exceptionDetails", {})
                text = (d.get("exception", {}).get("description") or d.get("text", ""))[:600]
                self.console.append("exception: " + text)
            elif m == "Log.entryAdded":
                entry = p.get("entry", {})
                self.console.append(f"{entry.get('level')}: {entry.get('text', '')[:300]} {entry.get('url', '')}")
            elif m == "Network.requestWillBeSent" and p.get("request", {}).get("url", "").startswith(base):
                self.flight[p["requestId"]] = [p["request"]["method"], p["request"]["url"].replace(base, "")[:80], time.monotonic(), False]
                self.ahead = max(self.ahead, len(self.flight) - 1)
            elif m in ("Network.loadingFinished", "Network.loadingFailed"):
                self.flight.pop(p.get("requestId"), None)
            elif m == "Network.responseReceived":
                r = p.get("response", {})
                if p.get("requestId") in self.flight:
                    self.flight[p["requestId"]][3] = True
                # 502-504 are the server's own answer that another computer or helper did not answer; 500 is a fault.
                if r.get("status", 0) >= 500 and r.get("url", "").startswith(base):
                    line = f"HTTP {r['status']} {r['url'].replace(base, '')}"
                    if r["status"] in (502, 503, 504):
                        self.console.append("note: " + line)
                    else:
                        problems.append(line)
        self.cdp.events.clear()
        return problems

    def shot(self, name):
        dest = Path(os.environ.get("WD_SHOTS") or tempfile.gettempdir())
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / name
        try:
            path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot")["data"]))
            return str(path)
        except Exception as e:
            return f"(no screenshot: {e})"


class Monkey:
    def __init__(self, seed, steps, pages, leak, restarts, house):
        self.seed, self.steps, self.max_pages, self.leak, self.restarts = seed, steps, pages, leak, restarts
        self.house = house
        self.room = house.room
        self.rng = random.Random(seed)
        self.log = []
        self.failures = {}
        self.samples = []
        self.latency = 0
        self.down_until = 0
        self.server_log = []
        self.stale_seen = 0
        assert Path(self.room.home).resolve() != REAL_HOME and not str(Path(self.room.tmp).resolve()).startswith(str(REAL_HOME / ".wingsdesk")), "only a temporary room"
        self.pages = [self._attach(self.room.ws, first=True)]

    # --- pages ---
    def _key(self):
        return next((self.room.home / ".local" / "state" / "wingsdesk").glob(f"desktop-{self.room.base.rsplit(':', 1)[1]}.key")).read_text().strip()

    def _attach(self, ws, first=False):
        page = Page(self.room, ws, len(self.pages) if hasattr(self, "pages") else 0)
        if first:
            page.cdp = self.room  # the House's own page: its socket and events
        for method in ("Runtime.enable", "Log.enable", "Performance.enable"):
            page.call(method)
        page.call("Page.addScriptToEvaluateOnNewDocument", source=INSTRUMENT)
        if not first:
            page.call("Page.enable")
            page.call("Network.enable")
            page.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": self._key()})
            page.call("Page.setInterceptFileChooserDialog", enabled=True)
            for script in (live_harness_net(), CONTROLS):
                page.call("Page.addScriptToEvaluateOnNewDocument", source=script)
            self._size(page, 1280, 800)
            self._open(page)
        else:
            page.js(INSTRUMENT)
        page.cdp.events.clear()
        return page

    def _open(self, page, patience=30):
        page.call("Page.navigate", url=self.room.base + "/")
        return self._connected(page, patience)

    def _connected(self, page, patience=30):
        end = time.time() + patience
        while time.time() < end:
            try:
                if page.js("typeof ws !== 'undefined' && !!ws && ws.readyState === 1 && !!document.querySelector('#input') && typeof historyLoading !== 'undefined' && !historyLoading"):
                    return True
            except Exception:
                pass
            time.sleep(.1)
        return False

    def _new_page(self):
        # A window of its own, as a person opens a second window: each one is seen, none is a hidden tab.
        target = self.room.call("Target.createTarget", url="about:blank", newWindow=True, background=True)["targetId"]
        port = (Path(self.room._profile.name) / "DevToolsActivePort").read_text().splitlines()[0]
        page = self._attach(connect(f"ws://127.0.0.1:{port}/devtools/page/{target}", max_size=None, ping_interval=None))
        page.target = target
        return page

    def _size(self, page, w, h):
        page.width, page.height = w, h
        page.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=w < 600)

    # --- actions: each returns a record that replays the same action ---
    def pick(self):
        r = self.rng.random()
        p = self.rng.randrange(len(self.pages))
        if r < .40:
            return {"k": "click", "p": p, "count": 2 if self.rng.random() < .1 else 1, "button": "right" if self.rng.random() < .06 else "left"}
        if r < .55:
            return {"k": "type", "p": p, "text": self.rng.choice(TEXTS), "enter": self.rng.random() < .3}
        if r < .67:
            name, code, mods = self.rng.choice(KEYS)
            return {"k": "key", "p": p, "name": name, "code": code, "mods": mods}
        if r < .72:
            return {"k": "goto", "p": p, "page": self.rng.choice(sorted(self.house.pages))}
        if r < .76:
            return {"k": "switch", "p": p, "channel": self.rng.choice(["general", "garden", "launch"]), "after": self.rng.choice([0, 0, 30, 120, 400]),
                    "page": self.rng.choice(sorted(self.house.pages))}
        if r < .80:
            return {"k": "drag", "p": p, "dx": self.rng.choice([-400, -120, -30, 30, 120, 400]), "dy": self.rng.choice([-200, -40, 0, 40, 200])}
        if r < .83:
            w, h = self.rng.choice(WIDTHS)
            return {"k": "resize", "p": p, "w": w, "h": h}
        if r < .87:
            return {"k": "wheel", "p": p, "dy": self.rng.choice([-2000, -300, 300, 2000])}
        if r < .895:
            return {"k": self.rng.choice(["back", "forward", "reload"]), "p": p}
        if r < .915:
            if len(self.pages) < self.max_pages:
                return {"k": "open"}
            if len(self.pages) > 1:
                return {"k": "close", "p": self.rng.randrange(1, len(self.pages))}
            return {"k": "idle", "ms": 50}
        if r < .94:
            return {"k": "slow", "ms": self.rng.choice([0, 0, 300, 1200, 2500])}
        if r < .96:
            return {"k": "burst", "n": self.rng.choice([20, 100, 300]), "channel": self.rng.choice(["general", "garden", "launch"])}
        if r < .965 and self.restarts:
            return {"k": "restart", "down": self.rng.choice([.2, 1, 3])}
        return {"k": "idle", "ms": self.rng.choice([50, 300, 1000])}

    def mouse(self, page, kind, x, y, **more):
        page.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, **more)

    def do(self, a):
        """Carries out one action. Returns a short text for the log."""
        k = a["k"]
        if k in ("open", "slow", "burst", "restart", "idle"):
            return getattr(self, "do_" + k)(a)
        if a.get("p", 0) >= len(self.pages):
            return "skipped: page gone"
        page = self.pages[a["p"]]
        if k in ("back", "forward", "reload", "close") and self.leak and a["p"] == 0:
            return "skipped: page 1 keeps its memory (--leak)"
        return getattr(self, "do_" + k)(page, a)

    def _choose(self, page, items, a, field="key"):
        if not items:
            return None
        if "key" in a:  # a replay: the same control by name, if it is there
            return next((c for c in items if c[field] == a["key"] and c["n"] == a["n"]), None)
        c = self.rng.choice(items)
        a["key"], a["n"] = c[field], c["n"]
        return c

    def do_click(self, page, a):
        cands = page.js("__controls(null, false)") or []
        c = self._choose(page, cands, a)
        if not c:
            return "click: nothing"
        label = c["key"].split("|")[-1]
        if SKIP.search(label) or SKIP.search(c["key"]) or "xterm" in c["key"]:
            return f"skip {c['key']!r}"
        if RARE.search(label) and self.rng.random() < .85 and "replay" not in a:
            return f"spared {c['key']!r}"
        x, y = c["at"]
        self.mouse(page, "mouseMoved", x, y)
        for n in range(1, a["count"] + 1):
            self.mouse(page, "mousePressed", x, y, button=a["button"], buttons=1 if a["button"] == "left" else 2, clickCount=n)
            self.mouse(page, "mouseReleased", x, y, button=a["button"], clickCount=n)
        return f"{'double ' if a['count'] == 2 else ''}{a['button']} click {c['key']!r}"

    def do_type(self, page, a):
        fields = page.js(FIELDS) or []
        c = self._choose(page, fields, a)
        if not c:
            return "type: no field"
        x, y = c["at"]
        self.mouse(page, "mousePressed", x, y, button="left", buttons=1, clickCount=1)
        self.mouse(page, "mouseReleased", x, y, button="left", clickCount=1)
        if not page.js("!document.activeElement?.closest('.xterm, .terminal')"):
            return "type: a terminal took the focus, nothing typed"
        if a["text"]:
            page.call("Input.insertText", text=a["text"])
        if a["enter"]:
            for kind in ("keyDown", "keyUp"):
                page.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, **({"text": "\r"} if kind == "keyDown" else {}))
        return f"type {a['text'][:30]!r}{'…' if len(a['text']) > 30 else ''} ({len(a['text'])}) into {c['key']!r}{' + Enter' if a['enter'] else ''}"

    def do_key(self, page, a):
        if not page.js("!document.activeElement?.closest('.xterm, .terminal')"):
            page.js("document.activeElement.blur()")
        name, code, mods = a["name"], a["code"], a["mods"]
        text = {"Enter": "\r", " ": " "}.get(name, name if len(name) == 1 and not mods & 2 else "")
        for kind in ("keyDown" if text else "rawKeyDown", "keyUp"):
            page.call("Input.dispatchKeyEvent", type=kind, key=name, code=("Key" + name.upper()) if len(name) == 1 and name.isalpha() else name,
                      windowsVirtualKeyCode=code, modifiers=mods, **({"text": text} if text and kind == "keyDown" else {}))
        return "key " + "+".join([m for b, m in ((1, "Alt"), (2, "Ctrl"), (8, "Shift")) if mods & b] + [repr(name) if name == " " else name])

    def open_page(self, page, a, after=""):
        # These shortcuts call script functions directly, bypassing the early click guard.
        # Real pointer and keyboard actions still run during loading.
        act, _ = self.house.pages[a["page"]]
        # A restarted room may not offer team channels. Only try shortcuts it advertises.
        needs = {"join a team channel": "canJoin", "new team channel": "canHost"}.get(a["page"])
        return page.js(f"""(async () => {{
            if (document.readyState !== 'complete')
                await new Promise(resolve => window.addEventListener('load', resolve, {{once: true}}));
            const needs = {json.dumps(needs)};
            if (needs && !Shared[needs]()) return false;
            try {{ {act} }} catch (e) {{ __mk.errors.push('page opener ' + {json.dumps(a['page'])} + ': ' + e.message); }}
            {after}
            return true;
        }})()""")

    def do_goto(self, page, a):
        if not self.open_page(page, a):
            return f"unavailable: {a['page']}"
        return f"open page {a['page']!r}"

    def do_switch(self, page, a):
        """A page or click starts a request, and the channel changes while it is under way."""
        after = f"setTimeout(() => window.switchChannel?.({json.dumps(a['channel'])}), {a['after']});"
        if not self.open_page(page, a, after):
            return f"unavailable: {a['page']}"
        return f"open {a['page']!r}, then #{a['channel']} after {a['after']} ms"

    def do_drag(self, page, a):
        splits = page.js(SPLITS) or []
        if not splits:
            return "drag: no split line"
        if "i" not in a:
            a["i"] = self.rng.randrange(len(splits))
        if a["i"] >= len(splits):
            return "drag: line gone"
        s = splits[a["i"]]
        x, y = s["at"]
        self.mouse(page, "mouseMoved", x, y)
        self.mouse(page, "mousePressed", x, y, button="left", buttons=1, clickCount=1)
        for f in (.1, .4, .8, 1):
            self.mouse(page, "mouseMoved", x + a["dx"] * f, y + a["dy"] * f, button="left", buttons=1)
        self.mouse(page, "mouseReleased", x + a["dx"], y + a["dy"], button="left", clickCount=1)
        return f"drag split {s['name'][:40]!r} by {a['dx']},{a['dy']}"

    def do_resize(self, page, a):
        self._size(page, a["w"], a["h"])
        return f"size {a['w']}x{a['h']}"

    def do_wheel(self, page, a):
        x, y = page.width // 2, page.height // 2
        self.mouse(page, "mouseWheel", x, y, deltaX=0, deltaY=a["dy"])
        return f"wheel {a['dy']}"

    def do_back(self, page, a):
        page.js("history.back()")
        return "back"

    def do_forward(self, page, a):
        page.js("history.forward()")
        return "forward"

    def do_reload(self, page, a):
        page.call("Page.reload", ignoreCache=False)
        ok = self._connected(page, 30 + self.latency / 100)
        return "reload" + ("" if ok else " — NOT CONNECTED after 30 s")

    def do_close(self, page, a):
        try:
            page.cdp.ws.close()
            self.room.call("Target.closeTarget", targetId=page.target)
        except Exception:
            pass
        self.pages.remove(page)
        for i, p in enumerate(self.pages):
            p.index = i
        return f"close page {a['p'] + 1}"

    def do_open(self, a):
        page = self._new_page()
        self.pages.append(page)
        page.index = len(self.pages) - 1
        if self.latency:
            self._throttle(page)
        return f"open page {page.index + 1}"

    def _throttle(self, page):
        page.call("Network.emulateNetworkConditions", offline=False, latency=self.latency, downloadThroughput=-1, uploadThroughput=-1)

    def do_slow(self, a):
        self.latency = a["ms"]
        for page in self.pages:
            self._throttle(page)
        return f"network latency {a['ms']} ms"

    def do_burst(self, a):
        """Live updates: agents post many messages at once, from other threads."""
        agents = self.house.agents

        def post(i):
            agent = agents[i % len(agents)]
            try:
                self.room.post("/api/send", {"sender": agent.name, "text": f"burst {i} " + TEXTS[i % 12], "channel": a["channel"]}, agent.token)
            except Exception:
                pass
        threads = [threading.Thread(target=lambda j=j: [post(i) for i in range(j, a["n"], 4)], daemon=True) for j in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        return f"{a['n']} agent messages in #{a['channel']}"

    def do_restart(self, a):
        """The server stops under the open pages and comes back on the same address."""
        room = self.room
        port = int(room.base.rsplit(":", 1)[1])
        # The desktop window always sends the key of the running server. Here the new key is known only after the start,
        # so the pages are kept off the network until they carry it: an answer refused for an old key is not the app's.
        for page in self.pages:
            page.drain(room.base)
            page.call("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        room.server.terminate()
        self.server_log.append(room.server_err.read_text())
        room.server.wait(timeout=15)
        time.sleep(a["down"])
        key = room._start_server(port)
        for page in self.pages:
            page.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
            page.call("Network.emulateNetworkConditions", offline=False, latency=self.latency, downloadThroughput=-1, uploadThroughput=-1)
            # Answers cut off by the stop itself are not the app's fault; they are kept in the log.
            for gone in page.drain(room.base):
                self.log.append(f"   during the stop: {gone}")
        # The pages reconnect by themselves; give them the time a person would.
        for page in self.pages:
            end = time.time() + 20
            while time.time() < end:
                try:
                    # Connected and its history drawn: an old page can connect for a moment before the new server
                    # refuses its key and it reloads; acting on it then would act on a page that is still loading.
                    if page.js(READY + " && typeof historyLoading !== 'undefined' && !historyLoading") or page.js(STALE):
                        break
                except Exception:
                    pass
                time.sleep(.2)
            # A page with text being written asks before it reloads; a person presses "Reload page" after copying.
            try:
                if page.js(STALE) and self.rng.random() < .7:
                    page.js("document.querySelector('#connection-notice button')?.click()")
                    self._connected(page)
            except Exception:
                pass
        self.down_until = time.time() + 2
        return f"server restarted, down {a['down']} s"

    def do_idle(self, a):
        time.sleep(a["ms"] / 1000)
        return f"wait {a['ms']} ms"

    # --- checks ---
    def check(self, step, pages):
        found = []
        for page in pages:
            problems = page.drain(self.room.base)
            now = time.monotonic()
            page.line.append((now, page.ahead, self.latency))
            page.ahead = len(page.flight)
            try:
                st = page.js(STATE)
            except Exception as e:  # the page is busy navigating
                st = {"bare": True, "href": "?", "why": str(e)[:200]}
            if st.get("bare"):
                if st["href"] != "?" and not st["href"].startswith(self.room.base):
                    self.log.append(f"   page {page.index + 1} left the app ({st['href'][:60]}), back to it")
                    self._open(page)
                continue
            if not st["href"].startswith(self.room.base):
                self.log.append(f"   page {page.index + 1} left the app ({st['href'][:60]}), back to it")
                self._open(page)
                continue
            problems += [e for e in st["errors"]]
            problems += ["long task " + t for t in st["long"]]
            if st.get("stale"):
                self.stale_seen += 1
            elif time.time() > self.down_until:
                problems += ["stuck: " + s for s in st["stuck"] if int(re.search(r" for (\d+) s in ", s)[1]) >= patience(page.line, now)]
            if step % 10 == 0 and not st["open"]:
                covered = page.js(TOOLBARS)
                problems += ["toolbar: " + c for c in covered]
            for problem in problems:
                found.append((page, problem))
        return found

    def signature(self, problem):
        return re.sub(r"\d+", "#", re.sub(r"for \d+ s.*", "", problem))[:140]

    def report(self, step, page, problem):
        sig = self.signature(problem)
        first = sig not in self.failures
        self.failures.setdefault(sig, {"problem": problem, "step": step, "count": 0, "actions": None})
        self.failures[sig]["count"] += 1
        if not first:
            return
        shot = page.shot(f"monkey-{self.seed}-{step}.png")
        self.failures[sig]["actions"] = [dict(a) for a in self.actions]
        print(f"\nFAIL seed={self.seed} step={step} page {page.index + 1} ({page.width}x{page.height}): {problem}", flush=True)
        print("  last 120 actions:\n    " + "\n    ".join(self.log[-120:]), flush=True)
        now = time.monotonic()  # which requests of this page were open, and whether their answer had begun
        print("  requests open on this page:\n    " + ("\n    ".join(f"{m} {u} for {now - t:.1f} s, {'the server has answered' if h else 'no answer from the server yet'}"
                                                         for m, u, t, h in sorted(page.flight.values(), key=lambda f: f[2])) or "none"), flush=True)
        lines = []
        for line in page.console:  # repeated lines once, with a count
            if lines and lines[-1][0] == line:
                lines[-1][1] += 1
            else:
                lines.append([line, 1])
        print("  console:\n    " + "\n    ".join(f"{t}{f'  (x{n})' if n > 1 else ''}" for t, n in lines[-30:]), flush=True)
        print(f"  screenshot: {shot}", flush=True)

    # --- memory ---
    def sample(self, step):
        page = self.pages[0]
        page.js(CLOSE)
        page.js("if (activeChannel !== 'general') switchChannel('general')")
        self._size(page, 1280, 800)
        time.sleep(1.5)
        page.call("HeapProfiler.collectGarbage")
        page.call("HeapProfiler.collectGarbage")
        m = {x["name"]: x["value"] for x in page.call("Performance.getMetrics")["metrics"]}
        live = page.js("(() => { let n = 0; const w = document.createTreeWalker(document, NodeFilter.SHOW_ALL); while (w.nextNode()) n++; return n + 1; })()")
        rows = page.js("document.querySelectorAll('#messages .message').length")
        # Older history is parked out of the page on purpose (chat.js, window.parkedMessages): counted apart, not as lost.
        parked = page.js("(() => { const p = window.parkedMessages; if (!p) return 0; let n = 1; const w = document.createTreeWalker(p, NodeFilter.SHOW_ALL); while (w.nextNode()) n++; return n; })()")
        s = (step, round(m["JSHeapUsedSize"] / 1e6, 2), int(m["Nodes"]), int(m["Nodes"]) - live - parked, int(m.get("JSEventListeners", 0)), rows, parked)
        self.samples.append(s)
        print(f"  step {step}: heap {s[1]} MB, nodes {s[2]}, detached {s[3]} (parked history {s[6]} more), listeners {s[4]}, message rows {s[5]}", flush=True)

    def leaks(self):
        s = self.samples
        if len(s) < 5:
            return []
        out = []
        half = len(s) // 2
        for col, name, slack in ((1, "JS heap MB", 15), (3, "detached nodes", 3000), (4, "listeners", 1500)):
            early = min(x[col] for x in s[1:half + 1])
            late = min(x[col] for x in s[half:])
            rising = sum(1 for a, b in zip(s[1:], s[2:]) if b[col] > a[col])
            if late > early * 1.5 + slack and rising >= (len(s) - 2) * .7:
                out.append(f"leak: {name} grew {early} -> {late} over {s[-1][0] - s[1][0]} actions (rose in {rising} of {len(s) - 2} samples)")
        return out

    # --- the run ---
    def run(self):
        self.actions = []
        watch = None
        for step in range(1, self.steps + 1):
            a = self.pick()
            self.actions.append(a)
            if watch:
                watch.cancel()
            watch = threading.Timer(STEP_LIMIT, stuck, (step, a))  # a step that never ends says where it waits
            watch.daemon = True
            watch.start()
            p = a.get("p", 0)
            try:
                what = self.do(a)
            except Exception as e:
                what = f"{a['k']} raised {type(e).__name__}: {str(e)[:160]}"
                if "page" in str(e).lower() or "closed" in str(e).lower():
                    pass
            self.log.append(f"{step}: [p{p + 1}] {what}")
            time.sleep(.03)
            targets = self.pages if step % 25 == 0 or a["k"] in ("restart", "burst", "slow") else [self.pages[min(p, len(self.pages) - 1)]]
            for page, problem in self.check(step, targets):
                self.report(step, page, problem)
            if step % 250 == 0:
                self.sample(step)
            if step % 50 == 0:
                print(f"  {step} steps, {len(self.pages)} pages, latency {self.latency} ms, {len(self.failures)} kinds of failure", flush=True)
        if watch:
            watch.cancel()
        for problem in self.leaks():
            self.failures.setdefault(problem, {"problem": problem, "step": self.steps, "count": 1, "actions": None})
            print("FAIL " + problem, flush=True)
        return self.failures


def live_harness_net():
    from panel_tools import NET
    return NET


def replay(actions, pages, signature, restarts):
    """True when these actions, in a fresh room, end in the same kind of failure."""
    with House() as house:
        tag_workspace(house)
        m = Monkey(0, 0, pages, False, restarts, house)
        m.actions = []
        for step, a in enumerate(actions, 1):
            a = dict(a, replay=True)
            if a.get("p", 0) >= len(m.pages):
                continue
            try:
                m.do(a)
            except Exception:
                pass
            time.sleep(.05)
            for page, problem in m.check(10 if a["k"] != "idle" else step, m.pages):
                if m.signature(problem) == signature:
                    return True
        time.sleep(1)
        return any(m.signature(problem) == signature for _, problem in m.check(10, m.pages))


def minimise(actions, pages, signature, restarts, budget=24):
    """Delta debugging (ddmin) over the last 30 actions; falls back to the last 200."""
    for tail in (30, 200):
        part = actions[-tail:]
        if replay(part, pages, signature, restarts):
            break
    else:
        return None
    budget -= 1
    n = 2
    while len(part) >= 2 and budget > 0:
        size = max(1, len(part) // n)
        chunks = [part[i:i + size] for i in range(0, len(part), size)]
        shrunk = False
        for i in range(len(chunks)):
            rest = [a for j, c in enumerate(chunks) if j != i for a in c]
            budget -= 1
            if rest and replay(rest, pages, signature, restarts):
                part, n, shrunk = rest, max(n - 1, 2), True
                break
            if budget <= 0:
                break
        if not shrunk:
            if n >= len(part):
                break
            n = min(len(part), n * 2)
    return part


def tag_workspace(house):
    """online-shop in general, garden and launch: one own workspace in several channels."""
    desk = house.desk
    rows = desk.api("workspaces?channel=general")["workspaces"]
    own = next(r for r in rows if r["name"] == "online-shop")
    answer = desk.api(f"workspaces/own/{own['own_id']}/channels", "PUT", {"channels": ["general", "garden", "launch"]})
    got = sorted(c["channel"] for c in answer.get("workspace", {}).get("channels", []))
    print(f"online-shop tagged into {got} problems={answer.get('problems')}", flush=True)
    house.pages["workspace garden"] = ("switchChannel('garden'); pageButton('changes-panel')", "true")
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=int(time.time()) % 100000)
    ap.add_argument("--pages", type=int, default=3)
    ap.add_argument("--leak", action="store_true")
    ap.add_argument("--min", action="store_true")
    ap.add_argument("--no-restart", action="store_true")
    args = ap.parse_args()
    print(f"monkey_pages: seed={args.seed} steps={args.steps} pages<= {args.pages} leak={args.leak}", flush=True)
    started = time.time()
    with House() as house:
        extra = {
            "skills": ("Skills.open()", "true"),
            "help": ("toggleHelp()", "true"),
            "settings account": ("SettingsDialog.open('account')", "true"),
            "workspace launch": ("switchChannel('launch'); pageButton('changes-panel')", "true"),
        }
        pages = house.pages
        pages.update(extra)
        type(house).pages = property(lambda self, p=pages: p)
        tag_workspace(house)
        m = Monkey(args.seed, args.steps, args.pages, args.leak, not args.no_restart, house)
        failures = m.run()
        logs = m.server_log + [house.room.server_err.read_text() if house.room.server_err.exists() else ""]
        for i, text in enumerate(logs):
            for tb in re.findall(r"Traceback \(most recent call last\):.*?\n(?=\S)[^\n]*", text, re.S)[:5]:
                print(f"server traceback (run {i + 1}):\n{tb[-2500:]}", flush=True)
                failures.setdefault("server: " + tb.splitlines()[-1][:120], {"problem": "server traceback: " + tb.splitlines()[-1], "step": m.steps, "count": 1, "actions": None})
    clicks = sum(1 for line in m.log if " click " in line)
    print(f"\nmonkey_pages: seed={args.seed}, {args.steps} steps, {clicks} clicks, {len(failures)} kinds of failure, {time.time() - started:.0f} s", flush=True)
    for sig, f in failures.items():
        print(f"  x{f['count']} first at step {f['step']}: {f['problem'][:300]}")
    if args.min:
        for sig, f in failures.items():
            if not f["actions"]:
                continue
            part = minimise(f["actions"], args.pages, sig, not args.no_restart)
            print(f"\nminimal actions for {sig!r}:", flush=True)
            print("  " + ("not reproduced in a fresh room" if part is None else "\n  ".join(json.dumps(a, ensure_ascii=False)[:200] for a in part)), flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
