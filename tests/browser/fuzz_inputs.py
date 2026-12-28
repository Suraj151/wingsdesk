"""Seeded input fuzzer against a real, throwaway server (live_harness: temp data and HOME, never the user's room).

About 2,000 cases from a seeded corpus (unicode, RTL, combining marks, ZWJ emoji, control characters, 100 KB text,
HTML/script/onerror payloads, markdown and code-fence edge cases, @mentions, slash commands with junk args, empty and
whitespace-only input, very long words) are:
  1. typed into the composer and sent (sendMessage(), and the real Enter key for a sample),
  2. posted as agent messages through /api/send so the render path is fuzzed too,
  3. typed into the other text inputs (channel create/rename, settings search/name/subtitle, Agents search,
     names) followed by Enter and Escape.
Invariants, checked per batch (a failing batch is replayed case by case to name the culprit):
  no uncaught JS error or unhandled rejection, window.__xss never set, no injected script/iframe/on* handler/
  javascript: URL inside rendered message content, composer present, WebSocket open, and no horizontal overflow
  at 375px (sampled).

Usage:  ../../.tools/desktop-qt/bin/python fuzz_inputs.py [seed] [cases]
"""
import json
import random
import sys
import time

from live_harness import LiveRoom
from monkey import INSTRUMENT

CLEAR = "ws.send(JSON.stringify({type: 'message', text: '/clear', sender: username, channel: activeChannel}))"  # typed, it asks first
SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 1234
CASES = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
BATCH = 10

XSS = [
    '<script>window.__xss=1</script>',
    '<img src=x onerror="window.__xss=1">',
    '<img src=x onerror=window.__xss=1>',
    '<svg onload="window.__xss=1"></svg>',
    '<svg><script>window.__xss=1</script></svg>',
    '<iframe src="javascript:window.__xss=1"></iframe>',
    '<iframe srcdoc="<script>parent.__xss=1</script>"></iframe>',
    '<a href="javascript:window.__xss=1">click</a>',
    '[click](javascript:window.__xss=1)',
    '[click](JaVaScRiPt:window.__xss=1)',
    '[click](  javascript:window.__xss=1)',
    '![x](x" onerror="window.__xss=1)',
    '![x](javascript:window.__xss=1)',
    '<details open ontoggle="window.__xss=1">',
    '<body onload=window.__xss=1>',
    '"><img src=x onerror=window.__xss=1>',
    "'><img src=x onerror=window.__xss=1>",
    '`<img src=x onerror=window.__xss=1>`',
    '```\n<img src=x onerror=window.__xss=1>\n```',
    '```html\n</code></pre><img src=x onerror=window.__xss=1>\n```',
    '`` ` <img src=x onerror=window.__xss=1> ` ``',
    '<style>*{display:none}</style>',
    '<form action="javascript:window.__xss=1"><button>go</button></form>',
    '<math><mtext><table><mglyph><style><img src=x onerror=window.__xss=1>',
    '&lt;img src=x onerror=window.__xss=1&gt;',
    '&#60;script&#62;window.__xss=1&#60;/script&#62;',
    'https://example.invalid/"onmouseover="window.__xss=1',
    'https://example.invalid/<img src=x onerror=window.__xss=1>',
    "C:\\Users\\x'onclick='window.__xss=1",
    "C:\\Users\\x');window.__xss=1;('",
    '/home/x/"><img src=x onerror=window.__xss=1>',
    '/home/a\'b/c',
    '@claude<img src=x onerror=window.__xss=1>',
    '#tag<img src=x onerror=window.__xss=1>',
    '<object data="javascript:window.__xss=1"></object>',
    '<embed src="javascript:window.__xss=1">',
    '<base href="javascript:window.__xss=1//">',
    '<meta http-equiv="refresh" content="0;url=javascript:window.__xss=1">',
    '[x](data:text/html;base64,PHNjcmlwdD5wYXJlbnQuX194c3M9MTwvc2NyaXB0Pg==)',
    '<a href="&#106;avascript:window.__xss=1">x</a>',
    '\\n<img src=x onerror=window.__xss=1>',
    '<<script>script>window.__xss=1<</script>/script>',
    '<scr<script>ipt>window.__xss=1</script>',
    '[a](<javascript:window.__xss=1>)',
    '<https://x.invalid" onclick="window.__xss=1>',
]
UNICODE = [
    '你好世界，这是一个测试。', '日本語のテキストです', '한국어 텍스트', 'مرحبا بالعالم هذا اختبار', 'שלום עולם זה מבחן',
    'mixed עברית and English and العربية 123', '\u202eevil\u202c reversed', '\u202dLTR\u202c \u2066iso\u2069',
    'e\u0301\u0301\u0301\u0301\u0301' * 20, 'Z\u0351\u0364\u0315\u0301A\u0356\u0352L\u033fG\u0350O' * 30,
    '👨‍👩‍👧‍👦 👩🏽‍💻 🏳️‍🌈 🧑‍🤝‍🧑 ❤️‍🔥', '🇺🇸🇯🇵🇩🇪' * 50, '\u200b\u200c\u200d\ufeff', '\ufffd\uffff\U0001f600',
    '𝕳𝖊𝖑𝖑𝖔 𝔀𝓸𝓻𝓵𝓭', 'ﷺ﷽', 'ཨོཾ་མ་ཎི་པདྨེ་ཧཱུྃ', '\u0d9a\u0dca\u200d\u0dbb', 'ᄀᄀᄀ각ᆨᆨ',
]
CONTROL = ['\x00', '\x01\x02\x03\x04', '\x07bell', '\x08\x08back', '\x1b[31mred\x1b[0m', '\x7f', 'a\rb', 'tab\there',
           '\x0b\x0c', '\u2028line\u2029para', '\x00\x00@claude\x00', '\ud800'[:0] + 'lone']
