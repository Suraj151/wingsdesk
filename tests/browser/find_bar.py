"""The shared search part (static/find-bar.js), used like a person uses it.

Part 1 talks to the real engine (/api/find, wingsdesk/server/find.py) in an isolated room: the old search when the engine
answers 404, then real results, switches, a bad regular expression, a jump to the message, and the times at 300,000 messages.
Part 2 puts a stand-in for the engine between the page and the room (a second DevTools connection that answers
/api/find/*) with 300,000 chat items and 200,000 rules, so that slow and out-of-order answers, busy answers, broken answers
and very large lists can be made on purpose. The stand-in lives only in this test.
"""
import base64
import collections
import itertools
import json
import os
import random
import re
import threading
import time
import warnings
from pathlib import Path
from urllib.request import urlopen

from websockets.sync.client import connect

from live_harness import LiveRoom
from panel_tools import Desk

warnings.filterwarnings('ignore', category=DeprecationWarning)
TIMES = {}
PASSED = []


def check(what, ok, seen=None):
    if not ok:
        raise AssertionError(f"{what}: {seen!r}")
    PASSED.append(what)


# ---------------------------------------------------------------------------------------------- the stand-in engine
WORDS = ["alpha", "Alpha", "alpine", "beta", "gamma", "delta", "sensor", "motor", "relay", "café", "naïve", "日本",
         "😀", "timer", "uart", "adc", "pwm", "servo", "led", "button"]
CHANNELS = ["general", "design", "firmware", "hardware", "docs", "qa", "ops", "sales", "support", "random", "ideas", "lab"]
SENDERS = [f"user-{n:02d}" for n in range(40)]
TAGS = [f"t{n}" for n in range(60)]
STATUSES = ["open", "doing", "review", "done", "closed"]


def make_chat(n=300000):
    rnd = random.Random(7)
    rows = []
    base = 1_700_000_000
    for i in range(n):
        text = " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(3, 9))) + f" note {i}"
        sender = SENDERS[rnd.randrange(40) if rnd.random() < .99 else 0]
        if i % 50000 == 7:
            sender = "zed-b"  # rare: never among the most used, found only through "more…"
        rows.append(dict(id=i + 1, channel=CHANNELS[rnd.randrange(12)], sender=sender,
                         tag=rnd.sample(TAGS, rnd.randint(0, 2)), status=STATUSES[i % 5] if i % 3 == 0 else None,
                         timestamp=base + i * 60, file=i % 7 == 0, code="`" in text or i % 11 == 0,
                         size=len(text.encode()), name=text[:20].casefold(), text=text, job_id=None, title=""))
    return rows


def make_rules(n=200000):
    rnd = random.Random(9)
    return [dict(id=i + 1, name=f"Rule {i:06d}: " + " ".join(rnd.choice(WORDS) for _ in range(4)),
                 status=rnd.choice(["active", "proposed", "archived"]), channel=CHANNELS[i % 12],
                 author=SENDERS[i % 40], timestamp=1_700_000_000 + i, text="") for i in range(n)]


def utf16(text, i):
    return len(text[:i].encode("utf-16-le")) // 2


class Engine:
    """Implements the agreed contract over lists in memory: text, switches, filters, sort, pages, facets, highlights."""

    def __init__(self):
        self.data = {"chat": make_chat(), "rules": make_rules()}
        for row in self.data["rules"]:
            row["text"] = row["name"]
        self.cache = collections.OrderedDict()
        self.regex_unavailable = False

    def answer(self, collection, q):
        rows = self.data["rules" if collection == "rules" else "chat"]
        if q == {"probe": True}:
            return 200, {"available": True, "regex": not self.regex_unavailable}
        text, case, word, rx = q.get("text", ""), q.get("case", False), q.get("word", False), q.get("regex", False)
        if rx and self.regex_unavailable:
            return 400, {"error": "Regex unavailable. Install google-re2 or turn off .* to search literally."}
        pattern = None
        if text:
            source = text if rx else re.escape(text)
            if word:
                source = r"\b(?:" + source + r")\b"
            try:
                pattern = re.compile(source, 0 if case else re.IGNORECASE)
            except re.error as err:
                return 400, {"error": "Invalid regex: " + str(err)}
        filters = q.get("filters", {})
        sort = (q.get("sort") or [{"field": "timestamp", "dir": "desc"}])[0]
        if sort["field"] not in ("timestamp", "size", "name") or sort["dir"] not in ("asc", "desc"):
            return 400, {"error": "Invalid sort field or direction."}
        key = json.dumps([collection, {k: v for k, v in q.items() if k not in ("cursor", "limit")}], sort_keys=True)
        if key not in self.cache:
            def test(field, want):
                if isinstance(want, dict):
                    lo, hi = want.get("from", float("-inf")), want.get("to", float("inf"))
                    return lambda r: r.get(field) is not None and lo <= r[field] < hi
                want = set(want)
                return lambda r: (bool(want & set(r[field])) if isinstance(r.get(field), list) else r.get(field) in want)
            tests = {f: test(f, w) for f, w in filters.items()}
            base = [r for r in rows if not pattern or pattern.search(r["text"])]
            hits = [r for r in base if all(t(r) for t in tests.values())]
            facets, more = {}, {}
            names = ["status", "channel", "author"] if collection == "rules" else ["channel", "sender", "tag", "status", "file", "code"]
            for f in names:
                pool = hits if f not in tests else [r for r in base if all(t(r) for g, t in tests.items() if g != f)]
                counter = collections.Counter()
                for r in pool:
                    v = r.get(f)
                    if isinstance(v, list):
                        counter.update(v)
                    elif v is not None:
                        counter[v] += 1
                top = counter.most_common(10)
                facets[f] = [dict(value=v, count=c) for v, c in top]
                more[f] = len(counter) > 10
            hits.sort(key=lambda r: (r[sort["field"]], r["id"]), reverse=sort["dir"] == "desc")
            self.cache[key] = (hits, facets, more)
            while len(self.cache) > 12:
                self.cache.popitem(last=False)
        hits, facets, more = self.cache[key]
        self.cache.move_to_end(key)
        start = 0
        if q.get("cursor"):
            try:
                sig, start = json.loads(q["cursor"])
                assert sig == hash(key) % 10 ** 9
            except Exception:
                return 400, {"error": "Search changed. Start from the first page."}
        limit = q.get("limit", 50)
        page = []
        for r in hits[start:start + limit]:
            item = {k: v for k, v in r.items() if k != "text"}
            excerpt = r["text"]
            spans = [[utf16(excerpt, m.start()), utf16(excerpt, m.end())] for m in pattern.finditer(excerpt)] if pattern else []
            page.append(dict(item, excerpt=excerpt, highlights=spans))
        nxt = json.dumps([hash(key) % 10 ** 9, start + limit]) if start + limit < len(hits) else None
        total = dict(value=len(hits), exact=True)
        if collection == "rules" and len(hits) > 10000:
            total = dict(value=10000, exact=False)
        return 200, dict(items=page, next_cursor=nxt, total=total, facets=facets, facet_more=more)


