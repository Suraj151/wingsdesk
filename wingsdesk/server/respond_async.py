"""A slow answer does not keep a connection of the page open (RFC 7240 "Prefer: respond-async").

A browser opens at most 6 connections to one server. A page that waits on 6 slow answers (another member's app,
a version check, a decision) holds them all, and the next request, a search for example, waits unsent in the browser.
Every request may therefore ask "Prefer: respond-async, wait=N": when the answer is not ready after N seconds
(at most 1), the server answers 202 with "Location: /api/held/<id>" and keeps working; the page asks that address
again until it gets the real answer, exactly as it would have come. static/held.js does this. The page that asked
(header "X-Held-Page") is told on its own websocket when the answer is there ({"type": "held_ready", "id": ...}), so it
asks at once; its timed asks stay as the fallback.
Requests without the header are served as before.
"""
import asyncio
import json
import logging
import re
import secrets
import time

PREFIX = "/api/held/"
MOST = 1.0         # seconds a request may be held at most, whatever it asks
KEEP = 120         # seconds a finished answer waits to be fetched
LIMIT = 512        # answers kept at once; beyond that a request is served on its connection as before
_WAIT = re.compile(r"(?:^|[\s,;])wait\s*=\s*([0-9]+(?:\.[0-9]+)?)")
_held = {}         # id -> _Answer
_pages = {}        # page id -> that page's websocket (routes/ws.py)
_PAGE = re.compile(r"[0-9a-f]{32}")
_tasks = set()
log = logging.getLogger(__name__)


def attach(page, websocket):
    """A page's websocket, to tell that page alone when its answers are ready. Other ids are ignored."""
    if isinstance(page, str) and _PAGE.fullmatch(page):
        _pages[page] = websocket
        return page
    return None


def detach(page, websocket):
    if page and _pages.get(page) is websocket:
        del _pages[page]


def _tell(page, key):
    websocket = _pages.get(page)
    if websocket is None:
        return  # no websocket: the page's timed asks find the answer

    async def send():
        try:
            await websocket.send_text(json.dumps({"type": "held_ready", "id": key}))
        except Exception as error:
            log.debug("A page was not told that its answer is ready: %s", type(error).__name__)
    task = asyncio.get_running_loop().create_task(send())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


class _Answer:
    __slots__ = ("messages", "task", "finished", "key", "page")

    def __init__(self):
        self.messages, self.task, self.finished, self.key, self.page = [], None, None, None, None


def _header(scope, name):
    for key, value in scope.get("headers") or ():
        if key == name:
            return value.decode("latin-1")
    return ""


def _wanted(scope):
    """Seconds the request may be held, or None when it did not ask for an answer later."""
    prefer = _header(scope, b"prefer").lower()
    if "respond-async" not in prefer:
        return None
    found = _WAIT.search(prefer)
    return min(MOST, float(found.group(1))) if found else MOST


def _forget_old(now):
    for key in [k for k, a in _held.items() if a.finished is not None and now - a.finished > KEEP]:
        del _held[key]


async def _plain(send, status, body, headers=()):
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store"), *headers]})
    await send({"type": "http.response.body", "body": body})


async def _replay(answer, send):
    for message in answer.messages:
        await send(message)


async def _later(send, key):
    await _plain(send, 202, b'{"pending":true}', [(b"location", (PREFIX + key).encode()),
                                                  (b"preference-applied", b"respond-async"), (b"retry-after", b"1")])


class RespondAsync:
    """ASGI middleware. Inside the security middleware, so both the request and every ask for its answer carry the token."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path.startswith(PREFIX) and scope.get("method") == "GET":
            return await self.fetch(path[len(PREFIX):], send)
        wait = _wanted(scope) if path.startswith("/api/") else None
        if wait is None or len(_held) >= LIMIT:
            return await self.app(scope, receive, send)
        body, more = [], True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.append(message.get("body", b""))
            more = message.get("more_body", False)
        answer, whole = _Answer(), [b"".join(body)]
        gone = asyncio.Event()  # never set: the page's connection is not this request's any more

        async def inner_receive():
            if whole:
                return {"type": "http.request", "body": whole.pop(), "more_body": False}
            await gone.wait()

        async def inner_send(message):
            answer.messages.append(message)

        async def serve():
            try:
                await self.app(scope, inner_receive, inner_send)
            except Exception:
                if not answer.messages:
                    answer.messages[:] = [
                        {"type": "http.response.start", "status": 500,
                         "headers": [(b"content-type", b"application/json")]},
                        {"type": "http.response.body", "body": b'{"detail":"Internal Server Error"}'}]
                else:
                    raise
            finally:
                answer.finished = time.monotonic()
                if answer.key and answer.page:
                    _tell(answer.page, answer.key)

        answer.task = asyncio.create_task(serve())
        done, _ = await asyncio.wait([answer.task], timeout=wait)
        if done:
            return await _replay(answer, send)
        _forget_old(time.monotonic())
        key = secrets.token_urlsafe(18)
        _held[key] = answer
        answer.key, answer.page = key, _header(scope, b"x-held-page") or None
        await _later(send, key)

    async def fetch(self, key, send):
        answer = _held.get(key)
        if answer is None:
            return await _plain(send, 404, b'{"detail":"This answer is no longer there. Try again."}')
        if answer.finished is None:
            return await _later(send, key)
        del _held[key]
        await _replay(answer, send)
