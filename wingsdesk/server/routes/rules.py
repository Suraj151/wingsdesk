"""Shared rules."""

import json

from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from wingsdesk.server.jobs import accepts_work
from wingsdesk.server import channels, state
from wingsdesk.server.rules import MAX_TEXT_CHARS

routes = APIRouter()


@routes.get("/api/rules")
async def get_rules():
    """Get all rules (all states)."""
    return JSONResponse(state.rules.list_all())


@routes.get("/api/rules/active")
async def get_active_rules(request: Request):
    """Get compact active rules for agent injection."""
    channel=channels.current(request.query_params.get("channel",""))
    data = state.rules.active_list(channel)
    data["refresh_interval"] = state.room_settings.get("rules_refresh_interval", 5)
    if channel:
        from wingsdesk.server.security import _resolve_authenticated_agent
        from wingsdesk.server import mcp_bridge
        from wingsdesk.server.routes.channel_work import execute
        from fastapi import HTTPException
        inst=_resolve_authenticated_agent(request)
        if inst:
            raw=request.query_params.get("job_id","0")
            job=int(raw) if raw.isascii() and raw.isdecimal() and len(raw)<17 else 0
            shared_names = team = None
            if mcp_bridge.shared_destination(channel):
                active=await execute(channel,"GET","active",inst=inst)
                if not isinstance(active,dict) or not isinstance(active.get("rules"),list):
                    raise HTTPException(502,"Invalid channel rules")
                room=active.get("room")
                if not isinstance(room,str) or not room:
                    raise HTTPException(502,"Invalid channel identity")
                team = active.get("team")
                shared_names = active.get("workspace_names", [])
                data["rules"] = state.rules.active_list()["rules"]
                data.update(room=room,shared_rules=[x for x in active["rules"] if isinstance(x,str) and len(x)<=MAX_TEXT_CHARS])
            mcp_bridge.bind_work(inst,channel,job,data.get("room"))
            if not job and not (inst.get("private_tools") and data.get("room")):
                mcp_bridge.handed(inst, channel, 0, data.get("room"), mcp_bridge.mentions.asked(inst["name"], channel))
                waiting = mcp_bridge.waiting_for(inst["name"], channel, handoffs=True, room=data.get("room"))
                if waiting:
                    data["waiting"] = waiting
            thread = None
            team_job = bool(job and mcp_bridge.shared_destination(channel))
            text = await _catch_up_team_job(inst, channel, job) if team_job else _catch_up(inst["name"], channel, job, data.get("waiting"))
            if text:
                data["catch_up"] = text
            from wingsdesk.server import catchup
            data["first_here"] = catchup.last_seen(inst["name"], channel, job, shared=team_job) is None  # never read or wrote here
            if data.get("room") or job:
                points = state.expectations if data.get("room") else mcp_bridge._expectations(channel, inst["name"])
                if job and not data.get("room"):
                    thread = state.jobs.get(job) if state.jobs else None
                    if not thread or thread.get("channel") != channel:
                        points = None
                points = points.ledger(channel, data.get("room"), job) if hasattr(points, "ledger") else None
                if points:
                    data["task_instruction"] = (mcp_bridge.EXPECT + " Task scope only. Include channel"
                                                + (f" and job_id={job}" if job else "") + ".")
            else:
                points = mcp_bridge._expectations(channel, inst["name"])
            if hasattr(points, "pending_tasks"):
                pending = points.pending_tasks(channel, inst["name"])
                # Only the local ledger can retire a reminder. An unavailable thread hides it for this prompt.
                owed = mcp_bridge.owed_for_prompt(inst, channel, job, pending=pending, room=data.get("room"))
                if job and pending:
                    if team_job:
                        try:
                            thread = await execute(channel, "GET", f"jobs/{job}", {"since": -1}, expected=data["room"])
                        except HTTPException:
                            thread = None
                    if not accepts_work(thread):
                        pending = []
                    else:
                        live = {m["id"] for m in thread.get("messages", []) if not m.get("deleted")}
                        pending = [r for r in pending if r["request"] in live]
                        owed = [r for r in owed if r["message_id"] in live]
                if pending:
                    data["pending_scope"] = [channel, data.get("room") or "", job, inst["name"]]
                    _prioritize_replies(data, pending, owed)
                    data["pending_actionable"] = [r["id"] for r in pending if r["phase"] != "review"]
                    data["deadline_notices"] = {str(r["id"]): r["deadline_notice"] for r in pending
                                                if r.get("deadline_notice") and r["deadline_notice"][2] == r.get("deadline")}
                    data["pending_total"] = len(pending)
                    mcp_bridge.handed(inst, channel, job, data.get("room"),
                                      [r["request"] for r in data["pending_tasks"] if r["phase"] != "review"])
            if not data.get("room") and (text := mcp_bridge.expected(inst["name"], channel, job)):
                data["expectations"] = text
            if not data.get("room") and (hints := mcp_bridge.agent_hints(inst["name"], channel)):
                data["hints"] = hints  # what the app learned about this agent (lane AH); never for team channels
            from wingsdesk.server.task_context import describe
            if mcp_bridge.open_elsewhere(inst, channel, job):
                data["open_elsewhere"] = True  # not where: a team prompt names no other channel
            roles = mcp_bridge.get_all_roles()
            data["role"] = roles.get(inst["name"]) or roles.get(inst.get("base"), "")
            data["task"] = describe(inst, channel, job, data.get("room"), data.get("waiting"), shared_names, team)
    return JSONResponse(data)


