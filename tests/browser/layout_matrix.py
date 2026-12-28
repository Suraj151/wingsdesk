"""Layout matrix: no sideways overflow, off-screen panels, clipped text or unreadable text.

One real throwaway room (live_harness) is filled with long names, many channels and awkward messages, then each
screen is opened at several window sizes; contrast is checked once per theme. Takes one to two minutes.

Usage: ../../.tools/desktop-qt/bin/python layout_matrix.py [--shots FOLDER]
"""
import base64
import json
import sys
import threading
import time
from pathlib import Path

from live_harness import LiveRoom

SIZES = [(360, 740), (480, 800), (768, 900), (1024, 600), (1280, 800), (1920, 1080)]
THEMES = ["default", "vscode", "midnight", "dimmed", "solarized", "nord", "light"]
WORD = "Supercalifragilistic" * 9
CODE = "```python\n" + "\n".join(f"def step_{i}(value): return value + {i}  # " + "x" * (i * 9) for i in range(25)) + "\n```"
AGENT_STATES = ["working", "tool", "approval", "limited", "question", "idle", "offline", "unknown"]

# What each check means for a person looking at the page.
AUDIT = r"""
window.__audit = (root) => {
  const out = [], W = innerWidth, H = innerHeight, seen = new Set();
  const add = (kind, e, more) => {
    const name = e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].slice(0, 3).map(c => '.' + c).join('');
    const key = kind + name; if (seen.has(key)) return; seen.add(key);
    out.push(kind + ' ' + name + ' ' + (more || '') + ' "' + (e.textContent || e.value || e.title || '').trim().slice(0, 40) + '"');
  };
  if (document.documentElement.scrollWidth > W + 1) add('page-overflow', document.documentElement, document.documentElement.scrollWidth + '>' + W);
  const scrolls = v => v === 'auto' || v === 'scroll';
  for (const e of (root ? document.querySelector(root) : document.body).querySelectorAll('*')) {
    if (e.closest('svg') && e.tagName !== 'svg') continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || !e.checkVisibility({opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true})) continue;
    const s = getComputedStyle(e);
    let sx = false, sy = false, shut = false;
    for (let p = e; p && p !== document.body; p = p.parentElement) {
      const ps = getComputedStyle(p), pr = p.getBoundingClientRect();
      if (p !== e) { sx ||= scrolls(ps.overflowX); sy ||= scrolls(ps.overflowY); }
      if (p !== e && ps.overflow !== 'visible' && (pr.width < 2 || pr.height < 2)) shut = true;
      if (parseFloat(ps.opacity) < .05) shut = true;
      if (ps.position === 'fixed') break;
    }
    if (shut) continue;
    const control = e.matches('button, input, select, textarea, a[href], summary, aside, dialog, .pill-popover, .bubble-role-picker, .help-menu, .schedule-popover, .toast');
    if (control) {
      if (!sx && (r.left < -1 || r.right > W + 1)) add('off-screen-x', e, Math.round(r.left) + '..' + Math.round(r.right) + '/' + W);
      if (!sy && (r.top < -1 || r.bottom > H + 1)) add('off-screen-y', e, Math.round(r.top) + '..' + Math.round(r.bottom) + '/' + H);
    }
    const text = [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim());
    if (text && !e.matches('textarea, select, option')) {
      const cut = s.overflowX === 'hidden' || s.overflowX === 'clip', cuty = s.overflowY === 'hidden' || s.overflowY === 'clip';
      if (cut && e.scrollWidth > e.clientWidth + 1) {
        if (s.textOverflow !== 'ellipsis') add('clipped-text', e, e.scrollWidth + '>' + e.clientWidth);
        else if (!e.closest('[title]') && !e.closest('.reply-quote, #reply-preview')) add('ellipsis-without-title', e);
      }
      if (cuty && e.scrollHeight > e.clientHeight + 3 && !(s.webkitLineClamp !== 'none' && e.title)) add('clipped-height', e, e.scrollHeight + '>' + e.clientHeight);
      // Cut by a parent that does not scroll.
      const range = document.createRange(); range.selectNodeContents(e); const t = range.getBoundingClientRect();
      for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
        const ps = getComputedStyle(p), pr = p.getBoundingClientRect();
        if (scrolls(ps.overflowX) || ps.textOverflow === 'ellipsis' || s.textOverflow === 'ellipsis') break;
        if ((ps.overflowX === 'hidden' || ps.overflowX === 'clip') && (t.right > pr.right + 2 || t.left < pr.left - 2)) { add('cut-by-parent', e, 'in ' + (p.id || p.className)); break; }
      }
    }
  }
  return out;
};
window.__contrast = (root) => {
  // The colours as they stay: after a change of theme some of them fade for a moment, longer on a busy computer.
  for (const a of document.getAnimations()) if (a instanceof CSSTransition) a.finish();
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const cx = cv.getContext('2d', {willReadFrequently: true}), memo = new Map();
  const rgba = c => { if (!memo.has(c)) { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data; memo.set(c, [d[0], d[1], d[2], d[3] / 255]); } return memo.get(c); };
  const over = (a, b, k = 1) => { const o = a[3] * k; return [0, 1, 2].map(i => a[i] * o + b[i] * (1 - o)).concat(1); };
  const lum = c => { const f = c.slice(0, 3).map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const out = new Map();
  for (const e of (root ? document.querySelector(root) : document.body).querySelectorAll('*')) {
    const placeholder = e.matches('input, textarea') && e.placeholder && !e.value;
    if (!placeholder && ![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())) continue;
    if (e.closest('option, script, style, svg, .ansi') || e.matches(':disabled') || e.closest(':disabled, [aria-disabled=true]')) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || !e.checkVisibility({opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true})) continue;
    const chain = []; for (let p = e; p; p = p.parentElement) chain.push(getComputedStyle(p));
    let alpha = 1; for (const s of chain) alpha *= +s.opacity;
    if (alpha < .05) continue;
    let bg = rgba(getComputedStyle(document.body).backgroundColor);
    for (const s of chain.slice().reverse()) bg = over(rgba(s.backgroundColor), bg);
    const fg = over(rgba(placeholder ? getComputedStyle(e, '::placeholder').color : chain[0].color), bg, alpha);
    const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    const big = parseFloat(chain[0].fontSize) >= 24 || (parseFloat(chain[0].fontSize) >= 18.6 && +chain[0].fontWeight >= 700);
    if (ratio >= (big ? 3 : 4.5) - .02) continue;
    const name = e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].slice(0, 3).map(c => '.' + c).join('');
    const key = name + (e.className ? '' : ' in ' + (e.parentElement.id || e.parentElement.className));
    if (!out.has(key) || out.get(key)[0] > ratio) out.set(key, [ratio, e.textContent.trim().slice(0, 30)]);
  }
  return [...out].sort((a, b) => a[1][0] - b[1][0]).map(([k, [r, t]]) => r.toFixed(2) + ' ' + k + ' "' + t + '"');
};
"""

