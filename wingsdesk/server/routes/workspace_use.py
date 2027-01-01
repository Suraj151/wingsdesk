"""Workspaces of other members, for this computer's own page. The work is in server/workspace_access.py."""
import asyncio
import json
import logging
import re
import time
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from wingsdesk.server import gate as windows, once, state, workspaces
from wingsdesk.server.broadcast import Coalesce, _broadcast, _co_owners
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import channel_work, shared, sharing
from wingsdesk.server.store import reserved_channel
from wingsdesk.server.workspace_access import passing
from wingsdesk.sharing.guest import SharedError
from wingsdesk.sharing.reads import seconds
from wingsdesk.sharing.relay import targeted
from wingsdesk.whole_text import whole

log = logging.getLogger(__name__)
routes = APIRouter(prefix="/api/workspace-use", dependencies=[Depends(sharing.guard)])
_access = None


def who(channel):
    """(room, own member ID, {member ID: name}) of a shared channel."""
    if reserved_channel(channel):
        try:
            member = shared.guest.current(channel)
        except (SharedError, AttributeError):  # left, or not opened yet
            raise HTTPException(404, "Unknown team channel") from None
        return member.channel_id, member.member_id, {m["member_id"]: m["name"] for m in member.members}
    host = state.sharing
    if not host or channel not in host.rooms:
        raise HTTPException(404, "Unknown team channel")
    if channel not in host.settings["channels"]:  # as host.info() refused it
        raise HTTPException(404, "Unknown channel")
    room = host.rooms[channel]
    return room, "owner", host.roster(room)  # read-only, kept by the host until the members change (MC22)


def whose(channel):
    """The same for every channel: a private one has only this person."""
    host = state.sharing
    if not reserved_channel(channel) and not (host and channel in host.rooms):
        if channel not in state.room_settings["channels"]:
            raise HTTPException(404, "Unknown channel")
        return "local:" + channel, "owner", {"owner": state.room_settings.get("username") or "user"}
    return who(channel)


def latest(channel):
    """The number of the newest message this app knows of."""
    if reserved_channel(channel):
        try:
            return max(shared.guest.current(channel).messages, default=0)
        except (SharedError, AttributeError):
            return 0
    return state.store.next_id() - 1


def access():
    global _access
    folder = workspaces.directory(state.config)
    if _access is None or _access.folder != folder:
        from wingsdesk.server.workspace_access import Access
        from wingsdesk.server.workspace_gate import Gate

        async def announce(event):
            await _broadcast(json.dumps(event))
            if event.get("type") == "workspace_access":
                _co_owners(event)  # a suggestion can have come or gone
            if event.get("type") == "workspace_access" and (event.get("removed") or event.get("rights")) \
                    and state.sharing and event.get("channel") in state.sharing.rooms:
                sharing.changed(event["channel"])  # whose agents this person may use can have changed with it
        _access = Access(folder, Gate(folder), workspaces.entries, channel_work.execute, who, Coalesce(announce), latest, whose, asked)

        async def on_rights():
            from wingsdesk.server.routes import workspace_live
            await workspace_live.live().recheck()
        _access.on_rights = on_rights
    return _access


def waiting():
    """Terminal requests that came while no page was open: they are told once, when they come."""
    return _access.pairings.waiting() if _access else []


def scope(channel):
    """The scope of this channel's links in workspaces.sqlite3, as workspaces.entries() writes them. KeyError: not shared."""
    if reserved_channel(channel):
        try:
            member = shared.guest.current(channel)
        except (SharedError, AttributeError):
            raise KeyError(channel) from None
        return f"guest:{channel}:{member.channel_id}:{member.member_id}"
    host = state.sharing
    if not host or not host.rooms.get(channel):
        raise KeyError(channel)
    return "host:" + host.rooms[channel]


def shared_channels():
    """Every shared channel of this person: hosted and joined."""
    host = state.sharing
    names = [c for c in host.rooms] if host else []
    names += [c["key"] for c in (shared.guest.channels() if shared.guest else [])]
    return list(dict.fromkeys(names))


def letters(channel):
    """Letters are waiting for this app. They are asked for until they are handled: the host says only once that there is one."""
    if channel in _looking:
        return _looking[channel][0].set()
    wake = asyncio.Event()
    _looking[channel] = wake, asyncio.create_task(look(channel, wake))


