"""Texts that are hard to read as Markdown never hold the page or the server, in a message and in a file preview.

A long word before an "@", an address before thousands of "<", thousands of "*" or quote marks: each made the page of everybody in the channel stand still for
seconds, or the server for every open page. Looked at is how the time grows: twice the text may take about twice the time,
never four times. Below 60 ms a time says nothing. Usual texts give exactly the HTML marked alone gives.
Run: ../../.tools/desktop-qt/bin/python long_texts.py
"""
import json
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from live_harness import ROOT, LiveRoom
from page_tools import check, finish, ready, soon

FULL = 65536
# Every sign and word that means something, thousands of times, and one of the others in front, behind or in the middle.
MANY = ["x", "a.", "a ", "a-", "*", "*a ", "*a*", "**a", "_", "_a ", "a_", "**_a ", "~a ", "`", "`a", "``", "```\n", "[", "[a](", "[a]", "](", ")", "'", '"', "<",
        "<a ", "&", "\\", "@", "@a ", "a@b.", "#a ", "==a", "> ", "> a\n", "- ", "- a\n", "1. a\n", "a\n", "  a\n", "| a | b |\n|---|---|\n", "|a", "https://a.b/",
        "https://", "www.a.", "/a", "C:\\a ", "!", "é", " ", "\n", ":"]
ONE = ["", "@all", "@", "x" * 300, "https://a.b/c?d=", "- ", "> - ", "[", ")", "`", "*", "_", "<", '"', "#a", "==", "\n"]
PAGE = """window.times = (() => {
  // The whole way of a message: read, cleaned, its names and links made, its row put into the list and laid out.
  let id = 9e6;
  const message = text => { appendMessage({id: ++id, sender: 'claude', text, type: 'chat', channel: activeChannel, time: '10:00:00', timestamp: Date.now() / 1000, attachments: []}, {});
    const row = document.querySelector(`#messages [data-id="${id}"]`); row.offsetHeight; return () => handleDeleteBroadcast([id]); };
  const box = document.createElement('div'); document.body.append(box);
  const preview = text => { MarkdownPreview.show(box, text, {path: 'a.md', open() {}}); box.offsetHeight; return () => box.replaceChildren(); };
  const one = (f, text) => { let least = 1e9; for (let i = 0; i < 3 && least > 60; i++) { const t = performance.now(), away = f(text); least = Math.min(least, performance.now() - t); away(); if (least > 1500) break; } return least; };
  const ways = {front: (o, m, n) => o + m.repeat(n / m.length), after: (o, m, n) => o + ' ' + m.repeat(n / m.length), behind: (o, m, n) => m.repeat(n / m.length) + o,
    apart: (o, m, n) => m.repeat(n / m.length) + ' ' + o, middle: (o, m, n) => m.repeat(n / 2 / m.length) + o + m.repeat(n / 2 / m.length),
    parts: (o, m, n) => (o + m.repeat(1000 / m.length) + '\\n\\n').repeat(n / 1000)};
  return (many, ones, full, kind, limit) => { const f = kind === 'message' ? message : preview, found = [];
    for (const o of ones) for (const w in ways) { const long = one(f, ways[w](o, many, full)); if (long > limit) found.push([many, o.slice(0, 9), w, Math.round(one(f, ways[w](o, many, full / 2))), Math.round(long)]); }
    return found; }; })(); 0"""


def latency(room, stop, seen):
    """How long anybody else waits for the smallest answer of the server."""
    while not stop.is_set():
        start = time.time()
        try:
            urlopen(room.base + "/static/style.css", timeout=60).read()
        except HTTPError:
            pass
        seen.append(time.time() - start)
        time.sleep(.02)


