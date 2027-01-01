"""What a person chose for one session: the type's own options, a workspace, a job and rules.

Names and texts come from this computer's lists, never from the page. `plan` is the type with its rounds written out;
the session keeps it, so a type that is changed or deleted later does not break a running session.

A session belongs to a channel. It may read other channels first, and it may get a channel of its own: then only the
result goes back to the channel it was started in (`origin`).
"""
import copy
import re

from wingsdesk.server import channel_agents, channels, refs, state
from wingsdesk.server.rules import applies

MOST_RULES, MOST_CHANNELS = 10, 5


def words(value, size):
    return " ".join(value.split())[:size] if isinstance(value, str) else ""


def plan(tmpl, rounds=1):
    """The steps with the repeated part written out. 'rounds': the numbers of the steps that repeat."""
    result = {k: copy.deepcopy(tmpl[k]) for k in ("id", "name", "roles", "phases") if k in tmpl}
    if any(p.get("talk") for p in tmpl.get("phases", [])):
        result["limit"] = rounds  # a discussion ends when all agree, at the latest after so many rounds
        return result
    part = tmpl.get("rounds")
    if part and rounds > 1:
        phases, (first, last) = result["phases"], part
        block = phases[first:last + 1]
        again = [dict(copy.deepcopy(p), name=f"{p['name']} · round {n}") for n in range(1, rounds + 1) for p in block]
        result["phases"] = phases[:first] + again + phases[last + 1:]
    return result


def resolve(tmpl, raw, channel):
    """-> (what to keep with the session, rounds). Raises ValueError with words for the person."""
    raw = raw if isinstance(raw, dict) else {}
    given = raw.get("options") if isinstance(raw.get("options"), dict) else {}
    options, rounds = [], 1
    for field in tmpl.get("options", []):
        value = given.get(field["key"], "")
        if field.get("choices"):
            value = value if value in field["choices"] else field["choices"][0]
        value = words(value, 300)
        if field["key"] == "rounds":
            rounds = int(value) if value.isdigit() else 1
        elif value:
            options.append(dict(label=field["label"], value=value))
    found = dict(options=options)
    if raw.get("workspace"):
        row = next((w for w in refs.workspaces(channel) if str(w["id"]) == str(raw["workspace"])), None)
        if not row:
            raise ValueError("This workspace is no longer there. Choose another one.")
        found["workspace"] = dict(id=str(row["id"]), name=row["name"])
    if raw.get("job"):
        job = state.jobs.get(raw["job"]) if state.jobs and type(raw["job"]) is int else None
        if not job or job.get("channel", "general") != channel:
            raise ValueError("This job is no longer there. Choose another one.")
        found["job"] = dict(id=job["id"], title=words(job["title"], 160))
    if raw.get("rules"):
        wanted = raw["rules"]
        rules = {r["id"]: r["text"] for r in state.rules.list_all() if r["status"] == "active" and applies(r, channel)} if state.rules else {}
        if not isinstance(wanted, list) or len(wanted) > MOST_RULES or any(type(i) is not int or i not in rules for i in wanted):
            raise ValueError("A chosen rule is no longer active. Choose again.")
        found["rules"] = [words(rules[i], 300) for i in wanted]
    if raw.get("channels"):
        wanted = raw["channels"]
        known = state.room_settings.get("channels", [])
        if not isinstance(wanted, list) or len(wanted) > MOST_CHANNELS:
            raise ValueError(f"Choose up to {MOST_CHANNELS} channels to read.")
        if any(c not in known for c in wanted):
            raise ValueError("A chosen channel is no longer there. Choose again.")
        found["channels"] = [c for c in dict.fromkeys(wanted) if c != channel]
    if raw.get("own_channel"):
        found["origin"] = channel
    return found, rounds


def own_name(tmpl, goal, taken):
    """A name for the session's own channel, made of its goal. Short, so that it fits the left panel."""
    base = re.sub(r"[^a-z0-9]+", "-", (goal or tmpl["name"]).lower()).strip("-")[:17].strip("-")
    if not base or base.startswith("shared"):
        base = "session"
    return next(n for n in (base, *(f"{base}-{i}" for i in range(2, 100000))) if n not in taken)


def give_back(session):
    """The result of a session with its own channel, told in the channel where it was started."""
    origin = (session.get("setup") or {}).get("origin")
    result = state.store.get_by_id(session.get("output_message_id"))
    if not origin or not result or origin not in state.room_settings.get("channels", []):
        return
    title = f"Result of “{session['template_name']}” from #{session['channel']}"
    if state.sharing and origin in state.sharing.rooms:  # members read it too; the form says so
        return state.sharing.notice(origin, f"{title}:\n\n{result['text'][:4000]}")
    state.store.add("system", f"{title}:\n\n{result['text']}", msg_type="session_result", channel=origin,
                    metadata=dict(session_id=session["id"], title=title, by=result["sender"]))


