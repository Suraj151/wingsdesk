"""A room where every page has something on it, and a way to meet every control on every page.

Shared by the tests that look for one kind of fault everywhere at once: steady_under_mouse, focus_kept, once_only,
failed_requests and every_entrance. A new page or button is covered by itself, without a line for it in a test.
"""
import contextlib
import json
import subprocess
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk

# What leaves the page, as a person's action: changes over HTTP, and what is said on the socket.
SENT = r"""
(() => {
  window.__sent = [];
  const send = WebSocket.prototype.send;
  WebSocket.prototype.send = function (text) {
    try { const m = JSON.parse(text); if (!['typing', 'ping', 'seen', 'member_presence', 'read'].includes(m.type)) { const {uid, ...rest} = m; __sent.push('ws ' + JSON.stringify(rest)); } } catch (e) {}
    return send.call(this, text);
  };
  const ask = window.fetch;  // the one of panel_tools, which can answer in place of the server
  window.fetch = (url, options = {}) => {
    const method = options.method || 'GET', path = String(url).replace(location.origin, '');
    if (method !== 'GET' && !QUIET.test(path)) __sent.push(method + ' ' + path + ' ' + (typeof options.body === 'string' ? options.body.replace(/,?"client_id":"[^"]*"/, '') : options.body ? 'data' : ''));
    return ask(url, options);
  };
  const QUIET = /\/(preview|live|seen|presence|read|heartbeat|delivered|workspace-use\/summary)(\?|\/|$)/;
  window.open = () => null;
  window.print = () => {};
})();
"""

# The controls a person sees and can hit, each with a name that finds it again after the page was drawn anew.
CONTROLS = r"""
window.CONTROL = 'button, a[href], input:not([type=hidden]), select, textarea, summary, label, [onclick], [tabindex], [contenteditable=true], iframe, [role=button], [role=menuitem], [role=option], [role=tab], [role=treeitem], [role=separator]';
window.__key = e => {
  const name = (e.getAttribute('aria-label') || e.title || (e.matches('input, select, textarea') ? e.name || e.placeholder || e.type : e.innerText) || '').trim().replace(/\s+/g, ' ').slice(0, 50);
  const cls = [...e.classList].filter(c => !/^(active|open|on|hidden|confirming|selected|visible|pressed|recording)$|--/.test(c)).slice(0, 2).join('.');
  return [e.tagName.toLowerCase(), e.id, cls, name].join('|');
};
window.__point = e => {  // where a person would press, or null when it can't be pressed there
  if (!e.isConnected || e.disabled || e.closest('[inert]') || !e.checkVisibility({opacityProperty: true, visibilityProperty: true})) return null;
  const r = e.getBoundingClientRect();
  if (r.width < 3 || r.height < 3) return null;
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return null;
  const top = document.elementFromPoint(x, y);
  return top && (top === e || e.contains(top)) && (top.closest(CONTROL) === e || !e.matches(CONTROL)) ? [Math.round(x), Math.round(y)] : null;
};
window.__controls = (root, every) => {
  const out = [], seen = {}, kinds = {};
  for (const e of (root || document).querySelectorAll(CONTROL)) {
    const at = __point(e);
    if (!at || e.matches('[tabindex="-1"]:not(button, a, input, select, textarea)')) continue;
    const key = __key(e), n = seen[key] = (seen[key] ?? -1) + 1;
    // Long lists repeat one kind of row: the first two are enough, unless everything is asked for.
    const kind = e.tagName + '.' + [...e.classList].slice(0, 2).join('.') + '<' + (e.parentElement?.className || '');
    if (!every && !e.id && e.classList.length && (kinds[kind] = (kinds[kind] || 0) + 1) > 2) continue;
    out.push({key, n, at});
  }
  return out;
};
window.__find = (key, n) => [...document.querySelectorAll(CONTROL)].filter(e => __key(e) === key && e.checkVisibility({visibilityProperty: true}))[n] || null;
window.__open = () => ({
  pages: [...document.querySelectorAll('#app-main > aside:not(.hidden)')].map(e => e.id).join(),
  dialogs: [...document.querySelectorAll('dialog[open]')].filter(d => !d.closest('aside')).map(d => d.id || d.className).join(),
  channel: activeChannel,
});
// Lists, menus and small windows that go away by themselves when the person does something else.
window.__layers = () => [...document.querySelectorAll('[role=menu], [role=listbox], [role=dialog], .pill-popover, .schedule-popover, .bubble-role-picker, .help-menu, .mention-menu, #slash-menu, #mention-menu, #tag-menu')]
  .filter(e => e.checkVisibility({visibilityProperty: true}) && !e.closest('#ov-pick') && e.getBoundingClientRect().height > 4).map(e => e.id || e.className || e.getAttribute('role')).join();
"""

