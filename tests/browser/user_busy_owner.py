"""The busy owner: 30 channels, 60 jobs, 40 rules and four agents that talk at once.

The owner types, sends, changes channel, answers questions, pins, searches and edits a rule and a job while messages
arrive. Everything must land where it was meant, and the numbers must be right. Then the returning owner: what was
half-written in several places is still there after the server was started again and the page was loaded again.
All checks run, and the failed ones are listed at the end.
Run: ../../.tools/desktop-qt/bin/python user_busy_owner.py [--shots FOLDER]
"""
import asyncio
import base64
import json
import sys
import threading
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from live_harness import LiveRoom
from panel_tools import Agent, Desk
from restart_keeps_text import again, kill, ready

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
CHANNELS = ["general"] + [f"team{n:02}" for n in range(1, 30)]
STATES = ("open", "done", "archived")
HOLD = .13  # a usual click: 100 to 150 ms between down and up
faults, done = [], 0


def check(name, ok, detail=""):
    global done
    done += 1
    print("ok:" if ok else "FAULT:", name, "" if ok else detail, flush=True)
    if not ok:
        faults.append(f"{name}: {detail}")
    return ok


def soon(desk, expr, name, detail="null", tries=100):
    for _ in range(tries):
        if desk.js(expr):
            return check(name, True)
        time.sleep(.05)
    return check(name, False, desk.js(detail))


class Talker(threading.Thread):
    """An agent with one open connection. It says its lines without a break."""

    def __init__(self, room, agent, lines, pause=.02):
        super().__init__(daemon=True)
        self.room, self.agent, self.lines, self.pause, self.answers = room, agent, lines, pause, []

    def run(self):
        async def talk():
            async with streamablehttp_client(self.room.mcp_url, headers={"Authorization": "Bearer " + self.agent.token}) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    for channel, text, choices in self.lines:
                        r = await session.call_tool("chat_send", dict(sender=self.agent.name, message=text, channel=channel, choices=choices))
                        self.answers.append(r.content[0].text)
                        await asyncio.sleep(self.pause)
        asyncio.run(talk())


def talk(room, agents, lines, pause=.02):
    found = [Talker(room, a, lines[n::len(agents)], pause) for n, a in enumerate(agents)]
    for t in found:
        t.start()
    return found


def shot(desk, name):
    if SHOTS:
        (SHOTS / f"busy-{name}.png").write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png")["data"]))


def press(desk, target):
    """A click as long as a finger takes. What lay there when the mouse went down must get it."""
    x, y = desk.spot(target)
    desk.mouse("mouseMoved", x, y)
    desk.mouse("mousePressed", x, y, button="left", clickCount=1)
    time.sleep(HOLD)
    desk.mouse("mouseReleased", x, y, button="left", clickCount=1)


def row(channel):
    return f"#channel-sidebar-list [data-channel={channel}]"


def go(desk, channel):
    press(desk, row(channel))


def messages(desk, channel):
    return [m for m in desk.api(f"messages?channel={channel}&limit=600") if m.get("channel", "general") == channel]


def texts(desk, channel):
    # A message without a name goes to everyone: the app writes @all before it.
    return [m["text"].removeprefix("@all ") for m in messages(desk, channel)]


