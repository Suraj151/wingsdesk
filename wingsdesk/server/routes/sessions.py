"""Sessions and their templates."""
import json
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from wingsdesk.server import channels, state
from wingsdesk.server.broadcast import _broadcast, broadcast_settings
from wingsdesk.server.routes.sharing import guard
from wingsdesk.server.session_setup import begin_with
from wingsdesk.server.settings import _save_settings

routes = APIRouter()


@routes.get("/api/sessions/templates")
async def get_session_templates():
    if not state.session_store:
        return JSONResponse({"error": "sessions not configured"}, status_code=500)
    return JSONResponse(state.session_store.get_templates())


@routes.get("/api/sessions/active")
async def get_active_session(channel: str = "general"):
    if not state.session_engine:
        return JSONResponse(None)
    session = state.session_engine.get_active(channel)
    return JSONResponse(session)


@routes.get("/api/sessions/past")
async def past_sessions(channel: str = "general"):
    """The results of a channel's sessions. A result stays when the channel of its session was deleted."""
    found = []
    for s in state.session_store.past(channel) if state.session_store else []:
        result = state.store.get_by_id(s["output_message_id"])
        there = bool(result) and s["channel"] in state.room_settings.get("channels", [])
        if not result and s.get("result"):
            result = dict(sender=s.get("result_by", ""), id=None, text=s["result"])
        if result:
            found.append(dict(id=s["id"], name=s["template_name"], title=s.get("result_name") or s.get("goal") or s["template_name"],
                              channel=s["channel"], at=s["updated_at"],
                              by=result["sender"], message=result["id"] if there else None, text=result["text"]))
    return found


@routes.get("/api/sessions/active-all")
async def get_all_active_sessions():
    if not state.session_engine:
        return JSONResponse([])
    return JSONResponse(state.session_engine.list_active())


@routes.post("/api/sessions/start")
async def start_session(request: Request):
    if not state.session_engine or not state.session_store:
        return JSONResponse({"error": "sessions not configured"}, status_code=500)
    body = await request.json()
    template_id = body.get("template_id", "")
    draft_message_id = body.get("draft_message_id")
    channel = body.get("channel", "general")
    cast = body.get("cast", {})
    goal = body.get("goal", "")
    started_by = body.get("started_by", "user")
    channel = channels.current(channel)
    if not channels.own(channel):
        return JSONResponse({"error": "This channel was deleted."}, status_code=404)

    # If running from a draft, load the inline template from message metadata
    tmpl = None
    if draft_message_id not in (None, ""):  # 0 is the first message
        draft_msg = state.store.get_by_id(int(draft_message_id))
        if not draft_msg:
            return JSONResponse({"error": "draft message not found"}, status_code=404)
        meta = draft_msg.get("metadata") or {}
        if not meta.get("valid"):
            return JSONResponse({"error": "draft is not valid"}, status_code=400)
        tmpl = meta.get("template")
        if not tmpl:
            return JSONResponse({"error": "draft has no template"}, status_code=400)
        # Register as a temporary template
        template_id = tmpl.get("id", f"draft-{draft_message_id}")
        tmpl["id"] = template_id
        tmpl["is_custom"] = True
        state.session_store._templates[template_id] = tmpl

    # Validate template exists
    if not tmpl:
        tmpl = state.session_store.get_template(template_id)
    if not tmpl:
        return JSONResponse({"error": f"unknown template: {template_id}"}, status_code=400)

    session, error, status = begin_with(tmpl, channel, goal, started_by, cast, body.get("setup"))
    if error:
        return JSONResponse({"error": error}, status_code=status)
    if session["channel"] != channel:
        await broadcast_settings()

    return JSONResponse(session)


@routes.post("/api/sessions/{session_id}/end")
async def end_session(session_id: int):
    if not state.session_engine:
        return JSONResponse({"error": "sessions not configured"}, status_code=500)
    session = state.session_engine.end_session(session_id)
    if not session:
        return JSONResponse({"error": "session not found or already ended"}, status_code=404)

    # Banner is added by _on_session_change("interrupt", ...) callback
    return JSONResponse(session)


@routes.post("/api/sessions/{session_id}/{action}")
async def control_session(session_id: int, action: Literal["pause", "continue", "skip", "ask", "done", "accept", "discuss"]):
    session = state.session_engine.control(session_id, action) if state.session_engine else None
    if not session:
        return JSONResponse({"error": "This session has ended already."}, status_code=404)
    return JSONResponse(session)


