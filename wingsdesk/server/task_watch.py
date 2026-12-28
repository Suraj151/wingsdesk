"""Follow up on recorded work independently of the unread-message cursor."""
import logging
import time

from wingsdesk.server.jobs import accepts_work
log = logging.getLogger(__name__)


def _ledger(channel, job):
    from wingsdesk.server import state
    if state.expectations:
        room = state.sharing.rooms.get(channel) if state.sharing else None
        return state.expectations.ledger(channel, room, job)


def assigned(channel, message, agent, job=0):
    try:
        ledger = _ledger(channel, job)
        if ledger:
            ledger.assigned(channel, message, agent)
    except Exception:
        log.exception("Cannot record assignment in %s", channel)


def record_away(channel, room, message, routed, job=0):
    """An owner's explicit request survives a stopped agent. This never grants access or triggers a wake."""
    from wingsdesk.server import state
    from wingsdesk.server.router import named_for_owner

    try:
        host = state.sharing
        if not room or not host or host.rooms.get(channel) != room or not state.registry:
            return
        for name in named_for_owner(message["text"], host.owner).difference(routed):
            if host.selection.includes(room, name):
                assigned(channel, message, name, job)
    except Exception:
        log.exception("Cannot record offline request in %s", channel)


def _activity(agent, channel, job, bridge):
    """Use a fresh tool signal only when it has one unambiguous destination."""
    from wingsdesk.server.broadcast import _progress
    signal = _progress.rows.get(agent, {})
    if (signal.get("channel") != channel or signal.get("also")
            or not signal.get("activity", "").startswith("tool:")
            or (bridge.last_job(agent) or 0) != job):
        return 0
    return _progress.last_detail.get(agent, 0)


def schedule(state, bridge):
    """Check requests on the server loop that owns the shared channel database."""
    loop = state._event_loop
    if loop is None or not loop.is_running():
        return
    host = state.sharing

    def run():
        if state._event_loop is loop and state.sharing is host:
            check(state, bridge)

    try:
        loop.call_soon_threadsafe(run)
    except RuntimeError:
        if not loop.is_closed():
            raise


def check(state, bridge, now=None):
    now = time.time() if now is None else now
    failed = False
    try:
        for store in state.expectations.ledgers():
            seen = set()
            rows = store.pending_tasks()
            requests = {}
            for row in rows:
                requests.setdefault((row["agent"], row["channel"]), set()).add(row["request"])
            for row in rows:
                try:
                    key = row["agent"], row["channel"], row["request"]
                    if key not in seen:
                        seen.add(key)
                        _check_row(state, bridge, store, now, row, len(requests[key[:2]]) == 1)
                except Exception:
                    failed = True
                    log.exception("Cannot check pending point %s", row.get("id"))
    except Exception:
        failed = True
        log.exception("Cannot open task records")
    count = getattr(state.expectations, "_watch_errors", 0) + 1 if failed else 0
    state.expectations._watch_errors = count
    if count == 2:
        from wingsdesk.server.store import reserved_channel
        for channel in getattr(state, "room_settings", {}).get("channels", []):
            if not reserved_channel(channel) and not bridge.shared_destination(channel):
                state.store.add("system", "Some request checks failed twice. Check the WingsDesk log.",
                                msg_type="system", channel=channel)
                break


def _check_row(state, bridge, store, now, row, sole):
    _, room, job = store._destination or ("", "", 0)
    agent, channel, request = row["agent"], row["channel"], row["request"]
    if now - row["updated"] < 600:
        return
    if room:
        host = state.sharing
        if not host or host.rooms.get(channel) != room or not host.selection.includes(room, agent):
            return
    elif bridge._expectations(channel, agent) is not state.expectations:
        return
    if job:
        jobs = host.work(room).jobs if room else state.jobs
        if jobs is None:
            raise RuntimeError("The job store is unavailable")
        thread = jobs.get(job)
        if not accepts_work(thread) or not room and thread.get("channel") != channel:
            return
        original = next((m for m in thread["messages"] if m["id"] == request), None)
    else:
        original = state.store.get_by_id(request)
        if not original or original.get("channel") != channel or (original.get("shared_channel_id") or "") != room:
            return
    if not original or original.get("deleted"):
        return
    guest = room and original.get("origin") == "guest"
    if guest:
        if (room, original.get("member_id"), host.policy.key_for(agent)) not in host.policy.permissions:
            return
    elif not bridge._by_person(original):
        return
    recent = thread["messages"][-50:] if job else state.store.get_recent(50, channel=channel)
    progress = max((m.get("timestamp", 0) for m in recent
                    if m.get("reply_to") == request and m.get("sender") == agent), default=0)
    if sole:
        progress = max(progress, _activity(agent, channel, job, bridge))
    if not job and not room and getattr(state, "jobs", None) and bridge.last_job(agent):
        linked = state.jobs.get(bridge.last_job(agent))
        if (linked and linked.get("channel") == channel and linked.get("anchor_msg_id") == request
                and accepts_work(linked) and agent in linked.get("asked", [])):
            progress = max(progress, _activity(agent, channel, linked["id"], bridge))
    last = max(progress, row["updated"])
    age = now - last
    if age < 600:
        return
    paused = state.router.is_paused(channel)
    busy = bridge.is_active(agent)
    unavailable = not state.agents.is_available(agent)
    if paused or age >= 1200:
        interval = last + max(0, (age - 1200) // 3600) * 3600
        final = unavailable and interval >= last + 7200
        if final:
            interval = last + 7200
        if store.claim_notice(row, "alert", interval):
            reason = ("Agent replies are paused." if paused else
                      "Agent active, awaiting a request update." if busy else "No recent update on this request.")
            text = (f"{reason} {agent}, message {request}, pending {row['phase']}, "
                    f"{int(age // 60)} minutes since the last recorded update.")
            if final:
                text += " Agent unavailable. Hourly notices stopped."
            if job:
                jobs.add_message(job, "system", text, msg_type="system")
            elif room:
                host.notice(channel, text)
            else:
                state.store.add("system", text, msg_type="system", channel=channel)
    # An automatic hop pause blocks agent-to-agent routing. A single direct reminder
    # of an already recorded human task never forwards the message that hit the cap.
    if ((not paused or row["phase"] == "work") and not guest and row["phase"] != "review" and not busy
            and state.agents.is_available(agent) and bridge.last_job(agent) in (None, job)
            and store.claim_notice(row, "reminder", last)):
        state.agents.trigger_sync(agent, channel=channel, pending_id=row["id"], pending_room=room,
                                  job_id=job or None, named=False)
