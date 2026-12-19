"""Controllable fake WingsDesk server for desktop QA (no real agents).

Serves "/" with an injected __SESSION_TOKEN__ and /api/overview guarded by
X-Session-Token like app.py. Control knobs: restart() rotates the token,
delay (seconds) slows every response, states cycles agent states.
"""
from __future__ import annotations

import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeServer:
    def __init__(self, port: int | None = None):
        self.port = port or free_port()
        self.token = secrets.token_hex(32)
        self.delay = 0.0
        self.agents = [{"name": "claude", "label": "Claude", "state": "idle", "model": "opus",
                        "command": "SECRET-COMMAND --dangerously", "token": "SECRET-TOKEN"}]
        self.hits: list[str] = []
        self._httpd = None
        self._thread = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", ctype="text/html"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                fake.hits.append(self.path)
                if fake.delay:
                    time.sleep(fake.delay)
                if self.path == "/":
                    html = (f'<html><head><title>fake</title><script>window.__SESSION_TOKEN__="{fake.token}";'
                            f'</script><script src="/static/core.js"></script></head><body>fake wingsdesk</body></html>')
                    return self._send(200, html.encode())
                if self.path == "/api/overview":
                    if self.headers.get("X-Session-Token") != fake.token:
                        return self._send(403)
                    return self._send(200, json.dumps({"agents": fake.agents}).encode(), "application/json")
                return self._send(404)

        ThreadingHTTPServer.allow_reuse_address = True
        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def restart(self):
        self.stop()
        self.token = secrets.token_hex(32)
        self.start()

    def set_state(self, state: str):
        self.agents[0]["state"] = state


if __name__ == "__main__":
    s = FakeServer().start()
    print(s.url, flush=True)
    states = ["idle", "working", "approval"]
    i = 0
    while True:
        time.sleep(1)
        s.set_state(states[i % 3]); i += 1