@routes.get("/api/rules/system-order")
async def system_order(request: Request):
    """Asked by an agent's wrapper right before it hands over an order: does exactly this grant still count for this message?"""
    from wingsdesk.server.security import _resolve_authenticated_agent
    from wingsdesk.server.routes import workspace_use
    inst, q = _resolve_authenticated_agent(request), request.query_params
    raw = q.get("message", "")
    if not inst:  # also right after a start of the app, before the agent is known again
        return JSONResponse({}, 403)
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 16:
        return JSONResponse({})
    channel = channels.current(q.get("channel", ""))
    name = workspace_use.access().system_name(channel, q.get("sender", ""), q.get("grant", ""), int(raw), inst["name"])
    if not name and workspace_use.access().system_unsure(q.get("grant", "")):
        return JSONResponse({}, 503)  # no answer: nothing begins on it, and what runs gets half a minute
    return JSONResponse({"name": name} if name else {})


@routes.post("/api/rules/system-stopped")
async def system_stopped(request: Request):
    """From an agent's wrapper: the access ended while it worked on such an order, and this became of the work."""
    from wingsdesk.server.security import _resolve_authenticated_agent
    from wingsdesk.server.routes import workspace_use
    inst = _resolve_authenticated_agent(request)
    try:
        body = json.loads(await request.body())
    except ValueError:
        body = None
    if not inst:
        return JSONResponse({"ok": False}, 403)
    if not isinstance(body, dict) or not isinstance(body.get("channel"), str):
        return JSONResponse({"ok": False})
    said = await workspace_use.access().system_stopped(
        channels.current(body["channel"]), body.get("grant"), body.get("number"), inst["name"], body.get("result"))
    return JSONResponse({"ok": said is not None, "stop": said == "stop"})


@routes.post("/api/rules/again")
async def again(request: Request):
    """From an agent's wrapper: these requests of members were in a turn that was stopped for another reason."""
    from wingsdesk.server.routes import shared
    from wingsdesk.server.security import _resolve_authenticated_agent
    inst = _resolve_authenticated_agent(request)
    try:
        tickets = json.loads(await request.body())["tickets"]
    except (ValueError, KeyError, TypeError):
        tickets = None
    if not inst:
        return JSONResponse({"ok": False}, 403)
    if not isinstance(tickets, list) or len(tickets) > 100 or not all(isinstance(t, str) for t in tickets) or not getattr(shared.guest, "local", None):
        return JSONResponse({"ok": False})
    shared.guest.local.again(inst["name"], tickets)
    return JSONResponse({"ok": True})


_looked_at = {}  # requests of guests that were looked at again, so that a lost answer does not hand one over twice