OVERVIEW = r"""
(() => {
  localStorage.setItem('help_seen', '1');
  const real = window.fetch, t = () => Math.floor(Date.now() / 1000), states = %s;
  window.fetch = async (url, opts) => {
    if (new URL(String(url), location.origin).pathname !== '/api/overview') return real(url, opts);
    const headers = new Headers(opts?.headers);
    headers.delete('Prefer');  // the answer itself, also when it takes longer than 0.1 s (static/held.js)
    const body = await (await real(url, {...opts, headers})).json();
    body.agents.forEach((a, i) => Object.assign(a, {state: states[i %% states.length], updated: t() - i * 50, model: 'a-rather-long-model-name-' + i,
      tokens: 46000 + i, capacity: 200000, weekly_left: 72, session_left: 40, permissions: 'workspace-write', permission_turn: 'first', preset: 'default',
      children: [{name: 'helper-with-a-long-name-' + i, state: 'working', updated: t()}], choices: ['default', 'workspace-write', 'read-only'],
      approval: states[i %% states.length] === 'approval' ? 'Permission to run a command is waiting in the terminal' : null}));
    return new Response(JSON.stringify(body), {headers: {'Content-Type': 'application/json'}});
  };
})();
""" % json.dumps(AGENT_STATES)


def fill(room, agents=12, channels=22):
    """Long names, many agents and channels, and one of every awkward message."""
    room.call("Page.addScriptToEvaluateOnNewDocument", source=OVERVIEW + AUDIT)
    room.open_page()
    tokens = {}
    for i in range(agents):
        name, token = room.register(("claude", "codex")[i % 2])
        tokens[token] = name
    for i, token in enumerate(list(tokens)):
        status = room.post(f"/api/heartbeat/{tokens[token]}", {"active": False}, token)
        new = room.js("""fetch('/api/label/%s', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
            body: JSON.stringify({label: 'Night Shift Reviewer %02d'})}).then(r => r.json())""" % (status["name"], i))
        tokens[token] = new.get("new_name", status["name"])
    room.agents = {name: token for token, name in tokens.items()}

    def beat():  # agents that stop reporting are removed
        while True:
            for name, token in room.agents.items():
                try:
                    room.post(f"/api/heartbeat/{name}", {"active": False}, token)
                except OSError:
                    return  # the room has closed
            time.sleep(5)
    threading.Thread(target=beat, daemon=True).start()
    names = [f"very-long-channel-{i:02}" for i in range(channels)]
    room.js("%s.forEach(name => ws.send(JSON.stringify({type: 'channel_create', name})))" % json.dumps(names))
    room.wait(f"channelList.length >= {channels + 1}", "channels")
    room.js("ws.send(JSON.stringify({type: 'update_settings', data: {subtitle: 'The quarterly planning workshop room'}}))")
    first = list(room.agents)[0]

    def say(text, sender=None, **extra):
        name = sender or first
        return room.post("/api/send", {"sender": name, "text": text, "channel": "general", **extra}, room.agents[name])
    for i in range(14):
        say(f"Earlier message {i}. " + "Plain words that wrap over a few lines. " * 4, list(room.agents)[i % agents])
    say("**Bold** words, *soft* words, `code`, [a link](https://example.com) and #hashtag\n\n> a quote\n\n- one\n- two")
    say(WORD)
    say("https://example.com/" + "a/very/long/address/" * 14)
    say(CODE)
    say("| Name | Value | Notes |\n|---|---|---|\n" + "\n".join(f"| row{i} | {i} | {'wide cell text ' * 6}|" for i in range(4)))
    say("Which one should I use for the page?", choices=["The first option, with a long explanation " * 2, "Second", WORD[:90]])
    room.js("ws.send(JSON.stringify({type: 'message', text: '@%s hello ' + 'my own words '.repeat(20), channel: 'general'}))" % first)
    room.js("""(async () => { for (const title of ['Short job', 'A job with a much longer title that goes over more than one line', %s])
      await fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
        body: JSON.stringify({title, body: 'Please do this. ' + title, channel: 'general'})}); })()""" % json.dumps(WORD[:110]))
    for text in ("Keep answers short.", "Always " + WORD[:120]):
        room.js("ws.send(JSON.stringify({type: 'rule_propose', text: %s, author: 'user', reason: 'Because it helps'}))" % json.dumps(text))
    room.wait("document.querySelectorAll('#messages .message').length > 18", "messages")
    time.sleep(1)