def mark_deleted():
    """The cards whose session lost its channel, now marked. A new channel of the same name does not bring it back."""
    changed, names = [], state.room_settings.get("channels", [])
    gone = lambda s: s.get("channel_deleted") or s["channel"] not in names  # noqa: E731
    for msg in state.store.get_recent(1_000_000):
        meta = msg.get("metadata") or {}
        if msg.get("type") == "session_result":
            session = state.session_store.get(meta.get("session_id"))
            if session and bool(gone(session)) != bool(meta.get("deleted")):  # earlier versions marked too many at a start
                changed.append(state.store.update_message(msg["id"], {"metadata": {**meta, "deleted": bool(gone(session))}}))
    return changed


def brief(setup):
    """The lines every agent of the session gets."""
    lines = [f"{o['label'].upper()}: {o['value']}" for o in setup.get("options", [])]
    if w := setup.get("workspace"):
        lines.append(f"WORKSPACE: #{w['name']} (work on this project; show changes with chat_show_changes, workspace={w['id']})")
    if job := setup.get("job"):
        lines.append(f"JOB: #{job['id']} {job['title']} (read it first with chat_read, job_id={job['id']})")
    if names := setup.get("channels"):
        lines.append("READ FIRST: " + ", ".join(f"#{c}" for c in names) + " (chat_read with that channel). It is background, not a request to you.")
    lines += [f"RULE FOR THIS SESSION: {r}" for r in setup.get("rules", [])]
    return lines


def _auto_cast(roles: list[str], online_agents: list[str], started_by: str) -> dict:
    """Auto-assign roles to available agents. Returns empty dict if not enough agents."""
    cast = {}
    available = list(online_agents)

    for role in roles:
        if not available:
            # Reuse agents if we run out (one agent, multiple roles)
            available = list(online_agents)
        if not available:
            return {}
        agent = available.pop(0)
        cast[role] = agent

    return cast


def begin_with(tmpl, channel, goal, started_by, cast=None, raw=None, asked_in=None, by=None, co_owner=None):
    """Start a session, for a person's form or for an agent that was asked to. `co_owner`: the member with Full system access who
    starts it, see server/co_owner.py. -> (session, words, status)"""
    roles = tmpl.get("roles", [])
    if not cast:
        active = state.registry.get_active_names() if state.registry else []
        cast = _auto_cast(roles, [n for n in active if channel_agents.allowed(channel, n)], started_by)
        if not cast:
            return None, "not enough agents online to fill all roles", 400
    if set(roles) - {r for r, who in cast.items() if isinstance(who, str) and who}:
        return None, "Choose someone for every role.", 400
    away = sorted({who for who in cast.values() if state.registry and state.registry.is_registered(who) and not channel_agents.allowed(channel, who)})
    if away:
        return None, f"{' and '.join(away)} {'is' if len(away) == 1 else 'are'} not in #{channel}. Add them in Members or choose another agent.", 409
    try:
        setup, rounds = resolve(tmpl, raw, channel)
    except ValueError as error:
        return None, str(error), 400
    if setup.get("origin"):
        channel = own_name(tmpl, goal, channels.taken())
        state.room_settings["channels"].append(channel)
        from wingsdesk.server.settings import _save_settings  # settings itself needs the state
        _save_settings()

    def announce(session):
        meta = {"template_id": tmpl["id"], "goal": goal, "session_id": session["id"], "setup": setup}
        text = f"Session started: {tmpl.get('name', tmpl['id'])}"
        if by:  # the chat shows whose words started it
            meta.update(started_by_agent=by, asked_in=asked_in)
            text += f". {by} started it because {started_by} asked"
            state.session_store.change(session["id"], asked_in=asked_in)
        if co_owner:
            text += f". {co_owner['name']} started it."
        msg = state.store.add(sender="system", text=text, msg_type="session_start", channel=channel, metadata=meta,
                              **(state.sharing.mark(channel, "system") if state.sharing else {}))
        if co_owner:
            state.session_store.change(session["id"], co_owner=dict(co_owner, message=msg["id"]))
        state.session_engine.emit_current_phase_banner(session)
    session = state.session_engine.start_session(tmpl["id"], channel, cast, started_by, goal, setup, plan(tmpl, rounds), announce)
    if not session:
        return None, f"A session is running in #{channel} already. End it first, or use another channel.", 409
    return session, "", 200


def begin(*args, **kw):
    return begin_with(*args, **kw)[:2]
