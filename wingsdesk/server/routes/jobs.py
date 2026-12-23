"""Jobs and their message threads."""

import json

from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from wingsdesk.server import channel_agents, channels, state
from wingsdesk.server.routes import job_copy
from wingsdesk.server.work_store import in_order as _board

routes = APIRouter()

@routes.get("/api/jobs")
async def get_jobs(channel: str = "", status: str = ""):
    """List jobs, optionally filtered."""
    ch = channel if channel else None
    st = status if status else None
    return state.jobs.list_all(channel=ch, status=st)


@routes.post("/api/jobs")
async def create_job(request: Request):
    """Create a new job."""
    body = await request.json()
    title = body.get("title", "").strip()
    if not title:
        return JSONResponse({"error": "title required"}, status_code=400)
    job_type = body.get("type", "job")
    channel = body.get("channel", "general")
    channel = channels.current(channel)
    if not channels.known(channel):
        return JSONResponse({"error": "This channel was deleted."}, status_code=404)
    created_by = body.get("created_by", "user")
    anchor_msg_id = body.get("anchor_msg_id")
    assignee = body.get("assignee", "")
    job_body = body.get("body", "")
    result = await _board(
        state.jobs.create,
        title=title, job_type=job_type, channel=channel,
        created_by=created_by, anchor_msg_id=anchor_msg_id,
        assignee=assignee, body=job_body,
    )
    # Mark the proposal message as accepted so it persists across refresh
    if anchor_msg_id:
        anchor_msg = state.store.get_by_id(anchor_msg_id)
        if anchor_msg and anchor_msg.get("type") == "job_proposal":
            meta = dict(anchor_msg.get("metadata", {}))
            meta["status"] = "accepted"
            updated_msg = state.store.update_message(anchor_msg_id, {"metadata": meta})
            if updated_msg:
                payload = json.dumps({"type": "edit", "message": updated_msg})
                dead = set()
                for client in list(state.ws_clients):
                    try:
                        await client.send_text(payload)
                    except Exception:
                        dead.add(client)
                state.ws_clients.difference_update(dead)
    # Post breadcrumb in main timeline with job_id for clickable link
    state.store.add(created_by, f"Job created: {title}", msg_type="job_created",
              channel=channel, metadata={"job_id": result["id"]})
    return result


@routes.patch("/api/jobs/{job_id}")
async def update_job(job_id: int, request: Request):
    """Update a job's status, title, or assignee."""
    body = await request.json()
    from wingsdesk.sharing.work import patch_job
    return await _board(patch_job, state.jobs, job_id, body)


@routes.post("/api/jobs/reorder")
async def reorder_jobs(request: Request):
    """Reorder jobs within a status group (globally, not per-channel)."""
    body = await request.json()
    status = body.get("status", "open")
    ordered_ids = body.get("ordered_ids", [])
    if not isinstance(ordered_ids, list) or len(ordered_ids) == 0:
        return JSONResponse({"error": "ordered_ids required"}, status_code=400)
    updated = await _board(state.jobs.reorder, status=status, ordered_ids=ordered_ids)
    return {"ok": True, "updated": len(updated)}


@routes.get("/api/jobs/{job_id}/messages")
async def get_job_messages(job_id: int):
    """Get all messages in a job."""
    msgs = state.jobs.get_messages(job_id)
    if msgs is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return msgs


@routes.post("/api/jobs/{job_id}/messages")
async def post_job_message(job_id: int, request: Request):
    """Post a message to a job."""
    body = await request.json()
    text = body.get("text", "").strip()
    sender = body.get("sender", "user")
    attachments = body.get("attachments", [])
    if not text and not attachments:
        return JSONResponse({"error": "text or attachments required"}, status_code=400)
    msg_type = body.get("type", "chat")
    msg = await _board(state.jobs.add_message, job_id, sender, text,
                       attachments=attachments, msg_type=msg_type)
    if msg is None:
        return JSONResponse({"error": "job not found"}, status_code=404)

    # Route @mentions in job messages to agents (with job_id context)
    job = state.jobs.get(job_id)
    if job:
        channel = job.get("channel", "general")
        raw_targets = state.router.get_targets(sender, text, channel)
        targets = []
        for t in raw_targets:
            if state.registry:
                targets.extend(state.registry.resolve_to_instances(t))
            else:
                targets.append(t)
        targets = [t for t in dict.fromkeys(targets) if channel_agents.allowed(channel, t)]
        if body.get("ask") is True:  # "Ask … to start" or "Not finished…"
            await _board(state.jobs.ask, job_id, sorted(t for t in targets if state.agents.is_available(t)))

        chat_msg = f"{sender}: {text}" if text else ""
        for target in targets:
            if state.registry:
                inst = state.registry.get_instance(target)
                if inst and inst.get("state") == "pending":
                    continue
            if state.agents.is_available(target):
                await state.agents.trigger(target, message=chat_msg, channel=channel,
                                     job_id=job_id)

    return msg


@routes.delete("/api/jobs/{job_id}/messages/{msg_id}")
async def delete_job_message(job_id: int, msg_id: int):
    """Soft-delete a message in a job thread."""
    result = await _board(state.jobs.delete_message, job_id, msg_id)
    if result is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"ok": True, **result}


@routes.post("/api/jobs/{job_id}/messages/{msg_index}/resolve")
async def resolve_job_message(job_id: int, msg_index: int, request: Request):
    """Resolve a suggestion message (accept/dismiss)."""
    body = await request.json()
    resolution = body.get("resolution", "dismissed")
    job = state.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "not found"}, status_code=404)
    msgs = job.get("messages", [])
    if msg_index < 0 or msg_index >= len(msgs):
        return JSONResponse({"error": "invalid message index"}, status_code=400)
    msg = await _board(state.jobs.resolve_message, job_id, msg_index, resolution)
    if msg is None:
        return JSONResponse({"error":"Message no longer available"},status_code=409)

    # If accepted, trigger the suggesting agent with context
    if resolution == "accepted" and msg.get("sender"):
        agent_name = msg["sender"]
        channel = job.get("channel", "general")
        if state.agents.is_available(agent_name):
            await state.agents.trigger(agent_name,
                                 message=f"Your suggestion was accepted: {msg.get('text', '')}",
                                 channel=channel, job_id=job_id, named=True)

    return {"ok": True, "resolution": resolution}


@routes.delete("/api/jobs/{job_id}")
async def delete_job(job_id: int, request: Request):
    """Delete or archive a job. ?permanent=true for real delete."""
    permanent = request.query_params.get("permanent", "").lower() == "true"
    if permanent:
        if problem := await job_copy.before_delete(job_id):
            return JSONResponse({"error": problem}, status_code=409)
        result = await _board(state.jobs.delete, job_id)
    else:
        result = await _board(state.jobs.update_status, job_id, "archived")
    if result is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return result
