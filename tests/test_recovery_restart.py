"""A real server that is killed in the middle of something, and started again. Real processes: some seconds each."""
import contextlib
from contextlib import closing
import json
import secrets
import signal
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from tests.sharing_server import Server, free_port
from wingsdesk.server.store import MessageStore


class Killed(unittest.TestCase):
    def setUp(self):
        self.server = Server(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(self.server.stop)
        self.db = self.server.data / "channel-sharing.sqlite3"

    def share(self, channel="one"):
        with closing(sqlite3.connect(self.db)) as db, db:  # a port of its own, never the usual ones
            db.execute("CREATE TABLE IF NOT EXISTS lan_listener(port INTEGER,service TEXT)")
            db.execute("INSERT INTO lan_listener VALUES(?,?)", (free_port(), secrets.token_hex(16)))
        self.server.api("POST", f"/api/sharing/{channel}/invites", {})
        with closing(sqlite3.connect(self.db)) as db, db:
            room, = db.execute("SELECT id FROM rooms").fetchone()
            db.execute("INSERT INTO members VALUES('ben',?,'Ben',x'00')", (room,))
        return room

    def rooms(self):
        with closing(sqlite3.connect(self.db)) as db:
            return dict(db.execute("SELECT id,channel FROM rooms")), [n for n, in db.execute("SELECT name FROM members")]

    def page(self):
        s = self.server
        token = s.desktop["x-session-token"]
        return connect(f"ws://127.0.0.1:{s.port}/ws", subprotocols=["wingsdesk", "session." + token], origin=f"http://127.0.0.1:{s.port}", max_size=None,
                       additional_headers={"x-wingsdesk-desktop": s.desktop["x-wingsdesk-desktop"]})

    def kill(self):
        self.server.process.send_signal(signal.SIGKILL)
        self.server.process.wait()

    def fill(self, count):
        self.server.stop()
        store = MessageStore(str(self.chat()))
        for n in range(count):
            store.add("Maya", f"message {n} " + "x" * 400, channel="one", _bulk=True)
        store.flush_bulk()
        self.server.start()

    def chat(self):
        return next(self.server.data.glob("*log.jsonl"), self.server.data / "wingsdesk_log.jsonl")

    def test_killed_while_a_shared_channel_gets_another_name(self):
        room = self.share()
        self.fill(60_000)
        with self.page() as ws:
            ws.send(json.dumps(dict(type="channel_rename", old_name="one", new_name="new")))
            # A real page consumes the initial frames. Otherwise the client stops
            # reading and the server stalls before it can receive the rename.
            deadline = time.monotonic() + 30
            while json.loads(ws.recv(timeout=max(0, deadline - time.monotonic())))["type"] != "history_complete":
                pass
            end = time.monotonic() + 20
            while self.rooms()[0][room] != "new" and time.monotonic() < end:
                time.sleep(.002)
            self.kill()
        saved = json.loads((self.server.data / "settings.json").read_text())
        self.server.start()
        rooms, members = self.rooms()
        self.assertEqual((rooms, members), ({room: "new"}, ["Ben"]), saved["channels"])
        settings = json.loads((self.server.data / "settings.json").read_text())
        self.assertEqual(settings["channels"], ["general", "new", "two"])
        self.assertNotIn("renaming", settings)
        self.assertEqual(len([m for m in self.server.api("GET", "/api/messages?limit=100000&channel=new") if m["type"] == "chat"]), 60_000)

    def test_a_shared_message_that_is_twice_in_the_chat(self):
        room = self.share()
        self.server.stop()
        store = MessageStore(str(self.chat()))
        for _ in range(2):
            store.add("Ben", "hello", channel="one", sharing=dict(origin="guest", member_id="ben", shared_channel_id=room, client_id="c1"))
        self.server.start()
        self.assertTrue(self.server.api("GET", "/api/sharing")["channels"])

    def test_a_refused_save_is_said_and_leaves_nothing_behind(self):
        self.server.data.chmod(0o500)
        self.addCleanup(self.server.data.chmod, 0o700)
        with self.page() as ws:
            ws.send(json.dumps(dict(type="channel_create", name="extra", agents=[])))
            said = []
            with contextlib.suppress(ConnectionClosed, TimeoutError):
                while not any(e["type"] == "error" for e in said):
                    said.append(json.loads(ws.recv(timeout=5)))
        self.assertIn("could not be saved", next((e["text"] for e in said if e["type"] == "error"), "nothing was said"))
        with self.page() as ws:
            while (event := json.loads(ws.recv(timeout=5)))["type"] != "settings":
                pass
        self.assertNotIn("extra", event["data"]["channels"])
        self.assertNotIn("extra", event["data"].get("channel_agents", {}))

    def test_agent_selection_in_first_broadcast_and_after_restart(self):
        with self.page() as ws:
            for bad in (None, "claude", [None], ["unknown"]):
                ws.send(json.dumps(dict(type="channel_create", name="invalid", agents=bad)))
            ws.send(json.dumps(dict(type="channel_create", name="alone", agents=[])))
            while True:
                event = json.loads(ws.recv(timeout=5))
                if event["type"] == "settings" and "alone" in event["data"]["channels"]:
                    break
            self.assertNotIn("invalid", event["data"]["channels"])
            self.assertEqual(event["data"]["channel_agents"]["alone"], [])
        self.kill()
        self.server.start()
        with self.page() as ws:
            while (event := json.loads(ws.recv(timeout=5)))["type"] != "settings":
                pass
        self.assertEqual(event["data"]["channel_agents"]["alone"], [])


if __name__ == "__main__":
    unittest.main()
