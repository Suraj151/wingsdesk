"""Tool answers carry only what is new to the agent, and refusals say what to do."""
import json
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import mcp_bridge as bridge
from tests.test_expect_tool import ASK, ExpectTool


class ToolAnswers(ExpectTool):
    def add_point(self, words):
        m = self.store.add("maya", f"@all {words} please")["id"]
        return bridge.chat_expect("add", "claude", message_id=m,
                                  points=[dict(words=words, when="any form", scope="channel")])

    def test_open_points_only_new_ones_after_the_first_time(self):
        self.add()
        send = lambda: bridge.chat_send("claude", "Checking", [], channel="general")
        first = send()
        self.assertIn("Open points: [1]", first)
        self.assertIn("chat_expect(action='report')", first)
        self.add_point("second point words here")
        second = send()
        self.assertIn("New open points: [2]", second)
        self.assertNotIn(ASK[:40], second)                      # told already
        for i in range(3, 9):
            self.add_point(f"point number {i} with words")
        third = send()
        self.assertIn("[8]", third)
        self.assertIn("more: chat_expect(action=list)", third)
        self.assertLess(len(third), 600)
        self.assertNotIn("Open points", send())                # nothing changed
        bridge.chat_expect("report", "claude", message_id=self.m, id=1, state="delivered", proof="typed it, checked")
        self.assertNotIn("open points", send().lower())        # one fewer: nothing new to say
        self.inst["epoch"] += 1                                # a new start sees the list again
        self.assertIn("Open points: [", send())

    def test_refusals_in_shared_work_name_the_place(self):
        self.inst = dict(name="claude", identity_id="claude", epoch=1)
        with patch.dict(bridge._work_context, {bridge._key(self.inst): ("team", 0, "room1")}):
            for answer in (bridge.chat_read(sender="claude", channel="general"),
                           bridge._channel("secret-channel", None)[1], bridge._channel("other", None)[1]):
                self.assertEqual(answer, "Error: this task works only in #team. Use channel='team'.")
            self.assertIn("Reply in #team", bridge.chat_join("claude"))
        with patch.dict(bridge._work_context, {bridge._key(self.inst): ("team", 5, "room1")}):
            with patch.object(bridge, "shared_destination", return_value=True):
                self.assertIn("Use job_id=5", bridge.chat_read(sender="claude", channel="team", job_id=6))

    def test_corrected_decisions_lead(self):
        from wingsdesk.server.expectations import ExpectationStore
        points = ExpectationStore(self.enterContext(tempfile.TemporaryDirectory()) + "/points.json")
        for i, when in enumerate(["sidebar layout", "installer copies", "channel field"]):
            points.add(dict(id=i + 1, text=f"words {i}", channel="general"),
                       [dict(words=f"words {i}", when=when, scope="channel", kind="do")], "codex")
        self.assertEqual(points.brief("general", "adjust sidebar", focused=True),
                         "Owner decisions: [1] sidebar layout: “words 0” Other decisions if needed: chat_expect(action='list').")
        self.assertTrue(points.brief("general", "adjust sidebar", focused=True, first=[3]).startswith(
            "Owner decisions: [3] channel field: “words 2” [1] sidebar layout"))
        self.assertIn("[2] installer copies", points.brief("general", "", focused=True, first=[2]))
    def test_messages_are_compact_json(self):
        text = bridge._serialize_messages([dict(id=1, sender="maya", text="hi", time="12:00", type="chat",
                                                channel="general")], "claude", "general")
        self.assertEqual(text, '[{"id":1,"sender":"maya","text":"hi","time":"12:00"}]')
        self.assertEqual(json.loads(text)[0]["text"], "hi")


del ExpectTool  # the base class runs in its own file

if __name__ == "__main__":
    unittest.main()
