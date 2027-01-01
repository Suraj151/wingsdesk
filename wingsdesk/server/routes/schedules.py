"""Scheduled prompts."""

import time

from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from wingsdesk.server import channels, once, state
from wingsdesk.server.schedules import MAX_PROMPT, MAX_SEND_AT, compute_next_run, parse_schedule_spec
from wingsdesk.sharing.tags import shape

routes = APIRouter()
TOO_LONG = f"This message is too long to schedule. Shorten it to {MAX_PROMPT:,} characters, or attach the text as a file and send it now."


@routes.get("/api/schedules")
async def get_schedules():
    return state.schedules.list_all()


@routes.post("/api/schedules")
async def create_schedule(request: Request):
    return create(await request.json())


def create(body, co_owner=None):
    prompt = body.get("prompt", "")
    targets = body.get("targets", [])
    channel = body.get("channel", "general")
    spec = body.get("spec", "")
    one_shot = bool(body.get("one_shot", False))
    send_at_date = body.get("send_at_date", "")  # "YYYY-MM-DD" for one-shot
    created_by = body.get("created_by", "user")
    channel = channels.current(channel)
    if not channels.own(channel):
        return JSONResponse({"error": "This channel was deleted."}, status_code=404)
    if isinstance(targets, list):
        targets = [t for t in targets if not isinstance(t, str) or t.strip().lstrip("@")]
    if not isinstance(prompt, str) or not isinstance(spec, str) or not prompt.strip() or not targets or not spec:
        return JSONResponse({"error": "prompt, targets, and spec are required"}, status_code=400)
    if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets) or any("/" in t for t in targets):
        # owner/agent: at the set time nobody would ask that person, so it is refused here too.
        return JSONResponse({"error": "Only your own agents can get a scheduled message."}, status_code=400)
    if len(prompt) > MAX_PROMPT:
        return JSONResponse({"error": TOO_LONG}, status_code=400)
    # A relative send ("in 2h 30m") is resolved by the client, which posts the
    # resulting moment directly; there is no recurrence to parse out of it.
    # A send_at names a single moment, so it only means anything for a one-shot.
    # A recurring request ignores it, exactly as it did before the field
    # existed; that keeps an unparseable spec falling through to the 400 below
    # instead of being stored as an unasked-for daily repeat.
    explicit_send_at = None
    if one_shot and body.get("send_at") is not None:
        try:
            explicit_send_at = float(body["send_at"])
        except (TypeError, ValueError, OverflowError):
            return JSONResponse(
                {"error": "send_at must be an epoch timestamp"}, status_code=400
            )
    interval_sec, daily_at = parse_schedule_spec(spec)
    if interval_sec is None and explicit_send_at is None:
        return JSONResponse({"error": f"Invalid schedule spec: {spec}"}, status_code=400)
    # For one-shot, compute exact send_at timestamp from date + daily_at time
    send_at = explicit_send_at
    if send_at is None and one_shot and daily_at and send_at_date:
        import datetime as _dt
        try:
            dt = _dt.datetime.strptime(f"{send_at_date} {daily_at}", "%Y-%m-%d %H:%M")
            send_at = dt.timestamp()
        except (ValueError, OverflowError):
            return JSONResponse({"error": "That date does not exist. Choose another one."}, status_code=400)
    try:
        s = state.schedules.create(
            prompt=prompt, targets=targets, channel=channel,
            interval_seconds=interval_sec, daily_at=daily_at,
            one_shot=one_shot, send_at=send_at,
            created_by=created_by, refs=shape(body.get("refs")), request=once.mark(co_owner["member"] if co_owner else "owner", body), co_owner=co_owner,
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse(s)


@routes.delete("/api/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str):
    removed = state.schedules.delete(schedule_id)
    if not removed:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse({"ok": True})


@routes.patch("/api/schedules/{schedule_id}")
async def edit_schedule(schedule_id: str, request: Request):
    return edit(schedule_id, await request.json())


def edit(schedule_id, body, co_owner=None):
    """{prompt, and for another time either spec ("every 2h", "daily at 09:00") or send_at for once}"""
    prompt = body.get("prompt") if isinstance(body, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        return JSONResponse({"error": "Write a message."}, status_code=400)
    if len(prompt) > MAX_PROMPT:
        return JSONResponse({"error": TOO_LONG}, status_code=400)
    when = None
    if body.get("send_at") is not None:
        at = body["send_at"]
        if type(at) not in (int, float) or not time.time() < at <= MAX_SEND_AT:
            return JSONResponse({"error": "That time has already passed. Choose a later one."}, status_code=400)
        when = dict(one_shot=True, daily_at=None, next_run=float(at))
    elif body.get("spec") is not None:
        interval, daily = parse_schedule_spec(str(body["spec"]))
        if interval is None:
            return JSONResponse({"error": "Choose a time."}, status_code=400)
        when = dict(one_shot=False, interval_seconds=interval, daily_at=daily, next_run=compute_next_run(interval, None, daily))
    try:
        result = state.schedules.update(schedule_id, prompt, when, shape(body["refs"]) if "refs" in body else None,
                                        co_owner["name"] if co_owner else state.room_settings.get("username", "user"), co_owner)
    except OSError:
        return JSONResponse({"error": "Could not save. Nothing was changed."}, status_code=507)
    if not result:
        return JSONResponse({"error": "This schedule is gone. It was sent or deleted."}, status_code=404)
    return JSONResponse(result)


@routes.patch("/api/schedules/{schedule_id}/toggle")
async def toggle_schedule(schedule_id: str):
    result = state.schedules.toggle(schedule_id)
    if not result:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(result)
