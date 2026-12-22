"""Reactions to messages, WhatsApp style: one emoji per person, shown under the message with a count.

Every way to react meets here (the page's websocket, an agent's tool, a member of a shared channel),
so the rules, the saving and the live update to every open page are the same for all of them."""

import asyncio
import json
import logging

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast

log = logging.getLogger(__name__)


def event(msg_id, channel, reactions, job_id=None):
    return json.dumps({"type": "reaction", "id": msg_id, "channel": channel, "reactions": reactions or {},
                       **({"job_id": job_id} if job_id is not None else {})})


def react(msg_id, who, emoji):
    """Save the reaction and tell every open page. Returns (reactions, None) or (None, why not).
    Safe from the event loop and from the agents' tool threads: the pages are told without waiting."""
    if type(msg_id) is not int:
        return None, "message not found"
    msg = state.store.get_by_id(msg_id)
    channel = msg and msg.get("channel", "general")
    if not msg or channel not in state.room_settings.get("channels", ["general"]):
        return None, "message not found"
    reactions, error = state.store.react(msg_id, who, emoji)
    if error:
        return None, error
    host = state.sharing
    changed = getattr(host, "reacted_changed", None) if host else None
    if changed:  # the members of a shared channel see it too
        try:
            changed(state.store.get_by_id(msg_id))
        except Exception:
            log.exception("The members of #%s could not be told about a reaction", channel)
    tell(msg_id, channel, reactions)
    return reactions, None


def react_in_job(job_id, index, who, emoji):
    """A message of a job thread; `index` is its id in the thread."""
    if type(job_id) is not int:
        return None, "message not found"
    job = state.jobs.get(job_id)
    if not job or job.get("channel", "general") not in state.room_settings.get("channels", ["general"]):
        return None, "message not found"
    reactions, error = state.jobs.react(job_id, index, who, emoji)
    if error:
        return None, error
    tell(index, job.get("channel", "general"), reactions, job_id)
    return reactions, None


def tell(msg_id, channel, reactions, job_id=None):
    """Every open page of this app, from any thread."""
    loop = state._event_loop
    if loop and not loop.is_closed():
        asyncio.run_coroutine_threadsafe(_broadcast(event(msg_id, channel, reactions, job_id)), loop)
