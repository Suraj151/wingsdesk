"""Shared channels on the page: joining, the normal timeline, members, inviting, states, files and the own picture.

A real throwaway room (live_harness). The sharing routes are a small fake inside the page, so every state can be
reached without a second computer; tests of the routes themselves are elsewhere.

Usage: ../../.tools/desktop-qt/bin/python shared_channels.py [--shots FOLDER]
"""
import base64
import json
import sys
import threading
import time
from pathlib import Path

from live_harness import LiveRoom

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
THEMES = ["default", "vscode", "midnight", "dimmed", "solarized", "nord", "light"]
KEY = "shared-0123456789abcdef"
FAKE = r"""
(() => {
  const real = window.fetch, KEY = 'shared-0123456789abcdef', now = Math.floor(Date.now() / 1000), day = 86400;
  const F = window.__fake = {calls: [], offline: false, invites: [], made: 0, hosted: {}, files: 0, replies: new Map()};
  F.members = [{member_id: 'owner', name: 'asha', role: 'owner', agents: ['Codex'], avatar_rev: 'r1'},
               {member_id: 'm-claude', name: 'Claude', role: 'member', agents: []}];
  F.me = {member_id: 'm-me', name: 'ben'};
  const at = t => new Date(t * 1000).toTimeString().slice(0, 8);
  F.make = (id, sender, text, more = {}) => ({id, sender, text, type: 'chat', channel: 'general', kind: 'person', member_id: 'owner',
      client_id: 'c' + id, timestamp: now - 600 + id, time: at(now - 600 + id), ...more});
  F.messages = [];
  for (let i = 1; i <= 260; i++) F.messages.push(F.make(i, 'asha', 'Older message ' + i, {timestamp: now - 2 * day + i, time: at(now - 2 * day + i)}));
  F.messages.push(F.make(301, 'asha', 'MARKER hello from the host'), F.make(302, 'Codex', 'The build is green', {kind: 'agent', owner_member_id: 'owner'}),
      F.make(303, 'Claude', 'I am a person, not an agent', {member_id: 'm-claude'}));
  F.channel = () => ({key: KEY, channel: 'general', owner: 'asha', me: {...F.me}, members: [...F.members, {...F.me, role: 'member', agents: []}],
      allow_agents: false, agent_tags: F.tags !== false, live: !!F.live, agent_access: F.access?.map(a => ({...a})), agents: F.mine?.map(a => ({...a})), access: F.users, requests: F.asks, status: F.status, problem: F.problem || 'live'});
  F.joined = sessionStorage.fakeJoined === '1';
  F.push = e => handleServerEvent(e);
  F.list = () => F.push({type: 'shared_channels', channels: F.joined ? [F.channel()] : []});
  F.say = m => { F.messages.push(m); F.push({type: 'shared_messages', key: KEY, messages: [m]}); };
  const png = Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='), c => c.charCodeAt(0));
  const reply = (body, status = 200) => new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}});
  const picture = () => new Response(png, {headers: {'Content-Type': 'image/png'}});
  const away = () => reply({error: 'The person who shares this channel cannot be reached right now. Try again in a moment.', unreachable: true}, 502);
  window.fetch = async (url, opts = {}) => {
    const u = new URL(String(url), location.origin), path = u.pathname, method = opts.method || 'GET';
    if (!/^\/api\/shar(ed|ing)(\/|$)/.test(path)) return real(url, opts);
    if (new Headers(opts.headers).get('X-Session-Token') !== SESSION_TOKEN) return reply({error: 'no key'}, 403);
    const body = typeof opts.body === 'string' ? JSON.parse(opts.body) : opts.body;
    F.calls.push([method, path, body instanceof FormData ? 'form' : body]);
    await new Promise(r => setTimeout(r, 5));
    if (path === '/api/shared' && F.late) { const old = {...F.channel(), status: 'offline'}; F.late = false; F.list(); return reply({channels: [old]}); }
    if (path === '/api/shared') return reply({channels: F.joined ? [F.channel()] : []});
    if (path === '/api/shared/agents') return F.oldServer ? reply({detail: 'Not Found'}, 404) : reply({agents: [{name: 'claude', label: 'Claude'}, {name: 'codex', label: 'Codex'}]});
    if (path === '/api/shared/preview') {
      if (!body.invite.includes('#')) return reply({error: 'This is not a complete invite. Copy the whole invite and paste it again.'}, 400);
      if (body.invite.endsWith('old')) return reply({error: 'This invite has expired, was cancelled or was already used. Ask for a new one.'}, 410);
      return reply({channel: 'general', owner: 'asha'});
    }
    if (path === '/api/shared/name' && F.slowName) await new Promise(r => setTimeout(r, F.slowName));
    if (path === '/api/shared/name') return body.name.toLowerCase() === 'asha' ? reply({available: false, reason: 'taken', suggestion: 'asha2'}) : reply({available: true});
    if (path === '/api/shared/join') {
      if (body.name === 'moved') return reply({error: 'The host identity does not match the invite code.', reason: 'identity'}, 409);
      if (body.name === 'late') await new Promise(resolve => F.releaseJoin = resolve);
      if (body.name === 'late') return reply({error: 'That name is already used or reserved in this channel. Choose a different name.', reason: 'name'}, 409);
      F.joined = true; sessionStorage.fakeJoined = '1'; F.me.name = body.name;
      F.list();  // the server's news (connected) comes before its older answer to this request
      return reply({channel: {...F.channel(), members: [], status: 'offline'}});
    }
    if (path === `/api/shared/${KEY}/agents/add` || path === `/api/shared/${KEY}/agents/drop`) {
      F.mine.find(a => a.name === body.agent).added = path.endsWith('add');
      if (path.endsWith('drop')) F.users = [];
      F.list(); return reply({ok: true});
    }
    if (path === `/api/shared/${KEY}/agents/decide`) { const q = F.asks[0]; F.asks = []; if (body.allow) F.users = [{member_id: q.member_id, agent_id: q.agent_id, agent: q.agent, agent_name: 'claude'}]; F.list(); return reply({ok: true}); }
    if (path === `/api/shared/${KEY}/agents/remove`) { F.users = []; F.list(); return reply({ok: true}); }
    if (path.startsWith(`/api/shared/${KEY}/agents/`)) { F.access[0].state = 'waiting'; F.list(); return reply({state: 'waiting'}); }
    if (path === `/api/shared/${KEY}/messages` && method === 'GET') {
      const before = +(u.searchParams.get('before') || 1e9), limit = +u.searchParams.get('limit');
      const around = +u.searchParams.get('around'), after = u.searchParams.get('after');
      if (around) {
        const at = F.messages.findIndex(m => m.id === around), from = Math.max(0, at - (limit >> 1));
        return reply(at < 0 ? {messages: [], more: false, older: false} : {messages: F.messages.slice(from, from + limit), more: from + limit < F.messages.length, older: from > 0});
      }
      if (after !== null) { const next = F.messages.filter(m => m.id > +after); return reply({messages: next.slice(0, limit), more: next.length > limit}); }
      const found = F.messages.filter(m => m.id < before);
      return reply({messages: found.slice(-limit), more: found.length > limit});
    }
    if (path === `/api/shared/${KEY}/messages`) {
      let m = F.replies.get(body.client_id);
      if (!m) {
        m = F.make(400 + F.replies.size, F.me.name, body.text, {member_id: F.me.member_id, client_id: body.client_id, reply_to: body.reply_to,
          attachments: (body.file_ids || []).map(id => ({file_id: id, name: 'photo.png', size: 70, mime: 'image/png', kind: 'image'}))});
        F.replies.set(body.client_id, m);
        F.messages.push(m);
      }
      if (F.offline) return away();  // it arrived, but the answer was lost
      setTimeout(() => F.push({type: 'shared_messages', key: KEY, messages: [m]}), 20);
      return reply({message: m});
    }
    if (path.endsWith('/reconnect')) {
      if (body.invite !== 'WD1newcode') return reply({error: 'This code is for another channel.', reason: 'identity'}, 409);
      F.offline = false; F.status = 'live'; F.problem = null; F.list(); return reply({ok: true});
    }
    if (path.endsWith('/leave')) {
      if (F.offline && !body.forget) return away();
      F.joined = false; sessionStorage.removeItem('fakeJoined'); return reply({ok: true});
    }
    if (path.endsWith('/upload')) return reply({file: {file_id: 'file' + ++F.files, name: 'photo.png', size: 70, mime: 'image/png', kind: 'image'}});
    if (/\/files\//.test(path) || path.endsWith('/avatars/owner')) return picture();
    if (/\/avatars\//.test(path)) return reply({error: 'No picture'}, 404);
    if (path === '/api/sharing') return reply({channels: Object.values(F.hosted).map(h => JSON.parse(JSON.stringify(h)))});
    const [, , , name, what, id] = path.split('/');
    if (what === 'invites' && method === 'GET') {
      const snapshot = reply({invites: F.invites, port: 8311, network: '192.168.1.0/24'});
      if (F.holdList) await new Promise(resolve => F.releaseList = resolve);
      return snapshot;
    }
    if (what === 'invites' && method === 'DELETE' && F.refuseCancel) return reply({error: 'Invite unavailable'}, 404);
    if (what === 'invites' && method === 'DELETE') { F.invites = F.invites.filter(i => i.id !== id); return reply({ok: true}); }
    if (what === 'invites') {
      F.hosted[name] ??= {channel: name, channel_id: 'x', shared: true, agent_tags: true, shared_from: F.sharedFrom, owner: username, allow_agents: false, access: [],
        agents: ['claude', 'codex'].map(a => ({name: a, label: a, added: body.agents.includes(a)})),
        members: [{member_id: 'owner', name: username, role: 'owner', agents: []}]};
      F.invites.push({id: 'i' + ++F.made, uses_left: body.uses, expires_at: now + body.expires_in});
      return reply({invite: 'WD1' + 'x7Qe'.repeat(40) + 'secret' + F.made, expires_at: now + body.expires_in});
    }
    if (what === 'agents') {
      const h = F.hosted[name];
      if (path.endsWith('/request')) { h.agent_access.find(a => a.id === id).state = 'waiting'; return reply({state: 'waiting'}); }
      if (id === 'add' || id === 'drop') {
        h.agents.find(a => a.name === body.agent).added = id === 'add';
        if (id === 'drop') h.access = h.access.filter(a => a.agent_name !== body.agent);
        return reply({ok: true});
      }
      if (id === 'decide') { if (F.refuse) return reply({error: 'Asha left.'}, 409); const r = h.requests.find(r => r.id === body.id); h.requests = h.requests.filter(x => x !== r); if (body.allow) h.access = [{member_id: r.member_id, agent_id: r.agent_id, agent: r.agent, agent_name: 'claude'}]; }
      else h.access = h.access.filter(a => a.member_id !== body.member_id);
      return reply({ok: true});
    }
    if (what === 'revoke') { const h = F.hosted[name]; h.members = h.members.filter(m => m.member_id !== body.member_id); return reply({ok: true}); }
    return reply({detail: 'Not Found'}, 404);
  };
})();
"""
CONTRAST = r"""
(() => {
  const cv = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d', {willReadFrequently: true});
  const over = colors => { cv.clearRect(0, 0, 1, 1); for (const c of colors) { cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); } return [...cv.getImageData(0, 0, 1, 1).data]; };
  const lum = c => { const f = c.slice(0, 3).map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const bad = [];
  let seen = 0;
  const root = document.querySelector('dialog[open], #channel-add-menu') || document;
  for (const e of root.querySelectorAll('#channel-head *, #shared-note *, .shared-dialog *, dialog.shared-dialog *, .help-item, .help-item *, .shared-from *, .msg-owner, .person-avatar')) {
    if (!e.checkVisibility({visibilityProperty: true}) || e.disabled || ![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())) continue;
    const layers = [];
    for (let p = e; p; p = p.parentElement) layers.unshift(getComputedStyle(p).backgroundColor);
    const [a, b] = [lum(over(layers)), lum(over([...layers, getComputedStyle(e).color]))].sort((x, y) => y - x), ratio = (a + .05) / (b + .05);
    seen++;
    if (ratio < 4.5) bad.push(`${e.className || e.id || e.tagName} ${ratio.toFixed(2)} "${e.textContent.slice(0, 30)}"`);
  }
  return {seen, bad};
})()
"""
ERRORS = """window.__errors = []; addEventListener('error', e => __errors.push(e.message));
addEventListener('unhandledrejection', e => __errors.push(String(e.reason)));"""
ACTIVE = "messageRows().filter(e => e.matches('.message')).filter(e => e.dataset.channel === activeChannel)"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def press(room, name, code=0):
    for kind in ("keyDown", "keyUp"):
        extra = {"text": "\r"} if name == "Enter" and kind == "keyDown" else {}
        room.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code, **extra)


