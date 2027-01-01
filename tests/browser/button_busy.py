"""Only what a person's press sends makes that button busy. What the page sends by itself afterwards (a lookup, a name being
checked, the text and the cursor of an open file) never takes a click away, however slow the answer is.

Found where "Mark done" ignored a click: the page looked up a file name just after "Reopen", and the button stayed busy for it.
Every request of the page that is not a GET is in one of the two lists. Run: ../../.tools/desktop-qt/bin/python button_busy.py
"""
import json
from pathlib import Path
import re

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

LIVE = "/api/workspace-use/live/"
ITSELF = [LIVE + op for op in ("files", "search", "answers", "open", "push", "pull", "cursor", "leave", "versions", "version")] + [
    "/api/workspace-use/read", "/api/workspace-use/seen", "/api/workspace-use/summary", "/api/find/chat", "/api/find/jobs", "/api/shared/name", "/api/shared/preview"]
PRESSED = ["/api/jobs", "/api/jobs/5", "/api/jobs/5/messages", "/api/rules", "/api/skills", "/api/schedules", "/api/messages/5/resolve_decision",
    "/api/messages/5/demote", "/api/channel-agents", "/api/shared/shared-1/messages", "/api/shared/join", "/api/sharing/one/agents/decide",
    "/api/channel-work/one/jobs", "/api/channel-work/one/rules", "/api/workspaces/one", "/api/workspace-use/ask", "/api/workspace-use/change",
    LIVE + "feedback", LIVE + "git", LIVE + "index", "/api/reviews/5/file", "/api/team-work/commit", "/api/expectations/5/confirm", "/api/nearby/invite"]

with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    claude = Agent(room, "claude")
    desk.wait("!!agentConfig.claude", "agent online")
    desk.js("""(() => { const b = document.createElement('button'); b.id = 'probe'; b.textContent = 'Probe'; b.style.cssText = 'position:fixed;top:40%;left:50%;z-index:99999;padding:20px';
        window.__hits = 0; b.onclick = () => { __hits++; if (window.__send) return __send(); }; document.body.append(b); })()""")
    slow = "window.__net.rule = (m, p) => p.includes(%s) ? new Promise(r => setTimeout(r, 1200)) : null; 1"

    for url in ITSELF:  # sent by the page after the press was over
        desk.js("window.__hits = 0; window.__send = null; 1")
        desk.js(slow % json.dumps(url))
        desk.click("#probe")
        desk.js(f"window.__late = fetch({json.dumps(url)}, {{method: 'POST', body: '{{}}', headers: {{'Content-Type': 'application/json'}}}}).catch(() => 0); 1")
        desk.click("#probe")
        check(f"{url}: the next click counts", desk.js("__hits") == 2 and not desk.js("document.querySelector('#probe').dataset.waiting"), desk.js("__hits"))
    for url in PRESSED:  # sent by the press itself
        desk.js(f"window.__hits = 0; window.__send = () => fetch({json.dumps(url)}, {{method: 'POST', body: '[]', headers: {{'Content-Type': 'application/json'}}}}).catch(() => 0); 1")
        desk.js(slow % json.dumps(url))
        desk.click("#probe", times=2)
        check(f"{url}: a double click sends once", desk.js("__hits") == 1 and desk.js("document.querySelector('#probe').getAttribute('aria-busy')") == "true", desk.js("__hits"))
        desk.wait("!document.querySelector('#probe').dataset.waiting", "free again", 200)
    desk.js("document.querySelector('#probe').remove(); window.__send = null; 1")

    # The real forms, with a slow server: a double click makes one job and sends one message.
    desk.js(slow % json.dumps("/api/jobs"))
    desk.click("#jobs-toggle")
    desk.wait("!!document.querySelector('#jobs-list .sb-ghost-card')", "no jobs yet", 200)
    desk.click("#jobs-list .sb-ghost-card")
    desk.type("One job")
    desk.click(("#jobs-list .create-btn", "Create"), times=2)
    desk.until(lambda: len(desk.api("jobs")) >= 1, "created")
    desk.wait("!Waiting.busy()", "answered", 200)
    check("Create: one job", [j["title"] for j in desk.api("jobs")] == ["One job"], desk.api("jobs"))
    desk.js("window.__net.rule = null; closePages?.(); 1")
    desk.fill("#input", "one message")
    desk.click("#send", times=2)
    row = "[...document.querySelectorAll('#messages .message')].filter(m => (m.dataset.rawText || '').endsWith('one message')).length"
    desk.wait(f"{row} >= 1", "sent")
    desk.wait("!Waiting.busy()", "answered", 200)
    check("Send: one message", desk.js(row) == 1, desk.js(row))
    claude.tool("chat_propose_job", title="Proposed job", body="Do it", channel="general")
    accept = "[...document.querySelectorAll('#messages button')].find(b => b.textContent.trim() === 'Accept' && b.checkVisibility())"
    desk.wait(f"!!{accept}", "the proposal", 200)
    desk.js(slow % json.dumps("/api/jobs"))
    desk.click(("#messages button", "Accept"), times=2)
    desk.until(lambda: len(desk.api("jobs")) >= 2, "accepted")
    desk.wait("!Waiting.busy()", "answered", 200)
    check("Accept: one job", sorted(j["title"] for j in desk.api("jobs")) == ["One job", "Proposed job"], desk.api("jobs"))
    desk.js("""(async () => { await import('/static/file-feedback.js'); const side = document.createElement('div'); side.id = 'side';
        side.style.cssText = 'position:fixed;inset:0 0 0 60%;z-index:99999;background:var(--bg)'; document.body.append(side);
        window.item = {id: 1, who: 'Ben', text: 'Count them?', at: 1700000000, from: null, to: null, quote: '', answers: [], done: false};
        window.api = FileFeedback.open(side, {path: 'cart.py', channel: activeChannel, items: [item], mentions: () => [],
            send: async p => { await fetch('/api/workspace-use/live/feedback', {method: 'POST', body: JSON.stringify(p)}); api.update([item = {...item, done: p.do === 'done', by: 'Ben'}]); return {ok: true}; }}); })()""")
    desk.js(slow % json.dumps(LIVE + "feedback"))
    desk.js("window.__net.calls.length = 0; 1")
    desk.wait("!!document.querySelector('#side .ff-header button')", "the discussion")
    desk.click(("#side .ff-header button", "Mark done"), times=2)
    desk.wait("item.done && !Waiting.busy()", "done", 200)
    check("Mark done: sent once", desk.js("__net.calls.filter(c => c.includes('live/feedback')).length") == 1)
    desk.js(slow % json.dumps(LIVE + "files"))
    desk.js("fetch('/api/workspace-use/live/files', {method: 'POST', body: '{}'}).catch(() => 0); 1")  # the page looks up a name
    desk.click(("#side .ff-header button", "Reopen"))
    desk.wait("!item.done", "Reopen right after it, while the page looks something up", 200)
    claude.on = False

# A new live request of the page belongs in one of the lists above.
ops = set(re.findall(r'"(\w+)"', re.search(r"^OPS = \((.*)\)", (Path(__file__).parents[2] / "wingsdesk/server/workspace_live.py").read_text(), re.M)[1]))
known = {u.removeprefix(LIVE) for u in ITSELF + PRESSED if u.startswith(LIVE)}
check("every live request is in a list", ops - known == {"talk", "say", "askedtalk", "askedsay"}, sorted(ops - known))  # those four: agents only
print("ALL OK")
