"""Owner messages that reached no agent, and asking an agent to look at one afterwards.

Only messages typed by a person on the page are marked, at the moment they are saved:
  {"asked": []}    nobody was reached; the page offers Ask buttons and names are added here
  {"note": true}   "Nobody, just a note"; never offered to an agent
Messages saved before this existed, agent messages and system messages carry neither.
"""
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from wingsdesk.server import broadcast, channel_agents, state
from wingsdesk.server.security import _overview_local

routes = APIRouter()


def _running(targets):
    """The registered, named agents behind router targets (a base name may mean several)."""
    registry = state.registry
    active = set(registry.get_active_names())
    names = [n for t in targets for n in registry.resolve_to_instances(t)]
    return [n for n in dict.fromkeys(names) if n in active]


def mark(event, sender, text):
    """Metadata for a message sent from the page, or None when it needs no mark."""
    router, registry = state.router, state.registry
    if sender.lower() == "system" or router.is_agent(sender) or registry.is_agent_family(sender):
        return None
    host = state.sharing
    owner = host.owner if host and event.get("channel") in host.rooms else None
    if event.get("note") is True and not router.parse_mentions(text, owner):
        return {"note": True}
    if state.session_store and state.session_store.get_active(event.get("channel", "general")):
        return None  # every agent of the session reads it and answers when its turn comes
    targets = _running(router.human_targets(text, owner))
    if owner:
        targets = [n for n in targets if host.selection.includes(host.rooms[event["channel"]], n)]
    targets = [n for n in targets if channel_agents.allowed(event.get("channel", "general"), n)]
    return None if targets else {"asked": []}


def is_note(msg):
    return bool((msg.get("metadata") or {}).get("note"))


def prompt(msg, newer):
    channel, number = msg.get("channel", "general"), msg["id"]
    # since_id=0 means "unset" to chat_read, so the first messages start from -1.
    since = number - 1 if number > 1 else -1
    return (f"use mcp to read #{channel} - the user asks you to answer message #{number} there, which is not tagged "
            f"with your name. If you do not see it, call chat_read(channel='{channel}', since_id={since}, "
            f"limit={max(20, newer)}). Take appropriate action and respond with reply_to={number}")


@routes.post("/api/messages/{msg_id}/ask")
async def ask(msg_id: int, request: Request):
    if not _overview_local(request):
        return JSONResponse({"error": "Local desktop required"}, status_code=403)
    try:
        body = await request.json()
    except ValueError:
        body = None
    names = body.get("agents") if isinstance(body, dict) else None
    everyone = isinstance(body, dict) and body.get("all") is True
    if not everyone and not (isinstance(names, list) and names and all(isinstance(n, str) for n in names)):
        return JSONResponse({"error": "Choose an agent to ask."}, status_code=400)

    store, router = state.store, state.router
    msg = store.get_by_id(msg_id)
    if msg is None:
        return JSONResponse({"error": "That message no longer exists."}, status_code=404)
    if msg.get("origin") == "guest":
        return JSONResponse({"error": "Agents do not work on messages from people on other computers."}, status_code=409)
    asked = (msg.get("metadata") or {}).get("asked")
    if not isinstance(asked, list):
        return JSONResponse({"error": "That message is not waiting for an agent."}, status_code=409)
    sender, channel = msg["sender"], msg.get("channel", "general")
    tags = "@all" if everyone else " ".join("@" + n for n in names)
    # Same path as a tagged message from the owner, loop-guard reset included.
    targets = _running(router.get_targets(sender, tags, channel)) if router.parse_mentions(tags) else []
    if state.sharing and channel in state.sharing.rooms:
        targets = [n for n in targets if state.sharing.selection.includes(state.sharing.rooms[channel], n)]
    targets = [n for n in targets if channel_agents.allowed(channel, n)]
    if not targets:
        return JSONResponse({"error": "That agent is not running."}, status_code=409)

    # No await between reading "asked" and saving it, so a double click asks once.
    new = [n for n in targets if n not in asked]
    if new:
        asked = asked + new
        store.update_message(msg_id, {"metadata": dict(msg["metadata"], asked=asked)})
        from wingsdesk.server import mcp_bridge
        text = f"{sender}: {msg.get('text', '')}"
        newer = len(store.get_since(msg_id - 1, channel=channel))
        for name in new:
            if state.sharing and channel in state.sharing.rooms:
                state.sharing.policy.remember(channel, name, None)
            mcp_bridge.mentions.note(name, channel, msg_id)
            await state.agents.trigger(name, message=text, channel=channel, prompt=prompt(msg, newer), named=not everyone)
        await broadcast._broadcast(json.dumps({"type": "asked", "id": msg_id, "asked": asked}))
    return {"ok": True, "asked": asked, "new": new}
