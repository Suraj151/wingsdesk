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
            reminders = {}
            deadlines = {}
            unavailable = {}
            _, room, job = store._destination or ("", "", 0)
            # A newer delivery awaiting review must not hide unfinished work on the same request.
            rows = [r for r in store.pending_tasks() if r["phase"] != "review"]
            requests = {}
            for row in rows:
                requests.setdefault((row["agent"], row["channel"]), set()).add(row["request"])
            # Distinct deadlines in one message each need a check.
            rows.sort(key=lambda r: not bool(r.get("deadline")))
            for row in rows:
                try:
                    key = row["agent"], row["channel"], row["request"], row.get("deadline")
                    if key not in seen:
                        seen.add(key)
                        action = _check_row(state, bridge, store, now, row, len(requests[key[:2]]) == 1)
                        if isinstance(action, tuple):
                            deadlines.setdefault(key[:2], {})[str(row["id"])] = action
                            reminders.setdefault(key[:2], []).append(row["id"])
                        elif action == "reminder":
                            reminders.setdefault(key[:2], []).append(row["id"])
                        elif action == "unavailable":
                            unavailable.setdefault(key[:2], []).append(row["request"])
                except Exception:
                    failed = True
                    log.exception("Cannot check pending point %s", row.get("id"))
            for (agent, channel), ids in reminders.items():
                events = deadlines.get((agent, channel), {})
                queued = state.agents.trigger_sync(agent, channel=channel, pending_id=ids[0], pending_ids=ids,
                                          pending_room=room, job_id=job or None, named=bool(events), others=True,
                                          deadline_events=events)
                if events and queued is not False:
                    store.notice_queued(events)
            for (agent, channel), ids in unavailable.items():
                count_text = "One open request has" if len(ids) == 1 else f"{len(ids)} open requests have"
                text = (f"{agent} is unavailable. {count_text} had no update "
                        "for two hours. Reassign them if needed.")
                if job:
                    jobs = state.sharing.work(room).jobs if room else state.jobs
                    jobs.add_message(job, "system", text, msg_type="system")
                elif room:
                    state.sharing.notice(channel, text)
                else:
                    state.store.add("system", text, msg_type="system", channel=channel)
    except Exception:
        failed = True
        log.exception("Cannot open task records")
    count = getattr(state.expectations, "_watch_errors", 0) + 1 if failed else 0
    state.expectations._watch_errors = count
    if count == 2:
        from wingsdesk.server.store import reserved_channel
        for channel in getattr(state, "room_settings", {}).get("channels", []):
            if not reserved_channel(channel) and not bridge.shared_destination(channel):
                state.store.add("system", "Some request checks failed twice. The reason is in server-errors.log in the data folder.",
                                msg_type="system", channel=channel)
                break


def _notice(agent, request, due, kind):
    note = {"deadline_ask": "needs a reply of On time or Will slip",
            "deadline_silent": "has no confirmed delivery update",
            "deadline_slip": "reported a delay",
            "deadline_overdue": "is overdue"}[kind]
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(due))
    return f"{agent}, request {request} due {when} {note}."


def _check_row(state, bridge, store, now, row, sole):
    _, room, job = store._destination or ("", "", 0)
    agent, channel, request = row["agent"], row["channel"], row["request"]
    # Its answer was refused while it worked elsewhere, and the person was told that it comes: no ten minutes more.
    owed = row["phase"] != "review" and bridge.owes(agent, channel, request, room, job)
    if not row.get("deadline") and now - row["updated"] < 600 and not owed:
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
        if not host.policy.may(channel, original.get("member_id"), agent):
            return
    elif not bridge._by_person(original):
        return
    recent = thread["messages"][-50:] if job else state.store.get_recent(50, channel=channel)
    if row.get("deadline"):
        from wingsdesk.server.due import checkpoints, revised_time
        import re
        replies = [m for m in recent if m.get("sender") == agent and m.get("reply_to") == request
                   and not m.get("deleted") and row["deadline_start"] <= m.get("timestamp", 0) <= now
                   and re.match(r"^(?:on time|will slip)\b", m.get("text", "").strip(), re.I)]
        answer = max(replies, key=lambda m: m["timestamp"], default=None)
        if answer:
            slip = answer["text"].strip().lower().startswith("will slip")
            store.deadline_answer(row, answer["timestamp"], "will_slip" if slip else "on_time",
                                  revised_time(answer["text"], answer["timestamp"]) if slip else None)
        due = row["deadline"]

        def pending_notice():
            if not row.get("deadline_pending") or state.router.is_paused(channel) or not state.agents.is_available(agent):
                return
            version = row["deadline_notice"]
            return request, _notice(agent, request, version[2], version[0]), version

        marks = [t for t in checkpoints(row["deadline_start"], due) if t <= now]
        answered = row.get("answered_at", -1)
        if now >= due:
            kind, stamp = "deadline_overdue", due
        elif row.get("deadline_status") == "will_slip" and row.get("deadline_slip", -1) < answered:
            kind, stamp = "deadline_slip", answered
        elif marks and answered < marks[-1]:
            stamp = marks[-1]
            # The first check may be hours late after sleep. Older stores kept
            # only the checkpoint, which is the best available prior ask time.
            if row.get("deadline_ask") == stamp:
                if now < row.get("deadline_asked_at", stamp) + 300:
                    return pending_notice()
                kind = "deadline_silent"
            else:
                kind = "deadline_ask"
        else:
            return pending_notice()
        if store.claim_notice(row, kind, stamp, asked_at=now):
            row["deadline_pending"] = True
            text = _notice(agent, request, due, kind)
            if kind == "deadline_slip" and answer and answer["timestamp"] == answered:
                detail = " ".join(answer["text"].split())
                text += " " + detail[:300]
            if job:
                jobs.add_message(job, "system", text, msg_type="system")
            elif room:
                host.notice(channel, text)
            else:
                state.store.add("system", text, msg_type="system", channel=channel)
        return pending_notice()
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
    if age < 600 and not owed:
        return
    paused = state.router.is_paused(channel)
    busy = bridge.is_active(agent)
    unavailable = not state.agents.is_available(agent)
    if unavailable and age >= 7200 and row["phase"] != "review":
        if store.claim_notice(row, "alert", last + 7200):
            return "unavailable"
    # An automatic hop pause blocks agent-to-agent routing. A single direct reminder
    # of an already recorded human task never forwards the message that hit the cap.
    if ((not paused or row["phase"] == "work") and not guest and row["phase"] != "review" and not busy
            and not unavailable and (owed or bridge.last_job(agent) in (None, job))
            and store.claim_notice(row, "reminder", last, retry_at=now)):
        return "reminder"