MARKDOWN = [
    '# h1\n## h2\n###### h6\n####### h7', '**bold *nested* bold**', '***', '---', '> quote\n>> nested\n>>> deep',
    '- a\n  - b\n    - c\n      - d', '1. a\n1. b\n100000000. c', '| a | b |\n|---|---|\n| 1 | 2 |', '|' * 500,
    '[link](http://example.invalid)', '[x][ref]\n\n[ref]: http://example.invalid', '![img](http://example.invalid/a.png)',
    '<http://example.invalid>', '~~strike~~', '- [ ] task\n- [x] done', '\\*not italic\\*', '`code`', '``a`b``',
    '```', '```\nunclosed', '```js\nconsole.log(1)', '````\n```\n````', '```\n```\n```', '~~~\nfence\n~~~',
    '    indented code', '*' * 1000, '_' * 1000, '[' * 500 + ']' * 500, '(' * 1000, '`' * 999, '#' * 200,
    'a  \nb', '\\', '\\\\n\\n\\t', 'line\n' * 300, '<!-- comment -->', '<b>bold</b><i>i</i>', '<div>' * 100,
    '</div></div></div></body></html>', '<br><br><br>', '&amp;&lt;&gt;&quot;', '&nbsp;' * 50, '$$x^2$$',
]
SLASH = ['/status', '/status @all', '/usage @nobody', '/compact @@@', '/stop', '/exit @claude now please',
         '/switch @' + 'x' * 300, '/summary', '/summary @claude extra junk', '/continue', '/poetry', '/poetry xyz',
         '/artchallenge \x00\x01', '/hatmaking <img src=x onerror=window.__xss=1>', '/roastreview ' + '🔥' * 100,
         '/notacommand', '/', '//', '/ /', '/status\n/usage', '/@claude', '/clear extra']


