"""Everything the server sends to all open pages."""

import asyncio
import json
import logging

from wingsdesk.server import state
from wingsdesk.server.channel_activity import Activity
from wingsdesk.server.session_store import RUNNING
from wingsdesk.server.settings import _page_settings


log = logging.getLogger(__name__)

# --- broadcasting ---

SLOW = 10  # seconds a page may take to take one message; then it counts as gone (it connects again and reloads)


async def _broadcast(raw_json: str):
    """Send a pre-serialized JSON string to all WebSocket clients, to all of them at once: one by one, a page that hung
    (a frozen window, a full socket) held up every other page and the request that made the change."""
    clients = list(state.ws_clients)
    if not clients:
        return

    async def one(client):
        try:
            await asyncio.wait_for(client.send_text(raw_json), SLOW)
            return None
        except Exception:
            return client
    if len(clients) == 1:  # the usual case: no tasks
        dead = {await one(clients[0])}
    else:
        dead = set(await asyncio.gather(*(one(c) for c in clients)))
    dead.discard(None)
    state.ws_clients.difference_update(dead)
    for client in dead:
        try:
            await asyncio.wait_for(client.close(code=1011), 1)
        except Exception:
            pass


_progress = Activity(_broadcast)


URGENT = ("removed", "rights")  # a permission ended or changed: never held back, never merged


class Coalesce:
    """News about many channels, sent as few events: {"type", "channel", "channels"}. The first event after a quiet
    `window` goes out at once; what follows within the window goes out as ONE event at its end, every channel once.
    An event with removed or rights set goes out at once and alone, and its channel leaves the waiting batch.
    With 100+ channels a burst of changes is then two events instead of one per change and channel."""

    def __init__(self, send, window=0.25):
        self.send, self.window = send, window
        self.waiting = {}  # type -> {channel: None}, in the order they came
        self.timer, self.until, self.tasks, self.loop = None, 0.0, set(), None

    async def __call__(self, event):
        kind, channel = event.get("type"), event.get("channel")
        if not isinstance(channel, str):
            return await self.send(event)
        if any(event.get(k) for k in URGENT):
            self.waiting.get(kind, {}).pop(channel, None)
            return await self.send(dict(event, channels=[channel]))
        loop = asyncio.get_running_loop()
        if self.timer is not None and self.loop is not loop:  # a timer of a loop that has ended never fires
            self.timer, self.waiting, self.until = None, {}, 0.0
        self.loop = loop
        now = loop.time()
        if self.timer is None and now >= self.until:  # quiet before: at once
            self.until = now + self.window
            return await self.send(dict(event, channels=[channel]))
        self.waiting.setdefault(kind, {})[channel] = None
        if self.timer is None:
            self.timer = loop.call_later(max(0.0, self.until - now), self._flush)

    def _flush(self):
        self.timer = None
        batches, self.waiting = {k: list(v) for k, v in self.waiting.items() if v}, {}
        if not batches:
            return
        self.until = asyncio.get_running_loop().time() + self.window  # a steady stream stays one event per window
        for kind, channels in batches.items():
            task = asyncio.ensure_future(self.send({"type": kind, "channel": channels[0], "channels": channels}))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def drain(self):
        """Sends what waits now (tests, shutdown)."""
        if self.timer:
            self.timer.cancel()
            self._flush()
        if self.tasks:
            await asyncio.gather(*list(self.tasks))


async def broadcast(msg: dict):
    data = json.dumps({"type": "message", "data": msg})
    await _broadcast(data)


_running = set()  # the event loop itself keeps only a weak hold on a task


def run(work, failed=None):
    """Starts `work` on the server's event loop, from any thread. Nobody waits for it, so an error is written down here,
    and `failed` can tell a person about it."""
    loop = state._event_loop
    if loop is None or loop.is_closed():
        work.close()
        return

    def ended(task):
        _running.discard(task)
        if task.cancelled() or not (error := task.exception()):
            return
        log.error("Something started in the background failed", exc_info=error)
        if failed:
            failed(error)
    try:
        here = asyncio.get_running_loop() is loop
    except RuntimeError:
        here = False  # the thread of an agent's tool
    task = loop.create_task(work) if here else asyncio.run_coroutine_threadsafe(work, loop)
    _running.add(task)
    task.add_done_callback(ended)


def _schedule_status():
    run(broadcast_status())


async def broadcast_status():
    status = state.agents.get_status()
    status["paused"] = any(state.router.is_paused(ch) for ch in state.room_settings.get("channels", ["general"]))
    data = json.dumps({"type": "status", "data": status})
    await _broadcast(data)


async def broadcast_clear(channel: str | None = None):
    payload = {"type": "clear"}
    if channel:
        payload["channel"] = channel
    data = json.dumps(payload)
    await _broadcast(data)


async def broadcast_todo_update(msg_id: int, status: str | None):
    data = json.dumps({"type": "todo_update", "data": {"id": msg_id, "status": status}})
    await _broadcast(data)


async def broadcast_settings():
    data = json.dumps({"type": "settings", "data": _page_settings()})
    await _broadcast(data)


def _newest(store, action, item):
    """The saved state at the moment of sending. Two threads can announce their changes in the wrong order, and the
    page would keep the older one. None: it was deleted meanwhile, which its own news says."""
    if store is None or action in ("delete", "moved", "message", "message_delete") or not isinstance(item, dict) or "id" not in item:
        return item
    return store.get(item["id"])


async def broadcast_rule(action: str, rule: dict):
    rule = _newest(state.rules, action, rule)
    if rule is None:
        return
    data = json.dumps({"type": "rule", "action": action, "data": rule})
    await _broadcast(data)


async def broadcast_job(action: str, data: dict):
    data = _newest(state.jobs, action, data)
    if data is None:
        return
    payload = json.dumps({"type": "job", "action": action, "data": data})
    await _broadcast(payload)


async def broadcast_schedule(action: str, schedule: dict):
    schedule = _newest(state.schedules, action, schedule)
    if schedule is None:
        return
    _co_owners(schedule)
    payload = json.dumps({"type": "schedule", "action": action, "data": schedule})
    await _broadcast(payload)


def _co_owners(thing):
    """Their pages look at it again, see server/co_owner.py."""
    room = state.sharing.rooms.get(thing.get("channel")) if state.sharing else None
    if room:
        state.sharing.notify(room)


async def broadcast_session(action: str, session: dict):
    _co_owners(session)
    if action in ("create", "update") and state.session_store:
        session = _newest(state.session_store, action, session)
        if session is None or session["state"] not in RUNNING:
            return  # it ended meanwhile, which its own news says
        if state.session_engine:
            session = state.session_engine._enrich(session)
    payload = json.dumps({"type": "session", "action": action, "data": session})
    await _broadcast(payload)


async def broadcast_hats():
    data = json.dumps({"type": "hats", "data": state.agent_hats})
    await _broadcast(data)


async def broadcast_agents():
    """Send updated agent config (from registry) to all WebSocket clients."""
    agent_cfg = state.registry.get_agent_config() if state.registry else {}
    data = json.dumps({"type": "agents", "data": agent_cfg})
    await _broadcast(data)
