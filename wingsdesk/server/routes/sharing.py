"""Host controls are available only on the local desktop, never the guest listener."""
import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, UploadFile, Form, Depends, HTTPException, Request, Response
from wingsdesk.server import state
from wingsdesk.server.security import _overview_local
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
            if host.rooms:
                await host.start()
        except HTTPException:
            logging.getLogger(__name__).warning("Shared channels offline: listener unavailable")


async def shutdown():
    if state.sharing is not None:
        await state.sharing.close()
        state.sharing = None


def _running_agents():
    return sorted(i["label"] for i in state.registry.get_all().values() if i["state"] == "active")


def current(*, create=False):
    if state.sharing is None and not create:
        raise HTTPException(404, "Unknown shared channel")
    if state.sharing is None:
        directory = Path(state.config.get("server", {}).get("data_dir", "./data"))
        host = Host(directory, state.store, state.room_settings,
                    lambda: set(state.config.get("agents", {})) | set(state.registry.get_all_names()), state.config,
                    _running_agents)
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
        state.sharing = host
    return state.sharing


@routes.get("")
async def channels():
    host = state.sharing
    return {"channels": [host.info(c) for c in host.rooms] if host else []}


@routes.get("/{channel}")
async def info(channel: str):
    if state.sharing:
        return current().info(channel)
    if channel not in state.room_settings["channels"]:
        raise HTTPException(404, "Unknown channel")
    owner = state.room_settings.get("username") or "Host"
    return dict(channel=channel, shared=False, channel_id=None, owner=owner, shared_from=None,
                members=[dict(member_id="owner", name=owner, role="owner", agents=[])], allow_agents=False)


@routes.post("/{channel}/invites")
async def invite(channel: str, options: InviteOptions):
    if channel == "general":
        raise HTTPException(409, "Create another channel to share")
    if channel not in state.room_settings["channels"]:
        raise HTTPException(404, "Unknown channel")
    host = current(create=True)
    await host.start()
    return host.invite(channel, options)


@routes.get("/{channel}/invites")
async def invites(channel: str):
    return current().invites(channel) if state.sharing else {"invites": []}


@routes.delete("/{channel}/invites/{invite_id}")
async def cancel(channel: str, invite_id: str):
    return current().cancel(channel, invite_id)


@routes.post("/{channel}/revoke")
async def revoke(channel: str, data: Revoke):
    return current().revoke(channel, data.member_id)


@routes.post("/{channel}/upload")
async def upload(channel: str, file: UploadFile, display_name: str | None = Form(None)):
    host = current()
    room = host.rooms.get(channel)

    def authorize():
        if host.rooms.get(channel) != room:
            raise HTTPException(409, "Channel changed")
    return await host.files.upload(room, "owner", file, display_name, authorize, channel)


@routes.get("/{channel}/files/{file_id}")
async def download(channel: str, file_id: str):
    host = current()
    return host.files.download(host.rooms.get(channel), file_id, "owner")


@routes.get("/{channel}/avatars/{member_id}")
async def avatar(channel: str, member_id: str):
    host = current()
    return host.avatar(host.rooms.get(channel), member_id)