def shot(room, name):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


def put(room, selector, text):
    room.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); e.focus(); e.value = {json.dumps(text)}; "
            "e.dispatchEvent(new Event('input', {bubbles: true})); })()")


def last(room, expr="e.dataset.rawText"):
    return room.js(f"(e => {expr})({ACTIVE}.at(-1))")


def send(room, text):
    put(room, "#input", text)
    room.js("void sendMessage()")


def theme(room, name):
    prefs = json.dumps({"theme": name, "accent": "violet", "density": "comfortable", "size": "14", "motion": "reduce"})
    room.js(f"document.documentElement.dataset.theme = {json.dumps(name)}; document.documentElement.style.colorScheme = {json.dumps('light' if name == 'light' else 'dark')};"
            f"localStorage.setItem('wingsdesk.appearance', {json.dumps(prefs)})")


def ready(room):
    room.open_page()
    room.wait("typeof historyLoading !== 'undefined' && !historyLoading && !!document.querySelector('#members-count').textContent", "page ready")
    room.js("localStorage.setItem('help_seen', '1'); document.querySelectorAll('dialog[open]').forEach(d => d.close())")


with LiveRoom() as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source=ERRORS + FAKE)
    claude, token = room.register("claude")
    # A real agent says every few seconds that it is there. Without it the room takes it for gone after ten.
    def alive():
        while True:
            time.sleep(3)
            try:
                room.post(f"/api/heartbeat/{claude}", {"active": False}, token)
            except OSError:
                return
    threading.Thread(target=alive, daemon=True).start()
    ready(room)
    room.js("ws.send(JSON.stringify({type: 'message', text: 'A local message in my own general', channel: 'general'}))")
    room.wait("document.querySelectorAll('#messages .message.self').length === 1", "local message")

    # --- Channels on the left unless someone chose otherwise; a narrow window has the top bar ---
    side = "[document.querySelector('#channel-sidebar').checkVisibility({visibilityProperty: true}), document.querySelector('#channel-bar').checkVisibility({visibilityProperty: true}), document.querySelector('#setting-channel-sidebar').value].join()"
    check("channels are in the left panel by default", room.js(side) == "true,false,sidebar", room.js(side))
    room.resize(480, 800)
    room.wait(side + " === 'false,true,top'", "top bar in a narrow window")
    room.resize(1280, 800)
    room.wait(side + " === 'true,false,sidebar'", "left panel again")
    room.js("setChannelSidebarMode('top')")
    room.resize(500, 800)
    room.resize(1280, 800)
    time.sleep(.2)
    check("a chosen layout stays", room.js(side) == "false,true,top", room.js(side))
    room.js("localStorage.removeItem('wingsdesk-channel-sidebar-mode'); setChannelSidebarMode('sidebar', false)")

    # --- The "+" menu and joining ---
    check("no Team button or panel", room.js("!document.querySelector('[id^=team]') && typeof Team === 'undefined'"))
    room.js("document.querySelector('#channel-sidebar-add').focus()")
    press(room, "Enter", 13)
    check("Enter on + offers all three", room.js("[...document.querySelectorAll('#channel-add-menu button span')].map(b => b.textContent).join()") == "New channel,Join a team channel,New team channel")
    shot(room, "menu-1280")
    press(room, "Escape", 27)
    check("Escape closes the menu and returns", room.js("!document.querySelector('#channel-add-menu') && document.activeElement.id === 'channel-sidebar-add'"))
    press(room, "Enter", 13)
    press(room, "ArrowDown", 40)
    check("arrow keys move in the menu", room.js("document.activeElement.firstChild.textContent") == "Join a team channel")
    press(room, "Enter", 13)

    put(room, "#join-dialog input", "nonsense")
    room.wait("/not a complete invite/.test(document.querySelector('#join-dialog').textContent)", "wrong invite")
    put(room, "#join-dialog input", "http://127.0.0.1:9/#old")
    room.wait("/expired, was cancelled or was already used/.test(document.querySelector('#join-dialog').textContent)", "used invite")
    check("no username before a good invite", not room.js("document.querySelectorAll('#join-dialog input')[1].checkVisibility({visibilityProperty: true})"))
    put(room, "#join-dialog input", "http://127.0.0.1:9/#good")
    room.wait("document.querySelectorAll('#join-dialog input')[1].checkVisibility({visibilityProperty: true})", "preview")
    card = room.js("document.querySelector('.shared-card').innerText")
    check("preview shows channel and host", "# general" in card and "Hosted by asha" in card, card)
    name = "#join-dialog .shared-card ~ label input"
    put(room, name, "asha")
    room.wait("/asha is already used in this channel/.test(document.querySelector('#join-dialog').textContent)", "taken while typing")
    shot(room, "join-taken-1280")
    ticks = "[...document.querySelectorAll('#join-dialog .choose-agents input')]"
    check("joining asks which of my agents may work there, none ticked", room.js(f"{ticks}.map(t => t.value + t.checked).join()") == "claudefalse,codexfalse"
          and "only if you trust the host" in room.js("document.querySelector('#join-dialog').innerText"))
    # Another code: nothing of the first one may be used, not even by a click in the same moment.
    fast = room.js(f"""(() => {{
        const d = document.querySelector('#join-dialog'), i = d.querySelector('input'), name = d.querySelectorAll('input')[1], calls = __fake.calls.length;
        {ticks}[0].checked = true; name.value = 'quick';
        i.value = 'http://127.0.0.1:9/#other'; i.dispatchEvent(new Event('input'));
        d.querySelector('.primary').click();
        return [!name.checkVisibility({{visibilityProperty: true}}), {ticks}.some(t => t.checked), __fake.calls.slice(calls).some(c => /join$/.test(c[1]))];
    }})()""")
    check("a changed code hides the old channel, unticks the agents and cannot join", fast == [True, False, False], fast)
    put(room, "#join-dialog input", "http://127.0.0.1:9/#good")
    room.wait("document.querySelectorAll('#join-dialog input')[1].checkVisibility({visibilityProperty: true})", "preview of the second code")
    put(room, name, "asha")
    room.wait("/asha is already used in this channel/.test(document.querySelector('#join-dialog').textContent)", "taken again")
    room.js("document.querySelector('#join-dialog .shared-error .shared-link').click()")
    check("one click takes the suggestion", room.js(f"document.querySelector('{name}').value") == "asha2")
    for bad in ("two words", "-dash", "a.b", "@ben"):
        put(room, name, bad)
        room.wait("/Use 1 to 32 letters/.test(document.querySelector('#join-dialog').textContent)", f"rule for {bad}")
    put(room, name, "late")
    press(room, "Enter", 13)
    room.wait("!!__fake.releaseJoin && !!document.querySelector('#join-dialog .primary:disabled[aria-busy=true]') && !!document.querySelector('.toast .loading-spinner')", "pending join")
    room.js("__fake.releaseJoin()")
    room.wait("/already used or reserved/.test(document.querySelector('#join-dialog').textContent)", "409 while joining")
    check("the dialog stays after 409", room.js("document.querySelector('#join-dialog').open && !document.querySelector('#join-dialog .primary').disabled"))
    put(room, name, "moved")
    room.js("document.querySelector('#join-dialog .primary').click()")
    room.wait("/identity does not match/.test(document.querySelector('#join-dialog').innerText) && document.activeElement === document.querySelector('#join-dialog input')", "another computer: said at the code")
    # Code and name pasted with the mouse, no key: the page's own checks of them must not swallow the next click on Join.
    room.js("__fake.slowName = 1500")  # a host on a slow network
    put(room, "#join-dialog input", "")
    room.call("Input.insertText", text="http://127.0.0.1:9/#good")
    room.wait("document.querySelectorAll('#join-dialog input')[1].checkVisibility({visibilityProperty: true})", "preview again")
    room.js(f"document.querySelector('{name}').select()")
    room.call("Input.insertText", text="ben")
    room.js("document.querySelector('#join-dialog .primary').click(); __fake.slowName = 0")
    room.wait(f"activeChannel === '{KEY}' && {ACTIVE}.length > 90", "joined channel open")

    # --- The normal timeline ---
    check("joined and local general stay apart", room.js(
        f"{ACTIVE}.every(e => !/my own general/.test(e.textContent)) && [...document.querySelectorAll('.channel-tab')].map(t => t.dataset.channel).join()") == f"general,{KEY}")
    check("joined tab reads # general · asha with the shared icon", room.js(
        "(t => t.querySelector('.channel-tab-label').textContent === '# general · asha' && !!t.querySelector('.shared-icon') && /Hosted by asha/.test(t.title) && !t.querySelector('.channel-tab-actions'))"
        f"(document.querySelector('.channel-tab[data-channel=\"{KEY}\"]'))"))
    check("welcome line", "You joined. You can see messages since sharing started." in room.js(f"{ACTIVE}.at(-1).textContent"))
    codex = room.js(f"(e => [e.querySelector('.msg-sender').textContent, e.querySelector('.msg-owner').textContent, !!e.querySelector('.avatar svg'), !!e.querySelector('.away-badge')])(document.getElementById('message-{KEY}-302'))")
    check("host's agent: own icon, name and owner", codex == ["Codex", "asha/", True, True], codex)
    person = room.js(f"(e => [e.querySelector('.msg-sender').textContent, !!e.querySelector('.avatar svg'), e.querySelector('.person-avatar').textContent, !!e.querySelector('.msg-owner'), !!e.querySelector('.away-badge')])(document.getElementById('message-{KEY}-303'))")
    check("a person called Claude gets a letter, not the Claude icon", person == ["Claude", False, "C", False, True], person)
    room.wait(f"document.querySelector('#message-{KEY}-301 .person-avatar img')?.src.startsWith('blob:')", "the host's picture")
    # Older rows wait outside the page until someone scrolls up, their day line with them.
    days = room.js(f"[...olderHistoryBox().querySelectorAll('.date-divider'), ...document.querySelectorAll('.date-divider')].filter(e => e.dataset.channel === '{KEY}').map(e => e.dataset.date + ' before ' + (e.nextElementSibling?.dataset.id || '-'))")
    check("day lines", len(days) == 2, days)
    check("personal pin, no delete on another member's message", room.js(f"!!document.querySelector('#message-{KEY}-301 .todo-hint') && [...document.querySelectorAll('#message-{KEY}-301 .delete-btn')].every(b => getComputedStyle(b).display === 'none')"))
    # A double click on a personal pin pins once (it is kept on this device, so there is no answer to wait for).
    room.js(f"(b => {{ b.click(); b.click(); }})(document.querySelector('#message-{KEY}-301 .todo-hint'))")
    check("personal pin: a double click pins once, not pin and unpin", room.js(f"Shared.pinState('{KEY}-301')") == "todo", room.js(f"Shared.pinState('{KEY}-301')"))
    time.sleep(.7)
    room.js(f"document.querySelector('#message-{KEY}-301 .todo-hint').click()")
    check("personal pin: a later click goes on to done", room.js(f"Shared.pinState('{KEY}-301')") == "done", room.js(f"Shared.pinState('{KEY}-301')"))
    room.js(f"Shared.pin('{KEY}-301', 'remove')")
    room.js(f"document.querySelector('#message-{KEY}-301 .save-decision').click()")
    source = room.js("(d => { const t = d.querySelector('p').textContent; d.close(); return t; })(document.querySelector('#save-decision'))")
    check("the decision names the channel and the short number", "Message 301 ·" in source and KEY not in source, source)
    shot(room, "joined-1280")
    # Scroll again after the previous batch arrives. Keep a deadline for a stuck fetch.
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if room.js(f"{ACTIVE}.filter(e => e.dataset.id).length >= 263"):
            break
        room.js("autoScroll = false; document.querySelector('#timeline').scrollTop = 0; document.querySelector('#timeline').dispatchEvent(new Event('scroll'))")
        time.sleep(.15)
    ids = room.js(f"{ACTIVE}.filter(e => e.dataset.id).map(e => +e.dataset.id.split('-').pop())")
    check("scrolling up loads everything once, in order", ids == sorted(set(ids)) and len(ids) == 263, len(ids))
    check("still two day lines", room.js(f"[...document.querySelectorAll('.date-divider')].filter(e => e.dataset.channel === '{KEY}').length") == 2)

    # Restore a pin older than the newest two pages. No message text is kept.
    room.js(f"Shared.pin('{KEY}-1', 'cycle')")
    ready(room)
    room.wait(f"Shared.pinState('{KEY}-1') === 'todo' && !hasMessage('{KEY}-1')", "old pin restored before its row")
    room.js("togglePinsPanel(); document.querySelector('#pins-list .shared-link').click()")
    room.wait(f"document.querySelector('#message-{KEY}-1')?.classList.contains('highlight')", "pin opens older page")
    room.js(f"Shared.pin('{KEY}-1','remove'); scrollToBottom(true)")
    check("unpin clears local record", room.js("Object.keys(Shared.pinned()).length === 0"))

    # --- Untrusted text ---
    evil = ['<img src=x onerror="window.__xss=1">', '<script>window.__xss=1</script>', '[click](javascript:window.__xss=1)', '![p](https://example.com/track.png)',
            'see /home/ben/secret.txt', '<svg onload="window.__xss=1">', '`<img src=x onerror=window.__xss=1>`']
    for i, text in enumerate(evil):
        room.js(f"__fake.say(__fake.make({310 + i}, {json.dumps(chr(39) + '><img src=x onerror=window.__xss=1>')}, {json.dumps(text)}, {{member_id: 'm-claude'}}))")
    time.sleep(.3)
    check("text and names from others cannot run, load or link inside this computer", room.js(
        f"!window.__xss && {ACTIVE}.slice(-7).every(e => !e.querySelector('script, .msg-text img, .msg-sender img, a[href^=\"javascript\"], a.file-link')"
        " && [...e.querySelectorAll('*')].every(x => ![...x.attributes].some(a => a.name === 'onerror' || a.name === 'onload')))"))
    check("my own name from somebody else is not me", room.js(
        f"(__fake.say(__fake.make(320, username, 'same name', {{member_id: 'm-x'}})), document.getElementById('message-{KEY}-320').classList.contains('other'))"))

    # --- An older answer never replaces newer news ---
    calm = "!/can’t be reached/.test(document.querySelector('#shared-note').innerText) && !document.querySelector('#shared-note').classList.contains('problem')"
    check("no warning after joining", room.js(calm))
    room.js("__fake.late = true; Shared.refresh()")
    time.sleep(.3)
    check("no warning after a late answer", room.js(calm))

    tabs = lambda: room.js("[...document.querySelectorAll('.channel-tab .channel-tab-label')].map(t => t.textContent)")
    check("two channels with one name show whose the other is", tabs() == ["# general", "# general · asha"], tabs())

    # --- Sending ---
    check("what does not work here is hidden, with a reason", room.js(
        "['session-new','session-new-top','recipients-note','schedule-btn','clear-chat-btn'].every(i => !document.getElementById(i).checkVisibility({visibilityProperty: true})) && /only in your own channels/.test(document.querySelector('#shared-note').textContent)"))
    count = room.js(f"{ACTIVE}.length")
    send(room, "Hello @asha")
    room.wait(f"{ACTIVE}.length === {count + 1} && document.querySelector('#input').value === ''", "sent message")
    time.sleep(.2)
    check("shown once, as mine", room.js(f"{ACTIVE}.length") == count + 1 and last(room, "e.classList.contains('self') && !e.querySelector('.avatar')"))
    room.js("document.querySelector('#input').value = 'first of two'; sendMessage(); document.querySelector('#input').value = 'second of two'; sendMessage(); sendMessage(); 0")
    room.wait(f"{ACTIVE}.slice(-2).map(e => e.dataset.rawText).join() === 'first of two,second of two' && !document.querySelector('#input').value", "a message sent while the one before is on its way follows it, once")
    room.js("document.querySelector('#input').value = 'one'; sendMessage(); document.querySelector('#input').value = 'two'; sendMessage(); document.querySelector('#input').value = 'not finished'; 0")
    room.wait(f"{ACTIVE}.slice(-2).map(e => e.dataset.rawText).join() === 'one,two'", "the second as it was when sent")
    time.sleep(.3)
    check("text still being written stays in the box", room.js("document.querySelector('#input').value") == "not finished" and last(room) == "two")
    count = room.js(f"{ACTIVE}.length")
    room.js("__fake.offline = true; document.querySelector('#input').value = 'lost one'; sendMessage(); document.querySelector('#input').value = 'lost two'; sendMessage(); document.querySelector('#input').value = 'draft'; 0")
    room.wait("/^Not sent/.test(document.querySelector('#attachment-status').textContent)", "both not sent")
    check("every text is in the box again, in order", room.js("document.querySelector('#input').value") == "lost one\n\nlost two\n\ndraft", room.js("document.querySelector('#input').value"))
    check("nothing was shown as sent", room.js(f"{ACTIVE}.length") == count)
    room.js("__fake.offline = false")
    put(room, "#input", "")
    hint = "document.querySelector('#command-status')"
    for text in ("/", "/sta", "/status @claude", "/usage @all", "/exit", "/stop", "/switch", "/compact"):
        put(room, "#input", text)
        check(f"visible private-channel hint for {text}", room.js(
            f"{hint}.offsetHeight > 0 && {hint}.innerText.includes('private channel') && {hint}.innerText.includes('#general')"))
    for text in ("", "ordinary message", "/home/user/file", "/clear the cache"):
        put(room, "#input", text)
        check(f"no hint for {text}", room.js(f"!{hint}.textContent"))
    for command in ("/status", "/clear", "/summary"):
        room.js("document.querySelector('#toasts')?.replaceChildren()")
        send(room, command)
        check(f"{command} is refused with a reason", room.js("/Commands work only in your own channels/.test(document.querySelector('#toasts').textContent) && !!document.querySelector('#input').value"))
    room.js("__fake.offline = true; __fake.status = 'offline'; __fake.list()")
    check("offline is said", "asha’s computer can’t be reached right now" in room.js("document.querySelector('#shared-note').innerText"))
    send(room, "Sent twice")
    room.wait("/^Not sent/.test(document.querySelector('#attachment-status').textContent)", "not sent")
    check("the text stays in the box", room.js("document.querySelector('#input').value") == "Sent twice")
    shot(room, "offline-1280")
    # --- The host stays away, or somebody else answers at its address ---
    note = "document.querySelector('#shared-note').innerText"
    check("no new code is asked for in a short break", not room.js("document.querySelector('#shared-reconnect').checkVisibility({visibilityProperty: true})"))
    room.js("window.__now = Date.now; Date.now = () => __now() + 61000; __fake.list()")
    check("after a minute: what to check, and a way to enter a new code", "same network" in room.js(note)
          and room.js("document.querySelector('#shared-reconnect').checkVisibility({visibilityProperty: true})"), room.js(note))
    for width in (1280, 360):
        room.resize(width, 800)
        time.sleep(.2)
        shot(room, f"away-long-{width}")
    room.resize(1280, 800)
    room.js("Date.now = __now; __fake.problem = 'identity'; __fake.list()")
    check("another computer is named as such, at once", "Another computer answered instead of asha’s. Nothing was sent to it" in room.js(note)
          and room.js("document.querySelector('#shared-reconnect').checkVisibility({visibilityProperty: true})"), room.js(note))
    room.js("document.querySelector('#shared-reconnect').click()")
    put(room, "#reconnect-dialog input", "wrong")
    room.js("document.querySelector('#reconnect-dialog .primary').click()")
    room.wait("/for another computer or channel/.test(document.querySelector('#reconnect-dialog').innerText)", "a wrong code is refused with the reason")
    shot(room, "reconnect-1280")
    put(room, "#reconnect-dialog input", " WD1new\tcode ")
    room.js("document.querySelector('#reconnect-dialog .primary').click()")
    room.wait("!document.querySelector('#reconnect-dialog') && !document.querySelector('#shared-note').classList.contains('problem')", "connected again with the new code")
    check("the unsent text is still there", room.js("document.querySelector('#input').value") == "Sent twice")
    room.js("void sendMessage()")
    room.wait("document.querySelector('#input').value === ''", "sent the second time")
    time.sleep(.2)
    check("sending twice shows one message", room.js(f"{ACTIVE}.filter(e => e.dataset.rawText === 'Sent twice').length") == 1)
    posts = room.js("__fake.calls.filter(c => c[2]?.text === 'Sent twice').map(c => c[2].client_id)")
    check("both tries carry the same number", len(posts) == 2 and len(set(posts)) == 1, posts)

    # Each channel keeps its own unsent text: nothing written for one shows up in another.
    box, pens = "document.querySelector('#input').value", "[...document.querySelectorAll('.channel-sidebar-row')].filter(r => r.querySelector('.tab-draft')).map(r => r.dataset.channel).join()"
    room.js("document.querySelector('#toasts')?.replaceChildren()")
    room.js(f"__fake.offline = true; document.querySelector('#input').value = 'late one'; sendMessage(); switchChannel('general'); document.querySelector('#input').value = 'private words'; 0")
    room.wait("/Not sent to #/.test(document.querySelector('#toasts').textContent)", "failed after leaving the channel")
    check("a late failure leaves the open channel's text alone", room.js(box) == "private words", room.js(box))
    check("the channel with unsent text is marked", room.js(pens) == KEY, room.js(pens))
    room.js(f"__fake.offline = false; switchChannel('{KEY}')")
    check("the failed text waits in its own channel", room.js(box) == "late one" and room.js(pens) == "general", room.js(box))
    put(room, "#input", "")
    room.js(f"document.querySelector('#message-{KEY}-301 .reply-btn').click()")
    put(room, "#input", "half a reply")
    room.js("switchChannel('general')")
    check("back to the private words, no reply", room.js(box) == "private words" and room.js("!replyingTo && !document.querySelector('#reply-preview')"))
    put(room, "#input", "")
    room.js(f"switchChannel('{KEY}')")
    check("text and reply are back", room.js(box) == "half a reply" and "MARKER hello" in room.js("document.querySelector('#reply-preview').textContent") and room.js(pens) == "")
    room.js("cancelReply()")
    put(room, "#input", "")
    room.js("window._setPendingChannelSwitch('notes'); ws.send(JSON.stringify({type: 'channel_create', name: 'notes'}))")
    room.wait("activeChannel === 'notes'", "own channel")
    put(room, "#input", "about notes")
    room.js("""(() => { document.querySelector('.channel-sidebar-row[data-channel="notes"] [title=Rename]').click();
        const i = document.querySelector('#channel-sidebar-list input'); i.value = 'plans'; i.parentElement.querySelector('.confirm-btn').click(); })()""")
    room.wait("activeChannel === 'plans'", "renamed")
    check("renaming keeps the text", room.js(box) == "about notes", room.js(box))
    room.js("switchChannel('general'); switchChannel('plans')")
    check("and it follows the new name", room.js(box) == "about notes", room.js(box))
    put(room, "#input", "")
    put(room, "#input", "for plans only")
    room.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'plans'}))")
    room.wait("activeChannel === 'general'", "deleted")
    check("text of a deleted channel does not move to another", room.js(box) == "", room.js(box))
    room.js(f"switchChannel('{KEY}')")

    room.js(f"document.querySelector('#message-{KEY}-301 .reply-btn').click()")
    check("reply preview", "MARKER hello" in room.js("document.querySelector('#reply-preview').textContent"))
    send(room, "A reply")
    room.wait(f"{ACTIVE}.at(-1).dataset.rawText === 'A reply'", "reply")
    check("the reply quotes its message and the preview closes", "MARKER hello" in last(room, "e.querySelector('.reply-quote').textContent") and room.js("!document.querySelector('#reply-preview') && !replyingTo"))
    put(room, "#input", "@a")
    mention = room.js("[...document.querySelectorAll('#mention-menu .mention-item')].map(i => i.querySelector('.mention-name').textContent + ':' + !!i.querySelector('.avatar'))")
    check("@ lists people, not agents that only their owner can ask", mention == ["asha:true", "Claude:true"], mention)
    put(room, "#input", "")

    # --- Using the host's agent: ask, wait, allowed, and the same "To:" rule as at home ---
    check("no note while the host shares no agents", not room.js("document.querySelector('#recipients-note').checkVisibility({visibilityProperty: true})"))
    room.js("__fake.access = [{id: 'a1', name: 'codex', label: 'Codex', state: 'none'}]; __fake.list()")
    hint = "document.querySelector('#shared-note-text')"
    shot(room, "members-hint")
    check("one available agent", "To use asha/codex, ask in Members." in room.js(hint + ".textContent"))
    room.js("window.firstHint=document.querySelector('#shared-note-text button'); __fake.list()")
    check("no repeated live update", room.js("firstHint.isConnected"))
    room.js("__fake.access.push({id:'a2',name:'nova',state:'none'}); __fake.list()")
    check("several agents", "other members’ agents" in room.js(hint + ".textContent"))
    room.call("Emulation.setDeviceMetricsOverride", width=360, height=740, deviceScaleFactor=1, mobile=False)
    check("Members fits narrow screen", room.js(hint + ".querySelector('button').getBoundingClientRect().right <= innerWidth"))
    room.call("Emulation.clearDeviceMetricsOverride")
    room.js("__fake.access.pop(); __fake.access[0].online=false; __fake.list()")
    check("offline agent", not room.js(hint + ".querySelector('button') !== null"))
    room.js("__fake.access[0].online=true; __fake.list()")
    to = lambda: room.js("document.querySelector('#recipients-names').textContent")
    check("not allowed yet: people only", room.js("document.querySelector('#recipients-note').checkVisibility({visibilityProperty: true})") and to() == "People only", to())
    send(room, "to people")
    room.wait(f"{ACTIVE}.at(-1).dataset.rawText === 'to people'", "sent without a tag")
    room.js("document.querySelector('#shared-note-text button').click()")
    row = "[...document.querySelectorAll('#members-dialog .member-row')].at(-1)"
    check("the host's agent with the host's name", room.js(f"{row}.innerText.replace(/\\s+/g, ' ').trim()") == "asha/codex Online Ask to use", room.js(f"{row}.innerText"))
    shot(room, "agent-ask-1280")
    room.js(f"{row}.querySelector('button').click()")
    room.wait(f"/Waiting for approval/.test({row}.innerText) && !{row}.querySelector('button')", "waiting")
    check("hint matches request state", "Waiting for asha to allow asha/codex." in room.js(hint + ".textContent"))
    shot(room, "agent-waiting-1280")
    room.js("__fake.access[0].state = 'declined'; __fake.list()")
    check("hint matches request state", "ask in Members." in room.js(hint + ".textContent"))
    check("declined: said, and can ask again", room.js(f"/Not allowed/.test({row}.innerText) && {row}.querySelector('button').textContent === 'Ask again'")
          and "did not allow asha/codex" in room.js("document.querySelector('#toasts').textContent"))
    room.js(f"{row}.querySelector('button').click()")
    room.wait(f"/Waiting for approval/.test({row}.innerText)", "waiting again")
    room.js("__fake.access = [{...__fake.access[0], state: 'allowed'}]; __fake.list()")
    check("allowed: green, and said", room.js(f"!!{row}.querySelector('.access-badge.allowed')") and "asha allowed you to use asha/codex" in room.js("document.querySelector('#toasts').textContent"))
    check("hint matches request state", "Members" not in room.js(hint + ".textContent"))
    shot(room, "agent-allowed-1280")
    room.js("document.querySelector('#members-dialog').close()")
    room.js("document.querySelector('#toasts')?.replaceChildren(); __fake.kept = __fake.access; __fake.access = []; __fake.list()")
    check("hint matches request state", "Members" not in room.js(hint + ".textContent"))
    check("taken out of the channel: said to who could use it", "You can no longer use asha/codex" in room.js("document.querySelector('#toasts').textContent") and to() == "People only", to())
    room.js("__fake.access = __fake.kept; __fake.list(); __fake.say(__fake.make(390, 'system', 'asha removed asha/codex from this channel', {kind: 'system', member_id: null}))")
    room.wait(f"document.querySelector('#message-{KEY}-390')?.classList.contains('system-msg')", "grey line")
    check("a grey line has no name, reply or copy", room.js(f"(e => !e.querySelector('button, .msg-sender, .avatar') && e.textContent.trim())(document.querySelector('#message-{KEY}-390'))") == "asha removed asha/codex from this channel")
    to_text = lambda text: room.js(f"(w => [Recipients.address({json.dumps(text)}, w), w.names.join()])(Recipients.current({json.dumps(text)}))")
    room.js("__fake.savedMembers = __fake.members; __fake.members = [__fake.members[0]]; __fake.access = []; __fake.list()")
    check("two people address the other member", to_text("hi") == ["@asha hi", ""], to_text("hi"))
    send(room, "pair greeting")
    room.wait(f"{ACTIVE}.at(-1).dataset.rawText === '@asha pair greeting'", "guest sends to host")
    room.js("__fake.members = __fake.savedMembers; __fake.access = __fake.kept; __fake.list()")
    check("no name: everyone, with the allowed agent", to() == "Everyone" and to_text("hi") == ["@all hi", "asha/codex"], [to(), to_text("hi")])
    check("a person tagged: no agent", to_text("@asha hi") == ["@asha hi", ""], to_text("@asha hi"))
    check("the agent tagged", to_text("@codex hi") == ["@codex hi", "asha/codex"], to_text("@codex hi"))
    check("the agent tagged with its owner", to_text("@Asha/codex hi") == ["@Asha/codex hi", "asha/codex"], to_text("@Asha/codex hi"))
    check("my own Codex is not the host's", to_text("@ben/codex hi") == ["@ben/codex hi", ""], to_text("@ben/codex hi"))
    picked = "(Recipients.address('hi', {kind: 'picked', names: ['asha/codex'], missing: []}))"
    check("a picked agent is tagged with its owner", room.js(picked) == "@asha/codex hi", room.js(picked))
    room.js("__fake.tags = false; __fake.list()")
    check("an older host gets the short tag", room.js(picked) == "@codex hi", room.js(picked))
    room.js("__fake.tags = true; __fake.list()")
    check("an agent not in this channel", "not here" in room.js("(document.querySelector('#input').value = '@claude hi', Recipients.render(), document.querySelector('#recipients-names').textContent)"))
    put(room, "#input", "@")
    check("@ lists the allowed agent", "asha/codex" in room.js("document.querySelector('#mention-menu').innerText"))
    send(room, "everyone please look")
    room.wait(f"{ACTIVE}.at(-1).dataset.rawText === '@all everyone please look'", "sent to everyone")
    room.js(f"document.querySelector('#message-{KEY}-301 .reply-btn').click()")
    check("a reply to a person is for that person", to() == "asha", to())
    room.js("cancelReply()")
    put(room, "#input", "")

    # --- The line below the newest message: who types, what agents do ---
    line = "document.querySelector('#activity-bar')"
    live = lambda typing, agents=(): room.js(f"__fake.push({{type: 'channel_live', channel: '{KEY}', typing: {json.dumps([{'member_id': n, 'name': n} for n in typing])}, agents: {json.dumps(list(agents))}}}); new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(1))))")
    for names, text in ((["asha"], "asha is typing…"), (["asha", "rohit"], "asha and rohit are typing…"), (["a1", "a2", "a3", "a4", "a5"], "5 people are typing…")):
        live(names)
        check(text, room.js(f"{line}.innerText.trim()") == text, room.js(f"{line}.innerText"))
    codex_at_work = {"owner_id": "owner", "owner": "asha", "name": "codex", "tag": "asha/codex", "activity": "tool:command", "since": time.time()}
    live(["asha"], [codex_at_work])
    check("an agent's work in the same line", "asha/codex" in room.js(f"{line}.innerText") and "Running a command" in room.js(f"{line}.innerText"), room.js(f"{line}.innerText"))
    room.js("document.querySelector('#timeline').scrollTo({top: 1e9, behavior: 'instant'})")
    place = room.js("(b => { const m = [...document.querySelectorAll('#messages > *')].at(-1).getBoundingClientRect(); return [b.top - m.bottom, document.querySelector('#timeline').getBoundingClientRect().bottom - b.bottom]; })(document.querySelector('#activity-bar').getBoundingClientRect())")
    check("right below the newest message", 0 <= place[0] < 24 and -1 <= place[1] <= 1, place)
    for width in (360, 1280):
        room.resize(width, 800)
        room.js("document.querySelector('#toasts')?.replaceChildren()")
        shot(room, f"live-line-{width}")
    room.js("document.querySelector('#timeline').scrollTo({top: 0, behavior: 'instant'})")
    check("in view while older messages are read", room.js(f"(b => !!document.elementFromPoint(b.left + 40, b.top + 15)?.closest('#activity-bar'))({line}.getBoundingClientRect())"))
    room.js("document.querySelector('#timeline').scrollTo({top: 1e9, behavior: 'instant'})")
    room.js("switchChannel('general')")
    time.sleep(.1)
    check("only in its own channel", room.js(f"{line}.hidden"))
    room.js(f"switchChannel('{KEY}')")
    height = "document.querySelector('#timeline').scrollHeight"
    time.sleep(.3)
    live(["asha"])
    before = room.js(height)
    live([])
    check("empty, and nothing moved", room.js(f"{line}.hidden") and room.js(height) == before)
    room.js("window.__said = []; (send => { ws.send = d => { const e = JSON.parse(d); if (e.type === 'typing') __said.push([e.channel, e.active]); else send.call(ws, d); }; })(ws.send)")
    put(room, "#input", "x")
    check("an older server is not told about typing", room.js("__said.length") == 0)
    put(room, "#input", "")
    room.js("__fake.live = true; __fake.list()")
    for text in ("h", "he", "hel"):
        put(room, "#input", text)
    check("typing is said once, not at every key", room.js("__said") == [[KEY, True]], room.js("__said"))
    put(room, "#input", "")
    check("and ends with an empty box", room.js("__said") == [[KEY, True], [KEY, False]], room.js("__said"))
    put(room, "#input", "/stop")
    check("a command is not typing", len(room.js("__said")) == 2)
    put(room, "#input", "hello")
    room.js("switchChannel('general')")
    time.sleep(.1)
    check("and ends in another channel", len(room.js("__said")) == 4 and room.js("__said")[-1] == [KEY, False], room.js("__said"))
    put(room, "#input", "private")
    check("a private channel says nothing", len(room.js("__said")) == 4)
    put(room, "#input", "")
    room.js(f"switchChannel('{KEY}')")
    put(room, "#input", "")
    room.js("delete ws.send; __fake.live = false; __fake.list()")

    # --- My own agents in a channel somebody else hosts ---
    room.js("""(() => { for (const n of ['claude', 'codex']) agentConfig[n] = {...agentConfig[n], state: 'active', label: n};
        __fake.mine = [{name: 'claude', label: 'Claude', added: false}, {name: 'codex', label: 'Codex', added: false}]; __fake.users = []; __fake.asks = []; __fake.list(); })()""")
    words = "document.querySelector('#members-dialog').innerText.replace(/\\s+/g, ' ')"
    press_in = lambda text: room.js(f"[...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === {text!r}).click()")
    asked = "document.querySelector('#ask-once').innerText"
    room.js("document.querySelector('#members-btn').click()")
    check("my agents are listed, and not in the channel", "Your agents" in room.js(words) and room.js("document.querySelectorAll('#members-dialog .add-agent').length") == 2, room.js(words))
    check("then other people's agents, then people", room.js("[...document.querySelectorAll('#members-dialog h3')].map(h => h.textContent).join()") == "Your agents,Other people’s agents,People")
    # A second session of an earlier day is still in the channel.
    room.js("__fake.mine.unshift({name: 'codex-2', label: 'codex-2', added: true, running: false}); __fake.list()")
    room.wait("document.querySelector('#members-dialog').innerText.includes('codex-2')", "old session listed")
    check("a stopped agent is in a grey list of its own", "ben/codex Not in this channel Add Not running ben/codex-2 Remove" in room.js(words) and room.js("document.querySelectorAll('.member-gone').length") == 1, room.js(words))
    shot(room, "stopped-agent-1280")
    room.js("document.querySelector('#members-dialog .member-gone button').click()")
    check("and can only be removed", "Remove ben/codex-2 from" in room.js(asked), room.js(asked))
    room.js("document.querySelector('#ask-once button').click()")
    room.js("__fake.mine.shift(); __fake.list()")
    room.wait("!document.querySelector('#members-dialog').innerText.includes('codex-2')", "old session gone")
    room.js("document.querySelector('#members-dialog .add-agent').click()")
    # The question is drawn after the list's answer: wait for it instead of reading it in the same moment.
    room.wait("(document.querySelector('#ask-once')?.innerText || '').includes('only if you trust the host')", "the question about the host", 200)
    check("adding one first says that the host is trusted", "only if you trust the host" in room.js(asked) and not room.js("__fake.mine[0].added"))
    shot(room, "guest-add-1280")
    room.js("document.querySelector('#ask-once .review-main').click()")
    room.wait("!!document.querySelector('#members-dialog [data-manage=claude]')", "my agent added")
    check("nobody else can use it yet", "ben/claude Only you can use it" in room.js(words), room.js(words))
    room.js("document.querySelector('#members-dialog').close(); __fake.asks = [{id: 'q1', member_id: 'owner', member: 'asha', agent_id: 'b1', agent: 'ben/claude'}]; __fake.list()")
    bar = "document.querySelector('#agent-requests')"
    check("the host asks me for my agent", "asha wants to use ben/claude in #general" in room.js(f"{bar}.innerText"), room.js(f"{bar}.innerText"))
    shot(room, "guest-asked-1280")
    room.js(f"{bar}.querySelector('.accept').click()")
    room.wait(f"{bar}.hidden", "answered")
    both = lambda text: room.js(f"(w => [Recipients.address({json.dumps(text)}, w), w.names.join()])(Recipients.current({json.dumps(text)}))")
    check("everyone: my agent and the allowed one", both("hi") == ["@all hi", "claude,asha/codex"], both("hi"))
    for text, names in (("@claude hi", "claude"), ("@ben/claude hi", "claude"), ("@codex hi", "asha/codex"), ("@asha/codex and @ben/claude", "asha/codex,claude"), ("@asha/claude hi", "")):
        check(f"who gets {text}", both(text) == [text, names], both(text))
    check("my agent is tagged with my name", room.js("Recipients.address('hi', {kind: 'picked', names: ['claude'], missing: []})") == "@ben/claude hi")
    put(room, "#input", "@")
    menu = room.js("document.querySelector('#mention-menu').innerText")
    check("@ lists both", "ben/claude" in menu and "asha/codex" in menu, menu)
    put(room, "#input", "")
    room.js("__fake.say(__fake.make(391, 'claude', 'Done', {kind: 'agent', member_id: 'm-me', owner_member_id: 'm-me', owner: 'ben'})); __fake.say(__fake.make(392, 'claude', 'Old one', {kind: 'agent', member_id: 'm-gone', owner_member_id: 'm-gone', owner: 'rohit'}))")
    names = [room.js(f"document.querySelector('#message-{KEY}-{n} .bubble-header').textContent.trim().split(/\\s|\\d/)[0]") for n in (391, 392)]
    check("each agent has its owner's name, also after the owner left", names == ["ben/claude", "rohit/claude"], names)
    room.js(f"document.querySelector('#message-{KEY}-391 .reply-btn').click()")
    check("a reply to my agent is for my agent", to() == "ben/claude", to())
    room.js("cancelReply(); __fake.access = __fake.access.map(a => ({...a, online: false})); __fake.list()")
    check("offline: not asked, and said", both("hi")[1] == "claude" and "asha/codex is offline" in room.js("(w => Recipients.describe(w).more)(Recipients.current('@asha/codex hi'))"))
    room.js("document.querySelector('#members-btn').click()")
    check("offline in the members list", "asha/codex Offline" in room.js(words), room.js(words))
    check("the host can use my agent", "1 person can use it" in room.js(words) and "Can use your agents (1)" in room.js(words), room.js(words))
    for width in (360, 1280):
        room.resize(width, 800)
        shot(room, f"guest-members-{width}")
    room.js("document.querySelector('#members-dialog [data-manage=claude]').click()")
    press_in("Remove from channel")
    room.js("document.querySelector('#ask-once .review-main').click()")
    room.wait("document.querySelectorAll('#members-dialog .add-agent').length === 2", "my agent is out")
    room.js("document.querySelector('#members-dialog').close()")
    check("and not asked any more", both("hi")[1] == "", both("hi"))
    # Membership changes from another window while the composer still has focus.
    room.js("__fake.mine[0].added = true; __fake.list()")
    put(room, "#input", "@")
    offered = "[...document.querySelectorAll('#mention-menu:not(.hidden) .mention-item')].map(i => i.dataset.name)"
    check("my agent appears in the open menu", "ben/claude" in room.js(offered), room.js(offered))
    for added in (False, True, False):
        room.js(f"__fake.mine[0].added = {json.dumps(added)}; __fake.list()")
        names = room.js(offered)
        check(f"open @ menu follows membership without another keypress ({added})",
              "asha" in names and names.count("ben/claude") == int(added), names)
    put(room, "#input", "")
    room.js("__fake.mine = __fake.users = __fake.asks = undefined; __fake.access = undefined; delete agentConfig.codex; __fake.list()")

    # --- Files ---
    room.js("""(() => { const pick = document.querySelector('#attach-file'); pick.click = () => { const d = new DataTransfer();
        for (const n of ['one.png', 'two.png']) d.items.add(new File(['x'], n, {type: 'image/png'})); Object.defineProperty(pick, 'files', {value: d.files, configurable: true}); pick.onchange(); };
        document.querySelector('#attach-btn').click(); })()""")
    room.wait("pendingAttachments.length === 2", "two files picked")
    room.wait("[...document.querySelectorAll('#attachments img')].every(i => i.src.startsWith('blob:'))", "previews")
    room.js("__fake.offline = true")
    room.js(f"document.querySelector('#message-{KEY}-301 .reply-btn').click()")
    send(room, "Two files")
    room.wait("/^Not sent/.test(document.querySelector('#attachment-status').textContent)", "files not sent")
    check("files, text and reply are back", room.js("pendingAttachments.length === 2 && document.querySelectorAll('#attachments img').length === 2 && document.querySelector('#input').value === 'Two files' && !!replyingTo && !!document.querySelector('#reply-preview')"))
    room.js("__fake.offline = false; cancelReply()")
    send(room, "Two files")
    send(room, "no file with this one")
    room.wait(f"{ACTIVE}.at(-1).dataset.rawText === 'no file with this one'", "next message")
    check("a quick next message doesn't take the files along", room.js("!('file_ids' in __fake.calls.findLast(c => c[2]?.text === 'no file with this one')[2])"))
    room.js(f"{ACTIVE}.at(-1).remove()")
    room.wait(f"{ACTIVE}.at(-1).querySelectorAll('.msg-attachments img[src^=\"blob:\"]').length === 2", "files shown")
    check("file numbers were sent", room.js("__fake.calls.findLast(c => c[2]?.text === 'Two files')[2].file_ids.length") == 2)
    last(room, "e.querySelector('.msg-attachments img').click()")
    room.wait("document.querySelector('#image-modal img')?.src.startsWith('blob:')", "picture opens large")
    room.js("closeImageModal()")

    # --- Unsent text survives a reload, each in its own channel ---
    room.js("cancelReply()")
    put(room, "#input", "half written for asha")
    room.js("switchChannel('general')")
    put(room, "#input", "half written at home")
    room.js("window.__old = true")
    room.call("Page.reload")
    room.wait("!window.__old && typeof activeChannel !== 'undefined' && document.querySelector('#input')?.value === 'half written at home' && activeChannel === 'general'", "text is back after a reload", 400)
    room.wait(f"Shared.is('{KEY}')", "joined channel back")
    room.js(f"switchChannel('{KEY}')")
    check("and so is the other channel's", room.js(box) == "half written for asha", room.js(box))
    put(room, "#input", "")
    room.js("switchChannel('general')")
    put(room, "#input", "")
    room.js(f"switchChannel('{KEY}')")
    room.wait(f"{ACTIVE}.length > 5", "messages again")

    # --- Search and members ---
    # A host with the search engine is asked through the shared search bar; an older host falls back to the messages on the page.
    room.js("LocalSearch.open()")
    # Wait for the host's answer: results or a count in the bar, or the bar gone because the host can't search for members.
    room.wait("!document.querySelector('#local-search .fb-text') || !!document.querySelector('#local-search .fb-row')", "the host's answer", 100)
    if room.js("!!document.querySelector('#local-search .fb-text')"):
        put(room, "#local-search .fb-text", "marker")
        room.wait("[...document.querySelectorAll('#local-search .fb-row')].some(r => r.innerText.toLowerCase().includes('marker'))", "search finds messages through the host", 100)
        check("search finds messages through the host", True)
        room.js("document.querySelector('#local-search').close()")
    else:
        room.js("document.querySelector('#local-search [name=q]').value = 'marker'; document.querySelector('#local-search form').requestSubmit()")
        check("search finds messages on the page", "of 1 in loaded messages" in room.js("document.querySelector('#local-search p').textContent") and not room.js("document.querySelector('#local-search details').checkVisibility({visibilityProperty: true})"))
        room.js("document.querySelector('#local-search section button').click()")
    room.js("document.querySelector('#members-btn').click()")
    listed = room.js("document.querySelector('#members-dialog').innerText")
    check("members: people, then agents with their owner", listed.index("ben") < listed.index("asha") < listed.index("Claude") < listed.lower().index("asha/codex") and "Remove" not in listed, listed)
    shot(room, "members-joined-1280")
    room.js("document.querySelector('#members-dialog').close()")

    # --- Nothing of the channel is saved here ---
    saved = room.js("""(async () => JSON.stringify([{...localStorage}, await indexedDB.databases(), await caches.keys(), document.cookie]))()""")
    check("nothing from the host is saved on this computer", not any(w in saved for w in ("MARKER", "asha", "Codex", "photo", "Hello", "The build")) and json.loads(saved)[1:3] == [[], []], saved)
    ready(room)
    room.wait(f"activeChannel === '{KEY}' && {ACTIVE}.length > 90", "still open after a reload, read from the host again")

    # --- Unread, removal, leaving ---
    room.js("switchChannel('general')")
    room.js("__fake.say(__fake.make(500, 'asha', 'While you were away'))")
    check("unread count on the joined tab only", room.js("[...document.querySelectorAll('.channel-tab')].map(t => t.querySelector('.channel-unread-dot')?.textContent || '').join()") == ",1")
    check("local composer is back", room.js("document.querySelector('#schedule-btn').checkVisibility({visibilityProperty: true}) && document.querySelector('#shared-note').hidden && /Type a message/.test(document.querySelector('#input').placeholder)"))
    room.js(f"switchChannel('{KEY}')")
    check("unread message is there", last(room) == "While you were away")
    room.js(f"__fake.push({{type: 'shared_removed', key: '{KEY}', ids: [500]}})")
    check("a deleted message goes away", last(room) != "While you were away")
    room.js("__fake.status = 'removed'; __fake.list()")
    check("removed: said, box closed, messages gone", room.js(
        f"/Access ended by/.test(document.querySelector('#shared-note').innerText) && document.querySelector('#input').disabled && {ACTIVE}.length === 0"))
    shot(room, "removed-1280")
    room.js("document.querySelector('#shared-forget').click()")
    room.wait(f"activeChannel === 'general' && !document.querySelector('.channel-tab[data-channel=\"{KEY}\"]') && !document.querySelector('#input').disabled", "gone from the list")
    room.js(f"__fake.status = 'live'; __fake.joined = true; __fake.list(); switchChannel('{KEY}'); __fake.offline = true; document.querySelector('#members-btn').click()")
    room.js("[...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === 'Leave channel').click()")
    room.js("document.querySelector('#ask-once .review-main').click()")
    room.wait("document.querySelector('#ask-once .review-main')?.textContent === 'Leave anyway'", "leave while the host is away")
    room.js("document.querySelector('#ask-once .review-main').click()")
    room.wait("activeChannel === 'general' && !document.querySelector('#members-dialog').open", "left")
    room.js("__fake.offline = false")

    # --- Hosting ---
    room.js("document.querySelector('#members-btn').click()")
    check("general explains itself", "#general stays private" in room.js("document.querySelector('#members-dialog').innerText") and not room.js("document.querySelector('#invite-btn').checkVisibility({visibilityProperty: true})"))
    check("the members window makes no channels", not room.js("!!document.querySelector('#members-dialog .primary')"))
    room.js("document.querySelector('#members-dialog').close(); [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(room, "#new-shared-dialog input", "launch")
    check("no agent is ticked", room.js("[...document.querySelectorAll('#new-shared-dialog .choose-agents input')].map(t => t.value + t.checked).join()") == "claudefalse")
    room.js("document.querySelector('#new-shared-dialog .choose-agents input').click()")
    for width in (360, 1280):
        room.resize(width, 800)
        check(f"tick box and name side by side at {width}px", room.js("(r => r.querySelector('input').offsetWidth < 24 && r.offsetHeight < 50)(document.querySelector('#new-shared-dialog .choose-agents label'))"))
        shot(room, f"new-shared-{width}")
    press(room, "Enter", 13)
    room.wait("activeChannel === 'launch' && !!document.querySelector('#invite-dialog')", "new shared channel")
    check("agents chosen while making the channel are not asked again", not room.js("!!document.querySelector('#invite-dialog .choose-agents')"))
    room.js("ws.send(JSON.stringify({type: 'message', text: 'Private, before sharing', channel: 'launch'}))")
    room.wait("[...document.querySelectorAll('#messages .message')].some(e => e.dataset.rawText === 'Private, before sharing')", "older message")
    room.js(f"__fake.sharedFrom = Number({ACTIVE}.at(-1).dataset.id) + 1")
    words = room.js("document.querySelector('#invite-dialog').innerText")
    check("first share says what people will see", "from the first invitation on, also if they join later" in words and "Works once, for 15 minutes." in words, words)
    room.js("document.querySelector('#invite-dialog .primary').click()")
    check("a username is needed first", "Choose a username first" in room.js("document.querySelector('#invite-dialog').innerText") and room.js("__fake.invites.length") == 0)
    put(room, "#invite-dialog input", "User")
    room.js("document.querySelector('#invite-dialog .primary').click()")
    check("the default name is refused with its own reason", "is the default name" in room.js("document.querySelector('#invite-dialog').innerText") and room.js("__fake.invites.length") == 0)
    put(room, "#invite-dialog input", "maya")
    room.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }; document.querySelector('#invite-dialog .primary').click()")
    room.wait("/secret1$/.test(window.__copied)", "invite copied")
    room.wait("username === 'maya' && /Open invites/.test(document.querySelector('#invite-dialog').innerText)", "username kept, invite listed")
    shot(room, "invite-1280")
    check("only the ticked agent is sent with the first invite", room.js("JSON.stringify(__fake.calls.find(c => c[0] === 'POST' && /invites$/.test(c[1]))[2].agents)") == '["claude"]')
    words = room.js("document.querySelector('#invite-dialog').innerText.toLowerCase()")
    check("nothing technical in the words", not any(w in words for w in ("port", "token", "bridge", "loopback", "127.0.0.1", "192.168", "8311")), words)
    room.js("document.querySelector('#invite-dialog .invite-help summary').click()")
    check("firewall help: one command, only for the own network", "sudo ufw allow proto tcp from 192.168.1.0/24 to any port 8311" in room.js("document.querySelector('#invite-dialog .invite-help').innerText"))
    for width in (1280, 360):
        room.resize(width, 800)
        time.sleep(.2)
        check(f"the command stays inside the window at {width}px", room.js("(d => d.scrollWidth <= d.clientWidth)(document.querySelector('#invite-dialog'))"))
        shot(room, f"invite-help-{width}")
    room.resize(1280, 800)
    room.js("document.querySelector('#invite-dialog .invite-limits button').click()")
    room.js("(s => { s[0].value = '5'; s[1].value = '86400'; s[0].onchange(); document.querySelector('#invite-dialog .primary').click(); })(document.querySelectorAll('#invite-dialog select'))")
    room.wait("/secret2$/.test(__copied)", "second invite")
    check("chosen limits are sent", room.js("(({client_id, ...sent}) => [JSON.stringify(sent), /^[0-9a-f]{32}$/.test(client_id)])(__fake.calls.findLast(c => c[0] === 'POST' && /invites$/.test(c[1]))[2])") == ['{"uses":5,"expires_in":86400}', True])
    room.wait("document.querySelectorAll('#invite-dialog .member-row').length === 2", "two open invites")
    room.js("__fake.refuseCancel = true; document.querySelector('#invite-dialog .member-row button').click()")
    room.wait("document.querySelector('#invite-dialog').textContent.includes('Invite unavailable')", "refused")
    check("failed cancellation keeps both invites", room.js("document.querySelectorAll('#invite-dialog .member-row').length === 2"))
    room.js("__fake.refuseCancel = false; __fake.holdList = true; document.querySelector('#invite-dialog .member-row button').click()")
    room.wait("!!__fake.releaseList", "refresh waiting after confirmed cancellation")
    room.wait("document.querySelectorAll('#invite-dialog .member-row').length === 1 && !document.querySelector('#toasts .loading-spinner')",
              "cancel completes before list refresh")
    room.js("__fake.holdList = false; document.querySelector('#invite-dialog .member-row button').click()")
    room.wait("!document.querySelector('#invite-dialog .member-row') && __fake.invites.length === 0", "both cancelled")
    room.js("__fake.releaseList()")
    room.js("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
    check("an older answer cannot restore a cancelled invite", not room.js("!!document.querySelector('#invite-dialog .member-row')"))
    room.js("document.querySelector('#invite-dialog').close()")
    room.wait("document.querySelector('#invite-btn').checkVisibility({visibilityProperty: true})", "Invite button on a shared channel")
    room.js("""__fake.hosted.launch.members.push({member_id: 'g1', name: 'asha', role: 'member', agents: []});
        __fake.push({type: 'message', data: {id: 9001, sender: 'asha', text: 'Hi from outside', type: 'chat', channel: 'launch', time: '10:00:00', timestamp: Date.now() / 1000, origin: 'guest', member_id: 'g1', metadata: {asked: []}}})""")
    room.wait("document.querySelector('#members-count').textContent === '3'", "guest counted")
    check("a guest on the host's page: badge, letter, no role or Ask buttons", room.js(
        "(e => !!e.querySelector('.away-badge') && e.querySelector('.person-avatar').textContent === 'A' && !e.querySelector('.bubble-role, .ask-line'))(document.getElementById('message-9001'))"))
    check("Shared from here sits between older and shared messages", room.js(
        "(l => l.previousElementSibling.dataset.rawText === 'Private, before sharing' && l.nextElementSibling.dataset.id === '9001' && l.checkVisibility({visibilityProperty: true}))(document.querySelector('.shared-from'))"))
    shot(room, "host-1280")

    # --- The host writes to a person: no @all in front, no agent asked (two agents run in this test) ---
    room.js("agentConfig.claude = {...agentConfig.claude, state: 'active', label: 'Claude'}; agentConfig.codex = {...agentConfig.codex, state: 'active', label: 'Codex'}; Recipients.agentsChanged(); 0")
    to_here = "Recipients.current('hello').names.join()"
    check("an agent that was not ticked is not asked", room.js(to_here) == "claude", room.js(to_here))
    put(room, "#input", "@")
    check("nor offered with @", room.js("[...document.querySelectorAll('#mention-menu .mention-item')].map(i => i.dataset.name).join()") == "asha,maya/claude,all agents", room.js("document.querySelector('#mention-menu').innerText"))
    put(room, "#input", "")
    room.js("document.querySelector('#members-btn').click()")
    check("my agents come first, the other one can be added", room.js("document.querySelector('#members-dialog .members-list').innerText.replace(/\\s+/g, ' ')").startswith("Your agents maya/claude Only you can use it Manage Remove maya/codex Not in this channel Add People"), room.js("document.querySelector('#members-dialog').innerText"))
    room.js("document.querySelector('#members-dialog .add-agent').click()")
    room.wait("!document.querySelector('#members-dialog .add-agent')", "added")
    room.js("document.querySelector('#members-dialog').close()")
    who = lambda text: room.js(f"(w => [Recipients.address({json.dumps(text)}, w), !!w.note, w.names.join()])(Recipients.current({json.dumps(text)}))")
    check("no name: everyone", who("hello") == ["@all hello", False, "claude,codex"], who("hello"))
    for text in ("@asha hows you ?", "hi @Asha, thanks", "(@asha)"):
        check(f"only a person tagged: {text}", who(text) == [text, True, ""], who(text))
    check("my agent with my name in front", who("@maya/claude look") == ["@maya/claude look", False, "claude"], who("@maya/claude look"))
    check("a guest's agent with the same name is not mine", who("@asha/claude look") == ["@asha/claude look", True, ""], who("@asha/claude look"))
    put(room, "#input", "@maya/cl")
    check("@ finds owner/agent", room.js("[...document.querySelectorAll('#mention-menu .mention-item')].map(i => i.dataset.name).join()") == "maya/claude")
    check("my agents are listed with my name", all(f"maya/{a}" in room.js("[document.querySelector('#members-btn').click(), document.querySelector('#members-dialog').innerText][1]") for a in ("claude", "codex")))
    room.js("document.querySelector('#members-dialog').close()")
    room.js("""__fake.push({type: 'message', data: {id: 9002, sender: 'claude', text: 'For @maya/claude and @asha/claude', type: 'chat', channel: 'launch', time: '10:01:00', timestamp: Date.now() / 1000}})""")
    name9002 = "document.querySelector('#message-9002 .msg-owner').textContent + document.querySelector('#message-9002 .msg-sender').textContent"
    room.wait("!!document.querySelector('#message-9002')", "agent message")
    check("my agent's message carries my name", room.js(name9002) == "maya/claude", room.js(name9002))
    check("whole tags are coloured", room.js("[...document.querySelectorAll('#message-9002 .mention')].map(m => m.textContent).join()") == "@maya/claude,@asha/claude")
    room.js("document.querySelector('#message-9002 .reply-btn').click()")
    check("a reply names and tags it so", "maya/claude" in room.js("document.querySelector('#reply-preview').textContent") and who("yes") == ["@maya/claude yes", False, "claude"], who("yes"))
    room.js("cancelReply(); switchChannel('general')")
    check("a private channel keeps the short name", room.js("Shared.agentName('claude') + ' ' + Shared.agentTag('claude')") == "claude claude")
    room.js("switchChannel('launch')")
    check("person and agent: only that agent", who("@asha @claude look") == ["@asha @claude look", False, "claude"], who("@asha @claude look"))
    check("person and @all: everyone", who("@asha @all look") == ["@asha @all look", False, "claude,codex"], who("@asha @all look"))
    for text in ("@ashaben hi", "mail ben@asha.com", "asha hi"):
        check(f"not a tag of asha: {text}", who(text)[0] == "@all " + text, who(text))
    put(room, "#input", "@asha hows you ?")
    check("the person is known", room.js("document.querySelector('#recipients-names').textContent") == "asha" and "no agent is asked" in room.js("document.querySelector('#recipients-note').title"))
    check("a person can't be scheduled", room.js("scheduleTargets('@asha hi').size") == 0)
    shot(room, "host-person-1280")

    # --- A member asks to use an agent of this computer ---
    put(room, "#input", "")
    ask_host = "Object.assign(__fake.hosted.launch, {requests: [{id: 'r1', member_id: 'g1', member: 'asha', agent_id: 'a1', agent: 'Claude'}], access: []}); __fake.push({type: 'sharing_changed', channel: 'launch'})"
    room.js("switchChannel('general')")
    room.js(ask_host)
    room.wait("document.querySelector('#agent-requests').checkVisibility({visibilityProperty: true})", "request shown in another channel too")
    words = room.js("document.querySelector('#agent-requests').innerText")
    check("who wants what, where", "asha wants to use Claude in #launch" in words and "accept only people you trust" in words, words)
    for width, height in ((1280, 800), (360, 740)):
        room.resize(width, height)
        time.sleep(.2)
        check(f"request fits at {width}px", room.js("(e => e.scrollWidth <= e.clientWidth && document.documentElement.scrollWidth <= innerWidth)(document.querySelector('#agent-requests'))"))
        shot(room, f"agent-request-{width}")
    room.resize(1280, 800)
    room.js("__fake.refuse = true; document.querySelector('#agent-requests .accept').click()")
    room.wait("/Asha left/.test(document.querySelector('#agent-requests').innerText) && !document.querySelector('#agent-requests .accept').disabled", "a problem is shown, and can be tried again")
    room.js("__fake.refuse = false; document.querySelector('#agent-requests .accept').click()")
    room.wait("!document.querySelector('#agent-requests').checkVisibility({visibilityProperty: true})", "answered")
    check("the answer was sent", room.js("JSON.stringify(__fake.calls.findLast(c => /decide$/.test(c[1]))[2])") == '{"id":"r1","allow":true}')
    room.js("switchChannel('launch'); document.querySelector('#members-btn').click()")
    manage = "document.querySelector('#members-dialog [data-manage=claude]')"
    check("the agent says how many, the person says which", room.js("document.querySelector('#members-dialog .members-list').innerText.replace(/\\s+/g, ' ')").startswith("Your agents maya/claude 1 person can use it Manage Remove maya/codex Only you can use it Manage Remove Can use your agents (1) A asha Can use claude Remove Everyone else"), room.js("document.querySelector('#members-dialog').innerText"))
    room.js(f"{manage}.focus(); {manage}.click()")
    stop = "[...document.querySelectorAll('#members-dialog .agent-users button')].find(b => b.textContent === 'Stop')"
    check("Manage shows who, and keeps the focus", room.js(f"{stop}?.getAttribute('aria-label')") == "Stop asha using maya/claude" and room.js(f"document.activeElement === {manage}"))
    for width, height in ((360, 740), (1280, 800)):
        room.resize(width, height)
        time.sleep(.2)
        check(f"members fit at {width}px", room.js("(e => e.scrollWidth <= e.clientWidth)(document.querySelector('#members-dialog'))"))
        shot(room, f"agent-manage-{width}")
    # With many people: those who can use my agents are above the rest.
    room.js("""(h => { for (let i = 0; i < 120; i++) h.members.push({member_id: 'x' + i, name: 'person-' + String(i).padStart(3, '0'), role: 'member', agents: []});
        h.access.push(...['x77', 'x99'].map(m => ({member_id: m, agent_id: 'a1', agent: 'Claude', agent_name: 'claude'}))); __fake.push({type: 'sharing_changed', channel: 'launch'}); })(__fake.hosted.launch)""")
    room.wait("/3 people can use it/.test(document.querySelector('#members-dialog').innerText)", "a full channel")
    shown = room.js("document.querySelector('#members-dialog .members-list').innerText")
    check("who can use them comes before the others", "Can use your agents (3)" in shown and shown.rindex("person-077") < shown.index("Everyone else") < shown.index("person-000"), shown[:600])
    shot(room, "members-many-1280")
    put(room, "#members-dialog .members-find", "person-099")
    check("search finds one person", room.js("[...document.querySelectorAll('#members-dialog .members-list > .member-row .member-name')].map(e => e.textContent).join()") == "person-099")
    put(room, "#members-dialog .members-find", "")
    room.js("(h => { h.members = h.members.filter(m => !/^x/.test(m.member_id)); h.access = h.access.filter(a => a.member_id === 'g1'); __fake.push({type: 'sharing_changed', channel: 'launch'}); })(__fake.hosted.launch)")
    room.wait("/1 person can use it/.test(document.querySelector('#members-dialog').innerText)", "small again")
    shot(room, "agent-access-1280")
    room.js(f"{stop}.click()")
    room.wait(f"!{stop}", "taken back")
    drop = "[...document.querySelectorAll('#members-dialog .agent-users button')].find(b => b.textContent === 'Remove from channel')"
    room.js(f"{drop}.click()")
    check("removing an agent asks first", room.js("document.activeElement.textContent === 'Cancel' && /Remove maya.claude from #launch/.test(document.querySelector('#ask-once').innerText)") and room.js("__fake.hosted.launch.agents[0].added"))
    shot(room, "agent-remove-1280")
    room.js("document.querySelector('#ask-once .review-main').click()")
    room.wait("/maya.claude\\s+Not in this channel/.test(document.querySelector('#members-dialog').innerText)", "agent out of the channel")
    room.wait("Recipients.current('hello').names.join() === 'codex'", "not asked any more")
    room.js("document.querySelector('#members-dialog .add-agent').click()")
    room.wait("!document.querySelector('#members-dialog .add-agent')", "back in")
    room.js("document.querySelector('#members-dialog').close()")
    put(room, "#input", "@asha hows you ?")
    send(room, "@asha hows you ?")
    room.wait(f"{ACTIVE}.at(-1).dataset.rawText === '@asha hows you ?'", "sent as typed")
    check("no Ask buttons under it", not last(room, "!!e.querySelector('.ask-line')"))
    room.js("document.querySelector('#message-9001 .reply-btn').click()")
    check("a reply to a person is for that person", who("fine") == ["fine", True, ""] and room.js("document.querySelector('#recipients-names').textContent") == "asha", who("fine"))
    check("and that is said", room.js("document.querySelector('#recipients-note').checkVisibility({visibilityProperty: true})"))
    shot(room, "host-reply-person-1280")
    check("a name in the reply still asks an agent", who("@claude fine")[2] == "claude", who("@claude fine"))
    room.js("cancelReply()")
    check("after the reply: everyone again", who("hello")[0] == "@all hello")
    put(room, "#input", "")
    room.js("document.querySelector('#members-btn').click()")
    room.js("document.querySelector('#members-dialog [aria-label=\"Remove asha\"]').click()")
    check("removing asks first, with focus on Cancel", room.js("document.activeElement.textContent === 'Cancel' && __fake.hosted.launch.members.length") == 2)
    room.js("document.querySelector('#ask-once .review-main').click()")
    room.wait("__fake.hosted.launch.members.length === 1 && !/asha/.test(document.querySelector('#members-dialog').innerText)", "removed")
    room.js("document.querySelector('#members-dialog').close()")
    room.js("uploadFiles([new File(['x'], 'h.png', {type: 'image/png'})])")
    room.wait("pendingAttachments[0]?.url.startsWith('/api/sharing/launch/files/')", "host's file goes to the shared store")
    room.js("switchChannel('general')")
    check("a file stays with its channel", room.js("pendingAttachments.length === 0 && !document.querySelector('#attachments').children.length"))
    room.js("switchChannel('launch')")
    check("and is there again on return", room.js("pendingAttachments.length === 1 && document.querySelector('#attachments').children.length === 1"))
    # A channel can become shared, or stop being, while a file waits: that file is still refused.
    room.js("window.__kept = pendingAttachments; clearAttachments(); switchChannel('general'); pendingAttachments = __kept; renderAttachments()")
    send(room, "wrong place")
    check("a file of one channel is not sent in another", "added for another channel" in room.js("document.querySelector('#attachment-status').textContent"))
    room.js("clearAttachments(); document.querySelector('#input').value = ''")

    # --- The paperclip in a normal channel, and the own picture (real routes) ---
    room.js("uploadFiles([new File(['plain'], 'note.txt', {type: 'text/plain'})])")
    room.wait("pendingAttachments[0]?.url.startsWith('/uploads/')", "normal upload")
    room.js("clearAttachments()")
    room.js("toggleSettings()")
    room.js("""(async () => { const c = document.createElement('canvas'); c.width = 900; c.height = 500; const x = c.getContext('2d');
        for (let i = 0; i < 4500; i++) { x.fillStyle = `hsl(${i * 47 % 360} 80% ${20 + i % 60}%)`; x.fillRect(i * 37 % 900, i * 91 % 500, 9, 9); }
        await People.choose(new File([await new Promise(r => c.toBlob(r, 'image/jpeg'))], 'me.jpg', {type: 'image/jpeg'})); })()""")
    room.wait("document.querySelector('#picture-preview img')?.naturalWidth === 128", "picture preview")
    saved_picture = (room.tmp / "data" / "profile" / "avatar.png").read_bytes()
    check("picture saved small", len(saved_picture) < 65536 and saved_picture[:4] == b"\x89PNG", len(saved_picture))
    shot(room, "picture-1280")
    room.js("People.choose(new File(['<svg xmlns=\"http://www.w3.org/2000/svg\"/>'], 'x.svg', {type: 'image/svg+xml'}))")
    room.wait("/can’t be used/.test(document.querySelector('#picture-status').textContent)", "svg refused")
    room.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    check("own picture in the line above the chat", room.js("!!document.querySelector('#members-faces .person-avatar img')"))
    errors = room.js("window.__errors")
    check("no page errors so far", not errors, errors)
    ready(room)
    room.wait("!!document.querySelector('#members-faces .person-avatar img')", "still there after a reload")
    room.js("toggleSettings(); document.querySelector('#picture-remove').click()")
    room.wait("document.querySelector('#picture-preview').textContent === 'M' && document.querySelector('#picture-remove').hidden", "letter again after Remove")
    check("the file is gone", not (room.tmp / "data" / "profile" / "avatar.png").exists())
    room.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

    # --- Six themes, narrow and wide ---
    room.js(f"__fake.joined = true; __fake.members[1].name = 'a-rather-long-username-32-letter'; __fake.list(); switchChannel('{KEY}')")
    room.wait(f"{ACTIVE}.length > 90", "joined again")
    for width, height in ((1280, 800), (360, 740)):
        room.resize(width, height)
        time.sleep(.3)
        for look in THEMES:
            theme(room, look)
            for state, opener in (("chat", "0"), ("members", "document.querySelector('#members-btn').click()"),
                                  ("menu", "[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()"),
                                  ("join", "[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")):
                room.js(opener)
                if state == "join":
                    put(room, "#join-dialog input", "http://127.0.0.1:9/#good")
                    room.wait("document.querySelectorAll('#join-dialog input')[1].checkVisibility({visibilityProperty: true})", "preview")
                    put(room, name, "asha")
                    room.wait("/already used/.test(document.querySelector('#join-dialog').textContent)", "taken")
                time.sleep(.1)
                found = room.js(CONTRAST)
                assert found["seen"] and not found["bad"], f"{look} {width} {state}: {found}"
                wide = room.js("""[document.documentElement.scrollWidth - innerWidth, document.querySelector('#timeline').scrollWidth - document.querySelector('#timeline').clientWidth,
                    ...[...document.querySelectorAll('#channel-head > *, #input-row > *, dialog[open], #channel-add-menu')].filter(e => e.checkVisibility({visibilityProperty: true})).map(e => Math.round(e.getBoundingClientRect().right - innerWidth))]""")
                assert max(wide) <= 0, f"{look} {width} {state} too wide: {wide}"
                if look in ("default", "light", "nord"):
                    shot(room, f"{state}-{look}-{width}")
                room.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); document.querySelector('#channel-add-menu')?.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
        print("ok: six themes at", width, flush=True)
    room.js("switchChannel('general')")
    shot(room, "own-channel-360")
    errors = room.js("window.__errors")
    check("no page errors", not errors, errors)
print("shared_channels: all passed")
