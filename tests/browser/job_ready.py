"""A job from "Ask … to start" to "Close job": who was asked, who reported, and what the person still has to do.

Run: ../../.tools/desktop-qt/bin/python job_ready.py [--shots DIR]
"""
import base64
import json
import sys
import time
from pathlib import Path

from jobs_panel import INPUT, back, card, make, open_job, stored
from job_review import verify_job
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
NEXT, STATE = "#job-next", "#job-state-row .job-state"
REPORT = "[done] The file opens in Excel with all 6 columns.\n\n**Tested:** 3 files, one empty. **Not tested:** very large files."


def shot(desk, name):
    if SHOTS:
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png")["data"]))


def says(desk, words):
    desk.wait(f"document.querySelector('{NEXT}').innerText.includes({json.dumps(words)})", words)


def count(desk):
    return desk.js("(b => b.classList.contains('hidden') ? 0 : Number(b.textContent))(document.querySelector('#jobs-badge'))")


def main():
    with LiveRoom(1280, 720) as room:
        desk = Desk(room)
        desk.open()
        desk.click("#jobs-toggle")
        job, other = make(desk, "Export the report as Excel", body="Done when the file opens in Excel with all columns."), make(desk, "Sort the list by date")
        desk.wait("document.querySelectorAll('#jobs-list .job-card').length === 2", "both cards")
        time.sleep(.4)
        for part in ("to the right of the buttons", "at the lower edge"):
            x, y = desk.js(f"""(() => {{ const c = document.querySelector('{card(job)}').getBoundingClientRect(), b = document.querySelector('{card(job)} .job-controls').getBoundingClientRect();
                return {json.dumps(part)} === 'at the lower edge' ? [c.left + 14, c.bottom - 3] : [c.right - 12, b.top + b.height / 2]; }})()""")
            for kind in ("mousePressed", "mouseReleased"):
                room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
            desk.wait(f"board.openId === {job} && document.querySelector('#jobs-conversation-view').checkVisibility({{visibilityProperty: true}})", f"a click {part} opens the job")
            back(desk)
        open_job(desk, job)
        says(desk, "No agent is running")
        back(desk)
        claude, codex = Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        open_job(desk, job)
        says(desk, "Nobody has started yet.")
        hint = lambda: desk.js(f"document.querySelector('{INPUT}').placeholder")
        check("the empty box says that nobody answers", hint() == "Write a note…", hint())
        shot(desk, "1-new")
        desk.js("(l => { l.value = 'codex'; l.dispatchEvent(new Event('change')); })(document.querySelector('#job-reply-target'))")
        check("the button names the chosen agent", "Ask Codex to start" in desk.text(NEXT), desk.text(NEXT))
        desk.js("(l => { l.value = 'claude'; l.dispatchEvent(new Event('change')); })(document.querySelector('#job-reply-target'))")
        check("and what to ask the chosen agent", hint() == "What should be done?", hint())
        desk.fill(INPUT, "my draft")
        desk.click((NEXT + " button", "Ask Claude to start"))
        says(desk, "Claude was asked to work on this.")
        check("the request is in the job, the draft stays", stored(desk, job)["messages"][-1]["text"] == "@claude Please start this job." and desk.js(f"document.querySelector('{INPUT}').value") == "my draft")
        desk.fill(INPUT, "")
        shot(desk, "2-asked")

        refused = claude.tool("chat_send", job_id=job, message=REPORT, choices=[])
        check("an agent that has not read the job can't report it", refused.startswith("Not sent") and len(stored(desk, job)["messages"]) == 1, refused)
        check("the job tells the agent how to report", "[done]" in claude.tool("chat_read", job_id=job))
        claude.tool("chat_send", job_id=job, message="Half of it works. Which date format do you want?", choices=[])
        check("progress and questions don't finish it", "ready" not in stored(desk, job) and desk.text(STATE) == "Active")
        back(desk)
        verify_job(claude, codex, job, "Please start this job.")
        answer = claude.tool("chat_send", job_id=job, message=REPORT, choices=[])
        check("the agent learns that a person closes it", "A person closes it" in answer, answer)
        desk.wait(f"!!document.querySelector('{card(job)} .job-ready')", "the list says Ready to check")
        check("it is first in the list", desk.js("document.querySelector('#jobs-list .job-card').dataset.id") == str(job))
        lines = "[...document.querySelectorAll('#messages .job-outcome .proposal-title')].map(e => e.textContent)"
        check("one card in the chat says so", desk.js(lines) == ["Export the report as Excel"], desk.js(lines))
        shot(desk, "3-list")
        claude.tool("chat_send", job_id=job, message=REPORT, choices=[])
        check("the same report again makes no second line", len(desk.js(lines)) == 1)

        open_job(desk, job)
        says(desk, "Claude says this is finished. Please check it.")
        check("the report is in view", desk.js("(m => m.scrollTop + m.clientHeight >= m.scrollHeight - 2)(document.querySelector('#jobs-conv-messages'))"))
        check("the box helps to ask", hint() == "Is this job finished?", hint())
        check("the state says it too", desk.text(STATE) == "Ready to check")
        check("read, it still waits for the person", count(desk) == 1 and desk.js(f"!!board.jobs.find(j => j.id === {job}).ready"), count(desk))
        shot(desk, "4-ready")
        desk.open()
        desk.js("document.querySelector('#jobs-panel').classList.contains('hidden') && toggleJobsPanel()")
        desk.wait(f"!!document.querySelector('{card(job)} .job-ready')", "still there after opening the page again")
        check("and counted once", count(desk) == 1, count(desk))

        open_job(desk, job)
        desk.click((NEXT + " button", "Not finished…"))
        says(desk, "Write below what is missing")
        desk.click((NEXT + " button", "Cancel"))
        says(desk, "Claude says this is finished")
        check("Cancel changes nothing", "ready" in stored(desk, job))
        desk.click((NEXT + " button", "Not finished…"))
        desk.type("Please test a large file too.")
        check("the box asks what is missing", hint() == "What is missing?", hint())
        shot(desk, "5-missing")
        desk.key("Enter")
        says(desk, "Claude was asked to work on this.")
        check("the job is active again and the agent has the words", "ready" not in stored(desk, job) and stored(desk, job)["messages"][-1]["text"] == "@claude Please test a large file too.")
        check("nothing is counted any more", count(desk) == 0, count(desk))
        check("an old report doesn't count", claude.tool("chat_send", job_id=job, message=REPORT, choices=[]).startswith("Not sent"))
        claude.tool("chat_read", job_id=job)
        verify_job(claude, codex, job, "Please test a large file too.")
        claude.tool("chat_send", job_id=job, message="[done] A file with 100,000 rows opens too.", choices=[])
        says(desk, "Claude says this is finished")
        desk.click(("#job-state-row button", "Close job"))
        desk.wait(f"document.querySelector('{STATE}').textContent === 'Closed'", "closed")
        check("closed: no next step, nothing to count", not desk.sees(NEXT) and count(desk) == 0)
        check("a closed job takes no report", "is closed" in claude.tool("chat_send", job_id=job, message=REPORT, choices=[]))

        # --- two agents share one job ---
        back(desk)
        open_job(desk, other)
        desk.api(f"jobs/{other}/messages", "POST", {"text": "@claude @codex Please start this job.", "sender": "user", "ask": True})
        says(desk, "Claude and Codex were asked")
        for agent in (claude, codex):
            agent.tool("chat_read", job_id=other)
        verify_job(codex, claude, other, "@codex Please start this job.")
        verify_job(claude, codex, other, "@claude")
        codex.tool("chat_send", job_id=other, message="[done] The change is made.", choices=[])
        says(desk, "Codex finished. Claude still works on it.")
        check("one of two is not ready", "ready" not in stored(desk, other) and desk.text(STATE) == "Active")
        claude.tool("chat_send", job_id=other, message="[done] The tests pass.", choices=[])
        says(desk, "Codex and Claude say this is finished.")
        check("nothing is cut off", not desk.fits("#jobs-panel"), desk.fits("#jobs-panel"))
        # --- a person tells an agent to close it ---
        say = lambda text, **more: desk.api("send", "POST", {"text": text, "channel": "general", **more})
        close = lambda agent, number: agent.tool("chat_send", job_id=number, message="[close] All parts are checked.", choices=[])
        third = make(desk, "Add a dark theme")
        refused = close(claude, third)
        check("no agent closes a job on its own", refused.startswith("Not closed") and stored(desk, third)["status"] != "archived", refused)
        desk.js(f"sendMessage.call(null, document.querySelector('#input').value = '@claude hello')")
        check("a message that doesn't name the job is not enough", close(claude, third).startswith("Not closed"))
        desk.api(f"jobs/{third}/messages", "POST", {"text": "@codex please close this job", "sender": "user", "ask": True})
        verify_job(codex, claude, third, "please close this job")
        check("the words to another agent don't count", close(claude, third).startswith("Not closed"))
        codex.tool("chat_send", job_id=third, message="@claude please close this job", choices=[])
        check("nor do an agent's words", close(claude, third).startswith("Not closed"))
        told = close(codex, third)
        check("the agent that was told closes it", "is closed" in told and stored(desk, third)["status"] == "archived", told)
        desk.wait("[...document.querySelectorAll('#messages .message')].some(m => m.textContent.includes('codex closed the job') && m.textContent.includes('please close this job'))", "the chat says who asked")
        desk.api(f"jobs/{third}", "PATCH", {"status": "open"})
        check("opened again, the old request is used up", close(codex, third).startswith("Not closed"))
        check("no error in the page", not desk.js("__errors.length"), desk.js("__errors"))
        claude.on = codex.on = False
    print("job_ready: all passed")


if __name__ == "__main__":
    main()