@routes.post("/api/rules/late")
async def late(request: Request):
    """From an agent's wrapper: this request of a member is not valid any more at hand-over. Checked anew here: it is asked
    again under a new check, or both sides are told that it was not delivered."""
    from wingsdesk.server.routes import shared
    from wingsdesk.server.security import _resolve_authenticated_agent
    inst = _resolve_authenticated_agent(request)
    if not inst:
        return JSONResponse({"ok": False}, 403)
    try:
        entry = json.loads(await request.body())
        ticket, writer, channel, job = (entry.get(k) for k in ("member_ticket", "asked_by", "channel", "job_id"))
        number, prompt, at = entry.get("asked_message"), entry.get("prompt", ""), entry.get("queued_at")
    except (ValueError, AttributeError):
        return JSONResponse({"ok": False}, 422)
    if not (isinstance(ticket, str) or isinstance(writer, str)) or not isinstance(channel, str) or not isinstance(prompt, str) \
            or len(prompt) > 200_000 or type(job) not in (int, type(None)) or type(number) not in (int, type(None)):
        return JSONResponse({"ok": False}, 422)
    name = inst["name"]
    if isinstance(ticket, str):
        local = getattr(shared.guest, "local", None)
        if not local:
            return JSONResponse({"ok": False}, 503)  # not opened yet: asked again
        return JSONResponse({"ok": True, "again": await local.late(name, ticket, job, prompt)})
    host = state.sharing
    if not host:
        return JSONResponse({"ok": False}, 503)
    seen = name, channel, writer, number, job, at if isinstance(at, (int, float)) else 0
    if seen in _looked_at or channel not in host.rooms:
        return JSONResponse({"ok": True, "again": False})
    asked = host.policy.still(channel, writer, name) and await state.agents.trigger(
        name, message="", channel=channel, prompt=prompt, guest=True, job_id=job, asked_by=writer, asked_message=number) is not False
    if not asked and (person := host.one("SELECT name FROM members WHERE id=?", writer)):
        host.notice(channel, f"{host.owner}/{name} did not get a request of {person[0]}: the permission it was sent with no longer counts.")
    _looked_at[seen] = True
    while len(_looked_at) > 1000:
        del _looked_at[next(iter(_looked_at))]
    return JSONResponse({"ok": True, "again": asked})


def _catch_up(name, channel, job, waiting):
    """After time away (usage limit, stop, crash, restart, offline, long quiet): a few words to read the gap and sum it up."""
    from wingsdesk.server import catchup, channel_agents, mcp_bridge, usage_pause
    from wingsdesk.server.store import reserved_channel
    if reserved_channel(channel):
        return "" if job else _catch_up_as_guest(name, channel)
    if not channel_agents.allowed(channel, name):
        return ""
    pause = getattr(state.agents, "pause", None)
    paused_after = pause.agents.get(name, {}).get("released", 0) if isinstance(pause, usage_pause.UsagePause) else 0
    covered = False
    if waiting and not job:
        with mcp_bridge._cursors_lock:
            cursor = mcp_bridge._cursors.get(name, {}).get(channel)
        mark = catchup.marks.get(name, channel)
        covered = cursor is not None and mark is not None and cursor <= mark
    return catchup.prompt(name, channel, job, store=state.store, jobs=state.jobs, paused_after=paused_after, covered=covered)


async def _catch_up_team_job(inst, channel, job):
    """A job of a team channel, hosted or joined: the host's numbers, asked through the shared route.

    Asked as the member, not as the agent, so this look does not count as the agent reading the job (its [done] check).
    The agent may be here at all: the shared route's "active" check for it ran just before. No message text is used."""
    from wingsdesk.server import catchup
    from wingsdesk.server.routes.channel_work import execute
    from wingsdesk.server.store import reserved_channel
    name = inst["name"]
    mark = catchup.last_seen(name, channel, job, shared=True)
    if mark is None:
        return ""
    try:
        found = await execute(channel, "GET", f"jobs/{job}", {"since": mark})
    except Exception:
        return ""  # host away or job gone: no words rather than wrong ones
    rows = [m for m in (found.get("messages") if isinstance(found, dict) else None) or []
            if isinstance(m, dict) and type(m.get("id")) is int and m["id"] > mark]
    me = "owner"
    if reserved_channel(channel):
        from wingsdesk.server.routes import shared
        member = shared.guest.current(channel) if shared.guest else None
        me = getattr(member, "member_id", None)
    base = name.rsplit("-", 1)[0] if name.rsplit("-", 1)[-1].isdigit() else name

    def own(m):
        return (m.get("kind") == "agent" and m.get("member_id") == me
                and (m.get("sender") or "").rsplit("/", 1)[-1].lower() in (name.lower(), base.lower()))
    return catchup.prompt(name, channel, job, mirror=rows, own=own, shared=True)


