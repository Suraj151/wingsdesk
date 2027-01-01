"""Store changes, from any thread, passed on to the open pages."""

import json

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast, broadcast_agents, broadcast_job, broadcast_rule, broadcast_schedule, broadcast_session, broadcast_status, run
from wingsdesk.server.dispatch import _handle_new_message


def set_event_loop(loop):
    state._event_loop = loop


def _message_stuck(msg, error):
    """The message is saved, but showing it or asking an agent failed (a full disk, for example). Nobody would know."""
    if msg.get("sender") == "system":
        return
    why = f" ({error.strerror})" if isinstance(error, OSError) and error.strerror else ""
    run(_broadcast(json.dumps({"type": "error", "channel": msg.get("channel", "general"), "text":
        f"The message from {msg.get('sender', '?')} in #{msg.get('channel', 'general')} is saved, but it may not have reached "
        f"every agent{why}. Check the free disk space, then send it again."})))


def _on_store_message(msg: dict):
    """Called from any thread when a message is added to the store."""
    if state._event_loop is None:
        return
    run(_handle_new_message(msg), lambda error: _message_stuck(msg, error))


def _on_rule_change(action: str, rule: dict):
    """Called from any thread when a rule changes."""
    if state._event_loop is None:
        return
    run(broadcast_rule(action, rule))


def _on_skill_change(action: str, skill: dict):
    """Called from any thread when a skill is made, changed or deleted: the open pages read the list again."""
    if state._event_loop is None:
        return
    raw = json.dumps({"type": "skills_changed", "data": {"action": action, "id": skill["id"]}})
    run(_broadcast(raw))


def _on_expectation_change(action: str, point: dict):
    """Called from any thread when a point is taken down, reported or changed: the open pages read it again."""
    if state._event_loop is None:
        return
    raw = json.dumps({"type": "expectations_changed", "data": {"channel": point["channel"], "requests": sorted({point["message_id"], *(r["request"] for r in point["reports"])})}})
    run(_broadcast(raw))

def _on_job_change(action: str, data: dict):
    """Called from any thread when a job changes."""
    if state._event_loop is None:
        return
    run(broadcast_job(action, data))


def _on_schedule_change(action: str, schedule: dict):
    """Called from any thread when a schedule changes."""
    if state._event_loop is None:
        return
    run(broadcast_schedule(action, schedule))


def _on_session_change(action: str, session: dict):
    """Called from any thread when a session changes."""
    if state._event_loop is None:
        return
    # Enrich with computed fields so the frontend gets phase_name, current_agent, etc.
    if state.session_engine:
        session = state.session_engine._enrich(dict(session))

    # Add completion/interruption banners to chat timeline
    if action == "complete" and state.store:
        output_id = session.get("output_message_id")
        # Tag the output message so it renders highlighted on reload
        if output_id:
            msg = state.store.get_by_id(output_id)
            if msg:
                meta = msg.get("metadata") or {}
                meta["session_output"] = True
                state.store.update_message(output_id, {"metadata": meta})
        state.store.add(
            sender="system",
            text=f"Session finished: {session.get('template_name', '?')}",
            msg_type="session_end",
            channel=session.get("channel", "general"),
            **(state.sharing.mark(session.get("channel", "general"), "system") if state.sharing else {}),
            metadata={"session_id": session.get("id"), "output_message_id": output_id},
        )
        from wingsdesk.server.session_setup import give_back
        give_back(session)
        job, result = (session.get("setup") or {}).get("job"), state.store.get_by_id(output_id) if output_id else None
        if job and result and state.jobs:
            state.jobs.add_message(job["id"], result["sender"],
                                   f"Result of the session “{session.get('template_name', '?')}”:\n\n{result['text']}")
    elif action == "interrupt" and state.store:
        reason = session.get("interrupt_reason", "interrupted")
        state.store.add(
            sender="system",
            text=f"Session ended: {session.get('template_name', '?')} ({reason})",
            msg_type="session_end",
            channel=session.get("channel", "general"),
            **(state.sharing.mark(session.get("channel", "general"), "system") if state.sharing else {}),
            metadata={"session_id": session.get("id"), "reason": reason},
        )

    run(broadcast_session(action, session))


def _on_registry_change():
    """Called from registry (any thread) when instances register/deregister/claim/rename."""
    # Update router with current agent names (base names + registered instances)
    if state.router and state.registry:
        base_names = list(state.registry.get_bases().keys())
        # Only include active instances in routing (pending ones are inert)
        instance_names = state.registry.get_active_names()
        all_names = list(set(base_names + instance_names))
        state.router.update_agents(all_names)
    # Broadcast to WebSocket clients
    if state._event_loop:
        run(broadcast_agents())
        run(broadcast_status())
