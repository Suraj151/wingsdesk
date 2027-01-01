"""Host controls are available only on the local desktop, never the guest listener."""
import asyncio
import logging
import json
from pathlib import Path
import sqlite3
from typing import Annotated

from fastapi import APIRouter, UploadFile, Form, Depends, HTTPException, Request, Response
from wingsdesk.server import channel_agents, once, state, gate, workspaces
from wingsdesk.server.broadcast import _broadcast
from pydantic import StrictBool
from wingsdesk.team.service import Body
from wingsdesk.server.security import _overview_local
from wingsdesk.sharing import safe_db
from wingsdesk.sharing.host import Host, InviteOptions
from wingsdesk.team.service import Revoke


def guard(request: Request, response: Response):
    if not _overview_local(request):
        raise HTTPException(403, "Local desktop required")
    response.headers["Cache-Control"] = "no-store"


routes = APIRouter(prefix="/api/sharing", dependencies=[Depends(guard)])


async def startup():
    if state.store is None:
        return
    directory = Path(state.config.get("server", {}).get("data_dir", "./data"))
    if (directory / "channel-sharing.sqlite3").exists():
        try:
            host = current(create=True)
            await host.lan.start()  # also when only members who were away still have to hear that their channel is gone
            if host.rooms:
                await host.start()
                from wingsdesk.server.routes import workspace_use
                for channel, room in list(host.rooms.items()):  # what came just before the app was closed
                    if host.letters.newest(room, "owner"):
                        workspace_use.letters(channel)
        except HTTPException:
            logging.getLogger(__name__).warning("Team channels offline: listener unavailable")
        except Exception:  # read-only, locked, a full disk: everything else still works
            logging.getLogger(__name__).exception("Team channels offline")
            safe_db.tell("team channels")
    if "team channels" in safe_db.damaged:
        channel_agents.close_unknown_teams()


async def shutdown():
    if state.sharing is not None:
        await state.sharing.close()
        state.sharing = None


def _running_agents():
    return sorted(i["label"] for i in state.registry.get_all().values() if i["state"] == "active" and not i.get("private_tools"))


def changed(channel):
    asyncio.create_task(_broadcast(json.dumps(dict(type="sharing_changed", channel=channel))))


def current(*, create=False):
    if state.room_settings.get("renaming"):
        raise HTTPException(503, "A channel rename is unfinished. Restart WingsDesk to finish it.")
    if state.sharing is None and not create:
        raise HTTPException(404, "Unknown team channel")
    if state.sharing is None:
        directory = Path(state.config.get("server", {}).get("data_dir", "./data"))
        host = Host(directory, state.store, state.room_settings,
                    lambda: set(state.config.get("agents", {})) | set(state.registry.get_all_names()), state.config,
                    _running_agents, lambda: state.registry.get_all(), changed,
                    lambda: state.registry.channel_upgrade_instances())
        host.discussion_limits = lambda channel: (state.router.max_hops, state.router.is_paused(channel)) if state.router else (100, False)
        loop = asyncio.get_running_loop()
        def removed(ids):
            if state.sharing is host:
                try:
                    same_loop = asyncio.get_running_loop() is loop
                except RuntimeError:
                    same_loop = False
                if same_loop:
                    host.removed(ids)
                else:
                    loop.call_soon_threadsafe(host.removed, ids)
        state.store.on_delete(removed)
        def work_changed(channel, version):
            asyncio.create_task(_broadcast(json.dumps(dict(type="channel_work", channel=channel, version=version))))
        host.work_changed = work_changed
        def reaction_came(channel, number, reactions):
            data = json.dumps({"type": "reaction", "id": number, "channel": channel, "reactions": reactions})
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(_broadcast(data)))
        host.reaction_came = reaction_came
        from wingsdesk.server.routes import workspace_use
        host.policy.served = workspace_use.served
        host.policy.system = lambda channel, member: workspace_use.access().system_now(channel, member)
        host.policy.counts = lambda key: workspace_use.access().system_counts(key)
        host.policy.order = lambda channel, member, number, name, grant: workspace_use.access().system_order(channel, member, number, name, grant)
        host.acted = lambda member, grant, what, kind="did": workspace_use.access().system_note(grant["id"], kind, f"{member['name']} {what}")
        host.relay.holds = lambda room, member: workspace_use.access().system_held(room, member)
        host.letter_came = workspace_use.letters
        from wingsdesk.server.routes import workspace_live
        host.quick_came = workspace_live.came
        from wingsdesk.server.routes import team_work
        host.team_changed = team_work.changed
        def told(messages):
            for msg in messages:
                asyncio.create_task(_broadcast(json.dumps({"type": "edit", "message": msg})))
        def became_shared(channel, room):
            from wingsdesk.server import job_move
            from wingsdesk.server.routes import rule_book
            for what, take in (("workspaces", lambda: workspaces.to_shared(state.config, host.db, channel, room)),
                               ("rules", lambda: state.rules and rule_book.to_shared(host, channel, room)),
                               ("jobs", lambda: state.jobs and told(job_move.to_shared(host, channel, room)))):
                try:
                    take()
                except Exception:  # nothing is lost: the next start tries again
                    logging.getLogger(__name__).exception("The %s of a channel did not go along", what)
        host.became_shared = became_shared
        for channel, room in list(host.rooms.items()):
            became_shared(channel, room)
        state.sharing = host
        host.lists_changed = channel_agents.keep_team_lists
        channel_agents.keep_team_lists()
    return state.sharing