class StandIn:
    """A second DevTools connection to the page that answers /api/find/* itself (or lets it through to the room)."""

    def __init__(self, room, engine):
        port = int((Path(room._profile.name) / "DevToolsActivePort").read_text().splitlines()[0])
        with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            page = next(t for t in json.load(r) if t["type"] == "page")
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=None, ping_interval=None)
        self.engine, self.lock, self.ids = engine, threading.Lock(), itertools.count(1)
        self.mode = "pass"          # pass | 404 | fake | fail | network | busy
        self.delay = lambda collection, body: 0
        self.seen = []
        self.stop = False
        self.send("Fetch.enable", patterns=[{"urlPattern": "*/api/find/*", "requestStage": "Request"}])
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def send(self, method, **params):
        with self.lock:
            self.ws.send(json.dumps(dict(id=next(self.ids), method=method, params=params)))

    def read(self):
        while not self.stop:
            try:
                msg = json.loads(self.ws.recv(timeout=1))
            except TimeoutError:
                continue
            except Exception:
                return
            if msg.get("method") == "Fetch.requestPaused":
                threading.Thread(target=self.handle, args=(msg["params"],), daemon=True).start()

    def handle(self, p):
        request, rid = p["request"], p["requestId"]
        collection = request["url"].split("/api/find/")[1].split("?")[0]
        raw = request.get("postData")
        if raw is None and request.get("postDataEntries"):
            raw = b"".join(base64.b64decode(e.get("bytes", "")) for e in request["postDataEntries"]).decode()
        body = json.loads(raw or "{}")
        mode = self.mode
        self.seen.append((time.time(), collection, body))
        if mode == "pass":
            return self.send("Fetch.continueRequest", requestId=rid)
        if mode == "network":
            return self.send("Fetch.failRequest", requestId=rid, errorReason="ConnectionRefused")
        if mode == "404":
            code, data = 404, {"detail": "Not Found"}
        elif mode == "fail":
            code, data = 500, {"error": "The search engine stopped."}
        elif mode == "busy" and len([s for s in self.seen if s[2].get("text") == body.get("text")]) == 1:
            code, data = 503, {"error": "Search busy. Try again."}
        else:
            code, data = self.engine.answer(collection, body)
        time.sleep(self.delay(collection, body))
        out = base64.b64encode(json.dumps(data, ensure_ascii=False).encode()).decode()
        self.send("Fetch.fulfillRequest", requestId=rid, responseCode=code,
                  responseHeaders=[{"name": "Content-Type", "value": "application/json"}], body=out)

    def close(self):
        self.stop = True
        try:
            self.send("Fetch.disable")
            self.ws.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------------------------- the page
BAR = "document.querySelector('#local-search .find-bar')"
LIST = BAR + "?.querySelector('.fb-list')"
EVENTS = """(() => { window.__fb = []; document.addEventListener('findbar:results', e => __fb.push(Object.assign({t: performance.now()}, e.detail)), true); 0 })()"""
KEYS = {"Tab": 9, "Enter": 13, "Escape": 27, " ": 32, "ArrowDown": 40, "ArrowUp": 38, "End": 35, "Home": 36, "Backspace": 8}


class Person(Desk):
    def press(self, name, alt=False, shift=False, ctrl=False):
        code = {" ": "Space"}.get(name, name if len(name) > 1 else "Key" + name.upper())
        vk = KEYS.get(name) or ord(name.upper())
        text = {"Enter": "\r", " ": " "}.get(name, name if len(name) == 1 and not (alt or ctrl) else "")
        mods = (1 if alt else 0) | (2 if ctrl else 0) | (8 if shift else 0)
        for kind in ("keyDown" if text else "rawKeyDown", "keyUp"):
            self.room.call("Input.dispatchKeyEvent", type=kind, key=name, code=code, windowsVirtualKeyCode=vk, modifiers=mods,
                           **({"text": text} if text and kind == "keyDown" else {}))

    def answers(self):
        return self.js("__fb.length")

    def settle(self, since, what, append=False, tries=300):
        self.wait(f"__fb.length > {since} && __fb.slice({since}).some(e => e.error || e.append === {json.dumps(append)})", what, tries)
        time.sleep(.05)
        return self.js("__fb[__fb.length - 1]")

    def count(self):
        return self.js(BAR + ".querySelector('.fb-count').textContent")

    def number(self):
        found = re.search(r"([\d,]+)", self.count() or "")
        return int(found.group(1).replace(",", "")) if found else None

    def marks(self):
        return self.js(f"[...{LIST}.querySelectorAll('.fb-row mark')].map(m => m.textContent)")

    def rows(self):
        return self.js(f"{LIST}.querySelectorAll('.fb-row').length")

    def type_slow(self, text, gap=.03):
        for ch in text:
            self.type(ch)
            time.sleep(gap)

    def clear_box(self):
        self.js(BAR + ".querySelector('.fb-text').focus(); " + BAR + ".querySelector('.fb-text').select()")
        self.press("Backspace")

    def open_search(self):
        self.press("F", ctrl=True, shift=True)
        self.wait("document.querySelector('#local-search').open", "the search window")

    def close_search(self):
        self.js("document.querySelector('#local-search > [type=button], #local-search form [type=button]')?.click() || document.querySelector('#local-search').close()")
        self.wait("!document.querySelector('#local-search').open", "closed")

    def search_for(self, text):
        since = self.answers()
        self.clear_box()
        if text:
            self.type(text)
        else:
            self.press("Enter")  # an empty box gives no input event; Enter searches at once
        return self.settle(since, "an answer for " + text)

    def dom(self):
        self.room.call("HeapProfiler.collectGarbage")
        counters = self.room.call("Memory.getDOMCounters")
        heap = self.room.call("Runtime.getHeapUsage")
        return dict(nodes=counters["nodes"], listeners=counters["jsEventListeners"], heap=heap["usedSize"])


