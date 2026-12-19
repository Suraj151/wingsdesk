"""Unread updates appear beside the job while the owner stays in chat."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check
from side_lists import call


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        claude = Agent(room, "claude")
        job = call(desk, "/api/jobs", {"title": "Export the report", "channel": "general", "created_by": "maya"})["id"]
        call(desk, "/api/jobs", {"title": "Other job", "channel": "general", "created_by": "maya"})
        desk.wait("document.querySelectorAll('#side-job .side-item').length === 2", "two jobs")
        claude.tool("chat_read", job_id=job)
        for n in (1, 2):
            claude.tool("chat_send", job_id=job, message=f"Update {n}", choices=[])
            desk.wait(f"document.querySelector('#side-job .job-unread-dot')?.textContent === '{n}'", "badge count")
        check("only the updated job",desk.js("document.querySelectorAll('#side-job .job-unread-dot').length===1 && document.querySelector('#side-job .job-unread-dot').parentNode.querySelector('span').textContent==='Export the report'"))
        desk.click("#side-job .job-unread-dot")
        desk.wait("!document.querySelector('#side-job .job-unread-dot')", "clears after opening")
        check("the closed list says it too", desk.js("document.querySelector('#side-job-count').textContent") == "2")
        claude.tool("chat_rules", action="propose", rule="Run the tests before saying done")
        desk.wait("document.querySelector('#side-rule .side-item.hot small')?.textContent === 'Needs you'", "a proposed rule needs the person")
        check("the rules head counts it", desk.js("document.querySelector('#side-rule-count').textContent") == "1 needs you")
        desk.js("""SessionSetup.dock([{id: 1, channel: 'general', template_name: 'Brainstorm', current_phase: 0, total_phases: 2, state: 'review'},
            {id: 2, channel: 'other', template_name: 'Bug Hunt', current_phase: 0, total_phases: 2, state: 'active', current_agent: 'claude'}])""")
        check("a session with a result needs the person", desk.js("[document.querySelectorAll('.session-dock-row.needs-you').length, document.querySelector('#session-dock-count').textContent]") == [1, "1 needs you"])
        print("badge passed")


if __name__ == "__main__":
    main()
