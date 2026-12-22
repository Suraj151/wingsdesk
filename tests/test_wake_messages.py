"""What people of this computer wrote comes with the wake-up, once, and nothing is lost on the way."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.agents import wrapper
from wingsdesk.server import mcp_bridge, state
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.router import Router
from wingsdesk.server.store import MessageStore


class WakeMessages(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = MessageStore(str(Path(folder) / "log.jsonl"))
        self.watch = MentionWatch()
        registry = mock.Mock()
        registry.is_agent_family.side_effect = lambda n: n in ("claude", "codex")
        self.enterContext(mock.patch.multiple(mcp_bridge, store=self.store, registry=None, jobs=None, _cursors={}, _presence={},
                                              _empty_read_count={}, mentions=self.watch, on_read=None, _save_cursors=lambda: None,
                                              _last_read_channel={}, _last_read_job_id={}, _work_context={},
                                              router=Router(["claude", "codex"], default_mention="all")))
        self.enterContext(mock.patch.object(state, "sharing", None))
        self.store.add("maya", "start")
        self.read()

    def read(self):
        text = mcp_bridge.chat_read(sender="claude", channel="general")
        return [m["text"] for m in json.loads(text)] if text.startswith("[") else []

    def waiting(self):
        return mcp_bridge.waiting_for("claude", "general")

    def test_delivered_messages_are_read_once(self):
        self.watch.note("claude", "general", self.store.add("maya", "@claude fix\nthe cart")["id"])
        got = self.waiting()
        self.assertNotIn("\n", got["messages"])
        self.assertEqual(json.loads(got["messages"])[0]["text"], "@claude fix\nthe cart")
        self.store.add("maya", "@claude and the totals")  # between the wake-up and the answer
        self.assertTrue(mcp_bridge.delivered("claude", "general", got["last"]))
        self.assertFalse(self.watch.unread("claude"))
        answer = mcp_bridge.chat_send(sender="claude", message="on it", channel="general")
        self.assertIn("and the totals", answer)
        self.assertNotIn("the cart", answer)
        self.assertEqual(self.read(), [])

    def test_the_longest_text_that_comes_along(self):
        """Counted as it is handed over: names, time and the JSON around the words belong to it."""
        words = "@claude पंख 🪽 «zwei»\nżółć\u2028\t"
        self.store.add("maya", words)
        around = len(self.waiting()["messages"])
        self.read()
        for length, along in ((mcp_bridge.WAKE_SIZE, True), (mcp_bridge.WAKE_SIZE + 1, False)):
            with self.subTest(length):
                text = words + "é" * (length - around)
                self.store.add("maya", text)
                got = self.waiting()
                self.assertEqual(bool(got), along)
                if along:
                    self.assertEqual(len(got["messages"]), length)
                    self.assertEqual(len(got["messages"].splitlines()), 1)
                    self.assertEqual(json.loads(got["messages"])[0]["text"].replace("\u2028", " "), text.replace("\u2028", " "))
                self.assertEqual(self.read(), [text])  # nothing is lost either way

    def test_not_delivered_is_not_read(self):
        self.store.add("maya", "@claude one")
        self.waiting()
        self.assertEqual(self.read(), ["@claude one"])
        self.assertIsNone(self.waiting())

    def test_reading_goes_never_back(self):
        last = self.store.add("maya", "@claude one")["id"]
        self.store.add("maya", "@claude two")
        self.read()
        self.assertFalse(mcp_bridge.delivered("claude", "general", last))
        self.assertFalse(mcp_bridge.delivered("claude", "general", 999))
        self.assertEqual(self.read(), [])

    def test_only_words_of_people_here(self):
        for sender, more in (("codex", {}), ("system", {}), ("maya", dict(text="x" * (mcp_bridge.WAKE_SIZE + 1)))):
            with self.subTest(sender=sender):
                self.read()
                self.store.add("maya", "@claude look")
                self.store.add(sender, more.pop("text", "hello"), **more)
                self.assertIsNone(self.waiting())
        with mock.patch.object(state, "sharing", SimpleNamespace(rooms={"general": "r"}, owner="maya", policy=None)):
            self.read_raw()
            self.store.add("maya", "@claude shared")
            self.assertIsNone(self.waiting())

    def test_local_agent_inline_only_for_the_correct_room(self):
        host = SimpleNamespace(rooms={"general": "room"}, owner="maya",
                               policy=mock.Mock(context=lambda *a: None),
                               selection=mock.Mock(includes=lambda *a: True))
        self.store.add("codex", "@maya/claude review", sharing=dict(
            member_id="owner", shared_channel_id="room", origin="agent"))
        with mock.patch.object(state, "sharing", host):
            def waiting():
                return mcp_bridge.waiting_for("claude", "general", handoffs=True, room="room")
            self.assertIsNone(mcp_bridge.waiting_for("claude", "general", handoffs=True, room="other"))
            self.assertEqual(waiting()["agents"], ["codex"])
            self.store.add("codex", "from elsewhere", sharing=dict(
                member_id="m2", owner_member_id="m2", shared_channel_id="room", origin="agent"))
            self.assertIsNone(waiting())

    def test_who_is_a_person_here(self):
        said = lambda **more: mcp_bridge._by_person(dict(dict(sender="ben", text="hi", type="chat"), **more))
        self.assertTrue(said())
        self.assertTrue(said(member_id="owner", origin="human"))
        for more in (dict(origin="guest", member_id="m1"), dict(member_id="m1"), dict(owner_member_id="m1"), dict(kind="agent"),
                     dict(origin="agent"), dict(sender="codex"), dict(type="join")):
            self.assertFalse(said(**more), more)

    def read_raw(self):
        mcp_bridge._cursors["claude"]["general"] = self.store.get_recent(1)[-1]["id"]

    def test_an_agent_that_never_read_loses_nothing(self):
        mcp_bridge._cursors.clear()
        self.store.add("maya", "@claude first")
        self.store.add("maya", "@claude second")
        self.assertIsNone(self.waiting())
        self.assertRegex(mcp_bridge.chat_send(sender="claude", message="answer", channel="general"), r"^Sent \(id=\d+\)$")
        self.assertEqual(self.read()[1:3], ["@claude first", "@claude second"])

    def test_only_the_agent_itself_can_say_delivered(self):
        from wingsdesk.server.routes import rules
        app = FastAPI()
        app.include_router(rules.routes)
        client = TestClient(app)
        last = self.store.add("maya", "@claude one")["id"]
        body = dict(channel="general", last=last)
        with mock.patch("wingsdesk.server.security._resolve_authenticated_agent", return_value=None):
            self.assertEqual(client.post("/api/rules/delivered", json=body).status_code, 403)
        with mock.patch("wingsdesk.server.security._resolve_authenticated_agent", return_value=dict(name="claude")):
            self.assertEqual(client.post("/api/rules/delivered", json=dict(channel="general", last=True)).status_code, 400)
            self.assertTrue(client.post("/api/rules/delivered", json=body).json()["ok"])
        self.assertEqual(self.read(), [])

    def test_the_wrapper_reports_only_what_arrived(self):
        for outcome in (True, False):
            stop, prompts, reports = threading.Event(), [], []

            def deliver(prompt):
                prompts.append(prompt)
                stop.set()
                return outcome
            data = dict(epoch=0, rules=[], waiting=dict(messages='[{"id": 5, "text": "fix the cart"}]', last=5))
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(wrapper, "_fetch_role", return_value=""), \
                    mock.patch.object(wrapper, "_fetch_active_rules", return_value=data), mock.patch.object(wrapper.time, "sleep"), \
                    mock.patch.object(wrapper, "_report_rule_sync"), \
                    mock.patch.object(wrapper, "_report_delivered", side_effect=lambda port, ch, last, token: reports.append((ch, last))):
                path = Path(folder) / "queue"
                path.write_text('{"channel":"general"}\n')
                wrapper._queue_watcher(lambda: ("claude", path), deliver, agent_name="claude", stop_event=stop)
            self.assertIn("fix the cart", prompts[0])
            self.assertNotIn("use mcp to read", prompts[0])
            self.assertEqual(reports, [("general", 5)] if outcome else [])


if __name__ == "__main__":
    unittest.main()