async def look(channel, wake):
    wait = 1
    try:
        while True:
            wake.clear()
            after = None
            try:
                done = await collect(channel) is not False
            except Exception as error:
                log.debug("No letters: %s", type(error).__name__)
                done = not passing(error)  # an older host without letters, or the channel was left
                after = seconds((getattr(error, "headers", None) or {}).get("Retry-After"))
            if not done:  # too many requests, the host is away, or something here was busy
                try:
                    await asyncio.wait_for(wake.wait(), after or wait)
                except asyncio.TimeoutError:
                    pass
                wait = min(wait * 2, 30)
            elif wake.is_set():
                wait = 1
            else:
                return
    finally:
        _looking.pop(channel, None)


_looking = {}  # channel -> (what wakes it, the task that fetches its letters)
_fetched = {}  # channel -> the newest letter the host had told of when all were fetched


def told(channel):
    """The newest letter that waits, as the host of a joined channel said with its last sync. None: not known now."""
    member = shared.guest.current(channel) if reserved_channel(channel) else None
    return (member.channel_id, member.letters) if member and member.status == "live" else None


async def collect(channel):
    number = told(channel)  # before asking: what comes meanwhile is news
    done = await access().collect(channel)
    if done is not False:
        _fetched[channel] = number
    return done


def listed(channels):
    """The members of these channels can have changed: a letter that came before its sender was listed is handled now."""
    try:
        me = access()
        for channel in channels:
            if me.ready(channel):
                letters(channel)
    except Exception as error:  # the event goes on to the pages all the same; the next look finds the letter
        log.warning("Kept letters were not looked at: %s", type(error).__name__)


async def run(work):
    try:
        return await work
    except ChangesError as error:
        raise HTTPException(error.status, str(error)) from None


def ordered(channel, number, agent, member):
    """Is this message an order to this agent under Full system access that still counts? Any thread."""
    from contextlib import closing
    from wingsdesk.server import system_access
    if type(number) is not int or not agent or not member or state.config is None:
        return False
    with closing(workspaces.database(workspaces.directory(state.config))) as db:
        return system_access.ordered(db, channel, number, agent, member)


def registration(inst):
    return f"{inst['identity_id']}:{inst['epoch']}"


def served(name, channel="", member="", own=False):
    """Remembers for whom this agent is woken. That it worked for another member lasts until the agent is started again."""
    inst = state.registry.get_all().get(name) if state.registry else None
    if inst and inst.get("identity_id"):
        access().asked_by(registration(inst), channel, member)
        if not own:
            access().served(registration(inst))


def only_own(inst, channel):
    """Whether nobody else can ask this agent, or has asked it since it was started. Only then is every request it
    works on one of its own user. A shared agent could be used to reach what only its user may open, so it has to
    name the message that asks for it: see request()."""
    key = registration(inst)
    if access().has_served(key):
        return False
    local, host = shared.guest.local if shared.guest else None, state.sharing
    if local and local.db.execute("SELECT 1 FROM approved JOIN chosen USING(token) WHERE registration=?", (key,)).fetchone():
        return False
    if host and any(agent == host.policy.key_for(inst["name"]) for _, _, agent in host.policy.permissions):
        return False
    return in_channel(inst, channel)


REQUEST = 24 * 3600  # how long a member's message counts as their request


def asking_member(inst, channel, number, own_copy=False):
    """The member whose request this agent works on now, named by message `number`: the one way to know for whom an agent
    acts. Who wrote the message is not enough: it must ask this agent, and the agent must be working on it now.
    `own_copy`: in its own user's copy. There that user's words in between (an answer such as "only this once") don't end
    the member's request: the user owns the copy and its history, and the member's narrower rights still count. Anywhere
    else they do, so that the copy's owner never sees a request in her name that the agent's user redirected since."""
    if not in_channel(inst, channel) or type(number) is not int or number <= 0:
        raise ChangesError(422, "Others can ask you too, so say in for_message which message of this channel asks for it: one in "
                           "which a person wrote to you.")
    me = who(channel)[1]
    by = request(channel, number, me, inst["name"], keep_own=True) if own_copy else request(channel, number, me, inst["name"])
    if access().asker(registration(inst)) not in ((channel, by), *([(channel, me)] if own_copy else [])):  # somebody else asked meanwhile
        raise ChangesError(403, "You are not working on that message now. The person has to ask again.")
    if by != me and not may_ask(inst, channel, by) and not ordered(channel, number, inst["name"], by):
        raise ChangesError(403, "This person may not ask you here.")
    return by