def fill_house(desk):
    for name in CHANNELS[1:]:
        desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
    desk.wait("channelList.length === 30", "30 channels")
    jobs, rules = {}, {}
    for n in range(60):
        channel, state = CHANNELS[n % 10], STATES[(n // 10) % 3]
        made = desk.api("jobs", "POST", dict(channel=channel, title=f"Job {n:02} of {channel}", status=state, created_by="user"))
        if state != "open":
            desk.api(f"jobs/{made['id']}", "PATCH", dict(status=state))
        jobs.setdefault(channel, {}).setdefault(state, []).append(made["title"])
    for n in range(40):
        channel, state = CHANNELS[n % 8], ("active", "draft")[(n // 8) % 2]
        made = desk.api("rules", "POST", dict(action="propose", channel=channel, text=f"Rule {n:02} for {channel}"))
        desk.api("rules", "POST", dict(action="activate" if state == "active" else "draft", id=made["id"]))
        rules.setdefault(channel, {}).setdefault(state, []).append(made["text"])
    return jobs, rules


def numbers(desk, jobs, rules, when):
    for channel in ("general", "team03", "team07", "team09", "team20"):
        go(desk, channel)
        desk.wait(f"activeChannel === '{channel}'", "opened " + channel)
        time.sleep(.1)
        want = sorted(jobs.get(channel, {}).get("open", []) + jobs.get(channel, {}).get("done", []))
        got = desk.js("[document.querySelector('#side-job-count').textContent, [...document.querySelectorAll('#side-job .side-name > span')].map(e => e.textContent).sort()]")
        check(f"jobs of #{channel} {when}", got == [str(len(want) or ""), want], got)
        want = sorted(rules.get(channel, {}).get("active", []))
        got = desk.js("ruleBook.here().filter(r => r.status === 'active').map(r => r.text).sort()")
        check(f"rules of #{channel} {when}", got == want, got)


def talking(desk, room, agents):
    """Four agents write into six channels while the owner writes into five of his own."""
    go(desk, "team01")
    quiet = ["team11", "team12", "team13"]  # never opened meanwhile: their number must be right
    mine = ["team01", "team02", "team03", "team04", "team05"]
    lines = [((quiet + mine)[n % 8], f"news {n:03} for {(quiet + mine)[n % 8]}", []) for n in range(320)]
    before = desk.js("Object.assign({}, channelUnread)")
    crowd = talk(room, agents, lines, .1)
    sent, taken = {}, lambda: sum(len(t.answers) for t in crowd)
    news_at = []  # agents' messages taken when each of the owner's messages went out
    for n in range(15):
        channel = mine[n % 5]
        go(desk, channel)
        if not soon(desk, f"activeChannel === '{channel}'", f"the click on #{channel} arrives", "activeChannel", 20):
            continue
        # Written slowly in two parts, with news between them. Every third one stays a draft for a moment.
        words = f"owner {n:02} to {channel}"
        desk.click("#input")
        desk.type(words[:8])
        time.sleep(.05)
        if n % 3 == 0:
            go(desk, "team20")
            soon(desk, "activeChannel === 'team20' && document.querySelector('#input').value === ''", "the box of another channel is empty", "[activeChannel, document.querySelector('#input').value]", 20)
            go(desk, channel)
        desk.type(words[8:])
        got = desk.js("document.querySelector('#input').value")
        check("what was typed stands in the box", got == words, got)
        desk.key("Enter")
        sent[words] = channel
        news_at.append(taken())
    # The owner's messages and the agents' must overlap: news between the owner's first and last message. On a busy
    # computer the owner is slower and the 320 lines may end before the 15th message; that still overlaps.
    check("the agents wrote while the owner wrote", len(news_at) > 1 and news_at[0] < len(lines) and news_at[-1] > news_at[0], news_at)
    for t in crowd:
        t.join(60)
    check("every agent's message was taken", all(len(t.answers) == len(t.lines) for t in crowd), [len(t.answers) for t in crowd])
    # The rows of the other channels may be parked at that moment (chat.js boundRows): messageRows() has both.
    desk.wait("messageRows().filter(e => /news \\d+ for/.test(e.dataset.rawText || '')).length >= 320", "all have arrived")
    for channel in mine + quiet:
        got = texts(desk, channel)
        check(f"#{channel} has its own messages and no others", sorted(t for t in got if t.startswith("owner ")) == sorted(w for w, c in sent.items() if c == channel)
              and sorted(t for t in got if t.startswith("news ")) == sorted(t for c, t, _ in lines if c == channel), got)
    for channel in quiet:
        want, got = sum(c == channel for c, _, _ in lines) + before.get(channel, 0), desk.js(f"document.querySelector('{row(channel)} .channel-sidebar-row-unread')?.textContent")
        check(f"unread of #{channel}", got == str(want), (got, want))
    go(desk, "team11")
    soon(desk, f"activeChannel === 'team11' && !document.querySelector('{row('team11')} .channel-sidebar-row-unread')", "read: no number any more", f"document.querySelector('{row('team11')}').innerText")
    shot(desk, "after-talk")


def questions(desk, room, agents):
    """Two agents ask nearly the same in one channel, others write, and the owner answers the first one."""
    go(desk, "team06")
    for n, agent in enumerate(agents[:2]):
        Talker(room, agent, [("team06", f"May I merge part {n}?", ["Yes", "No", "Wait"])]).run()
    desk.wait("document.querySelectorAll('.decision-choices[data-decision]').length === 2", "two questions")
    ids = desk.js("[...document.querySelectorAll('.decision-choices[data-decision]')].map(e => e.dataset.decision)")
    desk.click("#input")
    desk.type("half a thought ")
    crowd = talk(room, agents, [("team06", f"noise {n}", []) for n in range(40)])
    card = f".decision-choices[data-decision='{ids[0]}']"
    desk.js(f"document.querySelector({json.dumps(card)}).scrollIntoView({{block: 'center'}}); document.querySelector('#timeline').dispatchEvent(new WheelEvent('wheel', {{deltaY: -1}}))")
    press(desk, f"{card} [data-index='1']")
    soon(desk, f"document.querySelector({json.dumps(card)} + ' [data-index=\"1\"]').getAttribute('aria-pressed') === 'true'", "the choice under the mouse is taken")
    press(desk, card + " .decision-send")
    soon(desk, f"[...document.querySelectorAll('.decision-resolved')].some(e => e.innerText.includes('No'))", "answered with No")
    for t in crowd:
        t.join(30)
    now = {m["text"]: m.get("metadata") or {} for m in messages(desk, "team06")}
    check("only the first question is answered, with No", now["May I merge part 0?"].get("chosen") == "No" and not now["May I merge part 1?"].get("resolved"), now.get("May I merge part 1?"))
    check("the half thought is still in the box", desk.js("document.querySelector('#input').value") == "half a thought ")
    check("and the reader was not taken to the end", desk.js("!autoScroll"))
    desk.js("scrollToBottom(true); document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input', {bubbles: true}))")


def pins(desk, room, agents):
    go(desk, "team06")
    crowd = talk(room, agents, [("team06", f"more noise {n}", []) for n in range(40)])
    number = desk.js("[...document.querySelectorAll('.message')].find(m => m.dataset.rawText === 'noise 20').dataset.id")
    spot = desk.spot(f"#message-{number} .chat-bubble")
    desk.mouse("mouseMoved", *spot)
    press(desk, f"#message-{number} .todo-hint")
    soon(desk, f"Object.keys(todos).join() === '{number}'", "the message under the mouse is pinned, no other", "JSON.stringify(todos)")
    for t in crowd:
        t.join(30)
    go(desk, "team20")
    desk.click("#pins-toggle")
    soon(desk, "document.querySelectorAll('.todo-item').length === 1 && document.querySelector('.todo-item').innerText.includes('noise 20')", "Pins shows it from another channel", "document.querySelector('#pins-list')?.innerText")
    shot(desk, "pins")
    desk.click("#pins-panel .page-back")


def search(desk):
    """From one of 30 channels to a message that stands in another one."""
    go(desk, "team20")
    desk.click("#input")
    desk.type("kept while searching")
    desk.click("#local-search-toggle")
    desk.wait("document.activeElement.matches('input')", "the search field")
    desk.type("news 100 for team02")
    hit = "[...document.querySelectorAll('dialog[open] button, dialog[open] [role=option], #find-results button')].find(e => e.checkVisibility({visibilityProperty: true}) && e.innerText.includes('news 100'))"
    if not soon(desk, "!!" + hit, "found", "[document.activeElement.outerHTML.slice(0, 300), document.querySelector('dialog[open]')?.innerText]"):
        shot(desk, "search")
        return
    desk.click(".fb-row")  # the only one
    soon(desk, "activeChannel === 'team02' && [...document.querySelectorAll('.message')].some(m => m.dataset.rawText === 'news 100 for team02' && m.getBoundingClientRect().top > 0 && m.getBoundingClientRect().bottom < innerHeight)", "opened where it stands", "[activeChannel, autoScroll, document.querySelector('#timeline').scrollTop, ...[...document.querySelectorAll('.message')].filter(m => m.dataset.rawText === 'news 100 for team02').map(m => [m.dataset.id, m.style.display, m.className, m.checkVisibility({visibilityProperty: true}), m.getBoundingClientRect().top, m.getBoundingClientRect().height])]")
    shot(desk, "search")
    check("the draft did not come along", desk.js("document.querySelector('#input').value") == "")
    desk.js("closePages(); document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    go(desk, "team20")
    soon(desk, "document.querySelector('#input').value === 'kept while searching'", "and waits in its channel")
    desk.js("document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input', {bubbles: true}))")


def rule_and_job(desk, room, agents):
    """A rule and the title of a job are edited while agents propose rules, make noise and new jobs arrive."""
    go(desk, "team02")
    desk.js("document.querySelector('#rules-panel').classList.contains('hidden') && toggleRulesPanel()")
    desk.wait("ruleRows.some(r => r.text === 'Rule 02 for team02')", "the rules are shown")
    key = desk.js("ruleKey(ruleRows.find(r => r.text === 'Rule 02 for team02'))")
    desk.js(f"editRule({json.dumps(key)})")
    field = f".rule-card[data-key='{key}'] .rule-edit-field"
    desk.fill(field, "Rule 02 for team02, half")
    for n, a in enumerate(agents):
        a.tool("chat_rules", action="propose", rule=f"Proposal {n} from an agent", channel="team02")
    desk.wait("ruleRows.filter(r => /^Proposal/.test(r.text)).length === 4", "four proposals")
    desk.type(" and whole")
    got = desk.js(f"[document.activeElement === document.querySelector({json.dumps(field)}), document.querySelector({json.dumps(field)})?.value]")
    check("the rule being written keeps its text and the cursor", got == [True, "Rule 02 for team02, half and whole"], got)
    shot(desk, "rule")
    press(desk, f".rule-card[data-key='{key}'] .save-btn")
    desk.until(lambda: "Rule 02 for team02, half and whole" in [r["text"] for r in desk.api("rules")], "the rule is saved")
    all_rules = [r["text"] for r in desk.api("rules")]
    check("no other rule was changed", len(all_rules) == 44 and "Rule 02 for team02" not in all_rules and sum("half and whole" in t for t in all_rules) == 1, len(all_rules))
    desk.js("closePages()")

    desk.click(("#side-job .side-name > span", "Job 02 of team02"))
    desk.wait("document.querySelector('#jobs-conv-title').textContent === 'Job 02 of team02'", "the job is open")
    number = desk.js("board.openId")
    desk.click(("#job-state-row button", "Rename…"))
    desk.type("Job 02, renamed")
    for n in range(4):
        desk.api("jobs", "POST", dict(channel="team02", title=f"Late job {n}", status="open", created_by="claude"))
    agents[0].tool("chat_send", job_id=number, message="I am on it", choices=[])
    soon(desk, "document.querySelector('#jobs-conv-messages').innerText.includes('I am on it')", "the agent's answer in the open job")
    got = desk.js("[document.querySelector('.job-title-input')?.value, document.activeElement.className]")
    check("the title being written keeps its text and the cursor", got == ["Job 02, renamed", "job-title-input"], got)
    if got[0] is not None:
        desk.key("Enter")
        desk.until(lambda: any(j["title"] == "Job 02, renamed" and j["id"] == number for j in desk.api("jobs")), "renamed")
    desk.js("closePages()")
    soon(desk, "document.querySelector('#side-job-count').textContent.startsWith('8')", "8 jobs in the left panel", "document.querySelector('#side-job-count').textContent")


def moving_list(desk, room, agents):
    """An agent writes in another job just while the owner presses a row: the number beside that job changes."""
    go(desk, "team02")
    desk.wait("document.querySelectorAll('#side-job .side-name').length === 8", "the list")
    for n in range(3):
        names = desk.texts("#side-job .side-name > span")
        want, other = names[1], names[3]
        number = desk.js(f"board.jobs.find(j => j.title === {json.dumps(other)}).id")
        x, y = desk.spot(("#side-job .side-name > span", want))
        desk.mouse("mouseMoved", x, y)
        desk.mouse("mousePressed", x, y, button="left", clickCount=1)
        pressed = time.time()
        agents[n].tool("chat_send", job_id=number, message=f"progress {n}", choices=[])
        desk.wait(f"board.unread[{number}] === {n + 1}", "the news has come while the button is down")
        time.sleep(.1)
        desk.mouse("mouseReleased", x, y, button="left", clickCount=1)
        print(f"    pressed for {time.time() - pressed:.2f} s", flush=True)
        time.sleep(.5)
        got = desk.js("[document.querySelector('#jobs-panel').classList.contains('hidden'), document.querySelector('#jobs-conv-title').textContent]")
        check("the job that was pressed opens, although the list was drawn meanwhile", got == [False, want], (got, want))
        shot(desk, "moved")
        desk.wait(f"[...document.querySelectorAll('#side-job .side-item')].find(e => e.dataset.row === {json.dumps(other)}).querySelector('.job-unread-dot')?.textContent === '{n + 1}'", "the number is drawn")
        desk.js("board.openId && jobsBack(); closePages()")


def returning(desk, room, how):
    """What is half-written in seven places. `how`: the server dies and comes back, or the page is loaded again."""
    for channel in ("team14", "team15", "team16"):  # clean, also after a step that stopped
        desk.js(f"switchChannel('{channel}'); clearAttachments(); document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input', {{bubbles: true}}))")
    left = {"team14": "draft for fourteen", "team15": "draft for fifteen", "team16": "with a file"}
    for channel, words in left.items():
        go(desk, channel)
        desk.wait(f"activeChannel === '{channel}'", channel)
        desk.click("#input")
        desk.type(words)
        if channel == "team16":
            desk.js("uploadFiles([new File(['price,1\\n'], 'prices.csv', {type: 'text/csv'})]).then(() => 1)")
            desk.wait("pendingAttachments.length === 1", "attached")
    go(desk, "team02")
    desk.wait("activeChannel === 'team02'", "team02")
    if not desk.js("board.jobs.some(j => j.title === 'Late job 0')"):
        desk.api("jobs", "POST", dict(channel="team02", title="Late job 0", status="open", created_by="claude"))
    desk.click(("#side-job .side-name > span", "Late job 0"))
    desk.wait("document.querySelector('#jobs-conv-title').textContent === 'Late job 0'", "the job is open")
    desk.click("#jobs-conv-input-text")
    desk.type("half an answer in the job")
    desk.js("jobsBack()")
    desk.js("showCreateJob()")
    desk.wait("!!document.querySelector('.job-create-title')", "the form")
    desk.fill(".job-create-title", "Half a job")
    desk.fill(".job-create-body", "and half its text")
    desk.js("closePages()")  # like "Back to chat": it is there again next time
    # Rules was open, so its drafts are seen. The number of the same rules may not grow by loading the page.
    desk.js("toggleRulesPanel()")
    time.sleep(.5)
    desk.js("closePages()")
    badge = "document.querySelector('#rules-badge').classList.contains('hidden') ? '' : document.querySelector('#rules-badge').textContent"
    waits = desk.js(badge)
    if how == "restart":
        kill(room)
        again(room)
        def back():
            try:
                return room.js("typeof ws !== 'undefined' && ws?.readyState === 1 && !historyLoading")
            except (AssertionError, RuntimeError):
                return False  # it is loading again just now
        stands = """document.querySelector('#connection-notice button')?.checkVisibility({visibilityProperty: true}) && [document.querySelector('#connection-notice').innerText,
            [...document.querySelectorAll('.job-create-title, .job-create-body, #jobs-conv-input-text')].filter(i => i.value.trim() && i.checkVisibility({visibilityProperty: true, opacityProperty: true}) && i.getBoundingClientRect().left < innerWidth).length]"""
        for _ in range(200):
            if back():
                break
            time.sleep(.05)
        else:
            shot(desk, "not-back")
            said = desk.js(stands)
            check("restart: the page comes back by itself, or shows the text it wants to have copied", said and said[1] > 0, said)
            desk.click("#connection-notice button")
            time.sleep(1)
            ready(room)
    else:
        room.js("window.__old = 1; location.reload()")
        for _ in range(100):
            try:
                if room.js("!window.__old"):
                    break
            except (AssertionError, RuntimeError):
                pass
            time.sleep(.05)
        ready(room)
    time.sleep(.5)
    check(f"{how}: the number at Rules", desk.js(badge) == waits, (desk.js(badge), waits))
    check(f"{how}: the same channel is open", desk.js("activeChannel") == "team02", desk.js("activeChannel"))
    for channel, words in left.items():
        go(desk, channel)
        soon(desk, f"activeChannel === '{channel}' && document.querySelector('#input').value === {json.dumps(words)}", f"{how}: the draft in #{channel}", "[activeChannel, document.querySelector('#input').value]", 30)
    soon(desk, "pendingAttachments.length === 1 && pendingAttachments[0].name === 'prices.csv' && !!document.querySelector('.attachment-preview')?.checkVisibility({visibilityProperty: true})", f"{how}: the file is still attached", "JSON.stringify(pendingAttachments)", 30)
    shot(desk, how)
    desk.click("#input")
    desk.key("Enter")
    desk.until(lambda: any(m["text"].endswith("with a file") and m.get("attachments") for m in messages(desk, "team16")), "sent with its file")
    check(f"{how}: and can be sent with its file", True)
    for channel in ("team14", "team15"):
        go(desk, channel)
        desk.wait(f"activeChannel === '{channel}'", channel)
        desk.js("document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input', {bubbles: true}))")
    go(desk, "team02")
    desk.wait("activeChannel === 'team02'", "team02")
    desk.js("showBoard('team02', false); document.querySelector('#jobs-panel').classList.contains('hidden') && toggleJobsPanel()")
    desk.js("board.openId && jobsBack(); document.querySelector('.job-create-form') || showCreateJob()")
    got = desk.js("['.job-create-title', '.job-create-body'].map(s => document.querySelector(s)?.value)")
    check(f"{how}: the half-written job", got == ["Half a job", "and half its text"], got)
    desk.js("document.querySelector('.job-create-form')?.remove(); closePages()")
    desk.click(("#side-job .side-name > span", "Late job 0"))
    desk.wait("document.querySelector('#jobs-conv-title').textContent === 'Late job 0'", "the job is open")
    got = desk.js("document.querySelector('#jobs-conv-input-text').value")
    check(f"{how}: the half-written answer in a job", got == "half an answer in the job", repr(got))
    # Left again before its messages have come: the answer must still be there.
    got = desk.js("(() => { const id = board.openId; jobsBack(); openJobConversation(id); jobsBack(); openJobConversation(id); return document.querySelector('#jobs-conv-input-text').value; })()")
    check(f"{how}: the half-written answer survives leaving the job while it loads", got == "half an answer in the job", repr(got))
    desk.js("document.querySelector('#jobs-conv-input-text').value = ''; closePages()")


def main():
    with LiveRoom(1280, 1000) as room:
        desk = Desk(room)
        desk.open()
        jobs, rules = fill_house(desk)
        agents = [Agent(room, base) for base in ("claude", "codex", "gemini", "qwen")]
        desk.open()
        desk.wait("Object.keys(agentConfig).length >= 4 && soundEnabled", "the page is ready")
        only = [a for a in sys.argv[1:] if a in ("numbers", "talking", "questions", "pins", "search", "rule", "moving", "reload", "restart")]
        for step, work in (("numbers", lambda: numbers(desk, jobs, rules, "after the start")), ("talking", lambda: talking(desk, room, agents)),
                           ("questions", lambda: questions(desk, room, agents)), ("pins", lambda: pins(desk, room, agents)),
                           ("search", lambda: search(desk)), ("rule and job", lambda: rule_and_job(desk, room, agents)),
                           ("moving list", lambda: moving_list(desk, room, agents)), ("reload", lambda: returning(desk, room, "reload")), ("restart", lambda: returning(desk, room, "restart"))):
            start = time.time()
            if only and step.split()[0] not in only:
                continue
            try:
                work()
            except AssertionError as error:
                shot(desk, "stopped")
                check(step, False, str(error)[:600])
                desk.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); closePages()")
            print(f"-- {step}: {time.time() - start:.0f} s", flush=True)
        errors = desk.js("window.__errors || []")
        check("no error in the page", not errors, errors)
        for a in agents:
            a.on = False
    print(f"{done} checks, {len(faults)} faults")
    if faults:
        raise SystemExit("\n".join(faults))


if __name__ == "__main__":
    main()
