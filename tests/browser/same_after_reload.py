"""What stands on the screen must be what a fresh page shows. A robot works as two members at once.

maya hosts #launch, ben joined it. Each step does one random thing on one side: adds or changes a job, a rule or a
workspace, writes or deletes a message, pins, changes channel, opens or closes a page, clicks something that is on the
screen. Then both screens are compared with a second, freshly loaded page of the same person in the same channel.
Anything that "only appears after a click" fails here, without anyone having thought of that case.

Run: ../../.tools/desktop-qt/bin/python same_after_reload.py [steps] [seed] [--keep-going]
The seed and the steps before a difference are printed, so the run can be repeated.
"""
import json
import random
import sys
import time
from urllib.request import urlopen

from websockets.sync.client import connect

from live_harness import ROOT, LiveRoom
from monkey import CANDIDATES

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

numbers = [int(a) for a in sys.argv[1:] if a.isdigit()]
STEPS = numbers[0] if numbers else 150
SEED = numbers[1] if len(numbers) > 1 else int(time.time()) % 100000
LATE = []  # seconds until both agreed
SKIP = ("quit", "stop server", "restart", "sign out", "log out", "download", "export", "import", "leave", "stop sharing", "delete channel", "reconnect",
        "new window", "microphone", "voice", "clear", "hide channels", "channels: ")

# What a person reads in the lists. Unread numbers differ by nature: a fresh page has read nothing.
# The chat is read as it is drawn, also while a page over the whole width covers it: what the person finds on going back.
# (A fresh page opens no page, so it would always show more.) Hence plain checkVisibility() for the session bar and messages.
SEEN = """(() => {
    const text = e => { const c = e.cloneNode(true); c.querySelectorAll('.job-unread-dot, .unread-badge, .channel-unread').forEach(b => b.remove()); return c.textContent.replace(/\\s+/g, ' ').trim(); };
    const all = s => [...document.querySelectorAll(s)].map(text);
    // An open "who reacted" list is what this person is looking at, not the channel's state: a fresh page has it closed.
    const bare = e => { const c = e.cloneNode(true); c.querySelectorAll('.reaction-people').forEach(p => p.remove()); return c.textContent; };
    return {
        channel: activeChannel,
        channels: [...channelList].sort(),
        jobs: all('#side-job .side-name').sort(), rules: ruleBook.here().map(r => [r.text, r.status]).sort(), workspaces: all('#side-workspace .side-name').sort(),
        tags: window.tagWorkspaces().map(w => w.name + (w.linked ? ' (folder)' : '')).sort(),
        session: document.querySelector('#session-bar').checkVisibility() ? text(document.querySelector('#session-bar .session-template')) : '',
        pins: document.querySelector('#pins-toggle')?.textContent.trim() || '',
        messages: [...document.querySelectorAll('#messages > .message')].filter(e => e.checkVisibility() && e.dataset.id && (e.dataset.channel || 'general') === activeChannel)
            .map(e => e.dataset.id + ' ' + bare(e.querySelector('.msg-text, .chat-bubble') || e).replace(/\\s+/g, ' ').replace(/\\d\\d:\\d\\d:\\d\\d|just now|\\d+ ?(s|min|m) ago/g, '').trim().slice(0, 60)).slice(-15),
    }; })()"""


class Fresh(LiveRoom):
    """A second tab in the browser of a room."""
    def __init__(self, room):
        super().__init__()
        self.base, self.events = room.base, []
        target = room.call("Target.createTarget", url="about:blank", newWindow=True, background=True)["targetId"]
        port = int((room._profile.name and open(room._profile.name + "/DevToolsActivePort").read()).splitlines()[0])
        with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            page = next(t for t in json.load(r) if t["id"] == target)
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=None, ping_interval=None)
        self.call("Page.enable")
        self.call("Network.enable")
        self.resize(1280, 800)
        for page in (room, self):  # both count as the window in front: nothing is slowed down
            page.call("Emulation.setFocusEmulationEnabled", enabled=True)
        room.call("Page.bringToFront")

    def keep_coverage(self):
        pass


class Person:
    def __init__(self, name, room):
        self.name, self.room, self.fresh, self.shared = name, room, Fresh(room), None

    def open(self, page):
        page.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": self.key()})
        try:
            page.open_page()
        except AssertionError:
            raise AssertionError("page did not connect: " + json.dumps([page.js("[document.readyState, typeof ws, typeof ws === 'undefined' ? null : ws?.readyState, document.body.innerText.slice(0, 200)]"),
                                  self.room.server.poll(), self.room.server_err.read_text()[-800:]]))
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
        page.js("localStorage.setItem('help_seen', '1'); document.querySelectorAll('dialog[open]').forEach(d => d.close())")

    def key(self):
        return next((self.room.home / ".local/state/wingsdesk").glob("desktop-*.key")).read_text().strip()

    def api(self, path, body=None, method=None):
        return self.room.js(f"""fetch('/api/{path}', {{method: {json.dumps(method or ('POST' if body is not None else 'GET'))}, headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}}
            {', body: ' + json.dumps(json.dumps(body)) if body is not None else ''}}}).then(async r => ({{status: r.status, body: await r.json().catch(() => null)}}))""")

    def say(self, **event):
        self.room.js(f"ws.send({json.dumps(json.dumps(event))})")