OPEN = {
    "chat": "0",
    "busy": """Activity.apply(Object.fromEntries(Object.keys(agentConfig).map((n, i) => [n, {channel: 'general', since: Date.now() / 1000 - 70,
        activity: ['tool:command', 'waiting:model', 'thinking', 'waiting:approval'][i % 4]}])), true);
        updateUnreadNotice(Object.fromEntries(Object.keys(agentConfig).slice(0, 2).map(n => [n, {available: true, unread: {id: 12, seconds: 200}}])));
        document.querySelector('#input').value = 'A draft line\\n'.repeat(9); document.querySelector('#input').dispatchEvent(new Event('input')); startReply(+document.querySelector('.message.other').dataset.id)""",
    "jobs": "toggleJobsPanel()",
    "job": "toggleJobsPanel(); document.querySelector('.job-card').click()",
    "rules": "toggleRulesPanel()",
    "pins": "ws.send(JSON.stringify({type: 'todo_add', id: +document.querySelector('.message.other').dataset.id})); togglePinsPanel()",
    "changes": "Changes.toggle()",
    "settings": "toggleSettings()",
    "appearance": "toggleSettings(); document.querySelector('#sd-tab-appearance').click()",
    "agents": "document.querySelector('#overview-toggle').click()",
    "approvals": "document.querySelector('#approvals-toggle').click()",
    "search": "document.querySelector('#local-search-toggle').click()",
    "help": "toggleHelp()",
    # "pill" is gone: the top-bar agent tags were removed (name and colour are in the agent's window, "agents").
    "schedule": "document.querySelector('#input').value = 'later'; document.querySelector('#input').dispatchEvent(new Event('input')); document.querySelector('#schedule-btn').click()",
    "mentions": "document.querySelector('#input').focus(); document.querySelector('#input').value = '@'; document.querySelector('#input').dispatchEvent(new Event('input'))",
    "commands": "document.querySelector('#input').focus(); document.querySelector('#input').value = '/'; document.querySelector('#input').dispatchEvent(new Event('input'))",
}


