"""What the side-panel tests share: a person at the keyboard and mouse of a LiveRoom page, an agent using the real
MCP tools, and a server that can be told to fail, refuse or wait.

Clicks, keys and drags are real browser input, so a hidden, covered or disabled button can't be pressed here either.
"""
import asyncio
import json
import threading
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

KEYS = {"Enter": 13, "Escape": 27, "Tab": 9, "ArrowUp": 38, "ArrowDown": 40, "Backspace": 8}
# window.__net.rule(method, path) answers a request in place of the server: [status, body], 'offline', or a promise to
# wait for before the real request goes out. window.alert would stop a headless page; what it said is kept instead.
NET = r"""
(() => {
  const real = window.fetch;
  const net = window.__net = {rule: null, calls: []};
  window.__said = [];
  window.__errors = [];
  window.__hit = 0;
  window.alert = text => { __said.push(String(text)); };
  addEventListener('error', e => __errors.push(String(e.message)));
  addEventListener('unhandledrejection', e => __errors.push(String(e.reason)));
  window.fetch = async (url, options = {}) => {
    const method = options.method || 'GET', path = String(url), answer = net.rule && net.rule(method, path);
    net.calls.push(method + ' ' + path);
    if (answer === 'offline') throw new TypeError('Failed to fetch');
    if (Array.isArray(answer)) return new Response(typeof answer[1] === 'string' ? answer[1] : JSON.stringify(answer[1]), {status: answer[0]});
    const later = await answer;
    if (Array.isArray(later)) return new Response(JSON.stringify(later[1]), {status: later[0]});
    return real(url, options);
  };
  localStorage.setItem('help_seen', '1');
})();
"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


GO = """(name => { const open = document.querySelector('#app-main > aside:not(.hidden)')?.id; switchChannel(name);
    if (open && document.getElementById(open).classList.contains('hidden')) ({'jobs-panel': toggleJobsPanel, 'rules-panel': toggleRulesPanel}[open] || (() => {}))(); })"""


class Desk:
    """One open page and the person in front of it."""

    def __init__(self, room):
        self.room, self.js, self.wait, self.reload = room, room.js, room.wait, room.reload
        self.seen = 0
        room.call("Page.addScriptToEvaluateOnNewDocument", source=NET)

    def open(self):
        self.room.open_page()
        self.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history shown")
        self.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

    # --- eyes ---
    # (Rows that the browser hasn't drawn yet because they are off the screen have an empty innerText.)
    def text(self, selector):
        return self.js(f"document.querySelector({json.dumps(selector)})?.innerText || document.querySelector({json.dumps(selector)})?.textContent?.trim()")

    def texts(self, selector):
        return self.js(f"[...document.querySelectorAll({json.dumps(selector)})].filter(e => e.checkVisibility({{visibilityProperty: true}})).map(e => e.innerText.trim() || e.textContent.trim())")

    def sees(self, selector):
        return self.js(f"!!document.querySelector({json.dumps(selector)})?.checkVisibility({{opacityProperty: true, visibilityProperty: true}})")

    def told(self, words, what=None):
        """A notice with these words is on the screen."""
        self.wait(f"[...document.querySelectorAll('.toast')].some(t => t.textContent.includes({json.dumps(words)}))", what or f"notice: {words}", 60)

    def clear_notices(self):
        self.js("document.querySelectorAll('.toast').forEach(t => t.remove()); __said.length = 0; 0")

    # --- hands ---
    def spot(self, target, part=.5):
        """Where the middle of a thing is, after checking that a person can hit it. `target` is a selector or
        (selector, words): the first visible one whose text has exactly these words."""
        selector, words = target if isinstance(target, tuple) else (target, None)
        found = before = None
        for _ in range(80):
            # A resize or a list update can fold the section while the click is settling.
            section = selector.split(" ", 1)[0]
            if section in ("#side-job", "#side-skill") and self.js(
                f"document.body.classList.contains('channels-in-sidebar') && !document.body.classList.contains('side-folded') && document.querySelector('{section}')?.hidden"
            ):
                self.click(f"#channel-sidebar .side-fold[aria-controls='{section[1:]}']")
            before = found
            found = self.js(f"""(() => {{
                const e = [...document.querySelectorAll({json.dumps(selector)})].find(e => e.checkVisibility({{visibilityProperty: true}})
                    && ({json.dumps(words)} === null || e.textContent.trim() === {json.dumps(words)}));
                if (!e) return null;
                const chat = document.querySelector('#timeline'), from = chat?.scrollTop;
                e.scrollIntoView({{block: 'nearest', inline: 'nearest', behavior: 'instant'}});
                if (chat?.scrollTop < from) chat.dispatchEvent(new WheelEvent('wheel', {{deltaY: -1}}));  // a person would turn the wheel
                const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height * {part};
                const top = document.elementFromPoint(x, y);
                return {{x, y, hit: !!top && (e.contains(top) || top.contains(e)), top: top && (top.id || top.className || top.tagName)}};
            }})()""")
            if found and found["hit"] and before and abs(found["x"] - before["x"]) + abs(found["y"] - before["y"]) < 1:
                return found["x"], found["y"]  # and it has stopped sliding in
            time.sleep(.04)
        raise AssertionError(f"can't reach {target}: {found}")

    def mouse(self, kind, x, y, **more):
        self.room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, **more)

    # Jobs, rules and workspaces open from the left panel and close with "Back to chat".
    PAGES = {"#jobs-toggle": ("jobs", "job"), "#changes-toggle": ("changes", "workspace")}

    def click(self, target, times=1, shift=False, part=.5):
        if target in self.PAGES and self.js("document.body.classList.contains('channels-in-sidebar')"):
            panel, kind = self.PAGES[target]
            if self.js(f"!document.querySelector('#{panel}-panel').classList.contains('hidden')"):
                target = "#app-main > aside:not(.hidden) .page-close"
            else:
                target = f"#side-{kind} .side-more"
                self.wait(f"!!document.querySelector('{target}')", "the list in the left panel")
        x, y = self.spot(target, part)
        more = dict(button="left", modifiers=8 if shift else 0)
        self.mouse("mouseMoved", x, y)
        for n in range(1, times + 1):
            self.mouse("mousePressed", x, y, clickCount=n, **more)
            self.mouse("mouseReleased", x, y, clickCount=n, **more)

    def go(self, channel):
        """Another channel, with the same page open as before."""
        self.js(GO + f"({json.dumps(channel)})")

    def type(self, text):
        self.room.call("Input.insertText", text=text)

    def key(self, name, shift=False, times=1):
        text = {"Enter": "\r"}.get(name, "")
        for _ in range(times):
            for kind in ("keyDown" if text else "rawKeyDown", "keyUp"):
                self.room.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=KEYS[name],
                               modifiers=8 if shift else 0, **({"text": text} if text and kind == "keyDown" else {}))

    def fill(self, target, text):
        """Click a field, replace what is in it."""
        self.click(target)
        self.js("(e => e.select ? e.select() : getSelection().selectAllChildren(e))(document.activeElement)")  # the code editor is no text box
        self.key("Backspace")
        self.type(text)

    def sure(self, label, *says):
        """Answer the one question that is asked before something is deleted."""
        self.wait("!!document.querySelector('#ask-once[open]')", "a question")
        for words in says:
            check(f"the question says: {words}", words in self.text("#ask-once"), self.text("#ask-once"))
        self.click(("#ask-once button", label))
        self.wait("!document.querySelector('#ask-once')", "answered")

    def drag(self, start, end, part=.5, over=None):
        """Pick a thing up, move it (past `over`) and let go on `end`, at `part` of its height."""
        x, y = self.spot(start)
        self.mouse("mouseMoved", x, y)
        self.mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)
        self.mouse("mouseMoved", x + 4, y + 4, button="left", buttons=1)
        self.mouse("mouseMoved", x + 8, y + 8, button="left", buttons=1)
        for target, at in ([(over, .5)] if over else []) + [(end, part)]:
            x, y = self.spot(target, at)
            for step in (-3, -1, 0):
                self.mouse("mouseMoved", x, y + step, button="left", buttons=1)
                time.sleep(.03)
        self.mouse("mouseReleased", x, y, button="left", clickCount=1)
        time.sleep(.1)

    def pull(self, grip, dx):
        """Drag the edge of a panel sideways."""
        x, y = self.spot(grip)
        self.mouse("mouseMoved", x, y)
        self.mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)
        for step in (.3, .7, 1):
            self.mouse("mouseMoved", x + dx * step, y, button="left", buttons=1)
        self.mouse("mouseReleased", x + dx, y, button="left", clickCount=1)

    # --- the server ---
    def net(self, rule):
        self.js(f"__net.calls.length = 0; __net.rule = {rule or 'null'}; 0")

    def calls(self, start):
        return self.js(f"__net.calls.filter(c => c.startsWith({json.dumps(start)})).length")

    def api(self, path, method="GET", body=None):
        """The page's key, but not its buttons: what the server has, or what somebody else does."""
        return self.js(f"""fetch({json.dumps('/api/' + path)}, {{method: {json.dumps(method)}, headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
            body: {'undefined' if body is None else 'JSON.stringify(' + json.dumps(body) + ')'}}}).then(async r => r.json())""")

    def share(self, channel, agent, me="maya"):
        """Make a shared channel that this computer hosts, as the buttons do it; sharing starts with the first invite."""
        js = self.js
        js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()")
        js("document.querySelectorAll('#channel-add-menu button')[2].click()")
        put = "(() => {{ const i = document.querySelector('{} input'); i.value = {}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()"
        js(put.format("#new-shared-dialog", json.dumps(channel)))
        js(f"document.querySelector('#new-shared-dialog input[value={json.dumps(agent)}]').click(); document.querySelector('#new-shared-dialog .primary').click()")
        self.wait("!!document.querySelector('#invite-dialog')", "invite dialog", 400)
        js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
        js(put.format("#invite-dialog", json.dumps(me)))
        js("document.querySelector('#invite-dialog .primary').click()")
        self.wait("!!window.__copied", "invite copied", 400)
        js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        self.wait(f"activeChannel === {json.dumps(channel)} && !!Shared.host({json.dumps(channel)})", "shared", 400)

    def until(self, read, what, tries=100):
        for _ in range(tries):
            if read():
                return
            time.sleep(.05)
        raise AssertionError(f"{what}: {read()}")

    def fits(self, selector):
        """Nothing sticks out of the screen sideways and the page itself doesn't scroll sideways."""
        return self.js(f"""(() => {{ const out = [...document.querySelectorAll({json.dumps(selector)})].filter(e => e.checkVisibility({{visibilityProperty: true}})).filter(e => {{
            const r = e.getBoundingClientRect(); return r.left < -1 || r.right > innerWidth + 1; }}).map(e => e.className || e.tagName);
            if (document.documentElement.scrollWidth > innerWidth + 1) out.push('page'); return out; }})()""")


class Agent:
    """A registered agent that speaks through the real MCP tools and stays online."""

    def __init__(self, room, base):
        self.room = room
        self.name, self.token = room.register(base)
        self.on = True
        threading.Thread(target=self.alive, daemon=True).start()

    def alive(self):
        while self.on:
            try:
                self.room.post(f"/api/heartbeat/{self.name}", {}, self.token)
            except Exception:
                pass
            time.sleep(3)

    def tool(self, name, **args):
        async def run():
            async with streamablehttp_client(self.room.mcp_url, headers={"Authorization": "Bearer " + self.token}) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return (await session.call_tool(name, {"sender": self.name, **args})).content[0].text
        return asyncio.run(run())
