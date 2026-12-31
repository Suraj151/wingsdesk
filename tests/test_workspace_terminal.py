"""Exercise the desktop WebSocket and a real PTY with disposable local workspaces."""
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from wingsdesk.server import gate, state, workspaces
from wingsdesk.server.routes import workspace_terminal as terminal, workspace_use


@unittest.skipUnless(os.name == "posix", "POSIX pseudo-terminal")
class WorkspaceTerminal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.folder = base / "a folder Ω; echo unexpected"
        self.folder.mkdir()
        self.data = base / "data"
        config = {"server": {"data_dir": str(self.data), "port": 8300}}
        self.enterContext(patch.multiple(state, config=config, session_token="test-token", desktop_key="test-key",
                                         room_settings={"channels": ["general", "other"]}, sharing=None))
        self.enterContext(patch.object(workspace_use, "_access", None))
        self.enterContext(patch("pwd.getpwuid", return_value=SimpleNamespace(pw_shell="/bin/sh")))
        self.enterContext(patch.dict(os.environ, {"HOME": str(base), "ENV": "", "HISTFILE": "/dev/null"}))
        self.row = workspaces.local(config, "general", "Project")[0]
        workspaces.link(self.data, self.row["link_id"], self.folder)
        self.url = "http://127.0.0.1:8300"
        self.headers = {"origin": self.url, "cookie": gate.COOKIE + "=" + gate.cookie_value("test-key")}
        self.query = dict(channel="general", workspace=self.row["id"], owner="me")
        app = FastAPI()
        app.include_router(terminal.routes)
        self.client = self.enterContext(TestClient(app, base_url=self.url, client=("127.0.0.1", 1234)))

    def connect(self, **changes):
        token = changes.pop("token", "test-token")
        return self.client.websocket_connect(self.url.replace("http:", "ws:") + "/api/terminal?" +
                                             urlencode({**self.query, **changes}), headers=self.headers,
                                             subprotocols=["wingsdesk", "session." + token])

    def test_query_token_alone_cannot_launch_a_terminal(self):
        address = self.url.replace("http:", "ws:") + "/api/terminal?" + urlencode(dict(self.query, token="test-token"))
        with patch.object(terminal, "spawn") as spawn:
            with self.assertRaises(WebSocketDisconnect) as refused:
                with self.client.websocket_connect(address, headers=self.headers):
                    self.fail("accepted query credentials")
            self.assertEqual(refused.exception.code, 1008)
            spawn.assert_not_called()

    def test_requires_desktop_cookie_token_matching_origin_and_local_peer(self):
        with patch.object(terminal, "spawn") as spawn:
            for headers, token in [({}, "other"), ({"cookie": ""}, "test-token"),
                                   ({"origin": "http://localhost:8300"}, "test-token"),
                                   ({"host": "other:8300", "origin": "http://other:8300"}, "test-token")]:
                with patch.dict(self.headers, headers), self.assertRaises(WebSocketDisconnect):
                    with self.connect(token=token):
                        self.fail("accepted invalid connection")
            fake = SimpleNamespace(client=SimpleNamespace(host="10.1.2.3"), headers={"host": "127.0.0.1:8300",
                                   "origin": self.url, "sec-websocket-protocol": "wingsdesk, session.test-token"}, query_params=self.query,
                                   cookies={gate.COOKIE: gate.cookie_value("test-key")})
            self.assertFalse(terminal.authorized(fake))
            spawn.assert_not_called()

    def test_no_remote_copy_wrong_channel_missing_or_replaced_folder(self):
        with patch.object(terminal, "spawn") as spawn:
            for query in (dict(owner="someone"), dict(channel="other"), dict(workspace="/tmp"), dict(owner="")):
                with self.connect(**query) as ws:
                    self.assertEqual(ws.receive_json()["type"], "error")
            self.folder.rename(self.folder.parent / "moved")
            self.folder.symlink_to(self.data)
            with self.connect() as ws:
                self.assertEqual(ws.receive_json()["type"], "error")
            workspaces.link(self.data, self.row["link_id"], None)
            with self.connect() as ws:
                self.assertEqual(ws.receive_json()["type"], "error")
            spawn.assert_not_called()

    def session(self, command, code=0):
        with self.connect(path="/", command="exit 31") as ws:
            ws.send_json(dict(type="resize", cols=103, rows=37))
            ws.send_json(dict(type="input", data=command + "\r"))
            chunks = []
            while True:
                msg = ws.receive_json()
                if msg["type"] == "exit":
                    self.assertEqual(msg["code"], code)
                    return "".join(chunks)
                self.assertEqual(msg["type"], "output", msg)
                chunks.append(msg["data"])
                ws.send_json(dict(type="ack", size=len(msg["data"].encode("utf-16-le")) // 2))

    def test_owner_approved_shell_reopens_until_revoked(self):
        import asyncio
        from unittest.mock import AsyncMock
        access = workspace_use.access()
        key = "d" * 32
        sdp = "v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
        body = dict(channel="general", member="b", workspace=self.row["id"], id=key, step="offer", sdp=sdp)
        who = lambda channel: ("room", "owner", {"owner": "Alice", "b": "Bob"})
        with patch.multiple(access, who=who, write=AsyncMock(), announce=AsyncMock()):
            asyncio.run(access.pairings.signal("general", "b", body, incoming=True))
            with self.connect(pair=key) as ws:
                self.assertEqual(ws.receive_json()["type"], "error")
            endpoint = "/api/workspace-use/terminal-pair"
            answer = dict(body, step="answer", offer=sdp, minutes=7)
            self.assertEqual(self.client.post(endpoint, json=answer).status_code, 403)
            headers = {**self.headers, "x-session-token": "test-token"}
            response = self.client.post(endpoint, json=answer, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            with self.assertLogs("wingsdesk.server.routes.workspace_terminal", "INFO") as logs, self.connect(pair=key) as ws:
                ws.send_json(dict(type="input", data="pwd; exit\r"))
                output = ""
                while (frame := ws.receive_json())["type"] == "output":
                    output += frame["data"]
                self.assertIn(str(self.folder), output)
                self.assertEqual(frame["type"], "exit")
            self.assertEqual(len(logs.output), 1)
            for field in ('"member": "Bob"', '"workspace_id"', '"opened"', '"closed"'):
                self.assertIn(field, logs.output[0])
            self.assertNotIn("pwd", logs.output[0])
            self.assertNotIn(str(self.folder), logs.output[0])
            with self.connect(pair=key) as first, self.connect(pair=key) as second:
                for tab in (first, second):
                    self.assertEqual(tab.receive_json()["type"], "output")
                ended = self.client.post(endpoint, json=dict(body, step="end"), headers=headers)
                self.assertEqual(ended.status_code, 200)
                for tab in (first, second):
                    while (frame := tab.receive_json())["type"] == "output":
                        pass
                    self.assertEqual(frame["type"], "error")
                    self.assertIn("sharing ended", frame["text"])
            with self.connect(pair=key) as ws:
                self.assertEqual(ws.receive_json()["type"], "error")

    def test_real_cwd_tty_resize_unicode_and_exit(self):
        text = self.session("pwd -P; stty size; test -t 0 && printf 'ok%s\\n' '🌙'; exit 7", 7)
        self.assertIn(str(self.folder), text)
        self.assertIn("37 103", text)
        self.assertIn("ok🌙", text)
        self.assertNotIn("job control turned off", text)

    def test_backpressure_and_reopen(self):
        with patch.object(terminal, "AHEAD", 8192):
            text = self.session("head -c 1048576 /dev/zero | tr '\\000' X; exit")
        self.assertIn("X" * 1048576, text)
        other = self.folder.parent / "second"
        other.mkdir()
        workspaces.link(self.data, self.row["link_id"], other)
        self.assertIn(str(other), self.session("pwd; exit"))

    def test_cap_disconnect_and_cleanup(self):
        with patch.object(terminal, "MAX_SESSIONS", 1):
            with self.connect() as ws:
                ws.send_json(dict(type="input", data="echo $$ > pid; sleep 30\r"))
                for _ in range(100):
                    if (self.folder / "pid").exists():
                        break
                    time.sleep(.02)
                pid = int((self.folder / "pid").read_text())
                with self.connect() as second:
                    self.assertEqual(second.receive_json()["type"], "error")
            for _ in range(100):
                if not terminal._active:
                    break
                time.sleep(.02)
            self.assertFalse(terminal._active)
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_bad_frames_close_only_the_offending_terminal(self):
        with self.connect() as healthy:
            for frame in ({"type": "resize", "cols": -1, "rows": 24},
                          {"type": "ack", "size": 1 << 30},
                          {"type": "input", "data": []}, None):
                with self.subTest(frame=frame), self.connect() as ws:
                    ws.send_json(frame)
                    while (msg := ws.receive_json())["type"] == "output":
                        pass
                    self.assertEqual(msg["type"], "error")
            healthy.send_json(dict(type="input", data="exit 42\r"))
            while (msg := healthy.receive_json())["type"] == "output":
                pass
            self.assertEqual(msg, {"type": "exit", "code": 42})

    def test_windows_availability_without_starting_a_shell(self):
        with patch.object(terminal, "os", SimpleNamespace(name="nt")), patch.object(terminal, "spawn") as spawn:
            with self.connect() as ws:
                msg = ws.receive_json()
                self.assertEqual(msg["type"], "error")
                self.assertIn("Linux or macOS", msg["text"])
            spawn.assert_not_called()
