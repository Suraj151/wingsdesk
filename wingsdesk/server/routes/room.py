"""Room status, settings and hats."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from wingsdesk.server import state
from wingsdesk.server.hats import clear_agent_hat

routes = APIRouter()


@routes.get("/api/status")
async def get_status():
    status = state.agents.get_status()
    status["paused"] = any(state.router.is_paused(ch) for ch in state.room_settings.get("channels", ["general"]))
    return status


@routes.get("/api/settings")
async def get_settings():
    return state.room_settings


@routes.delete("/api/hat/{agent_name}")
async def delete_hat(agent_name: str):
    """Remove an agent's hat (called by the trash-can UI)."""
    clear_agent_hat(agent_name)
    return JSONResponse({"ok": True})
