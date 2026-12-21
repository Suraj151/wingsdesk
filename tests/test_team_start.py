"""Start a team: the local service proves itself before it is sent the owner key."""
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import FastAPI
import httpx
from wingsdesk.team import bridge as team_bridge
from wingsdesk.team import host as team_host


class Saved:
    data = None
    def save(self, url, token): self.data = {"url": url, "token": token}
    def read(self): return self.data
    def clear(self): self.data = None


class Start(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as probe:
            self.port = probe.server_port
        self.root = self.home / "team"
        self.local = f"http://127.0.0.1:{self.port}"
        real = team_host.subprocess.Popen
        def spawn(args, **kw):
            return real(args + ["--port", str(self.port), "--data-dir", str(self.root)], **kw)
        stack.enter_context(patch.object(team_host, "DEFAULT_DIR", self.root))
        stack.enter_context(patch.object(team_host, "LOCAL", self.local))
        stack.enter_context(patch.object(team_bridge, "LOCAL", self.local))
        stack.enter_context(patch.object(team_host, "PORT", self.port))
        stack.enter_context(patch.object(team_host.subprocess, "Popen", side_effect=spawn))
        self.saved = Saved()

    def ask(self, method, route):
        async def go():
            app = FastAPI()
            team_bridge.install(app, lambda r: True, lambda: ({}, {}), lambda: self.home, credentials=self.saved)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(base_url="http://d/api/team/", timeout=40,
                                             transport=httpx.ASGITransport(app=app)) as c:
                    return await c.request(method, route, json={} if method == "POST" else None)
        return asyncio.run(go())

    def test_first_start_reopen_and_stop(self):
        first = self.ask("POST", "host")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(team_host._listening())
        again = self.ask("GET", "sync")
        self.assertEqual(again.json()["member_id"], first.json()["member_id"])
        self.assertFalse(team_host._listening())

    def test_missing_owner_key_stops_before_any_request(self):
        seen = self.other_program()
        self.saved.save(self.local, "a" * 64)
        self.assertEqual(self.ask("GET", "sync").status_code, 502)
        self.assertEqual(seen, [])

    def test_proof_redirect_is_not_followed(self):
        seen = self.other_program(redirect=True)
        self.assertEqual(self.ask("POST", "host").status_code, 409)
        self.assertEqual(len(seen), 1)

    def other_program(self, redirect=False):
        seen = []
        class Other(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, dict(self.headers)))
                if redirect:
                    self.send_response(302)
                    self.send_header("Location", "/elsewhere")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = b'{"proof": "' + b"0" * 64 + b'", "room": "Team"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_PUT = do_POST = do_GET
            def log_message(self, *args): pass
        server = HTTPServer(("127.0.0.1", self.port), Other)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return seen

    def test_other_program_on_the_port_never_gets_the_key(self):
        seen = self.other_program()
        self.assertEqual(self.ask("POST", "host").status_code, 409)
        (self.root / "endpoint").write_text(self.local)
        (self.root / "endpoint").chmod(0o600)
        token = team_host.owner_token(self.root)
        self.saved.save(self.local, token)
        self.assertEqual(self.ask("GET", "sync").status_code, 502)
        self.assertTrue(seen)
        for path, headers in seen:
            self.assertTrue(path.startswith("/proof?"), path)
            self.assertNotIn("Authorization", headers)
            self.assertNotIn(token, path + repr(headers))


if __name__ == "__main__":
    unittest.main()