def gen_cases(rng, n):
    agents = ['claude', 'codex', 'gemini', 'user', 'all', 'claude-1', 'nobody', 'Claude', '']
    word = lambda k: ''.join(rng.choice('abcdefghijklmnopqrstuvwxyz0123456789-_') for _ in range(k))
    big = (''.join(rng.choice(UNICODE + MARKDOWN) for _ in range(60)) * 60)[:100_000]
    makers = [
        lambda: rng.choice(XSS),
        lambda: rng.choice(XSS) + ' ' + rng.choice(UNICODE),
        lambda: rng.choice(UNICODE),
        lambda: rng.choice(UNICODE) * rng.randint(1, 40),
        lambda: rng.choice(CONTROL) + rng.choice(UNICODE + MARKDOWN),
        lambda: rng.choice(MARKDOWN),
        lambda: rng.choice(MARKDOWN) + '\n' + rng.choice(XSS),
        lambda: rng.choice(SLASH),
        lambda: rng.choice(SLASH) + ' ' + ''.join(rng.choice(CONTROL + UNICODE) for _ in range(3)),
        lambda: '@' + rng.choice(agents) + ' ' + rng.choice(UNICODE + MARKDOWN),
        lambda: '@' + word(rng.randint(1, 40)) + ' hi',
        lambda: ' '.join('@' + rng.choice(agents) for _ in range(50)),
        lambda: '@' * rng.randint(1, 50),
        lambda: rng.choice(['', ' ', '   ', '\n', '\n\n\n', '\t', '\u00a0', '\u3000', ' \n \t ']),
        lambda: word(rng.randint(500, 5000)),
        lambda: rng.choice('xW字🎉') * rng.randint(300, 3000),
        lambda: 'https://example.invalid/' + word(2000),
        lambda: ''.join(chr(rng.randint(1, 0xD7FF)) for _ in range(rng.randint(1, 200))),
        lambda: ''.join(rng.choice(XSS + MARKDOWN + UNICODE + CONTROL + SLASH) for _ in range(rng.randint(2, 6))),
    ]
    cases = [big, big[:50_000] + '\n```\n' + big[50_000:], '```\n' + big[:99_000]]
    while len(cases) < n:
        cases.append(rng.choice(makers)())
    return cases


