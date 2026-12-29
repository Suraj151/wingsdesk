"""The page and an agent as the running server sees them: the page's WebSocket, and an agent's real tool calls."""
import json
import time
from urllib.request import Request, urlopen

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect


class Page:
    """One open window. `send` gives what came back, up to the answer to a last question that the server always answers."""

    def __init__(self, app):
        self.ws = connect(f"ws://127.0.0.1:{app.port}/ws", subprotocols=["wingsdesk", "session." + app.desktop['x-session-token']], open_timeout=10, max_size=None)
        self.first = self._until("history_complete")

    def _until(self, kind, seconds=15):
        out, end = [], time.monotonic() + seconds
        while time.monotonic() < end:
            out.append(json.loads(self.ws.recv(timeout=max(.05, end - time.monotonic()))))
            if out[-1].get("type") == kind:
                return out
        raise AssertionError(f"no {kind}")

    def send(self, *events):
        """Raises ConnectionClosed when one of the events costs the page its connection."""
        for event in events:
            self.ws.send(event if isinstance(event, str) else json.dumps(event))
        self.ws.send(json.dumps(dict(type="older_history", channel="general", cursor=[0, None])))
        return self._until("older_history")[:-1]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.ws.close()


class Agent:
    """A registered agent that calls the real tools over HTTP."""

    def __init__(self, app, base="claude"):
        self.app = app
        got = app.ok("POST", "/api/register", {"base": base})
        self.name, self.token = got["name"], got["token"]

    def call(self, tool, **arguments):
        body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=tool, arguments=dict(sender=self.name, **arguments)))
        request = Request(f"http://127.0.0.1:{self.app.mcp}/mcp", json.dumps(body).encode(), {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": f"Bearer {self.token}"})
        with urlopen(request, timeout=20) as answer:
            result = json.load(answer)["result"]
        return "\n".join(c.get("text", "") for c in result["content"])


__all__ = ["Agent", "ConnectionClosed", "Page"]