with LiveRoom(1280, 900) as room:
    js = room.js
    ready(room)
    js(PAGE)

    def held(measure, ones):
        try:
            return js(measure % json.dumps(ones))
        except TimeoutError:
            raise AssertionError(f"the page does not answer for 30 s: {measure[:60]!r} with {ones}") from None
        finally:
            # Removed rows of 65,536 signs are put away at once, not when the browser finds time: else it needs GB for them.
            room.call("HeapProfiler.collectGarbage")

    def nodes():
        room.call("HeapProfiler.collectGarbage")
        return next(m["value"] for m in room.call("Performance.getMetrics")["metrics"] if m["name"] == "Nodes")

    room.call("Performance.enable")
    # Every way a row leaves the page gives its memory back.
    js("""window.draw = (channel, n) => { for (let i = 0; i < n; i++) { const id = 95e5 + i; appendMessage({id, sender: 'claude', text: '@all ' + '@a '.repeat(20000), type: 'chat', channel, time: '10:00:00',
        timestamp: Date.now() / 1000, attachments: []}, {}); document.getElementById(`message-${id}`).offsetHeight; } };
        window.told = event => ws.onmessage({data: JSON.stringify(event)}); 0""")
    for way, channel, code in (("messages deleted", "general", "handleDeleteBroadcast([...Array(5).keys()].map(i => 95e5 + i))"), ("one channel cleared", "general", "told({type: 'clear', channel: 'general'})"),
                               ("everything cleared", "general", "told({type: 'clear'})"), ("a channel taken away", "away", "forgetChannel('away')")):
        before = nodes()
        js(f"draw('{channel}', 5)")
        full = nodes()
        js(code)
        after = nodes()
        check(f"{way}: the rows are gone from memory", full > before + 100000 and after < before + 5000, f"{before} nodes before, {full} with them, {after} after")
    held(f"times('a ', %s, {FULL}, 'message', 60)", [""])
    at_first = nodes()

    for kind in ("message", "preview"):
        slow, longest = [], [["", "", "", 0, 0]]
        for many in MANY:
            measure = f"times({json.dumps(many)}, %s, {FULL}, '{kind}', 60)"
            some = ONE if kind == "message" else ONE[::3]
            rows = [r for one in some for r in held(measure, [one])]
            longest += rows
            # A busy computer can disturb one measurement, but not three in a row.
            for _ in range(2):
                rows = [r for r in rows if r[4] > 2.5 * max(r[3], 20)]
                if rows:
                    rows = [r for one in ONE if one[:9] in {r[1] for r in rows} for r in held(measure, [one])]
            slow += [r for r in rows if r[4] > 2.5 * max(r[3], 20)]
        print(f"{kind}: the longest of {len(MANY) * len(some) * 6} texts:", sorted(longest, key=lambda r: -r[4])[:6])
        check(f"{kind}: twice the text takes about twice the time", not slow, slow[:8])
    left = nodes()
    check("nothing of the removed texts stays in memory", left < at_first + 5000, f"{at_first} nodes at first, {left} at the end")

    # Nothing is lost: what is too dear is there as plain text, with its line breaks, and nothing in it becomes an element.
    hard = "*a " * 9000 + "\n<img src=x onerror=alert(1)> & <b>end</b>"
    shown = js(f"(() => {{ const d = document.createElement('div'); d.innerHTML = renderMarkdown({json.dumps(hard)}); return {{text: d.innerText ?? d.textContent, all: d.textContent, tags: [...new Set([...d.querySelectorAll('*')].map(e => e.tagName))]}}; }})()")
    check("the whole text is there", shown["all"].replace("\n", "") == hard.replace("\n", ""), (len(shown["all"]), len(hard)))
    check("as text, not as elements", set(shown["tags"]) <= {"BR", "P"}, shown["tags"])
    mixed = "# Title\n\n**bold** and `code`\n\n" + "*a " * 9000 + "\n\n- one\n- two\n\n```\nx = 1\n```"
    parts = js(f"(() => {{ const d = document.createElement('div'); d.innerHTML = renderMarkdown({json.dumps(mixed)}); return ['h1', 'strong', 'p > code', 'li', 'pre'].map(s => d.querySelectorAll(s).length); }})()")
    check("only that paragraph is plain, the others keep their form", parts == [1, 1, 1, 2, 1], parts)

    # Usual texts: the same HTML as marked alone, loaded a second time without the limit.
    js("""(async () => { const f = document.createElement('iframe'); f.id = 'alone'; f.hidden = true; document.body.append(f);
        const s = f.contentDocument.createElement('script'); s.src = '/static/vendor/marked.min.js?v=14.0.0'; await new Promise(r => { s.onload = r; f.contentDocument.head.append(s); }); })()""")
    usual = {p.name: p.read_text() for p in sorted([*Path(ROOT).glob("*.md"), *Path(ROOT).glob("docs/**/*.md")])}
    usual["a long message"] = ("Done: **two** faults in `chat.js`, see [the list](https://example.com/a_b_c).\n\n1. `first_name` *and* `last_name`\n   - nested @claude\n2. ~~old~~ new\n\n"
                               "> quoted *words*\n\n| a | b |\n|---|---|\n| `x` | **y** |\n\n```py\nprint('*' * 3)\n```\n\n") * 60
    different = [name for name, text in usual.items() if not js(f"(() => {{ const t = {json.dumps(text)}; return [true, false].every(breaks => marked.parse(t, {{breaks, gfm: true}}) === alone.contentWindow.marked.parse(t, {{breaks, gfm: true}})); }})()")]
    check(f"{len(usual)} usual texts look as before", len(usual) > 1 and not different, different)

    # The server: while it reads such a message, everybody else is still answered.
    name, token = room.register("claude")
    for label, text in {"quotes": "@claude " + "\u201c" * (FULL - 9), "times": "@claude " + "in 1 hour " * (FULL // 10 - 1) + "x", "word": "x" * (FULL - 4) + "@all", "stars": "*a " * (FULL // 3)}.items():
        stop, seen = threading.Event(), []
        other = threading.Thread(target=latency, args=(room, stop, seen))
        other.start()
        before = js("document.querySelectorAll('#messages .message').length")
        js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: 'maya', channel: 'general', attachments: []}}))")
        soon(room, f"document.querySelectorAll('#messages .message').length > {before}", f"server, {label}: the message is there", 60)
        time.sleep(.5)
        stop.set()
        other.join()
        check(f"server, {label}: nobody else waits", max(seen) < 1, f"{max(seen):.1f} s")

    # A channel full of them.
    texts = ["*a " * (FULL // 3), "x" * (FULL - 4) + "@all", "_a " * (FULL // 3), "- a\n" * (FULL // 4)]
    for i in range(80):
        room.post("/api/send", {"sender": name, "text": texts[i % 4] if i % 4 < 3 else "- a\n" * 2000, "channel": "general"}, token)
    js("sessionStorage.long = '1'")
    room.call("Page.addScriptToEvaluateOnNewDocument", source="window.held = []; new PerformanceObserver(l => l.getEntries().forEach(e => held.push(Math.round(e.duration)))).observe({type: 'longtask', buffered: true})")
    start = time.time()
    room.reload()
    held = js("held")
    check("they are really shown", js("[...document.querySelectorAll('#messages .message')].filter(m => m.textContent.length > 4000).length") >= 20,
          js("document.querySelectorAll('#messages .message').length"))
    print(f"80 long messages: open after {time.time() - start:.1f} s, longest task {max(held, default=0)} ms, together {sum(held)} ms")
    check("a channel with 80 of them opens without standing still", max(held, default=0) < 1000, held)
finish("long_texts")
