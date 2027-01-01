"""What a co-owner, a member with Full system access to this computer, does here besides orders and answers: the other things its
owner can do in this team channel. One fixed list. The channel is the one of the access, never one that the request names.

Only for the real owner, and so not in the list: giving, extending or ending Full system access, everything about a person who
holds it, the owner's membership, and every other channel. A co-owner also decides nothing about himself: a right that he gave
himself would outlive his access.
"""
import hashlib
import json
import logging
import re
import sqlite3
import uuid
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from wingsdesk.server import state

log = logging.getLogger(__name__)
ACTIONS = {}


class Call(SimpleNamespace):
    """One request: host, member (the co-owner's row), channel, room, data, grant (the id of his access)."""

    def other(self, member):
        """Somebody else of this channel, about whom a co-owner may decide."""
        owner = self.host.owner
        if member == self.member["id"]:
            raise HTTPException(403, f"Only {owner} can decide about your own access.")
        if member == "owner" or self.host.policy.system(self.channel, member):
            raise HTTPException(403, f"Only {owner} can do this: this person has Full system access.")
        if not isinstance(member, str) or not self.host.one("SELECT 1 FROM members WHERE id=? AND room=?", member, self.room):
            raise HTTPException(404, "This member left the channel.")
        return member


def action(name, said="", look=False, kind="did"):
    """`said`: for the list of what the co-owner did, with the values of the request. `look`: it changes nothing.
    `kind`: "gave" for what gives or takes away something: small actions never push that out of the list."""
    def keep(work):
        ACTIONS[name] = (work, said, look, kind)
        return work
    return keep


async def run(host, member, body):
    """Raises 403 without the access and 404 for what is not in the list. What the owner would read as an error comes back as
    "problem": his co-owner reads the same words."""
    from wingsdesk.sharing.host import passes_on
    host.rate(member, "own", 240)
    grant = host.policy.system(member["channel"], member["id"])
    if not grant:
        raise HTTPException(403, "Only the owner can do this")
    name, data = body.get("action"), body.get("data", {})
    work, said, look, kind = ACTIONS.get(name if isinstance(name, str) else "", (None, "", False, ""))
    if not work:
        raise HTTPException(404, "Unknown action")
    if not isinstance(data, dict) or not passes_on(data):
        raise HTTPException(422, "Invalid request")
    data = dict(data)
    try:
        result = await work(Call(host=host, member=member, channel=member["channel"], room=member["room"], data=data, grant=grant["id"]))
    except ValidationError:
        return {"problem": "The host’s WingsDesk did not understand this. Update both, then try again."}
    except HTTPException as error:
        return {"problem": str(error.detail)}
    except (OSError, sqlite3.Error):
        log.exception("An action of a co-owner failed")
        return {"problem": f"{host.owner}’s computer could not save this. Try again."}
    if isinstance(result, JSONResponse):  # the owner's own routes answer so
        failed, result = result.status_code >= 400, json.loads(result.body)
        if failed:
            return {"problem": str(result.get("error", "That did not work."))}
    if not look:
        host.acted(member, grant, said.format_map(Words(data)), kind)
        with host.db:
            host.bump(member["room"])  # every co-owner's page looks again
    return {"result": result}


class Words(dict):
    """The values of a request in one line of the list, each cut. The list itself takes out what is no plain character."""
    def __getitem__(self, key):
        value = self.get(key, "?")
        text = ", ".join(map(str, value[:20])) if isinstance(value, list) else str(value)
        text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text[:200]).split())
        return text[:59] + "…" if len(text) > 60 else text


def about(member):
    return dict(member=member["id"], name=member["name"])


# --- What there is ---

