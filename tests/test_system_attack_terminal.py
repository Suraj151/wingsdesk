"""Attacks on the terminal of full system access: real shells in a disposable folder, only this computer."""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import anyio
from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.server import gate, state, system_access, workspaces
from wingsdesk.server.routes import workspace_terminal as terminal, workspace_use

SDP = "v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"


def alive(pid):
    try:
        os.kill(pid, 0)
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z" if Path("/proc").exists() else True
    except (OSError, IndexError):
        return False


@unittest.skipUnless(os.name == "posix", "POSIX pseudo-terminal")
class TerminalAttacks(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder, self.data = base / "project", base / "data"
        self.folder.mkdir()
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
        app = FastAPI()
        app.include_router(terminal.routes)
        self.client = self.enterContext(TestClient(app, base_url=self.url, client=("127.0.0.1", 1234)))
        self.people = {"owner": "Alice", "b": "Bob", "c": "Carol"}
        self.access = workspace_use.access()
        self.said = AsyncMock()
        self.enterContext(patch.multiple(self.access, who=lambda channel: ("room-" + channel, "owner", self.people), write=AsyncMock(),
                                         announce=self.said, on_rights=None))
        self.addCleanup(self.run_, self.stop)
        self.number = 0

    async def stop(self):
        task = self.access.watching
        if task and not task.done():
            task.cancel()

    def run_(self, work, *args, **kw):
        async def call():
            return await work(*args, **kw)
        return self.client.portal.call(call)

    def give(self, minutes=15, member="b"):
        return self.run_(self.access.system_give, "general", self.row["id"], member, {"minutes": minutes})["system"]

    def offer(self, member="b", more={}):
        """The member's app asks for a terminal. -> (pair id, what this app's page is told)"""
        self.number += 1
        key = f"{self.number:032x}"
        self.said.reset_mock()
        body = dict(workspace=self.row["id"], id=key, step="offer", sdp=SDP) | more
        self.run_(self.access.handle, "general", "room-general", member, "termpair", body)
        told = [c.args[0]["request"] for c in self.said.await_args_list if c.args[0].get("type") == "terminal_pair" and c.args[0]["request"]["step"] == "offer"]
        return key, told[0] if told else None

    def answer(self, key, member="b", minutes=15, **more):
        return self.client.post("/api/workspace-use/terminal-pair", headers=self.headers | {"x-session-token": "test-token"},
                                json=dict(channel="general", member=member, workspace=self.row["id"], id=key, step="answer", sdp=SDP, offer=SDP, minutes=minutes) | more)

    def connect(self, key):
        query = dict(channel="general", workspace=self.row["id"], owner="me", pair=key)
        ws = self.client.websocket_connect(self.url.replace("http:", "ws:") + "/api/terminal?" + urlencode(query),
                                           headers=self.headers, subprotocols=["wingsdesk", "session.test-token"])

        async def receive():  # without a limit a shell that lives on after End would keep the test waiting for good
            with anyio.fail_after(15):
                return await ws._send_rx.receive()
        ws.receive = lambda: ws.portal.call(receive)
        return ws

    def opened(self):
        key, told = self.offer()
        self.assertTrue(told and told.get("standing"), told)
        self.assertEqual(self.answer(key).status_code, 200)
        return key

    def type(self, ws, text):
        ws.send_json(dict(type="input", data=text + "\r"))

    def until(self, ws, word):
        """Reads until `word`, or until the terminal says something that is no output."""
        seen, end = "", time.monotonic() + 15
        while time.monotonic() < end:
            msg = ws.receive_json()
            if msg["type"] != "output":
                return seen, msg
            seen += msg["data"]
            ws.send_json(dict(type="ack", size=len(msg["data"].encode("utf-16-le")) // 2))
            if word and word in seen:
                return seen, None
        self.fail("no answer: " + seen[-300:])

    def pid(self, ws):
        self.type(ws, "echo p''id=$$=")
        seen, end = self.until(ws, "pid=")
        while end is None and "=" not in seen.partition("pid=")[2]:
            more, end = self.until(ws, "=")
            seen += more
        return int(seen.partition("pid=")[2].partition("=")[0])

    def gone(self, pid):
        end = time.monotonic() + 6
        while alive(pid) and time.monotonic() < end:
            time.sleep(.05)
        return not alive(pid)

    def refused(self, key):
        with self.connect(key) as ws:
            self.assertEqual(ws.receive_json()["type"], "error")

    def test_control_it_opens_without_a_question(self):
        self.give()
        with self.connect(self.opened()) as ws:
            self.type(ws, "pwd")
            self.assertIsNone(self.until(ws, str(self.folder))[1])

    def test_end_kills_the_open_shells_even_stubborn_ones(self):
        self.give(0)
        key = self.opened()
        with self.connect(key) as one, self.connect(key) as two:
            pids = [self.pid(one), self.pid(two)]
            self.type(one, "trap '' HUP TERM INT")
            self.type(two, "sleep 300")
            self.run_(self.access.system_end, "general", "b")
            for ws in (one, two):
                self.assertEqual(self.until(ws, None)[1]["type"], "error")
        for pid in pids:
            self.assertTrue(self.gone(pid), "a shell outlived the access")
        self.refused(key)

    def test_the_time_ends_the_open_shell(self):
        self.give(5)
        key = self.opened()
        with self.connect(key) as ws:
            pid = self.pid(ws)
            with closing(sqlite3.connect(self.data / "workspaces.sqlite3")) as db, db:
                db.execute("UPDATE system_grants SET until=?", (time.time() - 1,))
            self.assertEqual(self.until(ws, None)[1]["type"], "error")
        self.assertTrue(self.gone(pid))
        self.refused(key)

    def test_leaving_the_channel_ends_the_open_shell(self):
        self.give(0)
        with self.connect(self.opened()) as ws:
            pid = self.pid(ws)
            del self.people["b"]
            self.assertEqual(self.until(ws, None)[1]["type"], "error")
        self.assertTrue(self.gone(pid))

    def test_another_folder_ends_the_open_shell(self):
        self.give(0)
        other = self.folder.parent / "other"
        other.mkdir()
        with self.connect(self.opened()) as ws:
            pid = self.pid(ws)
            workspaces.link(self.data, self.row["link_id"], other)
            self.assertEqual(self.until(ws, None)[1]["type"], "error")
        self.assertTrue(self.gone(pid))
        self.assertFalse((self.offer()[1] or {}).get("standing"))

    def test_a_forged_standing_is_not_passed_on(self):
        for more in (dict(standing=dict(minutes=1440)), dict(system="x"), dict(quiet=True, minutes=1440), dict(system_grant="x", member="owner")):
            key, told = self.offer(more=more)
            self.assertIsNotNone(told, more)
            self.assertLessEqual(set(told), {"id", "workspace", "step", "sdp", "channel", "member", "name", "project"}, more)
            self.assertEqual(told["member"], "b")
            self.refused(key)
            self.run_(self.access.pairings.revoke_member, "general", self.row["id"], "b")

    def test_another_member_gets_nothing_from_it(self):
        self.give()
        _, told = self.offer("c")
        self.assertFalse((told or {}).get("standing"))
        key, _ = self.offer("b")
        self.assertEqual(self.answer(key, member="c").status_code, 403)
        self.refused(key)

    def test_the_members_own_answer_opens_nothing(self):
        self.give()
        key, _ = self.offer()
        self.run_(self.access.handle, "general", "room-general", "b", "termpair",
                  dict(workspace=self.row["id"], id=key, step="answer", sdp=SDP, offer=SDP, minutes=1440))
        self.refused(key)

    def test_an_old_request_does_not_live_under_a_new_access(self):
        self.give()
        waiting, _ = self.offer()
        self.run_(self.access.system_end, "general", "b")
        self.give()
        self.assertGreaterEqual(self.answer(waiting).status_code, 400)
        self.refused(waiting)
        old = self.opened()
        self.give()  # replaced: another id
        self.refused(old)

    def test_two_windows_answer(self):
        self.give()
        key = self.opened()
        with self.connect(key) as ws:
            self.pid(ws)
            self.assertEqual(self.answer(key).status_code, 409)
            self.type(ws, "echo st''ill")
            self.assertIsNone(self.until(ws, "still")[1], "the second answer must not end the first")

    def test_the_page_cannot_make_it_longer(self):
        self.give(1)
        key, _ = self.offer()
        self.assertEqual(self.answer(key, minutes=1440).status_code, 200)
        self.assertLessEqual(self.access.pairings.items[key].deadline, time.time() + 61)

    def test_reconnect_after_a_lost_connection(self):
        self.give()
        first = self.opened()
        with self.connect(first) as ws:
            pid = self.pid(ws)
        self.assertTrue(self.gone(pid), "a closed window leaves no shell")
        second = self.opened()
        self.refused(first)
        with self.connect(second) as ws:
            self.pid(ws)

    def test_floods_and_odd_messages(self):
        self.give()
        key = self.opened()
        for data in (dict(type="input", data="x" * (1024 * 1024 + 10)), dict(type="resize", cols=0, rows=5), dict(type="resize", cols=10 ** 9, rows=5),
                     dict(type="resize", cols="80", rows=24), dict(type="ack", size=-1), dict(type="ack", size=10 ** 9), dict(type="x"), [], "x", None,
                     dict(type="input", data=["a"]), dict(type="input")):
            with self.connect(key) as ws:
                pid = self.pid(ws)
                ws.send_json(data)
                self.assertEqual(self.until(ws, None)[1]["type"], "error", str(data)[:50])
            self.assertTrue(self.gone(pid), str(data)[:50])
        with self.connect(key) as ws:
            for n in range(500):
                ws.send_json(dict(type="resize", cols=1 + n % 900, rows=1 + n % 200))
            self.type(ws, "echo o''k")
            self.assertIsNone(self.until(ws, "ok")[1])

    def test_end_works_while_output_floods(self):
        self.give()
        with self.connect(self.opened()) as ws:
            pid = self.pid(ws)
            self.type(ws, "yes")
            time.sleep(.5)
            self.run_(self.access.system_end, "general", "b")
            self.assertTrue(self.gone(pid))

    def test_no_more_shells_than_the_limit(self):
        self.give()
        key = self.opened()
        with patch.object(terminal, "MAX_SESSIONS", 1), self.connect(key) as ws:
            self.pid(ws)
            self.refused(key)

    def test_the_log_names_the_person_and_no_typed_word(self):
        self.give()
        with self.assertLogs(level=logging.DEBUG) as logs:
            with self.connect(self.opened()) as ws:
                self.type(ws, "PASS=hunter2secret; echo don''e")
                self.until(ws, "done")
                self.type(ws, "exit")
                self.until(ws, None)
            self.run_(self.access.system_end, "general", "b")
        text = "\n".join(logs.output)
        self.assertIn("Bob", text)
        self.assertNotIn("hunter2secret", text)
        with closing(sqlite3.connect(self.data / "workspaces.sqlite3")) as db:
            rows = json.dumps(db.execute("SELECT * FROM system_log").fetchall())
        self.assertNotIn("hunter2secret", rows)
        self.assertNotIn("hunter2secret", str(self.said.await_args_list) + str(self.access.write.await_args_list))

    def test_no_shell_without_the_desktop_window(self):
        self.give()
        key, _ = self.offer()
        for headers in ({"cookie": ""}, {"x-session-token": ""}, {"cookie": "", "x-session-token": "test-token"}):
            with patch.dict(self.headers, {}):
                response = self.client.post("/api/workspace-use/terminal-pair", headers=self.headers | {"x-session-token": "test-token"} | headers,
                                            json=dict(channel="general", member="b", workspace=self.row["id"], id=key, step="answer", sdp=SDP, offer=SDP, minutes=5))
            self.assertEqual(response.status_code, 403, headers)
        self.refused(key)


if __name__ == "__main__":
    unittest.main()
