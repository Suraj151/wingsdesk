"""Long histories should not require replaying or rewriting the whole feed."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from wingsdesk.server import state, mcp_bridge
from wingsdesk.server.store import MessageStore
from wingsdesk.sharing.host import Host


class History(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.store = MessageStore(str(Path(self.folder) / "messages"))
        self.instances = {"agent": dict(identity_id="i", epoch=1, state="active", label="A")}
        self.lookups = 0

    def agents(self):
        self.lookups += 1
        return self.instances

    def start(self):
        host = Host(self.folder, self.store, dict(channels=["test"]), set, instances=self.agents)
        self.addCleanup(host.db.close)
        return host

    def test_restore_existing_and_missing(self):
        host = self.start()
        with host.db:
            host.db.execute("INSERT INTO rooms(id, channel) VALUES('room', 'test')")
        host.rooms["test"] = "room"
        self.store.add("user", "before sharing", channel="test", _bulk=True)
        opts = dict(channel="test", sharing=dict(shared_channel_id="room", member_id="owner"), _bulk=True)
        one = self.store.add("user", "one", **opts)
        host.record(one)
        two = self.store.add("user", "two", reply_to=one["id"], **opts)
        restored = self.start()
        self.assertEqual(len(restored.messages), 2)
        self.assertEqual(restored.ids["room", one["id"]], host.ids["room", one["id"]])
        row = restored.one("SELECT * FROM feed WHERE uid=?", two["uid"])
        self.assertEqual(restored.public(row, "test")["reply_to"], host.ids["room", one["id"]])
        # total_changes misses AUTOINCREMENT updates from ignored inserts.
        sequence = "SELECT seq FROM sqlite_sequence WHERE name='feed'"
        before = restored.one(sequence)[0]
        again = self.start()
        self.assertEqual(again.one(sequence)[0], before)
        self.assertEqual(again.db.total_changes, 0)
        self.assertEqual(again.ids, restored.ids)
        again.removed([one["id"], two["id"]])
        self.assertFalse(again.messages)
        self.assertFalse(again.ids)

    def test_recent_matches_history(self):
        for n in range(100):
            self.store.add("user", str(n), "leave" if n % 4 == 0 else "chat",
                           channel="general" if n % 3 else "test", _bulk=True)
        for channel in (None, "general", "test", "missing"):
            for count in (-3, 0, 1, 20, 999):
                self.assertEqual(self.store.get_recent(count, channel), self.store.get_since(-1, channel)[-count:])

    def test_one_registration_lookup_per_read(self):
        host = self.start()
        rows = [self.store.add("guest", "hello", _bulk=True,
                sharing=dict(origin="guest", shared_channel_id="room", member_id=str(i % 2))) for i in range(100)]
        host.policy.permissions = frozenset([("room", "0", host.policy.key_for("agent"))])
        with patch.object(state, "sharing", host):
            self.lookups = 0
            result = json.loads(mcp_bridge._serialize_messages(rows, "agent"))
            self.assertEqual(self.lookups, 1)
            self.assertEqual([m["guest_allowed"] for m in result], [True, False] * 50)
            host.policy.permissions = frozenset()
            self.assertFalse(json.loads(mcp_bridge._serialize_messages(rows[:1], "agent"))[0]["guest_allowed"])
