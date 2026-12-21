"""Quit-only evidence. Keep room content and registration secrets off the wire."""

from wingsdesk.server.session_store import RUNNING


def store_reasons(state):
    reasons = {}
    for session in state.session_store.list_all():
        if session["state"] in RUNNING:
            for name in session["cast"].values():
                reasons[name] = "Session in progress"
    for job in state.jobs.list_all():
        # JobStore.ask moves a job to "done" while agents are still working.
        if job["status"] == "archived" or job.get("ready"):
            continue
        for name in job.get("asked", ()):
            if name not in job.get("finished", ()):
                reasons[name] = "Job in progress"
        if job["status"] == "open" and job.get("assignee"):
            reasons[job["assignee"]] = "Open job"
    for store in (state.rules, state.skills):
        for card in store.list_all():
            if card.get("status") in ("pending", "proposed"):
                reasons[card["author"]] = "Proposal awaiting review"
    return reasons


def room_reasons(state, guest, reasons):
    # Sharing SQLite connections belong to the server loop.
    if state.sharing is not None:
        for (name,) in state.sharing.db.execute("""
                SELECT DISTINCT c.name FROM agent_access a
                JOIN members m ON m.id=a.member
                JOIN channel_registrations c ON c.room=m.room AND c.agent=a.agent
                WHERE a.state='waiting'"""):
            reasons[name] = "Guest request pending"
    if guest is not None:
        for mirror in guest.all.values():
            for request, offer in guest.local.pending(mirror):
                if request["state"] == "waiting":
                    reasons[offer["name"]] = "Guest request pending"
    status_by_name = state.agents.get_status()
    for name, status in status_by_name.items():
        if status["busy"] or status["unread"]:
            reasons[name] = "Active or unread request"
        if not status["available"]:
            reasons[name] = "Agent disconnected"
    return {name: reasons[name] for name in status_by_name if name in reasons}
