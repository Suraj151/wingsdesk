"""Exercise desktop chat via loopback using a blank server and two synthetic agents."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

from wingsdesk.desktop import main as desktop


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_LOCAL_SERVER") == "1", "local server smoke opt-in")
class ChatFlows(unittest.TestCase):
    def test_two_agents_in_separate_channels(self):
        import httpx
        from websockets.sync.client import connect

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for module in desktop.ROOT.glob("*.py"):
            shutil.copyfile(module, root / module.name)
        (root / "static").mkdir()
        shutil.copyfile(desktop.ROOT / "static/index.html", root / "static/index.html")
        (root / "session_templates").mkdir()
        (root / "config.toml").write_text(
            '[server]\nhost="127.0.0.1"\n[agents.alpha]\ncommand="dummy-alpha"\n'
            '[agents.beta]\ncommand="dummy-beta"\n', encoding="utf-8")
        sockets = [socket.socket() for _ in range(3)]
        try:
            for sock in sockets:
                sock.bind(("127.0.0.1", 0))
            port, http, sse = [str(sock.getsockname()[1]) for sock in sockets]
        finally:
            for sock in sockets:
                sock.close()
        self.enterContext(patch.object(desktop, "ROOT", root))
        home = root / "home"  # never touch the real ~/.local/state desktop keys
        home.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), WINGSDESK_DATA_DIR=str(root / "data"),
                                     WINGSDESK_UPLOAD_DIR=str(root / "uploads"),
                                     WINGSDESK_PORT=port, WINGSDESK_MCP_HTTP_PORT=http,
                                     WINGSDESK_MCP_SSE_PORT=sse))
        server = desktop.Server(desktop.load_config(root))
        self.addCleanup(server.close)
        server.start()
        self.assertIsNotNone(server.child)
        api = self.enterContext(httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False))
        # Desktop-only UI: a browser tab gets a notice and no token; the desktop key unlocks the app.
        plain = api.get("/", headers={"Sec-Fetch-Mode": "navigate"})
        self.assertEqual(plain.status_code, 403)
        self.assertNotIn("__SESSION_TOKEN__", plain.text)
        self.assertIn("desktop app", plain.text)
        self.assertEqual(api.post("/api/register", json={"base": "alpha"},
                                  headers={"Origin": f"http://127.0.0.1:{port}"}).status_code, 403)
        key = (home / ".local/state/wingsdesk" / f"desktop-{port}.key").read_text()
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        self.assertEqual(oct((home / ".local/state/wingsdesk" / f"desktop-{port}.key").stat().st_mode & 0o777), "0o600")
        page = api.get("/", headers={"X-WingsDesk-Desktop": key}).raise_for_status()
        html = page.text
        self.assertIn("wingsdesk_desktop", page.headers.get("set-cookie", ""))
        token = re.search(r'window\.__SESSION_TOKEN__="([a-f0-9]{64})"', html)[1]
        api.cookies.clear()
        url = f"ws://127.0.0.1:{port}/ws"

        def until(ws, kind):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                event = json.loads(ws.recv(timeout=5))
                if event["type"] == kind:
                    return event
            self.fail(f"Missing {kind} event")

        expected = {}
        with connect(url, subprotocols=["wingsdesk", "session." + token], open_timeout=5) as ws:
            until(ws, "history_complete")
            ws.send(json.dumps({"type": "channel_create", "name": "review"}))
            self.assertIn("review", until(ws, "settings")["data"]["channels"])
            agents = {}
            for name in ("alpha", "beta"):
                self.assertEqual(api.post("/api/register", json={"base": name}).status_code, 403)
                from wingsdesk.server.gate import registration_proof
                body = json.dumps({"base": name}).encode()
                headers = {"X-WingsDesk-Registration": registration_proof(key, body), "Content-Type": "application/json"}
                self.assertEqual(api.post("/api/register", content=body+b" ", headers=headers).status_code, 403)
                result = api.post("/api/register", content=body, headers=headers).raise_for_status().json()
                self.assertEqual(api.post("/api/register", content=body, headers=headers).status_code, 403)
                agents[name] = {"Authorization": "Bearer " + result["token"]}
            for name, channel in (("alpha", "general"), ("beta", "review")):
                text = f"@{name} check {channel}"
                ws.send(json.dumps({"type": "message", "channel": channel, "text": text}))
                message = until(ws, "message")["data"]
                self.assertEqual((message["text"], message["channel"]), (text, channel))
                reply = f"{channel} checked"
                sent = api.post("/api/send", headers=agents[name],
                                json={"channel": channel, "text": reply}).raise_for_status().json()
                broadcast = until(ws, "message")["data"]
                self.assertEqual((broadcast["id"], broadcast["sender"], broadcast["channel"]),
                                 (sent["id"], name, channel))
                expected[channel] = [text, reply]
            for name, channel in (("alpha", "general"), ("beta", "review")):
                queued = (root / "data" / f"{name}_queue.jsonl").read_text().splitlines()
                self.assertEqual([json.loads(row)["channel"] for row in queued], [channel])
                history = api.get("/api/messages", params={"channel": channel},
                                  headers=agents[name]).raise_for_status().json()
                self.assertEqual([r["text"] for r in history], expected[channel])
        with connect(url, subprotocols=["wingsdesk", "session." + token], open_timeout=5) as ws:
            history = until(ws, "history")["messages"]
            until(ws, "history_complete")
            for channel, texts in expected.items():
                self.assertEqual([r["text"] for r in history if r["channel"] == channel], texts)