def on_request(inst, channel, number):
    """For an agent that several people may ask: {agent, message} for the app of the copy's owner, which looks at it again."""
    asking_member(inst, channel, number)
    host = state.sharing
    return {"agent": inst["name"], "message": host.shared_number(channel, number) if host and channel in host.rooms else number}


def asked(channel, number, owner, agent):
    """request() for the number that came from another app. LookupError: this app doesn't have the message, or not yet."""
    host = state.sharing
    if host and channel in host.rooms:
        number = host.own_number(channel, number)
    elif number > latest(channel):
        number = None
    if number is None:
        raise LookupError
    return request(channel, number, owner, agent)


def recent(msg):
    return isinstance(at := msg.get("timestamp"), (int, float)) and abs(time.time() - at) < REQUEST


def unquoted(text):
    """Quoted words and code are somebody else's."""
    return re.sub(r"(?ms)^[^\S\n]*>.*?$|```.*?(```|\Z)|`[^`\n]*`", " ", text or "")


def request(channel, number, owner, agent, keep_own=False):
    """The member who asks `owner`'s agent for something with this message. Both apps look at it: the agent's, and the one of
    the copy. It counts from the message on until somebody else asks the agent, at most a day: from then on it works for them."""
    room, _, people = who(channel)
    host = state.sharing
    if host and channel in host.rooms:
        rows = [m for m in state.store.get_since(number - 1, channel) if m.get("shared_channel_id") == room]
        person = lambda m: m.get("member_id") if m.get("kind") != "agent" and (m.get("origin") == "guest" or not m.get("origin") and m.get("type") == "chat") else None
    else:
        try:
            rows = [m for i, m in sorted(shared.guest.current(channel).messages.items()) if i >= number]
        except (SharedError, AttributeError):
            rows = []
        person = lambda m: m.get("member_id") if m.get("kind") == "person" else None
    if owner not in people or not rows or rows[0]["id"] != number or not recent(rows[0]):
        raise ChangesError(403, "for_message must be a message from the last day in this channel.")
    by = person(rows[0])
    if by not in people or not targeted(unquoted(rows[0].get("text")), people[owner], agent, by == owner):
        raise ChangesError(403, "That message doesn’t ask this agent. Give the one in which a person writes to you.")
    # Another person who asks the agent ends it; its own user too, unless `keep_own` (see asking_member).
    ends = (None, by, owner) if keep_own else (None, by)
    if any(person(m) not in ends and targeted(m.get("text") or "", people[owner], agent, person(m) == owner) for m in rows[1:]):
        raise ChangesError(403, "Somebody else asked you after this message, so it no longer counts. They have to ask again.")
    return by


def writer(channel, number):
    """The member who wrote this message themselves in the last day, or None. Not for what an agent wrote."""
    host = state.sharing
    if host and channel in host.rooms:
        msg = state.store.get_by_id(number) or {}
        return msg.get("member_id") if msg.get("origin") == "guest" and msg.get("shared_channel_id") == host.rooms[channel] and msg.get("kind") != "agent" and recent(msg) else None
    try:
        msg = shared.guest.current(channel).messages.get(number) or {}
    except (SharedError, AttributeError):
        return None
    return msg.get("member_id") if msg.get("kind") == "person" and recent(msg) else None


def own_words(inst, channel, number):
    """What this app's own user wrote to this agent: (True, the members it is about), or (False, []). Only a message they
    wrote themselves in the last day, which names the agent or answers it. Never a message of an agent or a member."""
    room, me, people = who(channel)
    if reserved_channel(channel):
        find = shared.guest.current(channel).messages.get
        own = lambda m: m.get("kind") == "person" and m.get("member_id") == me
        mine = lambda m: m.get("kind") == "agent" and m.get("owner_member_id") == me
    else:
        find = state.store.get_by_id
        own = lambda m: m.get("shared_channel_id") == room and m.get("member_id") == me and not m.get("origin") and m.get("type") == "chat"
        mine = lambda m: m.get("shared_channel_id") == room and m.get("origin") == "agent" and m.get("owner_member_id") == me
    msg = find(number) or {}
    if not own(msg) or not recent(msg):
        return False, []
    text = unquoted(msg.get("text"))
    to = find(msg.get("reply_to")) or {} if msg.get("reply_to") is not None else {}
    if not targeted(text, people[me], inst["name"], True) and not (mine(to) and to["sender"].rpartition("/")[2] == inst["name"]):
        return False, []
    named = [i for i, n in people.items() if i != me and re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text, re.I)]
    if not named and to.get("member_id") in people and to.get("member_id") != me and not mine(to):
        named = [to["member_id"]]
    return True, named


