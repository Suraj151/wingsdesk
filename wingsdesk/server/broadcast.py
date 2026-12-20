"""Everything the server sends to all open pages."""

import asyncio
import json

from wingsdesk.server import state
from wingsdesk.server.channel_activity import Activity
from wingsdesk.server.session_store import RUNNING
from wingsdesk.server.settings import _page_settings


# --- broadcasting ---

async def _broadcast(raw_json: str):
    """Send a pre-serialized JSON string to all WebSocket clients."""
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(raw_json)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


_progress = Activity(_broadcast)


async def broadcast(msg: dict):
    data = json.dumps({"type": "message", "data": msg})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


def _schedule_status():
    if state._event_loop and not state._event_loop.is_closed():
        asyncio.run_coroutine_threadsafe(broadcast_status(), state._event_loop)


async def broadcast_status():
    status = state.agents.get_status()
    status["paused"] = any(state.router.is_paused(ch) for ch in state.room_settings.get("channels", ["general"]))
    data = json.dumps({"type": "status", "data": status})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_typing(agent_name: str, is_typing: bool):
    data = json.dumps({"type": "typing", "agent": agent_name, "active": is_typing})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_clear(channel: str | None = None):
    payload = {"type": "clear"}
    if channel:
        payload["channel"] = channel
    data = json.dumps(payload)
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_todo_update(msg_id: int, status: str | None):
    data = json.dumps({"type": "todo_update", "data": {"id": msg_id, "status": status}})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_settings():
    data = json.dumps({"type": "settings", "data": _page_settings()})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


def _newest(store, action, item):
    """The saved state at the moment of sending. Two threads can announce their changes in the wrong order, and the
    page would keep the older one. None: it was deleted meanwhile, which its own news says."""
    if store is None or action in ("delete", "message", "message_delete") or not isinstance(item, dict) or "id" not in item:
        return item
    return store.get(item["id"])


async def broadcast_rule(action: str, rule: dict):
    rule = _newest(state.rules, action, rule)
    if rule is None:
        return
    data = json.dumps({"type": "rule", "action": action, "data": rule})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_job(action: str, data: dict):
    data = _newest(state.jobs, action, data)
    if data is None:
        return
    payload = json.dumps({"type": "job", "action": action, "data": data})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_schedule(action: str, schedule: dict):
    schedule = _newest(state.schedules, action, schedule)
    if schedule is None:
        return
    payload = json.dumps({"type": "schedule", "action": action, "data": schedule})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_session(action: str, session: dict):
    if action in ("create", "update") and state.session_store:
        session = _newest(state.session_store, action, session)
        if session is None or session["state"] not in RUNNING:
            return  # it ended meanwhile, which its own news says
        if state.session_engine:
            session = state.session_engine._enrich(session)
    payload = json.dumps({"type": "session", "action": action, "data": session})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_hats():
    data = json.dumps({"type": "hats", "data": state.agent_hats})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)


async def broadcast_agents():
    """Send updated agent config (from registry) to all WebSocket clients."""
    agent_cfg = state.registry.get_agent_config() if state.registry else {}
    data = json.dumps({"type": "agents", "data": agent_cfg})
    dead = set()
    for client in list(state.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    state.ws_clients.difference_update(dead)