@action("look", look=True)
async def look(call):
    """Everything of this channel that only its owner sees otherwise."""
    from wingsdesk.server.routes import expectations, workspace_use
    host, channel = call.host, call.channel
    owner = host.policy.owner(channel)
    names = {r["id"]: r["name"] for r in host.db.execute("SELECT id,name FROM members WHERE room=?", (call.room,))}
    session = state.session_engine.get_active(channel) if state.session_engine else None
    from wingsdesk.server.routes import sessions
    past = [{k: v for k, v in s.items() if k != "message"} for s in await sessions.past_sessions(channel) if s["channel"] == channel]
    pending = (await expectations.pending(channel))["requests"] if state.expectations else []
    asks = [dict(a, name=names[a["member"]], workspace_name=(await workspace_use.access().row(channel, a["workspace"]))["name"])
            for a in workspace_use.access().asked(call.room) if a["member"] in names]
    return dict(
        holders=[m for m in names if host.policy.system(channel, m)],
        agents=host.selection.choices(call.room), removed_agents=host.relay.removed(call.room),
        requests=owner["requests"], access=owner["access"], invites=host.invites(channel)["invites"],
        asks=asks,
        changes=[c for c in await workspace_use.access().suggested(channel, "host:" + call.room)
                 if c["member"] in names and not host.policy.system(channel, c["member"])],
        paused=bool(state.router and state.router.is_paused(channel)),
        session=shown(session) if session else None,
        past=past, templates=list(state.session_store.get_templates()) if state.session_store else [],
        schedules=[s for s in state.schedules.list_all() if s.get("channel", "general") == channel] if state.schedules else [],
        reminders=pending)


def version(host, channel, room):
    """Changes when something in look() did. It comes with every sync of a co-owner."""
    from wingsdesk.server.routes import workspace_use
    session = state.session_engine.get_active(channel) if state.session_engine else None
    found = [host.policy.owner(channel), host.selection.choices(room), host.relay.removed(room), host.invites(channel), workspace_use.access().asked(room), workspace_use.access().gate.pending("host:" + room),
             [s["id"] for s in state.session_store.past(channel)] if state.session_store else [],
             state.router and state.router.is_paused(channel), session and [session[k] for k in ("id", "state", "updated_at")],
             [s for s in state.schedules.list_all() if s.get("channel", "general") == channel] if state.schedules else []]
    return hashlib.sha256(json.dumps(found, sort_keys=True, default=str).encode()).hexdigest()[:16]


def shown(session):
    """Without the names of other channels that its agents read first."""
    setup = {k: v for k, v in (session.get("setup") or {}).items() if k not in ("channels", "origin")}
    return {k: v for k, v in session.items() if k not in ("plan", "said", "told", "asked_in")} | {"setup": setup}


# --- Agents and people ---

@action("agents/add", "added the agent {agent}", kind="gave")
async def agent_add(call):
    from wingsdesk.server.routes import sharing
    return await sharing.add_agent(call.channel, sharing.Selection(**call.data))


@action("agents/drop", "took the agent {agent} out", kind="gave")
async def agent_drop(call):
    from wingsdesk.server.routes import sharing
    return await sharing.drop_agent(call.channel, sharing.Selection(**call.data))


@action("agents/decide", "{did} {name} to use the agent {agent}", kind="gave")
async def agent_decide(call):
    from wingsdesk.server.routes import sharing
    data = sharing.Decision(**call.data)
    row = next((r for r in call.host.policy.owner(call.channel)["requests"] if r["id"] == data.id), None)
    if not row:
        raise HTTPException(404, "This request is not there any more.")
    call.other(row["member_id"])
    call.data.update(name=row["member"], agent=row["agent_name"], did="allowed" if data.allow else "did not allow")
    return call.host.policy.decide(call.channel, data, by=call.grant)


@action("agents/remove", "ended the use of an agent by {name}", kind="gave")
async def agent_remove(call):
    from wingsdesk.server.routes import sharing
    data = sharing.RemoveAccess(**call.data)
    call.data["name"] = call.host.one("SELECT name FROM members WHERE id=?", call.other(data.member_id))[0]
    return await sharing.remove_access(call.channel, data)


@action("member-agents/add", "let the agent {name} of a member in again", kind="gave")
async def member_agent_add(call):
    from wingsdesk.server.routes import sharing
    data = sharing.MemberAgent(**call.data)
    call.other(data.member_id)
    return await sharing.add_member_agent(call.channel, data)


@action("member-agents/drop", "took an agent of a member out", kind="gave")
async def member_agent_drop(call):
    from wingsdesk.server.routes import sharing
    data = sharing.Offered(**call.data)
    row = call.host.one("SELECT member FROM offers WHERE id=?", data.agent_id)
    if row:  # not there, or of another channel: the action itself says so
        call.other(row["member"])
    return await sharing.drop_member_agent(call.channel, data)


