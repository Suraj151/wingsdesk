"""Delivery checks with a disposable channel database and no live agent."""
from contextlib import closing
from io import BytesIO
import json
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from wingsdesk.agents import wrapper
from wingsdesk.agents.trigger_queue import append
from wingsdesk.server import system_access as access


class DeliveryFixture(unittest.TestCase):
    def respond(self, request, **kwargs):
        target = urlsplit(request.full_url)
        query = parse_qs(target.query)
        self.calls.append((target.path, request.get_header("Authorization"), query))
        valid = (target.path == "/api/rules/system-order"
                 and request.get_header("Authorization") == "Bearer test-token"
                 and query.get("sender") == ["user1"] and query.get("channel") == ["one"]
                 and query.get("grant") == [self.active_id])
        return BytesIO(json.dumps({"name": "Alex"} if valid else {}).encode())

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "bot_queue.jsonl"
        self.db = self.enterContext(closing(sqlite3.connect(folder / "channel-sharing.sqlite3")))
        self.db.executescript("""
            CREATE TABLE rooms(id TEXT, channel TEXT);
            CREATE TABLE channel_agents(room TEXT, version TEXT);
            INSERT INTO rooms VALUES ('room1', 'one');
            INSERT INTO channel_agents VALUES ('room1', 'v1');
        """)
        self.active_id = "g1"
        self.calls = []
        self.enterContext(patch("urllib.request.urlopen", side_effect=self.respond))
        self.order = dict(channel="one", sender="Alex", text="Alex: @bot check",
                          selection_version="v1", system_grant="g1", system_from="user1", system_message=101)

    def poll(self, on_rules=None):
        stop = threading.Event()
        seen = []

        def rules(*args, **kwargs):
            if on_rules:
                on_rules()
            return dict(epoch=1, rules=[], room="room1", role="", task=dict(agent="bot", host="Host"))

        def pause(seconds):
            if seconds == wrapper.QUEUE_CHECK:
                stop.set()

        self.enterContext(patch.object(wrapper, "_report_rule_sync"))
        with patch.object(wrapper, "_fetch_active_rules", side_effect=rules), \
             patch.object(wrapper.time, "sleep", side_effect=pause):
            wrapper._queue_watcher(lambda: ("bot", self.path), lambda p: seen.append(p) or True,
                                   stop_event=stop, server_port=0, get_token_fn=lambda: "test-token")
        return seen


class Removal(DeliveryFixture):
    def test_removal_during_delivery(self):
        append(self.path, self.order)
        checked = []

        def remove():
            checked.append(True)
            with self.db:
                self.db.execute("DELETE FROM channel_agents")

        self.assertEqual(self.poll(remove), [])
        self.assertEqual(checked, [True])
        self.assertEqual(self.poll(), [])

    def test_missing_membership_database(self):
        append(self.path, self.order)
        self.db.execute("DROP TABLE channel_agents")
        self.assertEqual(self.poll(), [])

    def test_ended_before_delivery(self):
        append(self.path, self.order)
        self.active_id = None
        prompt, = self.poll()
        self.assertTrue(self.calls)
        self.assertIn("shared workspace only", prompt.lower())
        self.assertNotIn("has full system access", prompt.lower())

    def test_validation_unavailable(self):
        for result in (TimeoutError(), ConnectionError(), b"invalid", b"null",
                       b'{"name":false}', b'{"name":["Alex"]}', b'{"name":"  "}'):
            with self.subTest(result=result):
                with patch("urllib.request.urlopen", side_effect=result if isinstance(
                        result, Exception) else None, return_value=BytesIO(
                            result if isinstance(result, bytes) else b"")):
                    self.assertEqual(wrapper._system_order(0, "test-token", "one", self.order), "")

    def test_incomplete_order_never_gets_permission(self):
        for key in ("system_from", "system_grant", "system_message"):
            row = self.order.copy()
            del row[key]
            self.assertEqual(wrapper._system_order(0, "test-token", "one", row), "")
        self.assertEqual(self.calls, [])


class GrantFixture(unittest.TestCase):
    def setUp(self):
        from wingsdesk.server import workspaces
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        for schema in (workspaces.BASE_TABLES, workspaces.OWN_TABLES, access.TABLES):
            self.db.executescript(schema)
        self.db.executescript("""
            INSERT INTO links VALUES('a','host:room1','A','folder-a');
            INSERT INTO links VALUES('b','host:room1','B','folder-b');
            INSERT INTO links VALUES('c','host:room2','C','folder-c');
        """)
        self.enterContext(patch.object(access, "_ends", {}))
        self.enterContext(patch.object(access, "present", {str(Path.cwd()): lambda grant: ("", False)}))

    def give(self, number=1):
        grant = access.give(self.db, link="a", room="room1", me="owner", member="user1",
                            name="Alex", channel="one", workspace="A", minutes=1)
        access.order(self.db, grant["id"], "one", number, "bot")
        self.assertTrue(access.ordered(self.db, "one", number, "bot", "user1"))
        return grant


class EndGrant(GrantFixture):
    def test_end_across_workspaces(self):
        grant = self.give()
        for token in ("a", "b"):
            self.assertEqual(access.for_link(self.db, token, "user1")["id"], grant["id"])
        self.assertIsNone(access.for_link(self.db, "c", "user1"))
        self.assertIsNone(access.for_link(self.db, "a", "user2"))
        self.assertTrue(access.end(self.db, grant["id"], "ended"))
        self.assertFalse(access.end(self.db, grant["id"], "again"))
        for token in ("a", "b"):
            self.assertIsNone(access.for_link(self.db, token, "user1"))
        self.assertFalse(access.ordered(self.db, "one", 1, "bot", "user1"))

    def test_order_expires_exactly_at_deadline(self):
        grant = self.give()
        with patch.object(access.time, "time", return_value=grant["until"]):
            self.assertFalse(access.ordered(self.db, "one", 1, "bot", "user1"))
            self.assertIsNone(access.for_link(self.db, "b", "user1"))

    def test_order_scope(self):
        self.give()
        for args in [("two", 1, "bot", "user1"), ("one", 2, "bot", "user1"),
                     ("one", 1, "other", "user1"), ("one", 1, "bot", "user2")]:
            self.assertFalse(access.ordered(self.db, *args), args)
