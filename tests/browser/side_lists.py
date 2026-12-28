"""Jobs and workspaces in the left panel, their # in a message, and the job's result in the channel.

Run: ../../.tools/desktop-qt/bin/python side_lists.py
"""
import json
import time

from jobs_panel import stored
from job_review import verify_job
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

BOX = "document.querySelector('#input')"


def call(desk, url, body, method="POST"):
    return desk.js(f"""fetch({json.dumps(url)}, {{method: '{method}', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}},
        body: JSON.stringify({json.dumps(body)})}}).then(r => r.json())""")


def names(desk, kind):
    return desk.js(f"[...document.querySelectorAll('#side-{kind} .side-name span')].map(e => e.textContent)")


def hash_of(desk, kind, name):
    n = names(desk, kind).index(name) + 1
    return f"#side-{kind} .side-item:nth-child({n}) .side-hash"


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        claude, codex = Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        job, other = (call(desk, "/api/jobs", {"title": t, "channel": "general", "created_by": "maya"})["id"] for t in ("Export the report", "Fix <b>cart</b> totals"))
        call(desk, "/api/workspaces?channel=general", {"name": "online-shop"})
        desk.js("Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-job .side-item').length === 2 && document.querySelectorAll('#side-workspace .side-item').length === 1", "the left lists")
        check("names are text", "Fix <b>cart</b> totals" in names(desk, "job"), names(desk, "job"))
        check("no second button at the top", not desk.sees("#jobs-toggle") and desk.sees("#side-foot #rules-toggle + #approvals-toggle") and desk.sees("#rules-toggle") and not desk.js("!!document.querySelector('#side-rule')") and not desk.sees("#changes-toggle") and desk.sees("#pins-toggle"))

        desk.fill("#input", "Check #export")
        desk.type(" ")
        check("space keeps the picker open", desk.sees("#tag-menu"))
        desk.type(" the rep")
        desk.key("Tab")
        check("Tab replaces the whole query", desk.js(f"{BOX}.value") == "Check #Export-the-report ")
        check("picked job stays closed", not desk.sees("#tag-menu") and desk.js(f"Tags.refs({BOX}.value)[0]?.id") == str(job))
        desk.type("and #online sh")
        check("spaces also match workspace hyphens", desk.sees("#tag-menu"))
        desk.key("Escape")
        desk.type("op")
        check("Escape stays dismissed", not desk.sees("#tag-menu"))
        desk.js("Tags.clear()")

        desk.js("window.savedJobs = window.tagJobs; window.tagJobs = () => [{id: 11, title: 'Install the first update'}, {id: 12, title: 'Install the second update'}]")
        desk.fill("#input", "Please #install the ")
        check("both titles match", desk.js("document.querySelectorAll('#tag-menu .tag-item').length") == 2)
        desk.type("sec")
        check("third word narrows the list", desk.js("document.querySelectorAll('#tag-menu .tag-item').length") == 1)
        desk.key("Tab")
        check("second job selected", desk.js(f"Tags.refs({BOX}.value)[0]?.id") == "12")
        desk.js("window.tagJobs = window.savedJobs; delete window.savedJobs; Tags.clear()")

        # Files only after a workspace and a slash (paths.py). Alone, a # shows workspaces, jobs, rules and channels in this order.
        desk.js("""window.realFetch = window.fetch; window.fetch = (url, o) => {
            const u = new URL(String(url), location.origin);
            if (u.pathname !== '/api/tags') return realFetch(url, o);
            const tags = [1, 2, 3, 4, 5].map(i => ({type: 'commit', id: 'c' + i, name: 'c' + i + ' on the cart'}));
            return Promise.resolve(new Response(JSON.stringify({tags}), {headers: {'Content-Type': 'application/json'}})); }""")
        rows = "[...document.querySelectorAll('#tag-menu .tag-item')].map(r => r.querySelector('.tag-kind').textContent)"
        desk.fill("#input", "#on")
        desk.wait(f"{rows}.includes('Commit')", "commits that fit")
        kinds = desk.js(rows)
        check("workspace first, commits last and few, no files", kinds[0] == "Workspace" and kinds[-3:] == ["Commit"] * 3 and kinds.count("Commit") == 3 and "File" not in kinds, kinds)
        check("the list says how to find a file", "Type / after a workspace" in desk.js("document.querySelector('#tag-menu .tag-hint').textContent"))
        desk.js("window.fetch = realFetch; Tags.clear()")
        desk.fill("#input", "")

        # The # goes where the cursor is. What stands in the message stays, and nothing is sent.
        desk.fill("#input", "@codex what is left on  today")
        desk.js(f"{BOX}.setSelectionRange(23, 23)")
        desk.click(hash_of(desk, "job", "Fix <b>cart</b> totals"))
        value = desk.js(f"{BOX}.value")
        check("the tag stands at the cursor", value == "@codex what is left on #Fix-bcartb-totals today", value)
        desk.click(hash_of(desk, "workspace", "online-shop"))
        refs = desk.js(f"Tags.refs({BOX}.value).map(r => [r.type, r.id])")
        check("with the exact job and workspace", refs[0] == ["job", str(other)] and refs[1][0] == "workspace", refs)
        check("nothing was sent", desk.js("document.querySelectorAll('#messages .chat-bubble').length") == 0)
        desk.key("Enter")
        desk.wait("document.querySelectorAll('#messages .msg-tag').length === 2", "the sent message")
        check("the job's state stands in the tag", desk.js("document.querySelector('.msg-tag-state').textContent") == "active")
        check("a question starts no work", not stored(desk, other).get("asked"))

        # The name opens the details in the middle. The chat underneath keeps its draft.
        desk.fill("#input", "half a message")
        desk.click("#side-job .side-item .side-name")
        desk.wait("document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true}) && document.querySelectorAll('#side-job .side-item.active').length === 1", "the job, marked on the left")
        box = desk.js("(() => { const p = document.querySelector('#jobs-panel').getBoundingClientRect(), m = document.querySelector('#app-main').getBoundingClientRect(); return [p.left - m.left, p.right - m.right, p.top - m.top, p.bottom - m.bottom].map(Math.abs); })()")
        check("over the whole middle", max(box) < 2, box)
        claude.tool("chat_send", channel="general", message="The list is sorted now.", choices=[])
        desk.wait("document.querySelector('#jobs-conversation-view .page-back').textContent === '← Back to chat (1 new)'", "a message that came meanwhile is counted")
        count = "document.querySelector('.channel-sidebar-row.active .channel-sidebar-row-unread')?.textContent || ''"
        desk.wait(f"({count}) === '1'", "and on the left too, at the open channel")
        desk.click("#side-workspace .side-name")
        desk.wait("document.querySelector('#jobs-panel').classList.contains('hidden') && document.querySelector('#changes-panel').checkVisibility({visibilityProperty: true})", "one page at a time")
        desk.click("#changes-panel .page-back")
        desk.wait("!document.querySelector('#app-main > aside:not(.hidden)')", "back in the chat")
        desk.wait(f"({count}) === ''", "the chat is in sight: no count on the left")
        check("the draft is still there", desk.js(f"{BOX}.value") == "half a message")
        desk.click("#side-job .side-more")
        desk.wait("document.querySelector('#jobs-list-view').checkVisibility({visibilityProperty: true})", "all jobs")
        desk.click(".channel-sidebar-row.active")
        desk.wait("!document.querySelector('#app-main > aside:not(.hidden)')", "a click on the channel leads back too")

        # Beside the chat: both in sight, the line between them can be pulled, and the choice stays.
        place = "(() => { const at = s => document.querySelector(s).getBoundingClientRect(), p = at('#jobs-panel'), f = at('footer'), m = at('#app-main'); return [p.left - f.right, m.right - p.right, p.width, p.bottom - m.bottom, p.top - m.top]; })()"
        desk.click("#side-job .side-item .side-name")
        desk.click("#jobs-conversation-view .page-mode[aria-label='Beside the chat']")
        desk.wait("document.querySelector('#input').checkVisibility({visibilityProperty: true})", "the message box beside the job")
        gap, right, wide, bottom, top = desk.js(place)
        check("no overlap, full height", abs(gap) < 2 and abs(right) < 2 and abs(bottom) < 2 and abs(top) < 2 and wide > 340, desk.js(place))
        desk.pull("#page-grip", -60)
        check("pulled wider", abs(desk.js(place)[2] - wide - 60) < 12, (wide, desk.js(place)))
        desk.fill("#input", "half a message")
        desk.click(hash_of(desk, "job", "Export the report"))
        check("a # keeps the job open", desk.js(f"{BOX}.value") == "half a message #Export-the-report " and desk.sees("#jobs-conversation-view"))
        desk.reload()
        desk.wait("document.querySelectorAll('#side-job .side-item').length === 2", "drawn again")
        desk.click("#side-job .side-item .side-name")
        desk.wait("document.querySelector('#app-main').classList.contains('beside')", "still beside")
        check("with the same width", abs(desk.js(place)[2] - wide - 60) < 12, desk.js(place))
        room.resize(800, 800)
        desk.wait("!document.querySelector('#app-main').classList.contains('beside')", "a narrow window has no room for both")
        check("and offers no choice", not desk.sees("#jobs-conversation-view .page-mode"))
        room.resize(1280, 800)
        desk.wait("document.querySelector('#app-main').classList.contains('beside')", "beside again")
        check("size and close stand in the corner, as on a window", desk.js("""(() => { const a = document.querySelector('#jobs-panel').getBoundingClientRect(), [m, x] = ['.page-mode', '.page-close'].map(s => document.querySelector('#jobs-conversation-view ' + s).getBoundingClientRect());
            return m.right <= x.left && a.right - x.right < 16 && x.top - a.top < 16 && m.top === x.top; })()""") and not desk.sees("#jobs-conversation-view .page-back"))
        desk.click("#jobs-conversation-view .page-mode[aria-label='Full width']")
        desk.wait("!document.querySelector('#input').checkVisibility({visibilityProperty: true})", "over the chat again")
        desk.click("#jobs-conversation-view .page-back")

        # Start from the list, answer in the channel.
        desk.fill("#input", "")
        desk.click("#side-job .side-more")
        desk.click((f".job-card[data-id='{job}'] .job-ask", "Ask to start"))
        desk.wait(f"{BOX}.value.includes('please start #Export-the-report') && {BOX}.checkVisibility({{visibilityProperty: true}})", "the request stands in the message box")
        check("not asked before Send", not stored(desk, job).get("asked"))
        asked = desk.js(f"{BOX}.value")
        desk.key("Enter")
        desk.wait("!![...document.querySelectorAll('.msg-tag-state')].find(e => e.textContent === 'being worked on')", "the tag says that somebody works on it")
        who = stored(desk, job)["asked"]
        check("the agent named in the message", len(who) == 1 and asked.startswith("@" + who[0]), (asked, who))
        worker = claude if who == ["claude"] else codex
        ref = json.loads(worker.tool("chat_read", channel="general"))[-1]["refs"][0]
        check("the agent learns what to do", ref["start"] is True and f"chat_read(job_id={job})" in ref["use"], ref)
        worker.tool("chat_read", job_id=job)
        report = "[done] The file opens in Excel.\n\n**Tested:** 3 files. <img src=x onerror=window.__bad=1>"
        worker.tool("chat_send", job_id=job, message=report, choices=[])
        desk.wait("!!document.querySelector('.job-outcome .proposal-accept')", "the result as a card")
        check("with the report", "The file opens in Excel." in desk.text(".job-outcome") and not desk.js("!!window.__bad"))
        desk.wait("document.querySelector('#side-job-count').textContent === '1 to check'", "and a number on the left")

        # What is missing is written in the card. An older card can't close the job any more.
        desk.click((".job-outcome button", "Not finished…"))
        desk.click((".job-outcome button", "Cancel"))
        desk.click((".job-outcome button", "Not finished…"))
        desk.type("The date column is empty.")
        desk.key("Enter")
        desk.wait("document.querySelector('.job-outcome .proposal-pill').textContent === 'Continued'", "the old card")
        check("without Close job", desk.texts(".job-outcome button") == ["Open job"], desk.texts(".job-outcome button"))
        last = stored(desk, job)["messages"][-1]["text"]
        check("the agent got it in the job", last == f"@{who[0]} The date column is empty.", last)
        worker.tool("chat_read", job_id=job)
        verify_job(worker, codex if worker is claude else claude, job, "The date column is empty.")
        worker.tool("chat_send", job_id=job, message="[done] The dates are filled in.", choices=[])
        desk.wait("document.querySelectorAll('.job-outcome .proposal-accept').length === 1", "only the newest card asks")
        desk.click((".job-outcome button", "Close job"))
        desk.wait("[...document.querySelectorAll('.job-outcome .proposal-pill')].every(e => e.textContent === 'Closed')", "closed")
        check("and gone from the left list", names(desk, "job") == ["Fix <b>cart</b> totals"], names(desk, "job"))
        desk.reload()
        desk.wait("[...document.querySelectorAll('.job-outcome .proposal-pill')].map(e => e.textContent).join() === 'Closed,Closed'", "the same after loading the page again")

        # A closed list stays closed; "+" makes a new one.
        desk.click("#side-head-job .side-fold")
        desk.reload()
        desk.wait("document.querySelectorAll('#side-job .side-item').length === 1", "drawn again")
        # Just after loading, the left panel may still be fading in: what counts is how it stands once drawn.
        desk.wait("!document.querySelector('#side-job').checkVisibility({opacityProperty: true, visibilityProperty: true}) && document.querySelector('#side-head-job').checkVisibility({opacityProperty: true, visibilityProperty: true})", "the list stays closed")
        check("the list stays closed", not desk.sees("#side-job") and desk.sees("#side-head-job"))
        for kind, field in (("job", ".job-create-title"), ("rule", ".rule-create-text"), ("workspace", "#workspace-name")):
            if kind == "rule":
                desk.click("#rules-toggle")
                desk.click("#rules-panel .jobs-create-btn")
            else:
                desk.click(f"#side-head-{kind} .channel-sidebar-header-add")
            desk.wait(f"!!document.querySelector('{field}')?.checkVisibility({{visibilityProperty: true}})", f"a new {kind}")
            time.sleep(.2)
        claude.on = codex.on = False
    print("side_lists: all passed", flush=True)


if __name__ == "__main__":
    main()