@action("invite", "made an invite", kind="gave")
async def invite(call):
    from wingsdesk.sharing.host import InviteOptions
    options = InviteOptions(**call.data)
    if options.agents is not None:
        raise HTTPException(422, "An invite has no agents here.")
    options._by = call.grant
    return await call.host.lan.invite(call.channel, options)


@action("invite-cancel", "cancelled an invite", kind="gave")
async def invite_cancel(call):
    return call.host.cancel(call.channel, str(call.data.get("id")))


@action("revoke", "removed {name}", kind="gave")
async def revoke(call):
    member = call.other(call.data.get("member_id"))
    call.data["name"] = call.host.one("SELECT name FROM members WHERE id=?", member)[0]
    return call.host.revoke(call.channel, member, cancel_invites=True, by=call.member["name"])


@action("asks/answer", "{did} {name} to use a workspace", kind="gave")
async def asks_answer(call):
    from wingsdesk.server.routes import workspace_live, workspace_use
    data = call.data
    if set(data) - {"workspace", "member", "rights", "ack_full"}:
        raise HTTPException(403, f"Only {call.host.owner} can give Full system access.")
    member = call.other(data.get("member"))
    done = await workspace_use.run(workspace_use.access().answer(call.channel, data.get("workspace"), member, data.get("rights"), data.get("ack_full") is True, by=call.grant))
    await workspace_live.live().recheck()
    data["name"] = call.host.one("SELECT name FROM members WHERE id=?", member)[0]
    data["did"] = "did not allow" if data.get("rights") is None else "allowed"
    return done


async def _suggested(call):
    """The suggestion that is meant, if he may answer it: never his own, and none of another co-owner."""
    from wingsdesk.server.routes import workspace_use
    record = await workspace_use.access().suggestion(call.channel, call.data.get("workspace"), call.data.get("request"))
    if record["member"] == call.member["id"]:
        raise HTTPException(403, f"Only {call.host.owner} can answer your own suggestion.")
    call.other(record["member"])
    return record


@action("changes/look", look=True)
async def changes_look(call):
    return await _suggested(call)


@action("changes/decide", "{did} of {name} in the workspace {workspace_name}", kind="gave")
async def changes_decide(call):
    """Written only if each file still is as it was when it was suggested (Transaction.apply)."""
    from wingsdesk.server.routes import workspace_use
    data, access = call.data, workspace_use.access()
    if set(data) - {"workspace", "request", "paths", "reason"}:
        raise HTTPException(422, "Invalid request")
    record = await _suggested(call)
    done = await workspace_use.decided(call.channel, data["workspace"], data["request"], data.get("paths"), data.get("reason", ""), by=call.grant, who=call.member["id"])
    yes, files = len(done["applied"]), len(record["files"])
    data.update(name=call.host.one("SELECT name FROM members WHERE id=?", record["member"])[0], workspace_name=(await access.row(call.channel, data["workspace"]))["name"],
                did="did not accept the change" if not yes else f"accepted {yes} of {files} changed files" if yes < files else "accepted the change")
    return done


# --- Messages ---

async def delete(ids):
    from wingsdesk.server.broadcast import _broadcast
    deleted = state.store.delete(ids)
    if state.expectations:
        state.expectations.deleted(deleted)
    await _broadcast(json.dumps({"type": "delete", "ids": deleted}))
    return {"ok": True}


@action("message-delete", "deleted a message of {sender}", kind="gave")
async def message_delete(call):
    number = call.data.get("id")
    row = call.host.one("SELECT uid FROM feed WHERE room=? AND id=? AND removed IS NULL", call.room,
                        number if type(number) is int and 0 < number < 2**53 else -1)
    msg = call.host.messages.get(row["uid"]) if row else None
    if not msg:
        raise HTTPException(404, "This message was deleted already.")
    call.data["sender"] = msg["sender"]
    return await delete([msg["id"]])