@routes.get("")
async def channels():
    host = state.sharing
    return {"channels": [dict(host.info(c), agent_access=host.relay.access(host.rooms[c],"owner"), agents=host.selection.choices(host.rooms[c]), removed_agents=host.relay.removed(host.rooms[c]), **host.policy.owner(c)) for c in host.rooms] if host else [],
            "problem": host.lan.problem if host else None}


@routes.get("/{channel}")
async def info(channel: str):
    if state.sharing:
        return dict(current().info(channel), **current().policy.owner(channel))
    if channel not in state.room_settings["channels"]:
        raise HTTPException(404, "Unknown channel")
    owner = state.room_settings.get("username") or "Host"
    return dict(channel=channel, shared=False, channel_id=None, owner=owner, shared_from=None,
                members=[dict(member_id="owner", name=owner, role="owner", agents=[])], allow_agents=False)


class Selection(Body):
    agent: str


class Decision(Body):
    id: str
    allow: StrictBool


class RemoveAccess(Body):
    member_id: str
    agent_id: str


def owner_window(request: Request):
    if not (gate.is_desktop(request.headers, state.desktop_key)
            or gate.has_cookie(request.cookies, state.desktop_key)):
        raise HTTPException(403, "Owner window required")


@routes.post("/identity/renew", dependencies=[Depends(owner_window)])
async def renew_identity():
    await current().lan.renew()
    return {"ok": True}


@routes.post("/{channel}/agents/{agent_id}/request", dependencies=[Depends(owner_window)])
async def request_member_agent(channel: str, agent_id: str):
    return current().relay.ask(channel,"owner",agent_id)


class MemberAgent(Body):
    member_id: str
    name: str


class Offered(Body):
    agent_id: str


@routes.post("/{channel}/member-agents/drop", dependencies=[Depends(owner_window)])
async def drop_member_agent(channel: str, data: Offered):
    return current().relay.bar(channel, data.agent_id)


@routes.post("/{channel}/member-agents/add", dependencies=[Depends(owner_window)])
async def add_member_agent(channel: str, data: MemberAgent):
    return current().relay.unbar(channel, data.member_id, data.name)


@routes.post("/{channel}/agents/add", dependencies=[Depends(owner_window)])
async def add_agent(channel: str, data: Selection):
    return current().selection.change(channel, data.agent, True)


@routes.post("/{channel}/agents/drop", dependencies=[Depends(owner_window)])
async def drop_agent(channel: str, data: Selection):
    from wingsdesk.server.mcp_bridge import mentions
    result = current().selection.change(channel, data.agent, False)
    mentions.read(data.agent, channel)
    return result


@routes.post("/{channel}/agents/decide", dependencies=[Depends(owner_window)])
async def decide(channel: str, data: Decision):
    return current().policy.decide(channel, data)


@routes.post("/{channel}/agents/remove", dependencies=[Depends(owner_window)])
async def remove_access(channel: str, data: RemoveAccess):
    return current().policy.decide(channel, data)


@routes.post("/{channel}/invites")
async def invite(channel: str, options: InviteOptions, request: Request):
    if options.agents:
        owner_window(request)
    if channel == "general":
        raise HTTPException(409, "Create another channel to share")
    if channel not in state.room_settings["channels"]:
        raise HTTPException(404, "Unknown channel")
    host = current(create=True)
    return await host.lan.invite(channel, options)


@routes.get("/{channel}/invites")
async def invites(channel: str, request: Request):
    result = current().invites(channel) if state.sharing else {"invites": []}
    if state.sharing and current().lan.route:
        try:
            owner_window(request)
        except HTTPException:
            return result
        from wingsdesk.sharing.network import subnet
        route = current().lan.route
        result.update(port=route.port, network=await asyncio.to_thread(subnet,route.ip))
    return result


@routes.delete("/{channel}/invites/{invite_id}")
async def cancel(channel: str, invite_id: str):
    return current().cancel(channel, invite_id)


@routes.post("/{channel}/revoke")
async def revoke(channel: str, data: Revoke):
    return current().revoke(channel, data.member_id, cancel_invites=True)


@routes.post("/{channel}/upload")
async def upload(channel: str, file: UploadFile, display_name: str | None = Form(None),
                 client_id: Annotated[str | None, Form(min_length=1, max_length=once.LONGEST)] = None):
    host = current()
    room = host.rooms.get(channel)

    def authorize():
        if host.rooms.get(channel) != room:
            raise HTTPException(409, "Channel changed")
    return await host.files.upload(room, "owner", file, display_name, authorize, channel, client_id)


@routes.get("/{channel}/files/{file_id}")
async def download(channel: str, file_id: str):
    host = current()
    return host.files.download(host.rooms.get(channel), file_id, "owner")


@routes.get("/{channel}/avatars/{member_id}")
async def avatar(channel: str, member_id: str):
    host = current()
    return host.avatar(host.rooms.get(channel), member_id)