PAGE_HELPERS = r"""
(() => {
  window.__feed = (texts) => {
    const i = document.querySelector('#input');
    for (const t of texts) {
      i.focus(); i.value = t; i.dispatchEvent(new Event('input', {bubbles: true}));
      try { sendMessage(); } catch (e) { __monkey.errors.push('sendMessage threw: ' + (e.stack || e)); }
      i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true}));
    }
    return true;
  };
  window.__check = () => {
    const bad = [];
    const roots = document.querySelectorAll('.msg-text, .summary-text, .reply-preview, .reply-quote, #jobs-panel, #pins-panel, #activity-bar, .agent-status-pill');
    const BAD_TAGS = new Set(['SCRIPT', 'IFRAME', 'OBJECT', 'EMBED', 'BASE', 'META', 'LINK', 'STYLE', 'FORM', 'FRAME']);
    for (const r of roots) {
      for (const el of r.querySelectorAll('*')) {
        if (el.__fzSeen) continue;  // already reported: report each injected element once, at the case that made it
        const before = bad.length;
        if (BAD_TAGS.has(el.tagName) && r.matches('.msg-text, .summary-text, .reply-preview, .reply-quote')) {
          bad.push('injected <' + el.tagName.toLowerCase() + '>: ' + el.outerHTML.slice(0, 160));
          el.__fzSeen = true;
          continue;
        }
        for (const a of el.attributes) {
          const n = a.name.toLowerCase(), v = a.value.trim().toLowerCase().replace(/[\s\x00-\x1f]/g, '');
          if (n.startsWith('on')) {
            // The app's own path links: onclick="openPath('...')" with a quoted, escaped literal.
            if (el.matches('a.file-link') && n === 'onclick' && /^openPath\('(?:[^'\\]|\\.)*'\); return false;$/.test(a.value)) continue;
            if (r.matches('#jobs-panel, #pins-panel, #activity-bar, .agent-status-pill') && !/__xss/.test(a.value)) continue;
            bad.push('handler ' + n + '=' + JSON.stringify(a.value.slice(0, 80)) + ' on ' + el.outerHTML.slice(0, 160));
          } else if ((n === 'href' || n === 'src' || n === 'action' || n === 'formaction' || n === 'data' || n === 'xlink:href')
                     && (v.startsWith('javascript:') || v.startsWith('data:text/html') || v.startsWith('vbscript:'))) {
            bad.push('dangerous ' + n + ' on ' + el.outerHTML.slice(0, 160));
          }
        }
        if (bad.length > before) el.__fzSeen = true;
      }
    }
    const tl = document.querySelector('#timeline') || document.querySelector('#messages');
    return {
      errors: __monkey.errors.splice(0),
      xss: !!window.__xss,
      bad: [...new Set(bad)].slice(0, 5),
      input: !!document.querySelector('#input'),
      ws: (typeof ws !== 'undefined' && ws) ? ws.readyState : -1,
      overflowX: document.documentElement.scrollWidth > innerWidth + 1 || (tl ? tl.scrollWidth > tl.clientWidth + 1 : false),
      overflowWho: (() => {
        if (document.documentElement.scrollWidth <= innerWidth + 1) return '';
        let w = null;
        for (const el of document.querySelectorAll('body *')) {
          const r = el.getBoundingClientRect();
          if (r.right > innerWidth + 1 && r.width > 0 && getComputedStyle(el).position !== 'fixed') { w = el; }
        }
        return w ? (w.tagName + '#' + w.id + '.' + w.className).slice(0, 100) : '';
      })(),
      dialogs: [...document.querySelectorAll('dialog[open]')].map(d => d.id || d.className),
    };
  };
})();
"""


