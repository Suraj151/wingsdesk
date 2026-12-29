"""One check for everything the page and the agents' programs send: request bodies and page events.

The same field has the same kind of value everywhere, so its kind is written down once, here. A wrong one is answered in
words. Before, each route met it somewhere in its work: a bare server error, or the page lost its connection.
"""
import json

from fastapi.responses import JSONResponse

from wingsdesk.whole_text import loads, whole

TEXT = ("text", "title", "body", "name", "reason", "channel", "label", "sender", "created_by", "assignee", "status", "type", "agent", "message", "prompt",
        "spec", "send_at_date", "resolution", "goal", "template_id", "started_by", "description", "author", "decision",
        "old_name", "new_name", "folder")
NUMBER = ("anchor_msg_id", "source_msg_id", "draft_message_id", "message_id")
EVENT_NUMBER = ("id", "job_id", "reply_to")  # in page events. In requests an "id" can also be a word
NUMBERS = ("ids", "ordered_ids")
OBJECTS = ("attachments", "refs")
WORDS = ("targets",)
OBJECT = ("cast", "setup", "data")
MOST = 2 ** 53  # the page's own numbers end here
# These routes check every field themselves: file texts and folder names must stay exactly as they are (workspace_use.named), and
# the form of a local model marks the wrong field.
OWN = ("/api/workspace-use/", "/api/local-models")


def number(value):
    """A number as the page or an agent may write it (7 or "7"), else None."""
    if type(value) is str and value.isascii() and value.isdigit() and len(value) < 17:
        value = int(value)
    return value if type(value) is int and -MOST < value < MOST else None


def wrong(data, event=False):
    """Why this request or page event can't be used, in words, or ""."""
    if not isinstance(data, dict):
        return "Send one JSON object."
    for name in TEXT:
        if data.get(name) is not None and not isinstance(data[name], str):
            return f"“{name}” must be text."
    for name in NUMBER + (EVENT_NUMBER if event else ()):
        if data.get(name) is not None and number(data[name]) is None:
            return f"“{name}” must be a number."
    for names, good, kind in ((NUMBERS, lambda v: number(v) is not None, "numbers"), (WORDS, lambda v: isinstance(v, str), "texts"),
                              (OBJECTS, lambda v: isinstance(v, dict), "objects")):
        for name in names:
            if data.get(name) is not None and not (isinstance(data[name], list) and all(map(good, data[name]))):
                return f"“{name}” must be a list of {kind}."
    for name in OBJECT:
        if data.get(name) is not None and not isinstance(data[name], dict):
            return f"“{name}” must be an object."
    return ""


async def refused(request, error):
    """The answer to a wrong field of a described body: where and why. Not what was sent: that may be what can't be sent back."""
    return JSONResponse({"detail": [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in whole(error.errors())]}, status_code=422)


class CheckedInput:
    """ASGI middleware for JSON bodies. Innermost: whoever may not ask is refused before the body is read."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope["method"] in ("GET", "HEAD") or not scope["path"].startswith("/api/")
                or scope["path"].startswith(OWN)):
            return await self.app(scope, receive, send)
        message = await receive()
        parts, more = [message.get("body", b"")], message.get("more_body", False)
        registration = scope["path"].rstrip("/") == "/api/register"
        size = len(parts[0])
        if registration and size > 65536:
            return await JSONResponse({"error": "registration too large"}, status_code=413)(scope, receive, send)
        if not registration and not self._json(scope) and (parts[0] or more or message["type"] != "http.request"):  # a file: passed on as it comes
            ready = [message]
            return await self.app(scope, lambda: self._next(ready, receive), send)
        while more:
            message = await receive()
            parts.append(message.get("body", b""))
            size += len(parts[-1])
            if registration and size > 65536:
                return await JSONResponse({"error": "registration too large"}, status_code=413)(scope, receive, send)
            more = message.get("more_body", False)
        if message["type"] == "http.disconnect":
            return
        body = b"".join(parts)
        if not body.strip():
            body = b"{}"  # nothing was sent: the route says what it needs
        else:
            try:
                data = loads(body)
                why = wrong(data)
            except ValueError:
                why = "This request is not valid JSON."
            if why:
                return await self._answer(send, why)
            data = {k: v for k, v in data.items() if v is not None or k not in TEXT}  # null is the same as missing
            body = json.dumps(data, ensure_ascii=False).encode()
        ready = [{"type": "http.request", "body": body, "more_body": False}]
        await self.app(scope, lambda: self._next(ready, receive), send)

    @staticmethod
    async def _next(ready, receive):
        return ready.pop() if ready else await receive()

    @staticmethod
    def _json(scope):
        kind = next((v for k, v in scope["headers"] if k == b"content-type"), b"").split(b";")[0].strip().lower()
        return kind.endswith(b"json") or kind == b"application/x-www-form-urlencoded"  # curl says so when it is told nothing

    @staticmethod
    async def _answer(send, why):
        body = json.dumps({"error": why}, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 400, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