def may_ask(inst, channel, member):
    """Whether this member may ask this agent in this channel. Only then can it work for them."""
    local, host = shared.guest.local if shared.guest else None, state.sharing
    if host and channel in host.rooms:
        return (host.rooms[channel], member, host.policy.key_for(inst["name"])) in host.policy.permissions
    return bool(local and local.db.execute("SELECT 1 FROM approved JOIN chosen USING(token) WHERE registration=? AND channel=? AND writer=?",
                                           (registration(inst), channel, member)).fetchone())


def in_channel(inst, channel):
    """Whether its user added this agent to the shared channel."""
    key, host = registration(inst), state.sharing
    local = shared.guest.local if shared.guest else None
    if reserved_channel(channel):
        return bool(local) and any(r["registration"] == key and r["offer"] for r in local.rows(channel))
    return bool(host and host.selection.includes(host.rooms.get(channel), inst["name"]))


NAMES = ("channel", "workspace", "owner", "member", "request", "id", "team", "commit", "task", "note")


def named(body: dict = Body()):
    """The sent fields. What names something has to be text."""
    if any(not isinstance(body.get(k, ""), str) for k in NAMES):
        raise HTTPException(422, "Invalid request")
    return body


Sent = Annotated[dict, Depends(named)]


@routes.get("")
async def view(channel: str, listing: bool = False, news: bool = False):
    """`news`: the page asks because this app told it of a change. Anything else can be a person's click, and that always sees
    the newest permission: the host's word that a letter waits comes with its next sync, so it can be late."""
    me = access()
    try:
        who(channel)
    except HTTPException:  # just left, or not open yet: nothing to show, and no error for the page
        return {"workspaces": []}
    try:
        number = told(channel) if news else None
        if not number or number[1] and _fetched.get(channel) != number:  # else the host would only say that there is nothing
            await collect(channel)
    except HTTPException as error:
        if error.status_code != 404:  # an older host has no letters; the own workspaces still show
            raise
    return await run(me.view(channel, listing=listing))


SUMMARY_MAX = 4096  # channels in one summary request; the page asks in batches above it


async def _summary(body):
    channels, known = body.get("channels"), body.get("known", {})
    if channels is None:
        channels = shared_channels()
    if not isinstance(channels, list) or len(channels) > SUMMARY_MAX or any(not isinstance(c, str) for c in channels) \
            or not isinstance(known, dict) or len(known) > SUMMARY_MAX or any(not isinstance(k, str) or not isinstance(v, str) for k, v in known.items()):
        raise HTTPException(422, "Invalid request")
    scopes, missing = {}, []
    for channel in dict.fromkeys(channels):
        try:
            scopes[channel] = scope(channel)
        except KeyError:
            missing.append(channel)
    result = await access().summary(scopes, known)
    result["missing"] = sorted(set(result["missing"]) | set(missing))
    return result


@routes.get("/summary")
async def summary_all():
    """What waits for this person in every shared channel: one request for all of them, read only. See summary_some()."""
    return await _summary({})


@routes.post("/summary")
async def summary_some(body: dict = Body(default={})):
    """{channels?: [names], known?: {name: etag}} -> {v, channels: {name: {etag, same} | {etag, workspaces}}, missing}.
    For the channels that are not open. The open one still uses GET ?channel=, which also fetches letters."""
    if not isinstance(body, dict):
        raise HTTPException(422, "Invalid request")
    return await _summary(whole(body))


def desktop(request):
    """The window of the desktop app itself, as a terminal needs it: a program that knows only the page's token can't."""
    if not windows.has_cookie(request.cookies, state.desktop_key):
        raise HTTPException(403, "Local desktop required")