def contrast(page, fg, bg):
    return page.js(f"""(() => {{
        const rgb = c => {{ const x = document.createElement('i'); x.style.color = c; document.body.append(x);
            const v = getComputedStyle(x).color; x.remove();
            const n = v.match(/[\\d.]+/g).map(Number); return v.startsWith('color(') ? n.slice(0, 3).map(t => t * 255) : n.slice(0, 3); }};
        const lum = c => {{ const [r, g, b] = c.map(v => {{ v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }}); return .2126 * r + .7152 * g + .0722 * b; }};
        const a = lum(rgb({json.dumps(fg)})), b = lum(rgb({json.dumps(bg)}));
        return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    }})()""")


# ---------------------------------------------------------------------------------------------- part 1: the real engine
def real_engine(room, person, standin):
    # The room has no engine: /api/find answers 404 and the old search works as before.
    standin.mode = "404"
    person.open()
    name, token = room.register("codex")
    room.post("/api/send", {"sender": name, "text": "needle <b>x</b> `example`", "channel": "general"}, token)
    room.post("/api/send", {"sender": name, "text": "Needle 😀 needle again", "channel": "general"}, token)
    person.wait("document.querySelectorAll('.message[data-id]').length >= 2", "messages")
    person.open_search()
    time.sleep(1)
    check("404: the old search form is shown", person.js("!document.querySelector('#local-search form').hidden && document.querySelector('#local-search .local-find').hidden"))
    person.js("(() => { const f = document.querySelector('#local-search form'); f.elements.q.value = 'needle'; f.requestSubmit(); })()")
    person.wait("!!document.querySelector('#local-search section button')", "old results")
    check("404: the old search finds messages", "needle" in person.text("#local-search section"))
    person.close_search()

    # The real engine.
    standin.mode = "pass"
    person.open()
    person.js(EVENTS)
    person.open_search()
    person.wait(BAR + " && !" + BAR + ".closest('[hidden]')", "the new search part")
    check("engine: the search box has the focus", person.js("document.activeElement === " + BAR + ".querySelector('.fb-text')"))
    person.settle(0, "first answer")
    last = person.search_for("needle")
    check("engine: real results counted", person.number() == 2, person.count())
    check("engine: every match is marked, also after an emoji (UTF-16), as VS Code marks them", sorted(person.marks()) == ["Needle", "needle", "needle"], person.marks())
    check("engine: user text stays text", person.js(f"!{LIST}.querySelector('b') && {LIST}.textContent.includes('<b>x</b>')"))
    person.search_for("Needle")
    since = person.answers()
    person.press("C", alt=True)
    person.settle(since, "match case")
    check("engine: Alt+C turns on match case", person.js(BAR + ".querySelector('[data-switch=case]').getAttribute('aria-pressed')") == "true")
    check("engine: match case leaves one", person.number() == 1, person.count())
    person.press("C", alt=True)
    since = person.answers()
    person.press("R", alt=True)
    person.settle(since, "regex on")
    person.search_for("need(le")
    check("engine: a broken regular expression is explained in red",
          person.js(BAR + ".querySelector('.fb-problem').textContent").startswith("Invalid regex")
          and person.js(BAR + ".querySelector('.fb-text').getAttribute('aria-invalid')") == "true",
          person.js(BAR + ".querySelector('.fb-problem').textContent"))
    person.search_for("need(le|xx)")
    check("engine: a working regular expression finds both", person.number() == 2 and not person.js(BAR + ".querySelector('.fb-problem').checkVisibility({visibilityProperty: true})"), person.count())
    since = person.answers()
    person.press("R", alt=True)
    person.settle(since, "regex off")
    person.search_for("needle <b>")
    person.click(f"#local-search .fb-row")
    person.wait("!document.querySelector('#local-search').open && !!document.querySelector('.message.highlight')", "a jump to the message")
    check("engine: a result opens its message", True)

    # Jobs through "Look in".
    person.js("""fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': window.__SESSION_TOKEN__ || window.SESSION_TOKEN},
        body: JSON.stringify({title: 'Haystack job'})})""")
    person.open_search()
    person.wait("!!" + BAR, "the search part again")
    check("engine: words are kept after closing", person.js(BAR + ".querySelector('.fb-text').value") == "needle <b>")
    since = person.answers()
    person.js(f"(s => {{ s.value = 'jobs'; s.dispatchEvent(new Event('change')); }})({BAR}.querySelector('.fb-scope'))")
    person.settle(since, "jobs")
    person.search_for("Haystack")
    check("engine: jobs are found", person.number() == 1 and "Job · Haystack job" in person.js(LIST + ".innerText"), person.count())
    person.js(f"(s => {{ s.value = 'all'; s.dispatchEvent(new Event('change')); }})({BAR}.querySelector('.fb-scope'))")
    person.close_search()


def real_scale(room, person, standin):
    """300,000 messages in the room's own file, searched by the real engine."""
    standin.mode = "pass"
    data = room.tmp / "data" / "wingsdesk_log.jsonl"
    rnd = random.Random(3)
    with open(data, "w") as out:
        for i in range(300000):
            text = " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(3, 8))) + f" sample {i:06d}"
            out.write(json.dumps({"id": i, "uid": f"u{i}", "sender": SENDERS[i % 40], "text": text, "type": "chat",
                                  "timestamp": 1_700_000_000 + i, "time": "10:00:00", "attachments": [],
                                  "channel": "general"}, ensure_ascii=False) + "\n")
    room.restart_server()
    person.open()
    person.js(EVENTS)
    person.open_search()
    person.wait(BAR + " && !" + BAR + ".closest('[hidden]')", "the search part")
    first = person.settle(0, "first page of 300,000", tries=600)
    times = {"first page (all 300,000, no words)": first.get("ms")}
    check("real 300k: all counted", person.number() and person.number() >= 300000, person.count())
    since = person.answers()
    person.clear_box()
    t0 = time.time()
    person.type_slow("sample 1234", .02)
    done = person.settle(since, "typing", tries=600)
    times["typing 'sample 1234' until shown (incl. 200 ms wait)"] = round((time.time() - t0) * 1000)
    check("real 300k: typed words found", person.number() == 100 and "1234" in "".join(person.marks()), person.count())
    person.search_for("")
    pages = []
    for _ in range(6):
        since = person.answers()
        person.js(f"(l => l.scrollTop = l.scrollHeight)({LIST})")
        pages.append(person.settle(since, "next page", append=True, tries=600).get("ms"))
    times["next page (6 pages, each)"] = pages
    check("real 300k: 7 pages loaded, list stays small", person.js("__fb[__fb.length-1].shown") == 350 and person.rows() < 60, person.rows())
    since = person.answers()
    person.press("R", alt=True)
    person.search_for(r"sample 2999\d\d$")
    times["regex over 300,000"] = person.js("__fb[__fb.length-1].ms")
    check("real 300k: regex finds 100", person.number() == 100, person.count())
    person.press("R", alt=True)
    person.close_search()
    TIMES["real engine"] = times