def join(maya, ben):
    maya.api("overview")  # the entry for hosting comes with the first answer about sharing
    for p in (maya, ben):
        p.open(p.room)
    add = "[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()"
    entry = "document.querySelectorAll('#channel-add-menu button')"
    for p, n in ((maya, 3), (ben, 2)):
        p.room.wait(f"(() => {{ document.querySelector('#channel-add-menu')?.remove(); {add}; const n = {entry}.length; document.querySelector('#channel-add-menu')?.remove(); return n >= {n}; }})()", "channel menu")
    put = lambda page, sel, text: page.js(f"(() => {{ const i = document.querySelector({json.dumps(sel)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    m, b = maya.room, ben.room
    m.js(f"{add}; {entry}[2].click()")
    put(m, "#new-shared-dialog input", "launch")
    m.js("document.querySelector('#new-shared-dialog .primary').click()")
    m.wait("!!document.querySelector('#invite-dialog')", "invite")
    m.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if m.js("username") == "user":
        put(m, "#invite-dialog input", "maya")
    m.js("document.querySelector('#invite-dialog .primary').click()")
    m.wait("!!window.__copied", "copied", 400)
    m.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    b.js(f"{add}; {entry}[1].click()")
    put(b, "#join-dialog input", m.js("__copied"))
    b.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
    put(b, "#join-dialog .shared-card ~ label input", "ben")
    b.wait("document.querySelector('#join-dialog .primary')?.disabled === false", "the name is free")
    time.sleep(.6)  # the name is checked while it is typed
    b.js("document.querySelector('#join-dialog .primary').click()")
    try:
        b.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    except AssertionError:
        raise AssertionError("not joined: " + str(b.js("document.querySelector('#join-dialog')?.innerText")))
    maya.shared, ben.shared = "launch", b.js("activeChannel")


def act(p, rng, n):
    """One thing a person does, or an agent or another window does for them. Returns what it was, for the log."""
    here = rng.choice([p.shared, p.shared, "general"])
    shared = here == p.shared
    work = lambda kind: p.api(f"channel-work/{here}/{kind}")["body"] if shared else p.api(kind + ("" if kind == "rules" else f"?channel={here}"))["body"]
    roll = rng.choice(["job", "job", "job change", "rule", "rule change", "workspace", "workspace change", "message", "delete", "channel", "page", "page", "click", "click", "click", "switch", "switch", "close"])
    if roll == "job":
        r = p.api(f"channel-work/{here}/jobs" if shared else "jobs", {"title": f"Job {n}", "channel": here, "status": "open", **({} if shared else {"created_by": p.name})})
    elif roll == "job change":
        rows = [j for j in (work("jobs") or []) if isinstance(j, dict)]
        if not rows:
            return "no job"
        job = rng.choice(rows)
        body = rng.choice([{"status": "done"}, {"status": "archived"}, {"title": f"Renamed {n}"}, {"status": "open"}])
        r = p.api((f"channel-work/{here}/jobs/" if shared else "jobs/") + str(job["id"]), body, "PATCH")
        roll += f" {job['id']} {body}"
    elif roll == "rule":
        if shared:
            r = p.api(f"channel-work/{here}/rules", {"action": "propose", "text": f"Rule {n}"})
        else:
            r = p.say(type="rule_propose", text=f"Rule {n}", author=rng.choice(["claude", p.name]))
    elif roll == "rule change":
        rules = [x for x in (work("rules") or []) if isinstance(x, dict)]
        if not rules or shared:
            return "no rule"
        r = p.say(type=rng.choice(["rule_activate", "rule_deactivate", "rule_delete"]), id=rng.choice(rules)["id"])
    elif roll == "workspace":
        r = p.api(f"workspaces?channel={here}", {"name": f"space-{n}"})
        if r["status"] == 200 and rng.random() < .6:
            folder = p.room.tmp / f"space-{n}"
            folder.mkdir()
            workspaces.link(p.room.tmp / "data", r["body"]["link_id"], folder)
            p.api(f"workspace-use?channel={here}")  # the app tells the others when a folder was chosen
            roll += " with a folder"
    elif roll == "workspace change":
        rows = (p.api(f"workspaces?channel={here}")["body"] or {}).get("workspaces")  # none: too many requests this minute
        if not rows:
            return "no workspace"
        key = rng.choice(rows)["id"]
        r = p.api(f"workspaces/{key}?channel={here}", *(({"name": f"named-{n}"}, "PATCH") if rng.random() < .5 else (None, "DELETE")))
    elif roll == "message":
        if shared and p.name == "ben":
            r = p.api(f"shared/{here}/messages", {"text": f"hello {n}", "client_id": f"{n:032x}"})
        else:
            r = p.say(type="message", text=f"hello {n}", sender=p.name, channel=here)
    elif roll == "delete":
        ids = p.room.js("[...document.querySelectorAll('#messages > .message')].map(e => Number(e.dataset.id)).filter(Boolean).slice(-6)")
        if not ids:
            return "no message"
        r = p.say(type="delete", ids=[rng.choice(ids)])
    elif roll == "channel":
        own = p.room.js("channelList.filter(c => /^c\\d+$/.test(c))")
        if own and rng.random() < .6:
            r = p.say(type="channel_delete", name=rng.choice(own)) if rng.random() < .5 else p.say(type="channel_rename", old_name=rng.choice(own), new_name=f"c{n}")
        else:
            r = p.say(type="channel_create", name=f"c{n}")
    elif roll == "page":
        which = rng.choice(["#side-job .side-more", "#rules-toggle", "#side-workspace .side-more", "#pins-toggle"])
        r = p.room.js(f"document.querySelector({json.dumps(which)})?.click()")
        roll += " " + which
    elif roll == "close":
        r = p.room.js("document.querySelector('#app-main > aside:not(.hidden) .page-close')?.click()")
    elif roll == "switch":
        to = rng.choice([p.shared, p.shared, *p.room.js("channelList")])
        r = p.room.js(f"switchChannel({json.dumps(to)})")
        roll += " " + to
    else:
        found = [c for c in p.room.js(CANDIDATES) if not any(s in c["text"].lower() for s in SKIP)]
        if not found:
            return "nothing to click"
        c = rng.choice(found)
        for kind in ("mousePressed", "mouseReleased"):
            p.room.call("Input.dispatchMouseEvent", type=kind, x=c["x"], y=c["y"], button="left", clickCount=1)
        roll, r = f"click {c['tag']}#{c['id']} {c['text']!r}", None
    return f"{roll} in {here}" + (f" -> {r['status']}" if isinstance(r, dict) and r["status"] != 200 else "")


def differences(p):
    """The same person's fresh page is the truth. Only what stays different for seconds counts."""
    channel = p.room.js("activeChannel")
    p.open(p.fresh)
    p.fresh.js(f"switchChannel({json.dumps(channel)})")
    now = truth = None
    start = time.time()
    while time.time() - start < 75:  # a minute's limit of requests may have to pass first
        time.sleep(.25)
        now, truth = p.room.js(SEEN), p.fresh.js(SEEN)
        if now["channel"] != truth["channel"]:  # the open channel was deleted or renamed meanwhile
            p.fresh.js(f"switchChannel({json.dumps(now['channel'])})")
        if now == truth:
            LATE.append(time.time() - start)
            return {}
    return {k: {"screen": now[k], "fresh": truth[k]} for k in now if now[k] != truth[k]}


def main():
    rng, log, found = random.Random(SEED), [], []
    print(f"same_after_reload: seed={SEED} steps={STEPS}", flush=True)
    with LiveRoom() as one, LiveRoom() as two:
        for room in (one, two):
            room.open_page()
        maya, ben = Person("maya", one), Person("ben", two)
        join(maya, ben)
        for n in range(1, STEPS + 1):
            p = rng.choice([maya, ben])
            log.append(f"{n} {p.name}: {act(p, rng, n)}")
            if n % 3:
                continue
            for q in (maya, ben):
                if wrong := differences(q):
                    found.append(wrong)
                    print(f"DIFFERENT for {q.name} after step {n}: {json.dumps(wrong, ensure_ascii=False)[:1500]}\n  " + "\n  ".join(log[-8:]), flush=True)
                    if "rules" in wrong:
                        print("  rules held:", q.room.js("JSON.stringify([ruleBook.channel, ruleBook.here(), document.querySelector('#rules-list').innerText, document.querySelector('.work-problem')?.textContent])"), flush=True)
                    if "--keep-going" not in sys.argv:
                        raise SystemExit(1)
                    q.open(q.room)
        for room in (one, two):
            error = [x for x in room.server_err.read_text().splitlines() if "Traceback" in x]
            assert not error, room.server_err.read_text()[-3000:]
    print(f"same_after_reload: {STEPS} steps, {STEPS // 3 * 2} comparisons, {len(found)} differences; agreed after {sorted(LATE)[len(LATE) // 2] if LATE else 0:.1f} s (middle), {max(LATE, default=0):.1f} s (longest)", flush=True)
    raise SystemExit(bool(found))


if __name__ == "__main__":
    main()