@action("clear", "deleted all messages of the channel", kind="gave")
async def clear(call):
    """What the members can read. What the owner wrote here before he shared the channel stays."""
    host = call.host
    shared = [host.messages[uid]["id"] for uid, in host.db.execute("SELECT uid FROM feed WHERE room=? AND removed IS NULL", (call.room,)) if uid in host.messages]
    await delete(shared)
    host.notice(call.channel, f"{call.member['name']} deleted all messages.")
    return {"ok": True}


@action("continue", "let the agents answer each other again")
async def go_on(call):
    from wingsdesk.server.broadcast import broadcast_status
    state.router.continue_routing(call.channel)
    call.host.notice(call.channel, "The agents can answer each other again.")
    await broadcast_status()
    return {"ok": True}


# --- Sessions, scheduled messages, reminders ---

@action("session-start", "started a session")
async def session_start(call):
    from wingsdesk.server.session_setup import begin_with
    data = call.data
    tmpl = state.session_store.get_template(data["template_id"]) if state.session_store and isinstance(data.get("template_id"), str) else None
    if not tmpl:
        raise HTTPException(404, "This kind of session is not there any more. Choose another one.")
    setup, goal, cast = data.get("setup") or {}, data.get("goal", ""), data.get("cast") or {}
    if not isinstance(setup, dict) or not isinstance(cast, dict) or not isinstance(goal, str) or len(goal) > 10_000:
        raise HTTPException(422, "The goal is too long, or something is missing.")
    if setup.get("channels") or setup.get("own_channel"):
        raise HTTPException(403, f"Only {call.host.owner} can let a session read or use another channel.")
    session, why, status = begin_with(tmpl, call.channel, goal, call.member["name"], cast, setup, co_owner=about(call.member))
    if why:
        raise HTTPException(status, why)
    return shown(session)


def _session(call):
    number = call.data.get("id")
    session = state.session_engine.get_active(call.channel) if state.session_engine else None
    if not session or type(number) is not int or session["id"] != number:
        raise HTTPException(404, "This session has ended already.")
    return number


@action("session-control", "{do} in session {id}")
async def session_control(call):
    if call.data.get("do") not in ("pause", "continue", "skip", "ask", "done", "accept", "discuss"):
        raise HTTPException(422, "Unknown step")
    session = state.session_engine.control(_session(call), call.data["do"])
    if not session:
        raise HTTPException(404, "This session has ended already.")
    return shown(session)


@action("session-end", "ended session {id}")
async def session_end(call):
    session = state.session_engine.end_session(_session(call), f"ended by {call.member['name']}")
    if not session:
        raise HTTPException(404, "This session has ended already.")
    return shown(session)


def _schedule(call):
    """Its number, only if it belongs to this channel: others don't exist for a co-owner."""
    number = call.data.get("id")
    row = state.schedules.get(number) if isinstance(number, str) else None
    if not row or row.get("channel", "general") != call.channel:
        raise HTTPException(404, "This scheduled message is gone. It was sent or deleted.")
    return number


@action("schedule-add", "scheduled a message to {targets}")
async def schedule_add(call):
    from wingsdesk.server.routes import schedules
    return schedules.create(call.data | dict(channel=call.channel, created_by=call.member["name"]), about(call.member))


@action("schedule-edit", "changed the scheduled message {id}")
async def schedule_edit(call):
    """The words are his now, so it is his message from now on and lasts as long as his access."""
    from wingsdesk.server.routes import schedules
    return schedules.edit(_schedule(call), call.data, about(call.member))


@action("schedule-toggle", "{did} the scheduled message {id}")
async def schedule_toggle(call):
    result = state.schedules.toggle(_schedule(call), about(call.member))
    call.data["did"] = "started" if result and result["active"] else "paused"
    return result


@action("schedule-delete", "deleted a scheduled message of {by}", kind="gave")
async def schedule_delete(call):
    from wingsdesk.server.routes import schedules
    number = _schedule(call)
    row = state.schedules.get(number)
    call.data["by"] = (row.get("before") or row).get("created_by")
    return await schedules.delete_schedule(number)


@action("reminder-stop", "stopped the reminder for request {request}")
async def reminder_stop(call):
    from wingsdesk.server.routes import expectations
    return await expectations.stop_tracking(expectations.StopTracking(
        channel=call.channel, room=call.room, job=call.data.get("job", 0), request=call.data.get("request")))