@routes.post("/ask")
async def ask(request: Request, body: Sent):
    if body.get("want"):
        desktop(request)
    return await run(access().ask(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("note", ""), body.get("want") or ""))


@routes.post("/files")
async def files(body: Sent):
    return {"files": await run(access().files(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("folder", "")))}


@routes.post("/read")
async def read(body: Sent):
    return await run(access().read(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("path"), body.get("want", ""), side=body.get("side") or "all"))


@routes.post("/copy")
async def copy_file(body: Sent):
    from wingsdesk.server.workspace_transfer import send, compare
    if body.get("compare_all") is True:
        return await run(compare(access(), body.get("channel"), body.get("workspace"), body.get("owner"), None))
    if "destination" in body and not isinstance(body.get("source"), str):
        raise HTTPException(422, "Compare files first")
    return await run(send(access(), body.get("channel"), body.get("workspace"), body.get("owner"),
                          body.get("path"), "", None, body.get("destination"), body.get("source")))


@routes.post("/change")
async def change(body: Sent):
    return await run(access().change(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("files"), body.get("note", ""),
                                     key=once.client_id(body)))


@routes.post("/seen")
async def seen(body: Sent):
    return await run(access().seen(body.get("channel"), body.get("ref")))


@routes.post("/again")
async def again(body: Sent):
    return access().again(body.get("channel"), body.get("ref"))


own = [Depends(sharing.owner_window)]


@routes.post("/answer", dependencies=own)
async def answer(request: Request, body: Sent):
    if "system" in body or "ack_system" in body:
        desktop(request)
        if body.get("ack_system") is not True or body.get("ack_full") is not True:
            raise HTTPException(403, "Confirm the Full system access warning first")
        return await run(access().system_give(body.get("channel"), body.get("workspace"), body.get("member"), body.get("system")))
    done = await run(access().answer(body.get("channel"), body.get("workspace"), body.get("member"), body.get("rights"), body.get("ack_full") is True))
    from wingsdesk.server.routes import workspace_live
    await workspace_live.live().recheck()  # whoever has a file open learns it now
    return done


@routes.post("/system-end", dependencies=own)
async def system_end(body: Sent):
    return await run(access().system_end(body.get("channel"), body.get("member"), body.get("side") or ""))


@routes.get("/system-log", dependencies=own)
async def system_log(channel: str):
    return {"entries": access().system_log(channel)}


@routes.post("/system-stop", dependencies=own)
async def system_stop(body: Sent):
    return await run(access().system_stop_anyway(body.get("channel"), body.get("grant"), body.get("number"), body.get("agent")))


@routes.post("/decide", dependencies=own)
async def decide(body: Sent):
    return await decided(body.get("channel"), body.get("workspace"), body.get("request"), body.get("paths"), body.get("reason", ""), body.get("always") is True)


async def decided(channel, workspace, request, paths, reason, always=False, by=None, who=None):
    """`by`, `who`: the access of the co-owner who answers, and his member id."""
    result = await run(access().decide(channel, workspace, request, paths, reason, always, by))
    if result["declined"] and reason.strip():
        from wingsdesk.server.routes import workspace_live
        _, me, people = whose(channel)
        me = who or me
        link = await access().linked(channel, workspace)
        words = f"I did not take over the suggestion of {people.get(result['member'], 'a member')}: {reason.strip()}"
        for path in result["declined"]:
            try:
                await workspace_live.live().remark(link, path, people[me], me, words)
            except Exception as error:  # the answer itself has arrived
                log.warning("The reason was not added to the discussion: %s", type(error).__name__)
    return result


async def gate(body, work):
    me = access()
    link = await me.linked(body.get("channel"), body.get("workspace"))
    return await run(asyncio.to_thread(work, me.gate, link))


@routes.post("/review", dependencies=own)
async def review(body: Sent):
    return await gate(body, lambda _, link: access().review(link, body.get("member")))


@routes.post("/close", dependencies=own)
async def close(body: Sent):
    return await run(access().close(body.get("channel"), body.get("workspace"), body.get("member"), body.get("keep"), body.get("undo"), body.get("revision"), body.get("reason", "")))


@routes.post("/undo", dependencies=own)
async def undo(body: Sent):
    return await gate(body, lambda g, link: g.undo(link, body.get("id")))
