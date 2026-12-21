"""Exercise only disposable registrations. No process is stopped here."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock

from wingsdesk.desktop.quit_activity import check_activity, room_snapshot
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.quit_activity import room_reasons, store_reasons


class QuitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.token = "a" * 32
        self.row = dict(name="one", provider="codex", state="idle", registered_at=time.time()-500,
                        updated=time.time()-20, children=[])
        registration = dict(name="one", token=self.token, registered_at=self.row["registered_at"], state="active")
        (self.directory / "registry.json").write_text(json.dumps(dict(instances={"one": registration})))
        self.snap = dict(agents=[self.row], checked=time.monotonic(), quit_reasons={})

    def check(self):
        return check_activity(self.directory, "one", self.token, self.snap)[0]

    def test_idle_and_timing(self):
        for provider in ("codex", "claude"):
            self.row["provider"] = provider
            for seconds, expected in ((20, "idle"), (-1, "unknown"), (2, "busy"), (301, "unknown")):
                self.row["updated"] = time.time()-seconds
                self.assertEqual(self.check(), expected)

    def test_silent_child_and_active_child(self):
        for state in ("working", "idle", "unknown", "tool"):
            self.row["children"] = [dict(state=state, updated=time.time()-100)]
            self.assertNotEqual(self.check(), "idle")

    def test_status_and_approval(self):
        for state in ("unknown", "offline", "active", "working", "approval", "tool", "question", "failed"):
            self.row["state"] = state
            self.assertNotEqual(self.check(), "idle")
        self.row.update(state="idle", approval=True)
        self.assertEqual(self.check(), "busy")

    def test_changed_registration_and_missing_room(self):
        self.assertEqual(self.check(), "idle")
        self.token = "b" * 32
        self.assertEqual(self.check(), "unknown")
        self.token = "a" * 32
        self.row["registered_at"] += 1
        self.assertEqual(self.check(), "unknown")
        self.row["registered_at"] -= 1
        self.snap["checked"] -= 6
        self.assertEqual(self.check(), "unknown")
        self.snap = None
        self.assertEqual(self.check(), "unknown")

    def test_request_between_checks(self):
        for suffix in ("", ".pending"):
            self.assertEqual(self.check(), "idle")
            queue = self.directory / ("one_queue.jsonl" + suffix)
            queue.write_text("{}\n")
            self.assertEqual(self.check(), "busy")
            queue.unlink()
        self.snap["quit_reasons"]["two"] = "Working"
        self.assertEqual(self.check(), "idle")
        self.snap["quit_reasons"]["one"] = "Unread request"
        self.assertEqual(self.check(), "busy")

    def test_transport(self):
        client = Mock(_token="local")
        client._get.return_value = json.dumps(dict(agents=[self.row], quit_reasons={}, hosting=True))
        self.snap = room_snapshot(client)
        self.assertTrue(self.snap["hosting"])
        self.assertEqual(self.check(), "idle")
        for response in (b"{}", b"?", b'{"agents":[]}'):
            client._get.return_value = response
            self.assertIsNone(room_snapshot(client))
        client._get.side_effect = TimeoutError()
        self.assertIsNone(room_snapshot(client))

    def test_mentions_before_notification_delay(self):
        mentions = MentionWatch()
        mentions.note("one", "general", 4)
        self.assertEqual(mentions.waiting_agents(), {"one"})
        mentions.read("one")
        self.assertFalse(mentions.waiting_agents())

    def test_cards_sessions_jobs(self):
        room = Mock()
        room.session_store.list_all.return_value = [dict(state="waiting", cast={"lead":"one"}),
                                                    dict(state="complete", cast={"lead":"past"})]
        room.jobs.list_all.return_value = [
            dict(status="open", assignee="two"),
            dict(status="done", asked=["five", "finished"], finished=["finished"]),
            dict(status="archived", asked=["closed"]),
            dict(status="done", asked=["ready"], ready=1)]
        room.skills.list_all.return_value = [dict(status="proposed", author="three")]
        room.rules.list_all.return_value = [dict(status="pending", author="four")]
        self.assertEqual(set(store_reasons(room)), {"one", "two", "three", "four", "five"})
        room.jobs.list_all.assert_called_once_with()

    def test_guest_requests_both_directions(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE members(id,room);
            CREATE TABLE channel_registrations(room,agent,name);
            CREATE TABLE agent_access(member,agent,state);
            INSERT INTO members VALUES(1,2);
            INSERT INTO channel_registrations VALUES(2,3,'one'),(4,3,'other');
            INSERT INTO agent_access VALUES(1,3,'waiting');
        """)
        room = Obj(sharing=Obj(db=db), agents=Mock())
        room.agents.get_status.return_value = {n: dict(available=True, busy=False, unread={})
                                               for n in ("one", "two", "other")}
        guest = Obj(all={"mirror":1}, local=Mock())
        guest.local.pending.return_value = [(dict(state="waiting"),dict(name="two"))]
        self.assertEqual(set(room_reasons(room, guest, {})), {"one", "two"})
        db.execute("UPDATE agent_access SET state='allowed'")
        self.assertFalse(room_reasons(room, None, {}))