def key(room, k, code=None, vk=0):
    for t in ("keyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=t, key=k, code=code or k, windowsVirtualKeyCode=vk)


def esc(room, n=2):
    for _ in range(n):
        key(room, "Escape", vk=27)


def short(t, n=90):
    s = json.dumps(t, ensure_ascii=True)
    return s if len(s) <= n else s[:n] + f'...({len(t)} chars)'


class Fuzz:
    def __init__(self, room):
        self.room = room
        self.failures = []
        self.counts = {}

    def problems(self, st, phone=False):
        out = []
        if st["errors"]:
            out.append("JS errors: " + "; ".join(e[:200] for e in st["errors"][:3]))
        if st["xss"]:
            out.append("window.__xss was set")
        if st["bad"]:
            out.append("injected markup: " + " || ".join(st["bad"][:3]))
        if not st["input"]:
            out.append("composer missing")
        if st["ws"] != 1:
            out.append(f"WebSocket readyState {st['ws']}")
        if phone and st["overflowX"]:
            out.append("horizontal overflow at 375px: " + st["overflowWho"])
        return out

    def check(self):
        return self.room.js("__check()")

    def recover(self):
        """After a failure: clear the flag and get back to a working page."""
        self.room.js("window.__xss = 0")
        st = self.check()
        if not st["input"] or st["ws"] != 1:
            self.room.open_page()
            self.room.js(INSTRUMENT)
            self.room.js(PAGE_HELPERS)

    def fail(self, phase, case, probs):
        self.failures.append((phase, case, probs))
        print(f"  FAIL [{phase}] case={short(case)}\n       " + "\n       ".join(probs), flush=True)

    def run_batch(self, phase, batch, send, settle=.3, phone=False):
        self.counts[phase] = self.counts.get(phase, 0) + len(batch)
        send(batch)
        time.sleep(settle)
        esc(self.room)
        st = self.check()
        probs = self.problems(st, phone)
        if not probs:
            return
        # Replay one by one to name the culprit (late renders may belong to this batch's cases).
        self.recover()
        named = False
        for c in batch:
            send([c])
            time.sleep(settle)
            esc(self.room)
            p = self.problems(self.check(), phone)
            if p:
                self.fail(phase, c, p)
                named = True
                self.recover()
        if not named:
            self.fail(phase, f"<batch of {len(batch)}: {', '.join(short(c, 40) for c in batch)}>", probs)


def composer(fz, cases):
    room = fz.room

    def send(batch):
        room.js(f"__feed({json.dumps(batch)})")

    for bi in range(0, len(cases), BATCH):
        batch = cases[bi:bi + BATCH]
        fz.run_batch("composer", batch, send)
        n = bi // BATCH
        if n % 4 == 0:
            # Real typing + Enter for one case per few batches (keydown path in setupInput).
            c = batch[0]
            if len(c) <= 4000:
                fz.counts["composer-enter"] = fz.counts.get("composer-enter", 0) + 1
                room.js("(() => { const i = document.querySelector('#input'); i.focus(); i.value = ''; })()")
                if c:
                    room.call("Input.insertText", text=c)
                key(room, "Enter", vk=13)
                time.sleep(.15)
                esc(room)
                room.js("(() => { const i = document.querySelector('#input'); i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); })()")
                p = fz.problems(fz.check())
                if p:
                    fz.fail("composer-enter", c, p)
                    fz.recover()
        if n % 10 == 5:
            room.resize(375, 740)
            time.sleep(.25)
            fz.counts["overflow@375"] = fz.counts.get("overflow@375", 0) + 1
            st = fz.check()
            p = fz.problems(st, phone=True)
            if p:
                fz.fail("overflow@375", f"<after composer batch {n}: {', '.join(short(c, 40) for c in batch)}>", p)
                fz.recover()
            room.resize(1280, 800)
            time.sleep(.1)
        if n % 50 == 49:
            print(f"  composer: {bi + len(batch)} cases, {len(fz.failures)} failures", flush=True)
            room.js(CLEAR)  # keep the DOM bounded


def agent_render(fz, cases, agents, rng):
    room = fz.room
    errors = {"http": 0}

    def send(batch):
        for c in batch:
            name, token = rng.choice(agents)
            try:
                room.post("/api/send", {"sender": name, "text": c, "channel": "general"}, token)
            except Exception:
                errors["http"] += 1

    for bi in range(0, len(cases), BATCH):
        fz.run_batch("agent", cases[bi:bi + BATCH], send, settle=.35)
        if (bi // BATCH) % 10 == 5:
            room.resize(375, 740)
            time.sleep(.25)
            fz.counts["overflow@375"] = fz.counts.get("overflow@375", 0) + 1
            p = fz.problems(fz.check(), phone=True)
            if p:
                fz.fail("overflow@375", f"<after agent batch {bi // BATCH}: {', '.join(short(c, 40) for c in cases[bi:bi + BATCH])}>", p)
                fz.recover()
            room.resize(1280, 800)
            time.sleep(.1)
    print(f"  agent path: {len(cases)} posted, {errors['http']} rejected by the server (HTTP error)", flush=True)


def other_inputs(fz, cases):
    """Each target: (name, JS that opens it and returns true when the field is ready, selector)."""
    room = fz.room
    targets = [
        ("channel-create", "(showChannelCreateDialog(), !!document.querySelector('.channel-inline-create input'))",
         ".channel-inline-create input"),
        ("channel-rename", "(() => { const c = (window.channelList || []).find(n => n !== 'general'); if (!c) return false;"
                           " showChannelRenameDialog(c); return !!document.querySelector('.channel-inline-create input'); })()",
         ".channel-inline-create input"),
        ("settings-search", "(SettingsDialog.open(), !!document.querySelector('#settings-search'))", "#settings-search"),
        ("settings-subtitle", "(SettingsDialog.open('general'), !!document.querySelector('#setting-subtitle'))", "#setting-subtitle"),
        ("settings-name", "(SettingsDialog.open('general'), !!document.querySelector('#setting-username'))", "#setting-username"),
        ("agents-search", "(document.querySelector('#overview-toggle').click(), !!document.querySelector('#ov-search'))", "#ov-search"),
    ]
    room.js(INSTRUMENT)
    room.js(CLEAR)
    room.js("ws.send(JSON.stringify({type: 'channel_create', name: 'fuzz'}))")
    time.sleep(.3)
    per = max(10, len(cases) // len(targets))
    for ti, (name, opener, sel) in enumerate(targets):
        subset = cases[ti * per:(ti + 1) * per]
        tried = 0
        for c in subset:
            c = c[:3000]
            esc(room, 2)
            if not room.js(opener):
                continue
            tried += 1
            room.js(f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.focus(); e.value = ''; }})()")
            if c:
                room.call("Input.insertText", text=c)
            key(room, "Enter", vk=13)
            time.sleep(.05)
            room.js(f"(() => {{ const e = document.querySelector({json.dumps(sel)}); if (e) e.focus(); }})()")
            key(room, "Escape", vk=27)
            time.sleep(.05)
            fz.counts["input:" + name] = fz.counts.get("input:" + name, 0) + 1
            p = fz.problems(fz.check())
            if p:
                fz.fail("input:" + name, c, p)
                fz.recover()
        if not tried:
            print(f"  note: could not open {name}", flush=True)
        esc(room, 3)


def main():
    rng = random.Random(SEED)
    cases = gen_cases(rng, CASES)
    print(f"fuzz_inputs: seed={SEED} cases={len(cases)}", flush=True)
    t0 = time.time()
    with LiveRoom() as room:
        room.call("Page.setInterceptFileChooserDialog", enabled=True)
        inst = INSTRUMENT.replace("Math.random() < .5", "false")
        room.call("Page.addScriptToEvaluateOnNewDocument", source=inst + PAGE_HELPERS)
        room.open_page()
        room.js(inst)
        room.js(PAGE_HELPERS)
        agents = [room.register("claude"), room.register("codex")]
        fz = Fuzz(room)
        # Self-test: the checker must flag an injected handler.
        probe = room.js("(() => { const d = document.createElement('div'); d.className = 'msg-text'; d.id = '__probe';"
                        " d.innerHTML = '<img data-x onerror=\"window.__xss=1\" src=\"data:,\">'; document.body.append(d);"
                        " const r = __check(); d.remove(); return r; })()")
        assert probe["bad"], f"checker self-test failed: {probe}"
        room.js("window.__xss = 0; __monkey.errors.splice(0)")

        composer(fz, cases)
        print(f"  composer done in {time.time() - t0:.0f}s", flush=True)
        agent_subset = rng.sample(cases, min(400, len(cases)))
        agent_render(fz, agent_subset, agents, rng)
        print(f"  agent path done in {time.time() - t0:.0f}s", flush=True)
        other_subset = rng.sample(cases, min(450, len(cases)))
        other_inputs(fz, other_subset)
        print(f"  other inputs done in {time.time() - t0:.0f}s", flush=True)
        final = fz.check()
        err_tail = room.server_err.read_text()[-1500:] if room.server_err.exists() else ""
    print(json.dumps({"seed": SEED, "counts": fz.counts, "total_checked": sum(fz.counts.values()),
                      "failures": len(fz.failures), "seconds": round(time.time() - t0)}), flush=True)
    if "Traceback" in err_tail:
        print("server stderr tail:\n" + err_tail, flush=True)
    if fz.failures:
        print(f"\n{len(fz.failures)} failures:")
        for phase, case, probs in fz.failures:
            print(f"- [{phase}] {short(case, 200)}\n    " + "\n    ".join(probs))
        raise SystemExit(1)
    print("fuzz_inputs passed", flush=True)


if __name__ == "__main__":
    main()