# --- What he started counts only as long as his access does ---

def order(session, agent):
    """What an agent's work in a co-owner's session needs, so that it stops when the access ends. {}: the owner's own session.
    None: the access ended."""
    who = session.get("co_owner")
    if not who:
        return {}
    policy = state.sharing.policy if state.sharing else None
    grant = policy and policy.system(session["channel"], who["member"])
    if not grant or not policy.order(session["channel"], who["member"], who.get("message"), agent, grant["id"]):
        return None
    remember = policy.remember, session["channel"], agent, who["member"]  # the same limits as for an order in the channel
    state._event_loop.call_soon_threadsafe(*remember) if state._event_loop else remember[0](*remember[1:])
    return dict(system_grant=grant["id"], system_from=who["member"], system_message=who["message"], guest=True)


def send(schedule, tags):
    """A scheduled message of a co-owner is a message of this member, as if he wrote it now: the same checks decide what it can do."""
    from wingsdesk.sharing.host import Message
    host, who, channel = state.sharing, schedule["co_owner"]["member"], schedule["channel"]
    row = host and host.policy.system(channel, who) and host.one(
        "SELECT members.*,channel,revision FROM members JOIN rooms ON room=rooms.id WHERE members.id=?", who)
    if row:
        # With the owner's name: this member can have an agent that is called the same
        here = [a["name"] for a in host.policy.added(row["room"]).values()]
        names = dict.fromkeys(n for t in schedule["targets"] for n in (sorted(here) if t.lower() == "all" else [t]))
        host.send(dict(row), Message(client_id=uuid.uuid4().hex, text=" ".join([*(f"@{host.owner}/{n}" for n in names), schedule["prompt"]]), refs=tags))


async def ended(channel, grant, files):
    """The access is over, and with it what he started and what he gave to others: sessions, scheduled messages, permissions and
    open invites. Whoever joined with one stays a member. What the owner had before is back. One line in the channel says it all.
    `files`: [(member, workspace)] whose permission for a workspace ended already, see Access.system_lent."""
    from wingsdesk.server.routes import workspace_use
    host, member, name = state.sharing, grant["member"], grant["name"]
    lent, invites, came = host.policy.lent_ended(workspace_use.access().system_gone(grant["room"], host.policy.lent_keys())) if host else ([], 0, [])
    gone = [f"{who}’s access to the workspace {what}" for who, what in files] + [f"{who}’s use of {host.owner}/{agent}" for who, agent in lent]
    gone += [_many(invites, "open invite")] if invites else []
    more = []
    if not host or not host.policy.system(channel, member):  # he can have got a new one meanwhile
        for session in state.session_engine.list_active() if state.session_engine else ():
            if session.get("channel") == channel and (session.get("co_owner") or {}).get("member") == member:
                state.session_engine.end_session(session["id"], f"the access of {name} ended")
                gone.append("the session")
        deleted, back, paused = state.schedules.co_owner_ended(member, _holds(channel)) if state.schedules else (0, 0, 0)
        gone += [_many(deleted, "scheduled message")] if deleted else []
        more += [f"As before {name} changed them: {_many(back, 'scheduled message')}."] if back else []
        more += [f"Paused now, {host.owner if host else 'the owner'} can start them: {_many(paused, 'scheduled message')}."] if paused else []
    more += [f"{name} invited {_few(came)}."] if came else []
    if host and channel in host.rooms and (gone or more):
        host.notice(channel, " ".join([f"The Full system access of {name} ended" + (f", and with it {_few(gone)}." if gone else "."), *more]
                                      + ([f"{host.owner} can give them again."] if files or lent else [])))


def over(channel, member):
    """Before a scheduled message of a co-owner is sent: may it not? What the end of the access left behind is put right here."""
    from wingsdesk.server.routes import workspace_use
    if _holds(channel)(member):
        return False
    if workspace_use.access().system_over(member):
        state.schedules.co_owner_ended(member, _holds(channel))
    return True


def _holds(channel):
    return lambda member: bool(state.sharing and state.sharing.policy.system(channel, member))


def _few(names, most=12):
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _many(n, what):
    return f"1 {what}" if n == 1 else f"{n} {what}s"
