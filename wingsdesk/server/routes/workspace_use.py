"""Workspaces of other members, for this computer's own page. The work is in server/workspace_access.py."""
import asyncio
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException

from wingsdesk.server import state, workspaces
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import channel_work, shared, sharing
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.guest import SharedError

log = logging.getLogger(__name__)
routes = APIRouter(prefix="/api/workspace-use", dependencies=[Depends(sharing.guard)])
_access = None


def who(channel):
    """(room, own member ID, {member ID: name}) of a shared channel."""
    if reserved_channel(channel):
        try:
            member = shared.guest.current(channel)
        except (SharedError, AttributeError):  # left, or not opened yet
            raise HTTPException(404, "Unknown shared channel") from None
        return member.channel_id, member.member_id, {m["member_id"]: m["name"] for m in member.members}
    host = state.sharing
    if not host or channel not in host.rooms:
        raise HTTPException(404, "Unknown shared channel")
    return host.rooms[channel], "owner", {m["member_id"]: m["name"] for m in host.info(channel)["members"]}


def access():
    global _access
    folder = workspaces.directory(state.config)
    if _access is None or _access.folder != folder:
        from wingsdesk.server.workspace_access import Access
        from wingsdesk.server.workspace_gate import Gate

        async def announce(event):
            await _broadcast(json.dumps(event))
        _access = Access(folder, Gate(folder), workspaces.entries, channel_work.execute, who, announce)
    return _access


def letters(channel):
    """Letters are waiting for this app."""
    async def collect():
        for wait in (5, 15, 45, 0):
            try:
                return await access().collect(channel)
            except Exception as error:  # offline, or an older host without letters
                log.debug("No letters: %s", type(error).__name__)
                if getattr(error, "status_code", None) != 429 or not wait:
                    return
                await asyncio.sleep(wait)  # too many requests this minute: the letter still waits
    asyncio.create_task(collect())


async def run(work):
    try:
        return await work
    except ChangesError as error:
        raise HTTPException(error.status, str(error)) from None


def registration(inst):
    return f"{inst['identity_id']}:{inst['epoch']}"


def served(name):
    """Remembers that this agent worked for another member. It lasts until the agent is started again."""
    inst = state.registry.get_all().get(name) if state.registry else None
    if inst and inst.get("identity_id"):
        access().served(registration(inst))


def only_own(inst, channel):
    """Whether nobody else can ask this agent, or has asked it since it was started. Only then is every request it
    works on one of its own user. A shared agent could be used to reach what only its user may open, and which
    message an action belongs to cannot be proven, so a shared agent gets nothing."""
    key = registration(inst)
    if access().has_served(key):
        return False
    local, host = shared.guest.local if shared.guest else None, state.sharing
    if local and local.db.execute("SELECT 1 FROM approved JOIN chosen USING(token) WHERE registration=?", (key,)).fetchone():
        return False
    if host and any(agent == host.policy.key_for(inst["name"]) for _, _, agent in host.policy.permissions):
        return False
    return in_channel(inst, channel)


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
async def view(channel: str):
    me = access()
    try:
        who(channel)
    except HTTPException:  # just left, or not open yet: nothing to show, and no error for the page
        return {"workspaces": []}
    try:
        await me.collect(channel)
    except HTTPException as error:
        if error.status_code != 404:  # an older host has no letters; the own workspaces still show
            raise
    return await run(me.view(channel))


@routes.post("/ask")
async def ask(body: Sent):
    return await run(access().ask(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("note", "")))


@routes.post("/files")
async def files(body: Sent):
    return {"files": await run(access().files(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("folder", "")))}


@routes.post("/read")
async def read(body: Sent):
    return await run(access().read(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("path")))


@routes.post("/change")
async def change(body: Sent):
    return await run(access().change(body.get("channel"), body.get("workspace"), body.get("owner"), body.get("files"), body.get("note", "")))


own = [Depends(sharing.owner_window)]


@routes.post("/answer", dependencies=own)
async def answer(body: Sent):
    return await run(access().answer(body.get("channel"), body.get("workspace"), body.get("member"), body.get("rights"), body.get("ack_full") is True))


@routes.post("/decide", dependencies=own)
async def decide(body: Sent):
    return await run(access().decide(body.get("channel"), body.get("workspace"), body.get("request"), body.get("paths"), body.get("reason", "")))


async def gate(body, work):
    me = access()
    link = await me.linked(body.get("channel"), body.get("workspace"))
    return await run(asyncio.to_thread(work, me.gate, link))


@routes.post("/review", dependencies=own)
async def review(body: Sent):
    return await gate(body, lambda _, link: access().review(link, body.get("member")))


@routes.post("/close", dependencies=own)
async def close(body: Sent):
    return await gate(body, lambda g, link: g.close_review(link, body.get("member"), body.get("keep"), body.get("undo"), body.get("revision")))


@routes.post("/undo", dependencies=own)
async def undo(body: Sent):
    return await gate(body, lambda g, link: g.undo(link, body.get("id")))
