"""Adds an agent to a private channel or takes it out. Only the owner's window can."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import StrictBool

from wingsdesk.server import channel_agents, channels, settings, state
from wingsdesk.server.broadcast import broadcast_settings, broadcast_status
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.team.service import Body

routes = APIRouter(dependencies=[Depends(guard), Depends(owner_window)])


class Change(Body):
    channel: str
    agent: str
    added: StrictBool


@routes.post("/api/channel-agents")
async def change(data: Change):
    from wingsdesk.server.mcp_bridge import mentions
    channel = channels.current(data.channel)
    if channel not in state.room_settings["channels"]:
        return JSONResponse({"error": "This channel was deleted."}, 404)
    if state.sharing and channel in state.sharing.rooms:
        return JSONResponse({"error": "This is a team channel now. Open Members again."}, 409)
    if channels.team_off(channel):  # the list here is only a copy: the change would be undone
        return JSONResponse({"error": "Team channels are off now, so their agents can't be changed. Restart WingsDesk, then try again."}, 409)
    if channel_agents.room(channel):  # its room has the old name still
        return JSONResponse({"error": "The rename of this team channel is not finished. Check the free disk space, then restart WingsDesk to finish it."}, 409)
    if data.agent not in channel_agents.members(channel) and not state.registry.is_registered(data.agent):
        return JSONResponse({"error": "That agent is not running. Start it, then try again."}, 409)
    if channel_agents.allowed(channel, data.agent) != data.added:
        before = state.room_settings.get(channel_agents.KEY)
        state.room_settings[channel_agents.KEY] = channel_agents.change(channel, data.agent, data.added)
        try:
            settings._save_settings()
        except OSError:
            state.room_settings[channel_agents.KEY] = before or {}
            return JSONResponse({"error": "This could not be saved. Check the free disk space."}, 507)
        if not data.added:
            mentions.read(data.agent, channel)  # nobody waits for its answer there any more
            await broadcast_status()
        await broadcast_settings()
    return {channel_agents.KEY: channel_agents.lists()}