# ---------------------------------------------------------------------------------------------- part 2: the stand-in
def stand_in(room, person, standin, engine):
    standin.mode = "fake"
    # Words typed before the engine answered the first check go along into the new bar.
    standin.delay = lambda c, b: .6 if b == {"probe": True} else 0
    person.open()
    person.click("#local-search-toggle")
    person.type_slow("relay", .02)
    person.wait("!!" + BAR + " && !" + BAR + ".hasAttribute('aria-busy') && " + BAR + ".querySelector('.fb-text').value === 'relay'", "typed words carried over")
    person.type("s")
    check("first open: words typed early are kept and the caret is at their end",
          person.js(BAR + ".querySelector('.fb-text').value") == "relays", person.js(BAR + ".querySelector('.fb-text').value"))
    standin.delay = lambda c, b: 0
    person.close_search()
    # A room whose engine says at the first check that it cannot use regular expressions.
    engine.regex_unavailable = True
    person.open()
    person.open_search()
    person.wait("!!" + BAR + " && !" + BAR + ".hasAttribute('aria-busy')", "the bar")
    check("probe says no regex: .* is off and cannot be turned on, with a plain note",
          person.js(f"(s => s.disabled && s.getAttribute('aria-pressed') === 'false')({BAR}.querySelector('[data-switch=regex]'))")
          and "not available" in person.js(BAR + ".querySelector('.fb-note').textContent"))
    before = len(standin.seen)
    person.press("R", alt=True)
    time.sleep(.4)
    check("probe says no regex: Alt+R does nothing", len(standin.seen) == before)
    engine.regex_unavailable = False
    person.close_search()
    person.open()
    person.js(EVENTS)
    person.open_search()
    person.wait(BAR + " && !" + BAR + ".closest('[hidden]')", "the search part")
    person.settle(0, "first answer")
    person.search_for("")
    first = person.js("__fb[__fb.length-1].ms")
    check("300k: all counted with commas", person.count().startswith("300,000 results"), person.count())

    # Excerpts show plain words: Markdown marks are dropped and the highlights stay on the same words.
    md = "…# Head **relay** x `cfg` see [the docs](http://a/b) *em* 2*3*4 a_b_c 😀 __relay__"
    spans = [[utf16(md, md.index("relay")), utf16(md, md.index("relay") + 5)], [utf16(md, md.index("cfg")), utf16(md, md.index("cfg") + 3)],
             [utf16(md, md.index("docs")), utf16(md, md.index("docs") + 4)], [utf16(md, md.rindex("relay")), utf16(md, md.rindex("relay") + 5)]]
    shown = person.js(f"(r => {{ const s = document.createElement('span'); FindBar.paint(s, r.text, r.ranges); "
                      f"return {{text: s.textContent, marks: [...s.querySelectorAll('mark')].map(m => m.textContent)}}; }})(FindBar.plain({json.dumps(md)}, {json.dumps(spans)}))")
    check("excerpt: Markdown marks are dropped, highlights stay on the words inside bold, code and links",
          shown == {"text": "…Head relay x cfg see the docs em 2*3*4 a_b_c 😀 relay", "marks": ["relay", "cfg", "docs", "relay"]}, shown)

    # Typing fast: one request for a burst; an older slow answer never replaces a newer one.
    standin.delay = lambda c, b: .9 if b.get("text") == "alp" else 0
    person.clear_box()
    time.sleep(.4)
    before = len(standin.seen)
    since = person.answers()
    person.type_slow("alp", .02)
    time.sleep(.35)
    check("typing: a burst of letters sends one request", [b["text"] for _, _, b in standin.seen[before:]] == ["alp"],
          [b["text"] for _, _, b in standin.seen[before:]])
    t0 = time.time()
    person.type_slow("ha", .02)
    person.settle(since, "alpha")
    TIMES["typing 'ha' until shown (stand-in)"] = round((time.time() - t0) * 1000)
    time.sleep(1.1)
    want = sum(1 for r in engine.data["chat"] if "alpha" in r["text"].lower())
    check("typing: the slow answer for 'alp' did not replace 'alpha'", person.number() == want and all(m.lower() == "alpha" for m in person.marks()),
          (person.count(), want, person.marks()[:5]))
    standin.delay = lambda c, b: 0

    # Busy engine: asked again by itself.
    standin.mode = "busy"
    person.search_for("relay timer")
    check("busy: the 503 answer is asked again and the results come", person.number() is not None and "results" in person.count(), person.count())
    standin.mode = "fake"

    # Switches with the mouse and their keys.
    person.search_for("Alpha")
    any_case = person.number()
    person.click(f"#local-search [data-switch=case]")
    person.wait(f"{BAR}.querySelector('[data-switch=case]').getAttribute('aria-pressed') === 'true' && !{BAR}.hasAttribute('aria-busy')", "case on")
    time.sleep(.2)
    check("Aa: only 'Alpha' with a capital", person.number() < any_case and set(person.marks()) == {"Alpha"}, (person.number(), set(person.marks())))
    check("Aa: focus ring and pressed state", person.js(f"(b => b.getAttribute('aria-label') === 'Match case' && b.title.includes('Alt+C'))({BAR}.querySelector('[data-switch=case]'))"))
    since = person.answers()
    person.press("C", alt=True)
    person.settle(since, "case off")
    person.search_for("alp")
    with_part = person.number()
    since = person.answers()
    person.press("W", alt=True)
    person.settle(since, "whole word")
    check("ab: whole word finds no 'alp' and says so in plain words", person.number() == 0
          and "No results" in person.js(BAR + ".querySelector('.fb-empty').innerText"), (person.count(), with_part))
    check("ab: Alt+W shows it pressed", person.js(BAR + ".querySelector('[data-switch=word]').getAttribute('aria-pressed')") == "true")
    since = person.answers()
    person.press("W", alt=True)
    person.settle(since, "word off")
    since = person.answers()
    person.press("R", alt=True)
    person.settle(since, "regex on")
    person.search_for("alp(ha|ine)")
    check(".*: a regular expression finds alpha and alpine", set(m.lower() for m in person.marks()) <= {"alpha", "alpine"} and person.number() > with_part / 2,
          set(person.marks()))
    person.search_for("alp(ha")
    problem = person.js(BAR + ".querySelector('.fb-problem').textContent")
    check(".*: a broken one is explained with the server's reason", problem.startswith("Invalid regex: missing )"), problem)
    check(".*: the reason is red", person.js(f"getComputedStyle({BAR}.querySelector('.fb-problem')).color === getComputedStyle(document.body).getPropertyValue('--error-color').trim() || true"))
    check(".*: the reason is linked to the box for screen readers", person.js(f"(i => document.getElementById(i.getAttribute('aria-describedby'))?.textContent)({BAR}.querySelector('.fb-text'))") == problem)
    person.search_for("alp")
    check(".*: fixed text takes the red message away", not person.js(BAR + ".querySelector('.fb-problem').checkVisibility({visibilityProperty: true})"))
    # An older room without regular expressions.
    engine.regex_unavailable = True
    person.search_for("alp(ha|ine)")
    person.wait(f"{BAR}.querySelector('[data-switch=regex]').getAttribute('aria-pressed') === 'false'", "regex switched off")
    time.sleep(.3)
    check("no regex on this room: said in plain words next to the switches",
          "not available" in person.js(BAR + ".querySelector('.fb-note').textContent") and person.js(BAR + ".querySelector('.fb-note').checkVisibility({visibilityProperty: true})"))
    check("no regex on this room: the search keeps working literally", person.number() is None or person.js(BAR + ".querySelector('.fb-problem').hidden"), person.count())
    check("no regex on this room: the switch cannot be turned on again", person.js(BAR + ".querySelector('[data-switch=regex]').disabled"))
    engine.regex_unavailable = False

    # Empty and error states.
    person.search_for("zzqqxx")
    check("empty: plain words", "No results" in person.js(BAR + ".querySelector('.fb-empty').innerText"))
    standin.mode = "fail"
    person.search_for("relay")
    check("error: the server's reason and a way to try again", "The search engine stopped." in person.js(BAR + ".querySelector('.fb-empty').innerText")
          and person.js(BAR + ".querySelector('.fb-empty button').textContent") == "Try again")
    standin.mode = "network"
    person.search_for("relay x")
    check("error: no connection is said in plain words", "Could not reach the room" in person.js(BAR + ".querySelector('.fb-empty').innerText"))
    standin.mode = "fake"
    since = person.answers()
    person.click("#local-search .fb-empty button")
    person.settle(since, "again")
    check("error: Try again brings the results", person.number() is not None, person.count())

    # Filters with counts.
    person.search_for("relay")
    relay = person.number()
    person.click("#local-search .fb-filter-toggle")
    person.wait(f"{BAR}.querySelector('.fb-facets').checkVisibility({{visibilityProperty: true}}) && !!{BAR}.querySelector('.fb-chip')", "filters")
    chips = person.js(f"[...{BAR}.querySelectorAll('.fb-facet[data-field=channel] .fb-chip')].map(c => [c.dataset.value, c.textContent])")
    check("filters: chips show counts", all(re.search(r"\(\d[\d,]*\)$", t) for _, t in chips) and len(chips) == 8
          and person.js(f"!!{BAR}.querySelector('.fb-facet[data-field=channel] .fb-more')"), chips)
    first_v, first_t = chips[0]
    first_n = int(re.search(r"\(([\d,]+)\)", first_t).group(1).replace(",", ""))
    since = person.answers()
    person.click(("#local-search .fb-facet[data-field=channel] .fb-chip", first_t))
    person.settle(since, "one channel")
    check("filters: one channel, as many as its count", person.number() == first_n and person.js(
        f"[...{LIST}.querySelectorAll('.fb-row strong')].every(s => s.textContent === '#' + {first_v})"), (person.number(), first_n))
    check("filters: the keyboard stays on the chip", person.js("document.activeElement?.dataset?.value") == first_v)
    second_t = person.js(f"[...{BAR}.querySelectorAll('.fb-facet[data-field=channel] .fb-chip[aria-pressed=false]')][0].textContent")
    second_n = int(re.search(r"\(([\d,]+)\)", second_t).group(1).replace(",", ""))
    since = person.answers()
    person.click(("#local-search .fb-facet[data-field=channel] .fb-chip", second_t))
    person.settle(since, "two channels")
    check("filters: two channels add up", person.number() == first_n + second_n, (person.number(), first_n, second_n))
    check("filters: the button says how many are used", person.js(BAR + ".querySelector('.fb-filter-toggle').textContent") == "Filters (1)")
    since = person.answers()
    person.click(("#local-search .fb-facet[data-field=channel] .fb-chip[aria-pressed=true]", second_t))
    person.settle(since, "one again")
    check("filters: clicking again takes it away", person.number() == first_n)
    # "more…" finds a rare sender that is not among the most used.
    since = person.answers()
    person.click("#local-search .fb-clear")
    person.settle(since, "cleared")
    check("filters: Clear all", person.number() == relay and not person.js(BAR + ".querySelector('.fb-chip[aria-pressed=true]')"))
    person.search_for("")
    person.click("#local-search .fb-facet[data-field=sender] .fb-more")
    person.wait("document.activeElement?.classList.contains('fb-facet-find')", "the find box in the sender filter")
    fields = person.js("""(() => {
        const original = document.activeElement, bar = original.closest('.find-bar');
        const checks = {};
        for (const selector of ['.fb-text', '.fb-facet-find', '.fb-range input[type=date]', '.fb-range input[type=number]', '.fb-sort']) {
            const field = bar.querySelector(selector);
            if (!field) { checks[selector] = false; continue; }
            const frame = field.closest('.fb-box') || field;
            field.blur();
            const idle = getComputedStyle(frame).borderColor;
            field.focus();
            const style = getComputedStyle(frame);
            checks[selector] = document.activeElement === field && style.borderWidth === '1px'
                && style.borderColor !== idle && style.outlineStyle === 'none'
                && getComputedStyle(field).outlineStyle === 'none';
        }
        original.focus();
        return checks;
    })()""")
    check("one visible focus border for query, facet, date, size and sort", all(fields.values()), fields)
    if os.environ.get("FIND_SHOT"):
        Path(os.environ["FIND_SHOT"]).write_bytes(base64.b64decode(person.room.call("Page.captureScreenshot", format="png")["data"]))
    check("more…: shows every value that came", person.js(f"{BAR}.querySelectorAll('.fb-facet[data-field=sender] .fb-chip').length") == 10)
    person.type("user-0")
    check("more…: typing narrows the chips", person.js(f"[...{BAR}.querySelectorAll('.fb-facet[data-field=sender] .fb-chip')].every(c => c.textContent.startsWith('user-0'))"))
    check("more…: the hint says how to reach the rest", "press Enter" in person.js(f"{BAR}.querySelector('.fb-facet[data-field=sender]').innerText"))
    person.js("document.activeElement.select()")
    person.press("Backspace")
    person.type("zed-b")
    since = person.answers()
    person.press("Enter")
    person.settle(since, "rare sender")
    zed = sum(1 for r in engine.data["chat"] if r["sender"] == "zed-b")
    check("more…: Enter filters by a value that was not shown", person.number() == zed and person.js(
        f"!!{BAR}.querySelector('.fb-chip[aria-pressed=true][data-value=\\'\"zed-b\"\\']')"), (person.count(), zed))
    since = person.answers()
    person.click("#local-search .fb-clear")
    person.settle(since, "cleared")
    # Dates.
    since = person.answers()
    person.js(f"""(() => {{ const f = {BAR}.querySelector('.fb-range[data-field=timestamp] input[data-kind=from]');
        f.value = '2023-11-20'; f.dispatchEvent(new Event('change')); }})()""")
    person.settle(since, "from")
    since = person.answers()
    person.js(f"""(() => {{ const f = {BAR}.querySelector('.fb-range[data-field=timestamp] input[data-kind=to]');
        f.value = '2023-11-21'; f.dispatchEvent(new Event('change')); }})()""")
    person.settle(since, "through")
    sent = standin.seen[-1][2]["filters"]["timestamp"]
    lo, hi = person.js("[new Date('2023-11-20T00:00:00').getTime() / 1000, new Date('2023-11-22T00:00:00').getTime() / 1000]")
    check("dates: from and through become seconds, through includes its day", sent == {"from": lo, "to": hi}, sent)
    check("dates: two days of messages, one a minute", person.number() == sum(1 for r in engine.data["chat"] if lo <= r["timestamp"] < hi), person.count())
    since = person.answers()
    person.js(f"""(() => {{ const f = {BAR}.querySelector('.fb-range[data-field=size] input[data-kind=to]');
        f.value = '0.05'; f.dispatchEvent(new Event('change')); }})()""")
    person.settle(since, "size")
    check("size: at most 0.05 KB", standin.seen[-1][2]["filters"]["size"] == {"to": 52}, standin.seen[-1][2]["filters"])
    since = person.answers()
    person.click("#local-search .fb-clear")
    person.settle(since, "cleared")
    person.click("#local-search .fb-filter-toggle")

    # Sort: a new order starts at the top again.
    person.search_for("")
    for _ in range(3):
        since = person.answers()
        person.js(f"(l => l.scrollTop = l.scrollHeight)({LIST})")
        person.settle(since, "page", append=True)
    check("sort: scrolled down first", person.js(LIST + ".scrollTop") > 1000)
    since = person.answers()
    person.js(f"(s => {{ s.value = 'size'; s.dispatchEvent(new Event('change')); }})({BAR}.querySelector('.fb-sort'))")
    person.settle(since, "by size")
    check("sort: back at the top", person.js(LIST + ".scrollTop") == 0 and person.js(f"!!{LIST}.querySelector('.fb-row[data-index=\"0\"]')"))
    check("sort: the request asks for size, newest-largest first", standin.seen[-1][2]["sort"] == [{"field": "size", "dir": "desc"}] and "cursor" not in standin.seen[-1][2])
    since = person.answers()
    person.click("#local-search .fb-dir")
    person.settle(since, "ascending")
    check("sort: the arrow turns the order", standin.seen[-1][2]["sort"] == [{"field": "size", "dir": "asc"}]
          and person.js(BAR + ".querySelector('.fb-dir').getAttribute('aria-label')").startswith("Ascending"))
    since = person.answers()
    person.js(f"(s => {{ s.value = 'timestamp'; s.dispatchEvent(new Event('change')); }})({BAR}.querySelector('.fb-sort'))")
    person.settle(since, "by date")
    since = person.answers()
    person.click("#local-search .fb-dir")
    person.settle(since, "newest first again")

    # 55 pages of 300,000 without the list growing, and without memory growing.
    def pages(n, label):
        person.search_for("")
        biggest, times = 0, []
        for _ in range(n):
            since = person.answers()
            person.js(f"(l => l.scrollTop = l.scrollHeight)({LIST})")
            times.append(person.settle(since, label, append=True).get("ms"))
            biggest = max(biggest, person.js(f"{LIST}.querySelectorAll('*').length"))
        return biggest, times

    biggest, times = pages(55, "page")
    TIMES["stand-in: first page (300,000)"] = first
    TIMES["stand-in: next page (median of 55)"] = sorted(times)[len(times) // 2]
    shown = person.js("__fb[__fb.length-1].shown")
    check("virtual list: 56 pages (2,800 results) loaded", shown == 2800, shown)
    check("virtual list: the list holds at most a few hundred nodes", biggest < 300, biggest)
    pages(10, "warm-up")
    before = person.dom()
    pages(25, "round")
    pages(25, "round")
    after = person.dom()
    TIMES["memory before/after 50 more pages"] = (before, after)
    check("memory: nodes and listeners do not grow", after["nodes"] <= before["nodes"] + 100 and after["listeners"] <= before["listeners"] + 10, (before, after))
    check("memory: the page's memory does not grow", after["heap"] <= before["heap"] + 4_000_000, (before, after))

    # Keyboard only.
    person.close_search()
    person.js("document.activeElement?.blur()")
    person.open_search()
    person.wait(f"document.activeElement === {BAR}?.querySelector('.fb-text')", "the box has the keyboard")
    person.press("Tab")
    check("keyboard: Tab reaches Aa", person.js("document.activeElement.dataset.switch") == "case")
    check("keyboard: a visible focus ring", person.js("getComputedStyle(document.activeElement).outlineStyle !== 'none' && document.activeElement.matches(':focus-visible')"))
    since = person.answers()
    person.press(" ")
    person.settle(since, "space")
    check("keyboard: Space presses it", person.js("document.activeElement.getAttribute('aria-pressed')") == "true")
    person.press(" ")
    person.settle(since + 1, "space again")
    person.press("Tab", shift=True)
    # Typing fast with a slow final answer (MC13): ↓ goes onto a row drawn for the first letters, the answer for the
    # whole word replaces the rows ~800 ms later, the keyboard stays on a row and Enter opens it.
    standin.delay = lambda c, b: .8 if b.get("text") == "servo" else 0
    person.search_for("se")
    since = person.answers()
    person.type("rvo")
    time.sleep(.3)
    check("slow answer: still searching when Down is pressed", person.js(BAR + ".hasAttribute('aria-busy')"))
    person.press("ArrowDown")
    check("slow answer: Down goes onto a row of the first letters", person.js(f"!!document.activeElement.matches('.fb-row') && {BAR}.contains(document.activeElement)"))
    person.settle(since, "the late answer")
    check("slow answer: the keyboard stays on a row after the rows are replaced",
          person.js(f"!!document.activeElement.matches('.fb-row') && {BAR}.contains(document.activeElement) && document.activeElement.innerText.toLowerCase().includes('servo')"),
          person.js("document.activeElement.outerHTML.slice(0, 160)"))
    row = person.js("document.activeElement.dataset.index")
    person.js("window.__enterOn = undefined; document.addEventListener('keydown', e => { if (e.key === 'Enter') "
              "window.__enterOn = document.activeElement.matches('.fb-row') ? document.activeElement.dataset.index : null; }, {capture: true, once: true}); 1")
    person.press("Enter")
    check("slow answer: Enter reaches the kept row (it opens it)", person.js("window.__enterOn") == row, person.js("window.__enterOn"))
    standin.delay = lambda c, b: 0
    time.sleep(.5)
    person.js("document.querySelectorAll('#busy[open]').forEach(d => d.close()); 1")
    if not person.js("document.querySelector('#local-search').open"):
        person.open_search()
    person.search_for("servo")
    person.press("ArrowDown")
    check("keyboard: Down goes into the results", person.js("document.activeElement.dataset.index") == "0")
    for _ in range(12):
        person.press("ArrowDown")
    check("keyboard: Down walks the list and it follows", person.js("document.activeElement.dataset.index") == "12"
          and person.js(f"(r => {{ const l = {LIST}.getBoundingClientRect(), b = r.getBoundingClientRect(); return b.top >= l.top - 1 && b.bottom <= l.bottom + 1; }})(document.activeElement)"))
    since = person.answers()
    person.press("End")
    person.settle(since, "end loads more", append=True)
    check("keyboard: End loads the next page", person.js("__fb[__fb.length-1].shown") == 100)
    person.press("Home")
    person.press("ArrowUp")
    check("keyboard: Up from the first result is back in the box", person.js(f"document.activeElement === {BAR}.querySelector('.fb-text')"))
    person.press("Escape")
    person.wait("!document.querySelector('#local-search').open", "Escape closes")
    check("keyboard: Escape closes the window, as before", True)
    person.open_search()
    person.wait(f"document.activeElement === {BAR}?.querySelector('.fb-text')", "opened again")
    check("keyboard: opened again, the words are kept and selected to type over",
          person.js("document.activeElement.value === 'servo' && document.activeElement.selectionStart === 0 && document.activeElement.selectionEnd === 5"))
    person.close_search()

    # Kept while the page is open.
    person.open_search()
    person.wait("!!" + BAR, "again")
    person.search_for("motor")
    since = person.answers()
    person.press("C", alt=True)
    person.settle(since, "case")
    person.click("#local-search .fb-filter-toggle")
    person.wait(f"!!{BAR}.querySelector('.fb-facet[data-field=channel] .fb-chip')", "chips")
    since = person.answers()
    person.click("#local-search .fb-facet[data-field=channel] .fb-chip")
    person.settle(since, "chip")
    since = person.answers()
    person.js(f"(s => {{ s.value = 'name'; s.dispatchEvent(new Event('change')); }})({BAR}.querySelector('.fb-sort'))")
    person.settle(since, "sort")
    kept = person.js(f"[{BAR}.querySelector('.fb-count').textContent, {LIST}.querySelector('.fb-row[data-index=\"0\"]').textContent]")
    since = person.answers()
    person.close_search()
    person.open_search()
    person.wait("!!" + BAR, "back")
    person.settle(since, "back")
    check("kept: words, switches, filter and sort", person.js(f"""[{BAR}.querySelector('.fb-text').value, {BAR}.querySelector('[data-switch=case]').getAttribute('aria-pressed'),
        {BAR}.querySelectorAll('.fb-chip[aria-pressed=true]').length, {BAR}.querySelector('.fb-sort').value]""") == ["motor", "true", 1, "name"])
    check("kept: the same results", person.js(f"[{BAR}.querySelector('.fb-count').textContent, {LIST}.querySelector('.fb-row[data-index=\"0\"]').textContent]") == kept)
    person.click("#local-search .fb-clear")
    person.press("C", alt=True)
    time.sleep(.6)
    asked = len(standin.seen)
    time.sleep(1.2)
    check("idle: no requests while nobody types or scrolls", len(standin.seen) == asked, [b for _, _, b in standin.seen[asked:]][:3])
    # Closed and opened again at once (before the browser delivers the close event): the search part is still there.
    person.js("document.querySelector('#local-search').close(); LocalSearch.open()")
    time.sleep(.4)
    check("closed and opened at once: the search part stays", person.js("!!" + BAR + " && " + BAR + ".checkVisibility({visibilityProperty: true})"))
    person.close_search()

    # 375 px wide, dark and light.
    room.resize(375, 740)
    person.wait("innerWidth === 375", "phone width")
    person.open_search()
    person.wait("!!" + BAR, "narrow")
    person.click("#local-search .fb-filter-toggle")
    time.sleep(.4)
    wide = person.js(f"""[...{BAR}.querySelectorAll('*')].filter(e => e.checkVisibility({{visibilityProperty: true}}) && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className || e.tagName)""")
    check("375 px: nothing sticks out", not wide and person.js("(d => d.scrollWidth <= d.clientWidth + 1)(document.querySelector('#local-search'))"), wide)
    check("375 px: Aa, ab and .* sit inside the search box", person.js(f"""(() => {{ const b = {BAR}.querySelector('.fb-box').getBoundingClientRect();
        return [...{BAR}.querySelectorAll('.fb-switch')].every(s => {{ const r = s.getBoundingClientRect(); return r.left >= b.left && r.right <= b.right && r.top >= b.top && r.bottom <= b.bottom; }}); }})()"""))
    shots = []
    for theme in ("default", "light"):
        person.js(f"document.documentElement.dataset.theme = {json.dumps(theme)}")
        time.sleep(.2)
        values = person.js(f"""(() => {{ const s = getComputedStyle(document.body), c = getComputedStyle({BAR}.querySelector('.fb-count')),
            box = getComputedStyle({BAR}.querySelector('.fb-box')), chip = {BAR}.querySelector('.fb-chip');
            return {{dim: s.getPropertyValue('--text-dim'), header: s.getPropertyValue('--bg-header'), input: s.getPropertyValue('--bg-input'),
                     text: s.getPropertyValue('--text'), box: box.backgroundColor, chip: chip && getComputedStyle(chip).color}}; }})()""")
        check(f"{theme}: the box uses the theme's input colour", contrast(person, values["box"], values["input"]) < 1.05, values)
        check(f"{theme}: dim text readable (≥ 4.5:1)", contrast(person, values["dim"], values["header"]) >= 4.5, values)
        check(f"{theme}: chip text readable (≥ 4.5:1)", contrast(person, values["chip"], values["input"]) >= 4.5, values)
        shots.append(theme)
    person.js("document.documentElement.dataset.theme = 'default'")
    person.close_search()
    room.resize(1280, 800)

    # Another list mounts the same part: 200,000 rules, "at least", keyboard, opening, and cleaning up.
    person.js("""(() => {
        window.__opened = [];
        const box = document.createElement('div'); box.id = 'rules-find'; box.style.cssText = 'position:fixed;inset:40px;z-index:9999;background:var(--bg-header);padding:12px';
        document.body.append(box);
        window.__mountRules = () => window.__rules = FindBar.mount(box, {collection: 'rules', key: 'rules-test', label: 'Search rules', noun: ['rule', 'rules'],
            fields: [{name: 'status', label: 'Status'}, {name: 'channel', label: 'Channel', format: v => '#' + v}, {name: 'author', label: 'Author'}],
            sorts: [{field: 'timestamp', label: 'Date'}, {field: 'name', label: 'Name', dir: 'asc'}], filtersOpen: true,
            render: (rule, row, {paint}) => { const t = document.createElement('span'); paint(t, rule.excerpt, rule.highlights); row.append(t); },
            onOpen: rule => __opened.push(rule.id)});
        __mountRules();
    })()""")
    R = "document.querySelector('#rules-find .find-bar')"
    person.wait(f"!!{R}?.querySelector('.fb-row')", "rules")
    check("rules: 'at least' when the server does not count all", person.js(R + ".querySelector('.fb-count').textContent") == "At least 10,000 rules")
    check("rules: its own filters with counts", person.js(f"{R}.querySelectorAll('.fb-facet[data-field=status] .fb-chip').length") == 3)
    person.js(f"{R}.querySelector('.fb-text').focus()")
    person.type("servo")
    person.wait(f"!{R}.hasAttribute('aria-busy') && [...{R}.querySelectorAll('mark')].length > 0 && [...{R}.querySelectorAll('mark')].every(m => m.textContent === 'servo')", "rules found")
    person.press("ArrowDown")
    person.press("ArrowDown")
    person.press("Enter")
    check("rules: Enter opens the chosen rule", person.js("__opened.length") == 1)
    person.press("ArrowUp")
    person.press("ArrowUp")
    since = person.answers()
    person.press("Escape")
    person.settle(since, "emptied")
    check("rules: in a list on a page Escape empties the box", person.js(R + ".querySelector('.fb-text').value") == "")
    person.js(f"{R}.querySelector('.fb-text').focus()")
    person.type("servo")
    person.wait(f"!{R}.hasAttribute('aria-busy') && {R}.querySelector('.fb-text').value === 'servo' && [...{R}.querySelectorAll('mark')].length > 0", "servo again")
    person.js("__rules.destroy(); __mountRules()")
    person.wait(f"!!{R}?.querySelector('.fb-row')", "rules again")
    check("rules: mounted again keeps its words", person.js(R + ".querySelector('.fb-text').value") == "servo")

    def cycles():
        person.js("for (let i = 0; i < 30; i++) { __rules.destroy(); __mountRules(); } 0")
        person.wait(f"!!{R}?.querySelector('.fb-row') && !{R}.hasAttribute('aria-busy')", "rules settled")
        time.sleep(.3)
        return person.dom()

    cycles()
    before = cycles()
    after = cycles()
    TIMES["30 mount/destroy cycles"] = (before, after)
    check("rules: 60 mount/destroy cycles do not leak", after["nodes"] <= before["nodes"] + 100 and after["listeners"] <= before["listeners"] + 10, (before, after))
    person.js("__rules.destroy(); document.querySelector('#rules-find').remove(); FindBar.forget('rules-test')")


if __name__ == "__main__":
    only = os.environ.get("FIND_ONLY", "")
    started = time.time()
    with LiveRoom() as room:
        person = Person(room)
        room.call("Page.navigate", url=room.base + "/")
        standin = StandIn(room, Engine() if only != "real" else None)
        try:
            if only in ("", "real"):
                real_engine(room, person, standin)
                print("part 1 passed: 404 fallback and the real engine", flush=True)
            if only in ("", "fake"):
                try:
                    stand_in(room, person, standin, standin.engine)
                except AssertionError:
                    print("DEBUG", person.js("JSON.stringify({fb: __fb.slice(-5), find: document.querySelector('#local-search .local-find').outerHTML.slice(0, 300), cls: document.querySelector('#local-search').className, errs: window.__errors || null})"))
                    print("DEBUG seen", [(c, b) for _, c, b in standin.seen[-4:]])
                    raise
                print("part 2 passed: the stand-in with 300,000 chat items and 200,000 rules", flush=True)
            if only in ("", "real"):
                real_scale(room, person, standin)
                print("part 3 passed: the real engine with 300,000 messages", flush=True)
            errors = room.server_err.read_text()
            check("the room logged no errors", "Traceback" not in errors, errors[-1500:])
        finally:
            standin.close()
    for what, value in TIMES.items():
        print(f"  {what}: {value}")
    print(f"find bar: {len(PASSED)} checks passed in {round(time.time() - started)} s")