@routes.post("/api/sessions/request-draft")
async def request_session_draft(request: Request):
    """Ask an agent to design a session template. Called by the 'Design a session' UI."""
    body = await request.json()
    agent_name = body.get("agent", "").strip()
    description = body.get("description", "").strip()
    channel = body.get("channel", "general")
    sender = body.get("sender", "user")
    if not agent_name or not description:
        return JSONResponse({"error": "agent and description required"}, status_code=400)
    channel = channels.current(channel)
    if not channels.own(channel):
        return JSONResponse({"error": "This channel was deleted."}, status_code=404)

    mention_str = f"@{agent_name}"
    state.store.add(
        "system",
        f"{mention_str} is preparing a session for you. It appears here when it is ready.",
        channel=channel,
    )
    state.store.add(
        sender,
        f"{mention_str} Design a session workflow for: **{description}**\n\n"
        "Respond with a single chat message containing a fenced JSON code block with this exact structure:\n"
        "```session\n"
        '{"name": "...", "description": "...", "roles": ["role1", "role2", ...], '
        '"phases": [{"name": "...", "participants": ["role1"], "prompt": "...", "talk": false, "is_output": false}, ...]}\n'
        "```\n"
        "Rules: max 6 roles, max 8 phases, max 4 participants per phase, max 400 chars per prompt. "
        "Set `talk: true` on one phase before the result where at least two roles argue about what was said: "
        "they answer each other in rounds until nothing is open. "
        "Mark exactly one phase as `is_output: true` (the final deliverable). "
        f"Keep it focused and sequential. Use the chat_send tool to post your response in the #{channel} channel. "
        "Do NOT respond only in your terminal.",
        channel=channel,
        msg_type="session_request",
        metadata={"session_request": True, "mentions": [f"@{agent_name}"], "request": description},
    )
    return JSONResponse({"ok": True})


@routes.post("/api/sessions/save-draft")
async def save_draft(request: Request):
    if not state.session_store:
        return JSONResponse({"error": "sessions not configured"}, status_code=500)
    body = await request.json()
    msg_id = body.get("message_id")
    if msg_id in (None, ""):
        return JSONResponse({"error": "message_id required"}, status_code=400)
    msg = state.store.get_by_id(int(msg_id))
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    meta = msg.get("metadata") or {}
    if not meta.get("valid"):
        return JSONResponse({"error": "draft is not valid"}, status_code=400)
    tmpl = meta.get("template")
    if not tmpl:
        return JSONResponse({"error": "no template in draft"}, status_code=400)

    tmpl.setdefault("id", f"custom-{msg_id}")
    state.session_store.save_custom_template(tmpl)
    return JSONResponse({"ok": True, "template_id": tmpl["id"]})


@routes.delete("/api/sessions/templates/{template_id}")
async def delete_session_template(template_id: str):
    if not state.session_store:
        return JSONResponse({"error": "sessions not configured"}, status_code=500)
    deleted = state.session_store.delete_custom_template(template_id)
    if not deleted:
        return JSONResponse({"error": "template not found or not custom"}, status_code=404)
    return JSONResponse({"ok": True, "template_id": template_id})


async def _change_result(session_id, **values):
    """Only of sessions on this computer. Every open window reads its list again."""
    if not state.session_store or not state.session_store.change_result(session_id, **values):
        return JSONResponse({"error": "This result is no longer in the list."}, status_code=404)
    await _broadcast(json.dumps({"type": "session", "action": "results", "data": {"id": session_id}}))
    return JSONResponse({"ok": True})


@routes.patch("/api/sessions/{session_id}/result", dependencies=[Depends(guard)])
async def rename_result(session_id: int, request: Request):
    body = await request.json()
    name = body.get("name") if isinstance(body, dict) else None
    name = " ".join(name.split())[:120] if isinstance(name, str) else ""
    if not name:
        return JSONResponse({"error": "Write a name."}, status_code=400)
    return await _change_result(session_id, result_name=name)


@routes.delete("/api/sessions/{session_id}/result", dependencies=[Depends(guard)])
async def remove_result(session_id: int):
    """Out of the list. The messages in the chat stay."""
    return await _change_result(session_id, removed=True)