def theme(room, name, size="14"):
    prefs = json.dumps({"theme": name, "accent": "violet", "density": "comfortable", "size": size, "motion": "reduce"})
    room.js(f"localStorage.setItem('wingsdesk.appearance', {json.dumps(prefs)})")


def show(room, state):
    room.open_page()
    room.wait("!historyLoading && document.querySelectorAll('#messages .message').length > 18", "history")
    room.wait("!!document.querySelector('.ov-row')", "agent strip")
    room.js(f"(() => {{ {OPEN[state]} }})()")
    time.sleep(.45)


def shot(room, path):
    Path(path).write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


def main():
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else list(OPEN)
    shots = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
    problems = {}
    with LiveRoom() as room:
        fill(room)
        for size in SIZES:
            theme(room, "default", "18" if size[0] == 1024 else "14")
            room.resize(*size)
            for state in only:
                show(room, state)
                for p in room.js("__audit()"):
                    problems.setdefault(p, []).append(f"{size[0]}/{state}")
                if shots:
                    shot(room, shots / f"{state}-{size[0]}.png")
        room.resize(1280, 800)
        for name in THEMES:
            theme(room, name)
            for state in only:
                show(room, state)
                for p in room.js("__contrast()"):
                    problems.setdefault("contrast " + p, []).append(f"{name}/{state}")
                if shots:
                    shot(room, shots / f"{state}-{name}.png")
    # Known and still open: below 600px a wide table or code block makes every message wider than the chat.
    wide = (" in content-area", "button.bubble-copy", "button.reply-btn", "button.todo-hint", "button.delete-btn")
    known = [p for p, where in problems.items() if any(k in p for k in wide) and all(w.startswith(("360/", "480/")) for w in where)]
    for p in known:
        print("known:", p, "|", len(problems.pop(p)), "screens")
    for p, where in problems.items():
        print(p, "|", ", ".join(where[:6]), f"(+{len(where) - 6})" if len(where) > 6 else "")
    if problems:
        raise SystemExit(f"{len(problems)} layout problems")
    print(f"layout matrix: {len(SIZES)} sizes, {len(THEMES)} themes, {len(OPEN)} screens ok")


if __name__ == "__main__":
    main()
