"""Read and send messages, and wake an agent without posting."""

from fastapi import APIRouter, Query
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from wingsdesk.server import channel_agents, channels, state
from wingsdesk.server.store import reserved_channel

routes = APIRouter()


@routes.get("/api/messages")
async def get_messages(request: Request, since_id: int = 0, limit: int = 50, channel: str = ""):
    ch = channel if channel else None
    from wingsdesk.server.security import _resolve_authenticated_agent
    from wingsdesk.server.mcp_bridge import _private_messages, _work_context, _key
    inst = _resolve_authenticated_agent(request)
    if inst and _work_context.get(_key(inst)):
        return JSONResponse({"error": "Use the scoped team tools."}, status_code=403)
    rows = state.store.get_since(since_id, channel=ch) if since_id else state.store.get_recent(limit, channel=ch)
    if inst:
        rows = [r for r in rows if not reserved_channel(r.get("channel", "general"))
                and channel_agents.allowed(r.get("channel", "general"), inst["name"])]
    if inst and inst.get("private_tools"):
        return _private_messages(rows)
    return rows


@routes.get("/api/messages/window")
async def message_window(channel: str, after: int | None = Query(None, ge=-1, le=2**53 - 1),
                         around: int | None = Query(None, ge=0, le=2**53 - 1), limit: int = Query(100, ge=1, le=200)):
    """A page of a private channel for the chat page, which keeps only the messages around what is read."""
    if channel not in state.room_settings["channels"]:
        return JSONResponse({"error": "This channel was deleted."}, status_code=404)
    most = state.room_settings.get("history_limit", "all")
    rows, more, cursor = state.store.history_window(channel, limit, after, around, None if most == "all" else int(most))
    answered = {m.get("reply_to") for m in rows} - {None} - {m["id"] for m in rows}  # what the answers quote may be far away
    quotes = [m for m in state.store.by_ids(answered) if m.get("channel", "general") == channel]
    return {"messages": rows, "more": more, "cursor": cursor, "quotes": quotes}


@routes.get("/api/messages/pinned")
async def pinned_messages():
    """The pinned messages, for the list of pins of a page that keeps only the messages around what is read."""
    return {"messages": state.store.by_ids(set(state.store.get_todos()))}


@routes.post("/api/send")
async def api_send(request: Request):
    """REST endpoint for API agents to send messages without WebSocket.

    Authenticated via Bearer registration token. Sender is resolved from
    the token — the agent cannot impersonate another identity.
    """
    from wingsdesk.server.state import registry, store
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return JSONResponse({"error": "missing Authorization: Bearer <token>"}, status_code=401)
    token = auth[7:].strip()
    inst = registry.resolve_token(token) if registry else None
    if not inst:
        return JSONResponse({"error": "invalid or expired token"}, status_code=403)

    from wingsdesk.server.mcp_bridge import _work_context, _key
    if _work_context.get(_key(inst)):
        return JSONResponse({"error": "Use the scoped team tools."}, status_code=403)
    sender = inst["name"]
    body = await request.json()
    text = body.get("text", "").strip()
    if not text:
        return JSONResponse({"error": "text is required"}, status_code=400)
    channel = body.get("channel", "general")

    if not isinstance(channel, str) or reserved_channel(channel):
        return JSONResponse({"error": "invalid channel"}, status_code=400)
    channel = channels.current(channel)
    if not channels.known(channel):
        return JSONResponse({"error": "This channel was deleted."}, status_code=404)
    room = state.sharing.rooms.get(channel) if state.sharing else None
    if room and (inst.get("private_tools") or not state.sharing.selection.includes(room, sender)):
        return JSONResponse({"error": "This agent is not in the team channel."}, status_code=403)
    if not channel_agents.allowed(channel, sender):
        return JSONResponse({"error": "This agent is not in this channel."}, status_code=403)
    sharing = dict(origin="agent", shared_channel_id=room, member_id="owner") if room else None
    if room:
        from wingsdesk.sharing.mentions import agent_text
        text = agent_text(state.sharing, room, "owner", text)
    msg = store.add(sender, text, channel=channel, sharing=sharing)
    return JSONResponse(msg)


@routes.post("/api/trigger-agent")
async def trigger_agent_silent(request: Request):
    """Silently trigger an agent with a message (no chat message posted)."""
    body = await request.json()
    agent_name = body.get("agent", "").strip()
    message = body.get("message", "").strip()
    channel = body.get("channel", "general")
    source_msg_id = body.get("source_msg_id")
    if not agent_name or not message:
        return JSONResponse({"error": "agent and message required"}, status_code=400)

    custom_prompt = body.get("prompt", "").strip()
    if not custom_prompt:
        if source_msg_id is not None:
            custom_prompt = (
                f"use mcp to read #{channel} - you're mentioned, take appropriate action and respond "
                f"- conversion request: read all of message #{source_msg_id} with chat_read(since_id={int(source_msg_id) - 1}, limit=1000) "
                f"and use chat_propose_job to propose it as a job. title<=80 chars; the body has everything the message asks for, leave nothing out."
            )
        else:
            custom_prompt = (
                f"use mcp to read #{channel} - you're mentioned, take appropriate action and respond "
                f"- conversion request: use chat_propose_job to propose a job from the referenced message."
            )
    # Resolve to instances if multi-instance
    targets = [agent_name]
    if state.registry:
        resolved = state.registry.resolve_to_instances(agent_name)
        if resolved:
            targets = resolved
    targets = [t for t in targets if state.agents.is_available(t)]
    if not targets:
        return JSONResponse({"error": "That agent is not running. Start it, then try again."}, status_code=409)
    targets = [t for t in targets if channel_agents.allowed(channel, t)]
    if not targets:
        return JSONResponse({"error": "That agent is not in this channel. Add it in Members."}, status_code=409)
    asked = [t for t in targets if await state.agents.trigger(
        t, message=message, channel=channel, prompt=custom_prompt, named=True) is not False]
    if not asked:
        return JSONResponse({"error": "That agent can't be asked in this channel."}, status_code=409)
    return {"ok": True, "triggered": asked}
