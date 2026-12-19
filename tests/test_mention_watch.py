"""Owner mentions must never be skipped silently."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk.server import mcp_bridge
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.store import MessageStore


class ReadPosition(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store = MessageStore(str(root / "log.jsonl"))
        self.watch = MentionWatch()
        for name, value in dict(store=self.store, registry=None, jobs=None, _cursors={}, _presence={},
                                _empty_read_count={}, mentions=self.watch, on_read=None).items():
            stack.enter_context(patch.object(mcp_bridge, name, value))
        stack.enter_context(patch.object(mcp_bridge, "_save_cursors"))

    def read(self, **kw):
        text = mcp_bridge.chat_read(sender="claude", channel="general", **kw)
        return [m["text"] for m in json.loads(text)] if text.startswith("[") else []

    def send(self, text):
        return mcp_bridge.chat_send(sender="claude", message=text, channel="general")

    def test_message_written_during_a_reply_is_still_delivered(self):
        self.store.add("user", "@claude one")
        self.assertEqual(self.read(), ["@claude one"])
        self.store.add("user", "@claude two")
        self.assertIn('"text": "@claude two"', self.send("answer one"))  # no second step to read it
        self.assertEqual(self.read(), [])

    def test_many_missed_messages_are_read_separately(self):
        self.store.add("user", "start")
        self.read()
        for i in range(6):
            self.store.add("user", f"note {i}")
        self.assertIn("6 unread message(s) from user", self.send("answer"))
        self.assertEqual(self.read(), [f"note {i}" for i in range(6)])
        self.store.add("user", "x" * 7000)
        self.assertIn("1 unread message(s)", self.send("answer"))
        self.assertEqual(len(self.read()), 1)

    def test_reading_leaves_out_what_the_agent_knows(self):
        self.store.add("user", "one")
        row = json.loads(mcp_bridge.chat_read(sender="claude", channel="general"))[0]
        self.assertEqual(set(row), {"id", "sender", "text", "time"})
        self.store.add("user", "two")
        self.assertEqual(json.loads(mcp_bridge.chat_read(sender="claude"))[0]["channel"], "general")

    def test_plain_reply_has_no_warning_and_is_not_read_back(self):
        self.store.add("user", "@claude one")
        self.read()
        self.assertRegex(self.send("answer"), r"^Sent \(id=\d+\)$")
        self.assertEqual(self.read(), [])

    def test_mentions_survive_a_long_absence(self):
        self.store.add("user", "start")
        self.read()
        self.store.add("user", "@Claude early")
        for i in range(30):
            self.store.add("codex", f"note {i}")
        got = self.read()
        self.assertEqual(got[0], "@Claude early")
        self.assertEqual(len(got), 21)

    def test_reading_clears_the_notice(self):
        self.watch.note("claude", "general", 1)
        self.store.add("user", "@claude one")
        self.read()
        self.assertEqual(self.watch._waiting, {})


class Reminders(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.w = MentionWatch(clock=lambda: self.now)

    def test_shown_then_reminded_three_times(self):
        self.w.note("claude", "general", 7)
        self.now = 44
        self.assertIsNone(self.w.unread("claude"))
        self.now = 46
        self.assertEqual(self.w.unread("claude"), {"id": 7, "channel": "general", "seconds": 46})
        sent = 0
        for self.now in range(46, 4000, 3):
            sent += len(self.w.due(lambda a: False))
        self.assertEqual(sent, 3)

    def test_busy_agent_is_not_piled_up(self):
        self.w.note("claude", "general", 7)
        self.now = 400
        self.assertEqual(self.w.due(lambda a: True), [])
        self.assertEqual(self.w.due(lambda a: False), [("claude", "general")])
        self.assertEqual(self.w.due(lambda a: False), [])

    def test_rename_and_forget(self):
        self.w.note("claude", "general", 7)
        self.w.rename("claude", "claude-1")
        self.now = 60
        self.assertIsNotNone(self.w.unread("claude-1"))
        self.w.forget("claude-1")
        self.assertIsNone(self.w.unread("claude-1"))


if __name__ == "__main__":
    unittest.main()
