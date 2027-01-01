"""Cards in the chat: proposals, questions and rule suggestions."""

import json

from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast

routes = APIRouter()


def decided(msg):
    """A card is answered once, also when a second window still shows its buttons. -> the refusal, or None."""
    status = (msg.get("metadata") or {}).get("status") or "pending"
    if status != "pending":
        return JSONResponse({"error": f"This card was already answered: {status}."}, status_code=409)


def _drop_rule(rule_id):
    """The rule of a dismissed card goes only while nobody has decided on it, for example in the Rules panel."""
    rule = state.rules.get(int(rule_id))
    if rule and rule["status"] in ("pending", "proposed"):
        state.rules.delete(rule["id"])


@routes.post("/api/messages/{msg_id}/demote")
async def demote_proposal(msg_id: int):
    """Demote a proposal-style message back to a regular chat message."""
    msg = state.store.get_by_id(msg_id)
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    msg_type = msg.get("type")
    if msg_type not in {"job_proposal", "session_draft"}:
        return JSONResponse({"error": "not a proposal"}, status_code=400)
    if refused := decided(msg):
        return refused
    meta = msg.get("metadata") or {}
    updated_fields = {"type": "chat", "metadata": {}}

    if msg_type == "job_proposal":
        body_text = meta.get("body", "")
        title = meta.get("title", "")
        plain_text = f"**{title}**\n\n{body_text}" if title else body_text or msg.get("text", "")
        updated_fields["text"] = plain_text
    else:
        tmpl = meta.get("template")
        errors = meta.get("errors", []) or []
        proposed_by = meta.get("proposed_by") or msg.get("sender", "system")
        parts = []

        if isinstance(tmpl, dict):
            name = str(tmpl.get("name", "")).strip()
            desc = str(tmpl.get("description", "")).strip()
            if name:
                parts.append(f"**{name}**")
            if desc:
                parts.append(desc)
            phases = tmpl.get("phases")
            phases = [ph for ph in phases if isinstance(ph, dict)] if isinstance(phases, list) else []
            if phases:
                lines = []
                for i, ph in enumerate(phases, 1):
                    ph_name = ph.get("name", f"Round {i}")
                    who = ph.get("participants")
                    participants = ", ".join(map(str, who)) if isinstance(who, list) else ""
                    line = f"{i}. {ph_name}"
                    if participants:
                        line += f" -- {participants}"
                    prompt = str(ph.get("prompt") or "").strip()
                    if prompt:
                        line += f"\n   {prompt}"
                    lines.append(line)
                parts.append("\n".join(lines))
        else:
            label = str(msg.get("text", "")).strip() or "Session draft"
            parts.append(label)
            if errors:
                parts.append("\n".join(f"- {e}" for e in errors))

        updated_fields["sender"] = proposed_by
        updated_fields["text"] = "\n\n".join(p for p in parts if p).strip()

    updated = state.store.update_message(msg_id, updated_fields)
    if updated:
        await _broadcast(json.dumps({"type": "edit", "message": updated}))
    return updated or {"ok": True}


@routes.post("/api/messages/{msg_id}/resolve_decision")
async def resolve_decision(msg_id: int, request: Request):
    """Save a chat reply, never a permission or approval decision."""
    from wingsdesk.server.state import room_settings, store
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or ("choice" in body) == ("other" in body):
        return JSONResponse({"error": "supply one choice or typed reply"}, status_code=400)
    custom = "other" in body
    chosen = body["other" if custom else "choice"]
    if not isinstance(chosen, str) or not chosen.strip() or (custom and len(chosen) > 2000):
        return JSONResponse({"error": "invalid reply"}, status_code=400)
    try:
        updated, error = store.resolve_decision(
            msg_id, room_settings.get("username", "user"), chosen.strip() if custom else chosen,
            custom=custom)
    except (OSError, UnicodeError):
        return JSONResponse({"error": "could not save reply"}, status_code=503)
    if error:
        result = {"error": error}
        if updated:
            result["chosen"] = updated["metadata"]["chosen"]
            result["custom"] = updated["metadata"].get("custom", False)
            result["by"] = updated["metadata"].get("by", "")
        return JSONResponse(result, status_code=404 if error == "message not found" else 400)
    if state.sharing:
        state.sharing.decided(updated)
    await _broadcast(json.dumps({"type": "message_update", "message": updated}))
    return {"ok": True, "chosen": updated["metadata"]["chosen"]}


@routes.post("/api/messages/{msg_id}/resolve_rule_proposal")
async def resolve_rule_proposal(msg_id: int, request: Request):
    """Activate or dismiss a rule proposal."""
    from wingsdesk.server.state import rules, store
    body = await request.json()  # nothing is awaited between reading the card and saving the answer
    msg = store.get_by_id(msg_id)
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    if msg.get("type") != "rule_proposal":
        return JSONResponse({"error": "not a rule proposal"}, status_code=400)
    if refused := decided(msg):
        return refused
    action = body.get("action", "")
    meta = dict(msg.get("metadata") or {})
    rule_id = meta.get("rule_id")

    if action == "activate" and rule_id is not None:
        if not rules.activate(int(rule_id)):
            return JSONResponse({"error": "Rule no longer exists."}, status_code=409)
        meta["status"] = "activated"
    elif action == "draft" and rule_id is not None:
        if (rules.get(int(rule_id)) or {}).get("status") == "active":
            return JSONResponse({"error": "This rule is already active. You can change it in Rules."}, status_code=409)
        if not rules.make_draft(int(rule_id)):
            return JSONResponse({"error": "Rule no longer exists."}, status_code=409)
        meta["status"] = "drafted"
    elif action == "dismiss" and rule_id is not None:
        _drop_rule(rule_id)
        meta["status"] = "dismissed"
    else:
        return JSONResponse({"error": "invalid action"}, status_code=400)

    updated = store.update_message(msg_id, {"metadata": meta})
    if updated:
        await _broadcast(json.dumps({"type": "edit", "message": updated}))
    return updated or {"ok": True}


@routes.post("/api/messages/{msg_id}/demote_rule_proposal")
async def demote_rule_proposal(msg_id: int):
    """Demote a rule_proposal message back to a regular chat message and delete the rule."""
    from wingsdesk.server.state import store
    msg = store.get_by_id(msg_id)
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    if msg.get("type") != "rule_proposal":
        return JSONResponse({"error": "not a rule proposal"}, status_code=400)
    if refused := decided(msg):
        return refused
    meta = msg.get("metadata") or {}
    rule_id = meta.get("rule_id")
    if rule_id is not None:
        _drop_rule(rule_id)
    text = meta.get("text", msg.get("text", ""))
    updated = store.update_message(msg_id, {
        "type": "chat",
        "text": text,
        "metadata": {},
    })
    if updated:
        await _broadcast(json.dumps({"type": "edit", "message": updated}))
    return updated or {"ok": True}