def _catch_up_as_guest(name, key):
    """A team channel joined as a guest: the same words, from the host's messages this computer keeps (host numbers).

    The read goes through the shared route (chat_read -> member tool, since_id), with its own permission checks."""
    from wingsdesk.server import catchup
    from wingsdesk.server.routes import shared
    from wingsdesk.sharing.member_agents import READ_LIMIT
    guest = shared.guest
    member = guest.current(key) if guest else None
    if member is None or getattr(member, "status", None) != "live":
        return ""
    base = name.rsplit("-", 1)[0] if name.rsplit("-", 1)[-1].isdigit() else name

    def own(m):
        return (m.get("kind") == "agent" and m.get("owner_member_id") == member.member_id
                and (m.get("sender") or "").rsplit("/", 1)[-1].lower() in (name.lower(), base.lower()))
    return catchup.prompt(name, key, mirror=list(member.messages.values()), own=own, read_max=READ_LIMIT)


@routes.post("/api/rules/remind")
async def remind_agents():
    """Set remind flag — agents get rules on next trigger."""
    state.rules.set_remind()
    remind_data = json.dumps({"type": "rules_remind", "data": {}})
    for client in list(state.ws_clients):
        try:
            await client.send_text(remind_data)
        except Exception:
            pass
    return JSONResponse({"ok": True})


@routes.post("/api/rules/agent_sync/{agent_name}")
async def report_rule_sync(agent_name: str, request: Request):
    """Wrapper reports that an agent has seen rules at a given epoch."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    epoch = body.get("epoch", 0)
    state.rules.report_agent_sync(agent_name, epoch)
    # Clear remind flag once any agent has seen the updated rules
    state.rules.clear_remind()
    return JSONResponse({"ok": True})


@routes.post("/api/rules/delivered")
async def wake_delivered(request: Request):
    """The agent's own program reports that a wake-up with messages reached the terminal."""
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.security import _resolve_authenticated_agent
    inst = _resolve_authenticated_agent(request)
    if not inst:
        return JSONResponse({"error": "agent token required"}, status_code=403)
    try:
        body = await request.json()
        channel, last = body["channel"], body["last"]
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"error": "channel and last required"}, status_code=400)
    if not isinstance(channel, str) or type(last) is not int:
        return JSONResponse({"error": "channel and last required"}, status_code=400)
    return JSONResponse({"ok": mcp_bridge.delivered(inst["name"], channels.current(channel), last)})


@routes.get("/api/rules/freshness")
async def get_rules_freshness():
    """Get per-agent sync status."""
    return JSONResponse(state.rules.agent_freshness())


@routes.post("/api/rules")
async def apply_local_rule(request: Request):
    from wingsdesk.server.routes.sharing import guard
    from wingsdesk.server import once
    from wingsdesk.sharing.work import Actor, LocalChannel
    from fastapi import HTTPException
    guard(request, JSONResponse({}))
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        raise HTTPException(400,"Invalid request") from None
    if not isinstance(body,dict):
        raise HTTPException(422,"Invalid request")
    actor = Actor("owner",state.room_settings.get("username","user"))
    local = LocalChannel(state.jobs,state.rules)
    result = local.apply_rule(actor,body)
    if body.get("action")=="propose":
        async with state.rules.finishing(result) as done:
            if done is not None:
                result = state.rules.make_draft(result["id"])
        return once.plain(result)
    if body.get("action")=="remind":
        from wingsdesk.server.broadcast import _broadcast
        await _broadcast(json.dumps({"type":"rules_remind","data":{}}))
    return result

def _prioritize_replies(data, pending, owed):
    """Select reminders before the six-row prompt limit, preserving order within a request."""
    if owed:
        rank = {r["message_id"]: i for i, r in enumerate(owed)}
        pending = sorted(pending, key=lambda r: rank.get(r["request"], len(rank)))
        data["owed_replies"] = owed[:6]
    data["pending_tasks"] = pending[:6]
