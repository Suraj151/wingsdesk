"""Who a message is for: the "To:" button, its picker, and asking an agent after sending.

A real throwaway room with two registered agents (live_harness). What an agent was asked is read from its queue file.

Usage: ../../.tools/desktop-qt/bin/python recipients.py [--shots FOLDER]
"""
import base64
import copy
import json
import sys
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

from websockets.sync.client import connect

from live_harness import LiveRoom

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
THEMES = ["default", "vscode", "midnight", "dimmed", "solarized", "nord", "light"]
LABEL = "document.getElementById('recipients-names').textContent"
NOTE = "document.getElementById('recipients-note').checkVisibility({visibilityProperty: true})"
CONTRAST = r"""
(() => {
  const cv = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d', {willReadFrequently: true});
  const over = (colors) => { cv.clearRect(0, 0, 1, 1); for (const c of colors) { cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); } return [...cv.getImageData(0, 0, 1, 1).data]; };
  const lum = c => { const f = c.slice(0, 3).map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const bad = [];
  let seen = 0;
  for (const e of document.querySelectorAll('#recipients-note, #recipients-names, #schedule-btn *, .ask-line *')) {
    if (e.closest('svg') || !e.checkVisibility({visibilityProperty: true}) || ![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())) continue;
    const layers = [];
    for (let p = e; p; p = p.parentElement) layers.unshift(getComputedStyle(p).backgroundColor);
    const bg = over(layers), fg = over([...layers, getComputedStyle(e).color]);
    const [a, b] = [lum(bg), lum(fg)].sort((x, y) => y - x), ratio = (a + .05) / (b + .05);
    seen++;
    if (ratio < 4.5) bad.push(`${e.className || e.id} ${ratio.toFixed(2)} "${e.textContent.slice(0, 30)}"`);
  }
  return {seen, bad};
})()
"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name)


def second_window(room):
    """Another window of the same desktop profile, so both share saved choices."""
    port = (Path(room._profile.name) / "DevToolsActivePort").read_text().splitlines()[0]
    with urlopen(Request(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT"), timeout=5) as r:
        target = json.load(r)
    other = copy.copy(room)
    other.ws, other.events, other.seq = connect(target["webSocketDebuggerUrl"], max_size=None), [], 0
    other.call("Page.enable")
    other.call("Network.enable")
    key = next((room.home / ".local" / "state" / "wingsdesk").glob("desktop-*.key")).read_text().strip()
    other.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
    other.resize(1280, 800)
    return other


def key(page, name, code=0, text=""):
    for kind in ("keyDown", "keyUp"):
        extra = {"text": text} if text and kind == "keyDown" else {}
        page.call("Input.dispatchKeyEvent", type=kind, key=name, code="Space" if name == " " else name,
                  windowsVirtualKeyCode=code, **extra)


with LiveRoom() as room:
    agents = dict(room.register(n) for n in ("claude", "codex"))
    alive = True

    def beat():
        while alive:
            for name, token in list(agents.items()):
                try:
                    room.post(f"/api/heartbeat/{name}", {"active": False}, token)
                except OSError:
                    pass
            time.sleep(2)
    threading.Thread(target=beat, daemon=True).start()

    def queue(name):
        path = room.tmp / "data" / f"{name}_queue.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def saved():
        return [json.loads(line) for line in (room.tmp / "data" / "wingsdesk_log.jsonl").read_text().splitlines()]

    def ready(page):
        page.open_page()
        page.js("localStorage.setItem('help_seen','1'); document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        page.wait("Object.keys(agentConfig).length === 2 && !historyLoading", "agents and history loaded")

    def type_text(page, text):
        page.js(f"(() => {{ const i = document.getElementById('input'); i.focus(); i.value = {json.dumps(text)};"
                "i.dispatchEvent(new Event('input', {bubbles: true})); })()")

    def send(page, text):
        """Send from the composer; returns (saved message, how many prompts each agent got)."""
        before, count = {n: len(queue(n)) for n in agents}, page.js("document.querySelectorAll('.message.self').length")
        type_text(page, text)
        page.js("document.getElementById('send').click()")
        page.wait(f"document.querySelectorAll('.message.self').length === {count + 1}", "message shown")
        time.sleep(.3)
        msg = [m for m in saved() if m["sender"] == "user"][-1]
        return msg, {n: len(queue(n)) - before[n] for n in agents}

    def shot(page, name):
        if SHOTS:
            time.sleep(.3)
            SHOTS.mkdir(parents=True, exist_ok=True)
            (SHOTS / f"{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot")["data"]))

    def set_default(page, value):
        page.js(f"(() => {{ const s = document.getElementById('setting-default-recipients'); s.value = '{value}';"
                "s.dispatchEvent(new Event('change', {bubbles: true})); })()")

    ready(room)
    other = second_window(room)
    ready(other)
    room.call("Page.bringToFront")

    # Untagged: everyone in the room. A choice per channel from an earlier version must not narrow it.
    check("no note while everyone is asked", room.js(LABEL) == "Everyone" and not room.js(NOTE), room.js(LABEL))
    room.js("localStorage.setItem('wingsdesk-recipients', JSON.stringify({channels: {general: {names: ['codex']}}, last: {general: ['claude']}, lastAny: ['claude']}))")
    ready(room)
    check("a choice remembered by an earlier version is gone, the last agent asked is kept", room.js(LABEL) == "Everyone"
          and room.js("JSON.parse(localStorage.getItem('wingsdesk-recipients'))") == {"last": {"general": ["claude"]}, "lastAny": ["claude"]})
    msg, got = send(room, "hello there")
    check("an untagged message asks both agents", got == {"claude": 1, "codex": 1} and msg["text"] == "@all hello there", (msg, got))
    msg, got = send(room, "```python\nprint(1)\n```")
    check("a code block stays a code block", room.js("!!document.querySelector('.message.self:last-child pre code')"), msg)

    # A typed tag wins for one message
    type_text(room, "@codex and you?")
    check("the typed name is enough, no note", room.js(LABEL) == "Codex" and not room.js(NOTE), room.js(LABEL))
    msg, got = send(room, "@codex and you?")
    check("only the tagged agent is asked", got == {"claude": 0, "codex": 1} and msg["text"] == "@codex and you?", (msg, got))
    check("everyone again after sending", room.js(LABEL) == "Everyone", room.js(LABEL))

    # Reply: the author, once
    room.post("/api/send", {"text": "from codex", "channel": "general"}, agents["codex"])
    room.wait("[...document.querySelectorAll('.message.other .msg-text')].some(e => e.textContent.includes('from codex'))", "agent message")
    before = {n: len(queue(n)) for n in agents}
    time.sleep(.3)
    check("an untagged agent message wakes nobody", before == {n: len(queue(n)) for n in agents})
    room.js("[...document.querySelectorAll('.message.other')].pop().querySelector('.reply-btn').click()")
    check("a reply goes to its author, and that is said", room.js(LABEL) == "Codex" and room.js(NOTE), room.js(LABEL))
    type_text(room, "@claude and you?")
    check("a name in a reply wins", room.js(LABEL) == "Claude" and not room.js(NOTE), room.js(LABEL))
    type_text(room, "")
    msg, got = send(room, "thanks")
    check("the reply asks only the author", got == {"claude": 0, "codex": 1} and msg.get("reply_to") is not None, (msg, got))
    check("everyone again after the reply", room.js(LABEL) == "Everyone" and not room.js(NOTE), room.js(LABEL))

    # Commands take no recipients
    type_text(room, "/continue")
    check("a command is labelled as one", room.js(LABEL) == "Command" and not room.js(NOTE), room.js(LABEL))
    type_text(room, "")

    # Nobody asked, then asked afterwards, with an attachment and two windows
    set_default(room, "ask")
    check("the setting applies", room.js(LABEL) == "Nobody yet" and room.js(NOTE), room.js(LABEL))
    room.js("uploadImage(new File(['notes'], 'notes.txt', {type: 'text/plain'}))")
    room.wait("pendingAttachments.length === 1 && !channelUploads", "file attached")
    msg, got = send(room, "please check <b>this</b>")
    total = len(saved())
    line = f"document.querySelector('#message-{msg['id']} .ask-line')"
    check("the line offers each agent and all", set(got.values()) == {0}
          and sorted(room.js(f"[...{line}.children].map(e => e.textContent)")) == ["Ask Claude", "Ask Codex", "Ask all", "No agent was asked"],
          room.js(f"{line}?.textContent"))
    other.wait(f"!!{line}", "line in the other window")
    shot(room, "ask-1280")
    for theme in THEMES:
        room.js(f"document.documentElement.dataset.theme = '{theme}'; document.documentElement.style.colorScheme = '{'light' if theme == 'light' else 'dark'}'")
        time.sleep(.35)
        result = room.js(CONTRAST)
        check(f"contrast in {theme}", result["seen"] > 4 and not result["bad"], result)
        shot(room, f"theme-{theme}")
    room.js("document.documentElement.dataset.theme = 'default'")

    ask = f"[...{line}.querySelectorAll('button')].find(b => b.textContent === 'Ask Claude')"
    time.sleep(.5)  # the page settles after the last theme
    box = room.js(f"(() => {{ const r = {ask}.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()")
    before = {n: len(queue(n)) for n in agents}
    for clicks in (1, 2):       # a real double click
        for kind in ("mousePressed", "mouseReleased"):
            room.call("Input.dispatchMouseEvent", type=kind, x=box[0], y=box[1], button="left", clickCount=clicks)
    room.wait(f"{line}.textContent.startsWith('Asked Claude')", "line updated")
    other.wait(f"{line}.textContent.startsWith('Asked Claude')", "other window updated")
    time.sleep(.6)
    got = {n: len(queue(n)) - before[n] for n in agents}
    check("a double click asks one agent once", got == {"claude": 1, "codex": 0}, got)
    check("the prompt points at the message", f"message #{msg['id']}" in queue("claude")[-1]["prompt"], queue("claude")[-1])
    check("nothing was posted again", len(saved()) == total
          and next(m for m in saved() if m["id"] == msg["id"])["attachments"] == msg["attachments"])
    other.js(f"[...{line}.querySelectorAll('button')].find(b => b.textContent === 'Ask Codex').click()")
    room.wait(f"{line}.querySelectorAll('button').length === 0", "both windows finished")
    check("the other window can ask the other agent", {n: len(queue(n)) - before[n] for n in agents} == {"claude": 1, "codex": 1})

    # A scheduled message uses the same recipients, a typed tag wins there too
    check("schedules follow the same rule", room.js("[...scheduleTargets('x')]") == []
          and room.js("[...scheduleTargets('@codex x')]") == ["codex"])
    set_default(room, "last")
    check("last agent talked to", room.js(LABEL) == "Codex", room.js(LABEL))
    set_default(room, "everyone")
    check("Everyone again", room.js(LABEL) == "Everyone" and room.js("[...scheduleTargets('x')]") == ["all"], room.js(LABEL))
    room.js("activeSessionsByChannel.general = {}; Recipients.render()")
    check("a running session keeps its turns", room.js(LABEL) == "Next agent in the session", room.js(LABEL))
    room.js("delete activeSessionsByChannel.general; Recipients.render()")

    # After a reload: the asked state is kept, and messages from before the feature carry no line
    ready(room)
    check("the asked state survives a reload", room.js(f"{line}.textContent").startswith("Asked "))
    check("only marked messages have a line", room.js("document.querySelectorAll('.ask-line').length") == 1)

    set_default(room, "ask")
    send(room, "nobody yet")
    for width in (320, 360, 480, 768, 1280, 1920):
        room.resize(width, 740)
        time.sleep(.3)
        fit = room.js("""[document.documentElement.scrollWidth <= innerWidth,
            document.getElementById('timeline').offsetWidth <= innerWidth,
            ...['#recipients-note', '#schedule-btn', '#send', '.message.self:last-child .ask-line'].map(s => {
                const r = document.querySelector(s).getBoundingClientRect();
                return r.width > 0 && r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; }),
            document.querySelector('#send').getBoundingClientRect().right <= document.querySelector('#schedule-btn').getBoundingClientRect().left]""")
        shot(room, f"w{width}")
        check(f"fits at {width}px", all(fit), fit)

    # Typing must not redraw the note; a tag must.
    room.resize(1280, 800)
    set_default(room, "last")
    room.js("""(() => { const i = document.getElementById('input'); i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); i.focus();
        window.__changes = 0; new MutationObserver(list => { __changes += list.length; }).observe(document.getElementById('recipients-note'),
            {subtree: true, childList: true, characterData: true, attributes: true}); })()""")
    for letter in "twentylettersexactly":
        key(room, letter, ord(letter.upper()), letter)
    typed = room.js("[document.getElementById('input').value, __changes]")
    check("typing 20 letters leaves the note untouched", typed == ["twentylettersexactly", 0], typed)
    room.js("(() => { const i = document.getElementById('input'); i.value = '@codex hello'; i.dispatchEvent(new Event('input', {bubbles: true})); })()")
    room.wait(LABEL + " === 'Codex' && __changes > 0", "a typed tag updates the note")
    check("typing a tag updates the note", True)
    room.js("(() => { const i = document.getElementById('input'); i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); })()")

    send(room, "@claude once more")
    # Stopped, then started again. The name is reserved for a while, so it comes back as another Claude.
    room.post("/api/deregister/claude", {}, agents.pop("claude"))
    room.wait(LABEL + " === 'Nobody (Claude not running)'", "stopped agent shown")
    name, token = room.register("claude")
    agents[name] = token
    room.wait(f"{LABEL} === agentConfig['{name}']?.label", "choice returns with the agent")
    check("a stopped agent keeps its place", True)
    errors = (room.tmp / "server.err").read_text()
    check("no server errors", "Traceback" not in errors, errors[-1500:])
    alive = False
    other.ws.close()
print("recipients: all passed")