# The workspace window first, the app's own way: a bare dialog.close() leaves it "open" in workspace-window.js, and
# "Open files" would then only show the removed window again (the files page waited 3 s and built a new house each time).
CLOSE = """(() => { window.WorkspaceWindow?.current()?.finish(); document.querySelectorAll('dialog[open]').forEach(d => { if (!d.closest('aside')) d.close(); }); closePages();
    document.querySelectorAll('.toast').forEach(t => t.remove()); document.activeElement?.blur(); document.body.click(); })()"""


class House:
    """One person, two agents, and at least two of everything: in a private channel, in a second one and in a team channel."""

    def __init__(self, width=1280, height=900, team=True, scripts=()):
        self.size, self.team, self.scripts = (width, height), team, scripts

    def __enter__(self):
        self.room = LiveRoom(*self.size)
        room = self.room.__enter__()
        try:
            self._fill(room)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        for agent in getattr(self, "agents", []):
            agent.on = False
        self.room.__exit__(*exc)

    def anew(self):
        """A new house: buttons that delete and close things have been pressed in this one."""
        self.__exit__(None, None, None)
        self.__enter__()

    def _fill(self, room):
        desk = self.desk = Desk(room)
        room.call("Page.addScriptToEvaluateOnNewDocument", source=SENT)
        room.call("Page.addScriptToEvaluateOnNewDocument", source=CONTROLS)
        for script in self.scripts:
            room.call("Page.addScriptToEvaluateOnNewDocument", source=script)
        room.call("Page.setInterceptFileChooserDialog", enabled=True)
        desk.open()
        self.agents = [Agent(room, "claude"), Agent(room, "codex")]
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'garden'}))")
        desk.wait("channelList.includes('garden')", "a second channel")
        folder = room.tmp / "shop"
        (folder / "src").mkdir(parents=True)
        (folder / "src" / "cart.py").write_text("TAX = 0.19\n\n\ndef total(net):\n    return net * (1 + TAX)\n")
        (folder / "README.md").write_text("# Shop\n\nA small shop.\n")
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start"]):
            subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)
        (folder / "src" / "cart.py").write_text("TAX = 0.20\n\n\ndef total(net):\n    return round(net * (1 + TAX), 2)\n")
        from workspaces_panel import workspaces
        pick = workspaces.pick(room.tmp / "data", folder)["pick"]
        self.space = desk.api("workspaces?channel=general", "POST", {"name": "online-shop", "folder": pick})
        desk.api("workspaces?channel=general", "POST", {"name": "warehouse"})
        desk.api("workspaces?channel=garden", "POST", {"name": "flower-bed"})
        self.jobs = [desk.api("jobs", "POST", {"title": t, "body": "Please look at this.", "channel": c, "created_by": "user"})["id"]
                     for t, c in (("Export the report", "general"), ("Fix the cart totals", "general"), ("Water the roses", "garden"))]
        for text, channels in (("Prices with tax", ["general"]), ("Test before you say it is done", ["general", "garden"])):
            desk.api("rules/book", "POST", {"text": text, "channels": channels})
        claude, codex = self.agents
        claude.tool("chat_send", message="Good morning. The totals are **wrong** by one cent:\n\n```python\nprint(total(10))\n```\n\nSee src/cart.py and https://example.com", channel="general")
        codex.tool("chat_send", message="Which way should I round?", channel="general", choices=["Up", "To the nearest cent"])
        claude.tool("chat_propose_job", title="Check the invoices", body="They use the same total.", channel="general")
        claude.tool("chat_rules", action="propose", rule="Round to the nearest cent", reason="The law says so", channel="general")
        claude.tool("chat_send", message="I looked at the report.", job_id=self.jobs[0])
        codex.tool("chat_send", message="The roses need water.", channel="garden")
        desk.js("ws.send(JSON.stringify({type: 'message', text: 'Thank you both', sender: username, channel: 'general'}))")
        desk.wait("[...document.querySelectorAll('#messages .message')].some(m => (m.innerText || m.textContent).includes('Thank you both'))", "messages")
        desk.js("(id => ws.send(JSON.stringify({type: 'todo_add', id})))(+[...document.querySelectorAll('#messages .message')].find(m => m.textContent.includes('Good morning')).dataset.id)")
        desk.api("schedules", "POST", {"prompt": "How far are you?", "targets": ["claude"], "channel": "general", "spec": "every 5h", "created_by": "user"})
        if self.team:
            desk.share("launch", "claude")
            desk.js("ws.send(JSON.stringify({type: 'message', text: 'Welcome to the launch', sender: username, channel: 'launch'}))")
            desk.api("jobs", "POST", {"title": "Print the posters", "body": "", "channel": "launch", "created_by": "user"})
            desk.wait("[...document.querySelectorAll('#messages .message')].some(m => m.checkVisibility({visibilityProperty: true}) && m.textContent.includes('Welcome to the launch'))", "the team channel's message")
        desk.js("switchChannel('general')")
        desk.js("Tags.load('general')")
        # A narrow window has the channels in the top bar and draws no left lists (side-lists.js): then what they would show.
        desk.wait("document.getElementById('channel-sidebar').classList.contains('hidden') ? board.jobs.length >= 2 && window.tagWorkspaces().length === 2"
                  " : document.querySelectorAll('#side-job .side-item').length >= 2 && document.querySelectorAll('#side-workspace .side-item').length === 2", "the left lists")

    @property
    def pages(self):
        """name: how to get there, and what is seen then."""
        seen = lambda s: f"!!document.querySelector({json.dumps(s)})?.checkVisibility({{visibilityProperty: true}})"
        space = json.dumps(str(self.space["id"]))
        team = {
            "team chat": ("switchChannel('launch')", "activeChannel === 'launch' && !historyLoading && " + seen("#members-btn")),
            "team members": ("switchChannel('launch'); document.querySelector('#members-btn').click()", seen("#members-dialog")),
            "team invite": ("switchChannel('launch'); document.querySelector('#invite-btn').click()", seen("#invite-dialog")),
            "new team channel": ("document.querySelector('#channel-sidebar-add').click(); [...document.querySelectorAll('#channel-add-menu button')].find(b => b.textContent.includes('New team')).click()", seen("#new-shared-dialog")),
            "join a team channel": ("document.querySelector('#channel-sidebar-add').click(); [...document.querySelectorAll('#channel-add-menu button')].find(b => b.textContent.includes('Join')).click()", seen("#join-dialog")),
        } if self.team else {}
        return {
            "chat": ("0", "!historyLoading"),
            "jobs": ("pageButton('jobs-panel')", seen("#jobs-list .job-card")),
            "new job": ("pageButton('jobs-panel'); document.querySelector('#jobs-list .job-create-form') || showCreateJob()", seen(".job-create-title")),
            "job": (f"pageButton('jobs-panel'); openJobConversation({self.jobs[0]})", seen("#jobs-conversation-view") + " && document.querySelector('#jobs-conv-messages').textContent.includes('I looked at')"),
            "rules": ("pageButton('rules-panel')", seen("#rules-list .rule-card")),
            "new rule": ("pageButton('rules-panel'); const t = document.querySelector('#rules-panel .rule-create-text'); t ? t.focus() : document.querySelector('#rules-panel .jobs-create-btn').click()", "!!document.activeElement.matches('input, textarea')"),
            "workspaces": ("pageButton('changes-panel')", seen("#workspace-list .workspace")),
            "new workspace": ("SideLists.add('workspace')", "document.activeElement.id === 'workspace-name'"),
            "workspace": (f"Workspaces.open({space})", seen("#changes-panel") + f" && Workspaces.current() === {space}"),
            "files": (f"Workspaces.open({space}); const t = setInterval(() => {{ const b = [...document.querySelectorAll('#changes-panel button')].find(b => b.textContent === 'Open files'); if (b) {{ clearInterval(t); b.click(); }} }}, 50)",
                      "document.querySelectorAll('.workspace-window [aria-label=Files] [role=treeitem]').length >= 2"),
            "agents": ("document.querySelector('#overview-toggle').click()", seen("#agent-list-view") + " && " + seen("#overview-list > *")),
            "add agent": ("document.querySelector('#overview-toggle').click(); document.querySelector('#ov-add').click()", seen("#agent-add")),
            "agent tools": ("document.querySelector('#overview-toggle').click(); document.querySelector('#agent-tab-tools').click()", seen("#agent-tools")),
            "approvals": ("document.querySelector('#approvals-toggle').click()", seen("#approvals-title")),
            "settings": ("document.querySelector('#settings-toggle').click()", seen("#setting-username")),
            "appearance": ("SettingsDialog.open('appearance')", seen("#appearance-theme")),
            "settings about": ("SettingsDialog.open('about')", "document.querySelector('#settings-dialog [data-cat=about]').ariaSelected === 'true'"),
            "pins": ("togglePinsPanel()", seen("#pins-list > *")),
            "search": ("document.querySelector('#local-search-toggle').click()", "!!document.querySelector('dialog:modal')"),
            "members": ("document.querySelector('#members-btn').click()", seen("#members-dialog")),
            "new session": ("showSessionLauncher()", seen("#session-launcher-modal")),
            **team,
        }

    def reset(self):
        """The chat of #general with nothing open, without loading the page again."""
        self.desk.net(None)
        self.desk.js(CLOSE)
        self.desk.js("if (activeChannel !== 'general') switchChannel('general')")
        self.desk.wait("activeChannel === 'general' && !historyLoading", "in #general")

    def fresh(self):
        """The same after loading the page, with nothing left that was typed."""
        self.desk.js("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('help_seen', '1'); document.querySelectorAll('input[type=text], textarea').forEach(e => { e.value = ''; })")
        self.desk.open()
        self.desk.wait("document.querySelectorAll('#side-job .side-item').length >= 1 && document.querySelectorAll('.ov-row, .status-pill').length > 0", "the page is complete")
        self.reset()

    def go(self, page):
        self.reset()
        act, seen = self.pages[page]
        self.desk.js(f"(() => {{ {act} }})()")
        try:
            self.desk.wait(seen, page, 60)
        except AssertionError:  # what stood there was deleted by the last press
            self.anew()
            act, seen = self.pages[page]
            self.desk.js(f"(() => {{ {act} }})()")
            self.desk.wait(seen, page)
        self.calm()

    def calm(self, still=2, tries=40):
        """Until the page has stopped changing its size and place."""
        before, same = None, 0
        for _ in range(tries):
            now = self.desk.js("JSON.stringify([...document.querySelectorAll('button, input, textarea, select, dialog[open]')].filter(e => e.offsetParent || e.matches('dialog')).slice(0, 400).map(e => { const r = e.getBoundingClientRect(); return Math.round(r.left) + ',' + Math.round(r.top); }))")
            same, before = same + 1 if now == before else 0, now
            if same >= still:
                return
            time.sleep(.04)

    def controls(self, root="null", every=False):
        return self.desk.js(f"__controls({root}, {json.dumps(every)})")

    def at(self, c):
        """Where this control is now, or None when a person could not press it."""
        return self.desk.js(f"(e => e && __point(e))(__find({json.dumps(c['key'])}, {c['n']}))")

    def press(self, x, y):
        self.desk.mouse("mouseMoved", x, y)
        self.desk.mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)

    def release(self, x, y, count=1):
        self.desk.mouse("mouseReleased", x, y, button="left", clickCount=count)

    def errors(self):
        return self.desk.js("__errors.splice(0)")


class Faults:
    """Collects, so that one run tells everything."""

    def __init__(self, name):
        self.name, self.found, self.tried = name, [], 0

    def add(self, where, what):
        self.found.append((where, what))
        print(f"FAIL: {where}: {what}", flush=True)

    @contextlib.contextmanager
    def case(self, where):
        self.tried += 1
        try:
            yield
        except AssertionError as error:
            self.add(where, str(error).split(" {\"ws\"")[0][:400])

    def finish(self, least):
        print(f"{self.name}: {self.tried} cases, {len(self.found)} faults")
        if self.found:
            raise SystemExit(f"{self.name} failed")
        assert self.tried >= least, f"only {self.tried} cases were found, at least {least} were expected: the test no longer sees the page"
