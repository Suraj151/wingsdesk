"""Jobs and rules of shared channels, in the same panels as the workspace's own. The server's side is a stand-in here.

Run: ../../.tools/desktop-qt/bin/python channel_work.py [--shots FOLDER]
"""
import base64
import json
import sys
import time
from pathlib import Path

from panel_tools import GO
from live_harness import LiveRoom

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
FAKE = r"""
(() => {
  const real = window.fetch, reply = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), {status, headers: {'Content-Type': 'application/json'}}));
  const now = Date.now() / 1000;
  const F = window.__work = {calls: [], down: false, refuse: null, boards: {
    launch: {version: 1, me: 'owner', can_approve: true, jobs: [], rules: []},
    design: {version: 1, me: 'owner', can_approve: true, jobs: [], rules: []}}};
  F.job = (channel, id, title, more = {}) => F.boards[channel].jobs.push({id, title, body: '', status: 'open', assignee: '', created_by: 'asha', creator_id: 'm1', created_at: now, updated_at: now, sort_order: id, messages: [], ...more});
  F.news = channel => { F.boards[channel].version++; Hub.emit('channel_work', {type: 'channel_work', channel, version: F.boards[channel].version}); };
  window.fetch = (url, options = {}) => {
    const path = String(url).split('?')[0], method = options.method || 'GET', body = options.body && typeof options.body === 'string' ? JSON.parse(options.body) : null;
    if (path === '/api/sharing') return reply({channels: ['launch', 'design'].map(c => ({channel: c, channel_id: c, shared: true, agent_tags: true, shared_from: 1, owner: username, agents: [], access: [],
      agent_access: [{id: 'a1', name: 'codex', label: 'Codex', owner: 'asha', owner_id: 'm1', tag: 'asha/codex', state: 'allowed', online: true}],
      members: [{member_id: 'owner', name: username, role: 'owner', agents: []}, {member_id: 'm1', name: 'asha', role: 'member', agents: []}]}))});
    if (path === '/api/rules/book') {
      if (method === 'POST') return window.fetch('/api/channel-work/' + body.channels[0] + '/rules', {method, body: JSON.stringify({...body, action:'propose'})});
      return reply({rules: [], team_rules: Object.entries(F.boards).flatMap(([channel, b]) =>
        b.rules.filter(r => b.can_approve || ['active', 'pending'].includes(r.status)).map(r => ({...r, channel, me:b.me, may_approve:b.can_approve})))});
    }
    const m = path.match(/^\/api\/channel-work\/(\w+)(\/jobs|\/rules)?(.*)$/);
    if (!m) return real(url, options);
    F.calls.push([method, path, body]);
    if (F.down) return reply({detail: 'Not Found'}, 404);
    const b = F.boards[m[1]], rest = m[3].split('/').filter(Boolean), done = data => { F.news(m[1]); return reply(data); };
    if (!m[2]) return reply(JSON.parse(JSON.stringify(b)));
    if (F.refuse && method !== 'GET') return reply({error: F.refuse}, 403);
    if (m[2] === '/rules') {
      const r = b.rules.find(r => r.id === body.id);
      if (body.action === 'propose') b.rules.push({id: b.rules.length + 1, text: body.text, status: b.can_approve ? 'draft' : 'pending', author: 'maya', creator_id: b.me});
      else if (body.action === 'delete') b.rules = b.rules.filter(x => x !== r);
      else if (r) r.status = {activate: 'active', draft: 'draft', deactivate: 'archived'}[body.action] || r.status;
      return done(r || {ok: true});
    }
    const j = b.jobs.find(j => j.id === Number(rest[0]));
    if (!rest.length && method === 'POST') { F.job(m[1], b.jobs.length + 1, body.title, {body: body.body, created_by: username, creator_id: 'owner', status: 'done'}); return done(b.jobs.at(-1)); }
    if (rest[1] === 'messages' && rest[3] === 'react' && method === 'POST') {
        const msg = j.messages[Number(rest[2])];
        msg.reactions = msg.reactions?.[username] === body.emoji ? {} : {[username]:body.emoji};
        return done({reactions:msg.reactions});
    }
    if (rest[1] === 'messages' && method === 'GET') return reply(j.messages);
    if (rest[1] === 'messages') { j.messages.push({id: j.messages.length, sender: username, text: body.text, time: '10:00:00', kind: 'person', member_id: 'owner', attachments: []}); return done(j.messages.at(-1)); }
    if (method === 'PATCH') { Object.assign(j, body, {updated_at: j.updated_at + 1}); return done(j); }
    if (method === 'DELETE') { b.jobs = b.jobs.filter(x => x !== j); return done({ok: true}); }
    return reply({detail: 'Not Found'}, 404);
  };
})();
"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


with LiveRoom(1280, 800) as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source="document.addEventListener('DOMContentLoaded', () => {" + FAKE + "}, {once: true, capture: true});")
    room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
    room.open_page()

    def shot(name):
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            time.sleep(.6)  # the panels slide in
            (SHOTS / f"work-{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

    def go(channel):
        room.js(GO + f"({json.dumps(channel)})")

    def put(selector, text):
        room.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.focus(); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")

    cards = "[...document.querySelectorAll('#jobs-list .job-title')].map(e => e.textContent).join()"
    title = "document.querySelector('#jobs-title').textContent"
    for name in ("launch", "design", "private"):
        room.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
        room.wait(f"channelList.includes('{name}')", name)
    room.js("ws.send(JSON.stringify({type: 'update_settings', data: {username: 'maya'}}))")
    room.wait("username === 'maya'", "name")
    room.js("Shared.refresh()")
    room.wait("!!Shared.host('launch')", "shared channels known")

    # --- The workspace's own jobs ---
    for channel in ("general", "private"):
        go(channel)
        room.js(f"fetch('/api/jobs', {{method: 'POST', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}}, body: JSON.stringify({{title: 'Own in {channel}', type: 'job', channel: '{channel}', created_by: username, status: 'open'}})}})")
    room.wait("localBoard.jobs.length === 2", "own jobs")
    room.js("toggleJobsPanel()")
    room.js("document.querySelectorAll('.jobs-group-header.collapsed').forEach(h => h.click())")
    check("an own channel shows its own jobs", room.js(cards) == "Own in private", room.js(cards))
    shot("own-1280")
    room.js("document.querySelector('#jobs-all input').click()")
    check("and all own jobs on request", set(room.js(cards).split(",")) == {"Own in private", "Own in general"}, room.js(cards))

    # --- A shared channel has its own ---
    room.js("__work.job('launch', 1, 'Check the list', {body: '![x](http://evil.example/p.png) **bold**'}); __work.job('design', 1, 'Draw the logo')")
    go("launch")
    room.wait(f"{cards} === 'Check the list'", "the channel's own jobs")
    check("the title names the channel", room.js(title) == "Jobs in #launch" and not room.js("document.querySelector('#jobs-all').checkVisibility({visibilityProperty: true})"))
    go("design")
    room.wait(f"{cards} === 'Draw the logo'", "another shared channel, same job number")
    go("general")
    check("own jobs are back, without the shared ones", "Own in general" in room.js(cards) and "logo" not in room.js(cards) and room.js(title) == "Jobs", room.js(cards))

    # --- Work in a shared job ---
    go("launch")
    room.js("showCreateJob()")
    put("#jobs-list .job-create-title", "Write the notes")
    room.js("submitCreateJob(document.querySelector('#jobs-list .create-btn'))")
    room.wait(f"{cards}.includes('Write the notes')", "new job")
    check("a new shared job is not among the own ones", room.js("localBoard.jobs.length") == 2)
    room.js("openJobConversation(1)")
    room.wait("document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true})", "job open")
    check("no picture is loaded from the web", room.js("!document.querySelector('.job-brief-card img') && !!document.querySelector('.job-brief-card strong')"))
    check("another member's agent can be asked", "asha/codex" in room.js("getJobRecipientOptions().map(o => o.name).join()"))
    put("#jobs-conv-input-text", "@asha/codex please check")
    room.js("sendJobMessage()")
    room.wait("document.querySelectorAll('.job-msg').length === 1", "message in the job, once")
    room.js("document.querySelector('.job-msg .reaction-options button').click()")
    room.wait("document.querySelector('.job-msg .reaction-counts button')?.textContent === '👍 1'", "shared job reaction")
    room.js("document.querySelector('.job-msg .reaction-counts button').click()")
    room.wait("document.querySelector('.reaction-people li bdi')?.textContent==='You'", "shared job reaction list")
    room.js("document.querySelector('.reaction-people button').click(); document.querySelector('.job-msg .reaction-options button').click()")
    room.wait("!document.querySelector('.job-msg .reaction-counts')", "shared job reaction removed")
    room.js("__work.boards.launch.jobs[0].messages.push({id: 1, sender: 'codex', owner: 'asha', kind: 'agent', text: 'Done', time: '10:01:00', attachments: []}); __work.news('launch')")
    room.wait("document.querySelectorAll('.job-msg').length === 2", "the agent's answer arrives by itself")
    check("with its owner's name", room.js("[...document.querySelectorAll('.job-msg-sender')].at(-1).textContent") == "asha/codex")
    shot("job-1280")
    put("#jobs-conv-input-text", "half a thought")
    go("design")
    check("another channel never shows the open job", room.js("!document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true}) && document.querySelector('#jobs-conv-input-text').value === ''"))
    room.js("__work.boards.launch.jobs[0].messages.push({id: 2, sender: 'asha', kind: 'person', text: 'Thanks', time: '10:02:00', attachments: []}); __work.news('launch')")
    room.wait("JobBoard.of('launch').unread[1] === 1", "counted as unread there")
    check("and not here", room.js("document.querySelector('#jobs-badge').classList.contains('hidden')"))
    go("launch")
    room.js("openJobConversation(1)")
    room.wait("document.querySelectorAll('.job-msg').length === 3 && document.querySelector('#jobs-conv-input-text').value === 'half a thought'", "unsent text is kept with its job")
    room.js("__work.refuse = 'Only asha or the host can delete this job.'; jobsBack(); deleteJob(1)")
    room.wait("/Only asha or the host/.test(document.querySelector('#toasts').textContent)", "a refusal is said in the host's words")
    check("and the job is still there", "Check the list" in room.js(cards))
    room.js("__work.refuse = null; __work.boards.launch.jobs = __work.boards.launch.jobs.filter(j => j.id !== 1); __work.news('launch')")
    room.wait(f"{cards} === 'Write the notes'", "deleted by somebody else")
    room.js("showToast('Only asha or the host can delete this job.', 'error')")
    for width in (1280, 360):
        room.resize(width, 800)
        check(f"a notice stays readable at {width}px", room.js("[...document.querySelectorAll('.toast')].every(t => {const r = t.getBoundingClientRect(); return r.width > 250 && r.left >= 0 && r.right <= innerWidth;}) && !!document.querySelector('.toast')"),
              room.js("[...document.querySelectorAll('.toast')].map(t => [t.textContent, t.offsetWidth, t.parentElement.offsetWidth, innerWidth])"))
        time.sleep(.2)
        shot(f"jobs-{width}")
    room.resize(1280, 800)
    room.js("toggleJobsPanel()")

    # --- Rules ---
    rules = "[...document.querySelectorAll('#rules-list .rule-text')].map(e => e.firstChild.textContent).join()"
    press = lambda text: room.js(f"[...document.querySelectorAll('#rules-list button')].find(b => b.textContent === {text!r}).click()")
    room.js("toggleRulesPanel(); __work.boards.launch.rules.push({id: 7, text: 'Use short sentences', status: 'pending', author: 'asha', creator_id: 'm1'}); __work.news('launch')")
    room.wait(f"{rules} === 'Use short sentences'", "a suggestion waits for a member")
    check("the panel says whose rules these are", room.js("document.querySelector('.rule-tags .current').textContent") == "#launch" and "Any member can approve" in room.js("document.querySelector('#rules-guide').textContent"))
    shot("rules-host-1280")
    press("Approve")
    room.wait("document.querySelector('#rules-counter').textContent === '1 active'", "approved")
    go("general")
    check("team rules remain labelled in the book", room.js("document.querySelector('.rule-tags').textContent") == "#launch" and "short sentences" in room.js(rules))
    room.js("Object.assign(__work.boards.design, {can_approve: false, me: 'm2'}); __work.boards.design.rules.push({id: 1, text: 'Dark colours', status: 'active', author: 'asha', creator_id: 'm1'}, {id: 2, text: 'Old', status: 'archived', author: 'asha'}); 0")
    go("design")
    room.wait("ruleChannels().includes('design')", "team filter")
    room.js("document.querySelector('#rule-filter').value='design'; document.querySelector('#rule-filter').dispatchEvent(new Event('change'))")
    room.wait(f"{rules} === 'Dark colours'", "a member sees the active rules")
    check("and cannot change them", not room.js("!!document.querySelector('#rules-list .rule-controls button') || document.querySelector('.rules-remind-btn').checkVisibility({visibilityProperty: true})"))
    room.js("showCreateRule()")
    check("a member suggests", room.js("document.querySelector('#rules-list .create-btn').textContent") == "Suggest rule")
    put("#rules-list .rule-create-text", "Blue links")
    room.js("submitCreateRule(document.querySelector('#rules-list .create-btn'))")
    room.wait(f"{rules}.includes('Blue links') && !document.querySelector('#rules-list .job-create-form')", "suggested")
    shot("rules-member-1280")
    press("Take back")
    room.wait(f"!{rules}.includes('Blue links')", "taken back")

    # --- A host without this feature, and markup in what others wrote ---
    room.js("__work.down = true; ChannelWork.reload()")
    room.wait("[...document.querySelectorAll('.work-problem')].some(e => /doesn’t have shared jobs and rules yet/.test(e.textContent))", "an older host is explained")
    room.js("""__work.down = false; window.__hit = 0;
        __work.boards.launch.jobs = [{id: '1); __hit++; (', title: 'bad id', status: 'open'}, {id: 5, title: '<img src=x onerror=__hit++>', status: 'open', created_by: '<b>', messages: [{id: 1, sender: '<img src=x onerror=__hit++>', text: '<img src=x onerror=__hit++>', time: '<img src=x onerror=__hit++>'}]}];
        __work.boards.launch.rules = [{id: 9, text: '<img src=x onerror=__hit++>', status: 'active', author: '<img src=x onerror=__hit++>'}]; 0""")
    go("launch")
    room.js("toggleRulesPanel(); toggleJobsPanel()")
    room.js("__work.news('launch')")
    room.wait("JobBoard.of('launch').jobs.length === 1", "a job with a bad number is left out")
    room.js("openJobConversation(5)")
    time.sleep(.5)
    check("markup in titles, names, times and rules stays text", room.js("__hit") == 0)
    room.js("__work.boards.launch.damaged = ['rules']; __work.news('launch')")
    room.wait("[...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Could not load rules. The host saved a backup.'))", "a damaged channel board explains recovery")
print("channel_work: all passed")
