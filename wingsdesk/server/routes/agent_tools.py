"""Desktop-only management. Never pass room credentials to another MCP server."""
import asyncio
import httpx
from fastapi import APIRouter, Depends, HTTPException

from wingsdesk.agents import tool_servers
from wingsdesk.server import state
from wingsdesk.server.routes.sharing import guard, owner_window

routes = APIRouter(prefix="/api/agent-tools", dependencies=[Depends(guard), Depends(owner_window)])


async def settings(action, *args):
    try:
        return await asyncio.to_thread(action, state.config["server"]["data_dir"], *args)
    except tool_servers.Conflict as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except tool_servers.Damaged as error:
        raise HTTPException(503, {"damaged": error.revision}) from error
    except OSError as error:
        raise HTTPException(503, "Cannot use agent-tools.json. Check disk space, file permissions and that the file is not a link.") from error


@routes.get("")
async def list_servers():
    return await settings(tool_servers.read)


@routes.post("")
async def save(body: dict):
    return await settings(tool_servers.update, body)


@routes.post("/recover")
async def recover(body: dict):
    return await settings(tool_servers.recover, body)


async def probe(url):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=6) as client:
        async with streamable_http_client(url, http_client=client) as (rx, tx, _):
            async with ClientSession(rx, tx) as session:
                await session.initialize()
                tools = await session.list_tools()
                return {"count": len(tools.tools), "more": bool(tools.nextCursor)}


@routes.post("/test")
async def test_server(body: dict):
    try:
        url = tool_servers.address(body.get("url"))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    try:
        return await asyncio.wait_for(probe(url), 10)
    except Exception as error:
        raise HTTPException(502, "Could not list tools. Check the server, URL and whether sign-in is required.") from error
