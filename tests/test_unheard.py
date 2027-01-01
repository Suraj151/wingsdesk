"""Nobody waits for an answer that was refused, or for an agent that was never asked, without a word about it."""
import asyncio
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from wingsdesk.agents import wrapper
from wingsdesk.agents.trigger_queue import append, pickup
from wingsdesk.server import background, broadcast, dispatch, events, mcp_bridge, state, unheard
from wingsdesk.server.mention_watch import MentionWatch, reminder
from wingsdesk.server.store import MessageStore

FULL = OSError(28, "No space left on device")


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = MessageStore(str(self.folder / "log.jsonl"))
        self.now = 1000.0
        self.refused = unheard.Refused(clock=lambda: self.now)
        self.enterContext(patch.object(unheard, "refused", self.refused))
        self.enterContext(patch.multiple(state, store=self.store, sharing=None, room_settings={"channels": ["general", "shop"]}, _event_loop=None))

    def lines(self, channel="general"):
        return [m["text"] for m in self.store.get_recent(50, channel) if m["sender"] == "system"]


class RefusedAnswer(Case):
    def setUp(self):
        super().setUp()
        inst = dict(name="claude", identity_id="a", epoch=1)
        self.enterContext(patch.multiple(
            mcp_bridge, store=self.store, registry=None, jobs=None, _cursors={}, _presence={}, _empty_read_count={},
            mentions=MentionWatch(), on_read=None, _save_cursors=lambda: None, _last_read_channel={"claude": "shop"},
            _last_read_job_id={}, _work_context={}, router=None, agents=None, room_settings=state.room_settings,
            _authenticated_instance=lambda ctx: inst))
        self.send = next(f for f in mcp_bridge._ALL_TOOLS if f.__name__ == "chat_send")

    def test_the_person_is_told_when_no_answer_follows(self):
        answer = self.send(sender="claude", message="see this", image_path="/no/such/picture.png", channel="general")
        self.assertTrue(answer.startswith("Error"), answer)
        self.now += 30
        unheard.tell_refused()
        self.assertEqual(self.lines(), [])
        self.now += 20
        unheard.tell_refused()
        self.assertEqual(len(self.lines()), 1)
        self.assertIn("An answer of claude was refused by WingsDesk", self.lines()[0])
        self.assertIn("absolute path", self.lines()[0])
        unheard.tell_refused()
        self.assertEqual(len(self.lines()), 1)

    def test_nothing_is_said_when_the_next_try_arrives(self):
        self.send(sender="claude", message="see this", image_path="/no/such/picture.png", channel="general")
        self.assertTrue(self.send(sender="claude", message="without it", channel="general").startswith("Sent"))
        self.now += 100
        unheard.tell_refused()
        self.assertEqual(self.lines(), [])

    def test_an_answer_without_a_channel_counts_where_the_agent_read_last(self):
        self.send(sender="claude", message="see this", image_path="/no/such/picture.png")
        self.now += 100
        unheard.tell_refused()
        self.assertEqual((len(self.lines("shop")), self.lines()), (1, []))

    def test_an_error_of_the_app_is_told_too(self):
        with patch.object(MessageStore, "add", side_effect=FULL), self.assertRaises(OSError):
            self.send(sender="claude", message="done", channel="general")
        self.now += 100
        unheard.tell_refused()
        self.assertIn("No space left on device", self.lines()[0])

    def test_a_loop_of_refusals_is_one_line_in_ten_minutes(self):
        for _ in range(8):
            self.send(sender="claude", message="see this", image_path="/no/such/picture.png", channel="general")
            self.now += 60
            unheard.tell_refused()
        self.assertEqual(len(self.lines()), 1)

    def test_what_was_said_at_once_is_not_said_again(self):
        unheard.at_once("claude", "general", 12)
        self.refused.note("claude", "general", 0, "the lock")
        self.now += 100
        unheard.tell_refused()
        self.assertEqual(self.lines(), ["claude has an answer to message 12, but is still busy with other work. The answer comes here right after it."])

    def test_a_team_channel_hears_no_reason(self):
        loop = Mock(call_soon_threadsafe=lambda f, *a: f(*a))
        host = Mock(rooms={"shop": "r1"})
        with patch.multiple(state, sharing=host, _event_loop=loop):
            self.refused.note("claude", "shop", 0, "there is no channel #private-plans")
            self.now += 100
            unheard.tell_refused()
        (channel, text), _ = host.notice.call_args
        self.assertEqual(channel, "shop")
        self.assertNotIn("private-plans", text)


class Uncertain(Case):
    def broken(self, **entry):
        path = self.folder / "claude_queue.jsonl"
        append(path, dict(channel="general", **entry))
        with pickup(path) as snapshot:
            for end, _ in snapshot.batches(lambda *a: True, lambda item: object()):
                snapshot.deliver(end, lambda: False)

    def test_a_request_that_may_be_lost_is_told_once(self):
        watch = unheard.Uncertain(self.folder)
        self.broken(text="old", job_id=3)
        watch.check()
        self.assertEqual(self.lines(), [])  # from before this start of the app
        self.broken(text="maya: @claude start", job_id=7)
        watch.check()
        watch.check()
        unheard.Uncertain(self.folder).check()
        self.assertEqual(len(self.lines()), 1)
        self.assertIn("job #7", self.lines()[0])

    def test_what_is_asked_again_by_itself_needs_no_line(self):
        watch = unheard.Uncertain(self.folder)
        watch.check()
        self.broken(text="maya: @claude hi")
        self.broken(text="", prompt=reminder("general"))
        watch.check()
        self.assertEqual(self.lines(), [])


class HandOver(unittest.IsolatedAsyncioTestCase):
    async def test_a_failed_hand_over_is_written_down_and_told(self):
        page = Mock(send_text=AsyncMock())
        with patch.multiple(state, _event_loop=asyncio.get_running_loop(), ws_clients={page}), \
                patch.object(events, "_handle_new_message", AsyncMock(side_effect=FULL)), \
                self.assertLogs(broadcast.log, "ERROR"):
            events._on_store_message(dict(id=4, sender="maya", text="@claude go", channel="shop"))
            await asyncio.to_thread(events._on_store_message, dict(id=5, sender="maya", text="@claude go", channel="shop"))
            async with asyncio.timeout(5):
                while page.send_text.await_count < 2:
                    await asyncio.sleep(.01)
            self.assertFalse(broadcast._running)
        event = json.loads(page.send_text.await_args.args[0])
        self.assertEqual((event["type"], event["channel"]), ("error", "shop"))
        self.assertIn("No space left on device", event["text"])

    async def test_a_guest_hears_that_the_agent_was_not_asked(self):
        host = Mock(owner="Maya")
        host.policy.consume.return_value = ["claude"]
        agents = Mock(trigger=AsyncMock())
        for paused, there, why in ((True, True, "paused"), (False, False, "not running")):
            router = Mock(is_paused=lambda channel: paused)
            agents.is_available = lambda name: there
            with patch.multiple(state, sharing=host, router=router, agents=agents), patch.object(dispatch, "broadcast", AsyncMock()):
                await dispatch._handle_new_message(dict(id=4, sender="Ben", member_id="b", origin="guest", text="@claude go",
                                                        type="chat", channel="shop"))
            channel, text = host.notice.call_args.args
            self.assertEqual(channel, "shop")
            self.assertIn("Maya/claude was not asked", text)
            self.assertIn(why, text)
        agents.trigger.assert_not_awaited()


class Rounds(unittest.TestCase):
    def test_one_failing_step_does_not_stop_the_others(self):
        ran = []
        with patch.dict(background._failed, clear=True), self.assertLogs(background.log, "ERROR") as logs:
            for _ in range(5):
                background._step("first", Mock(side_effect=FULL))
                background._step("second", ran.append, 1)
        self.assertEqual((len(ran), len(logs.records)), (5, 1))

    def test_a_note_of_a_terminal_is_said_once_and_never_lost(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        add = Mock(side_effect=[FULL, None])
        flag = folder / "claude_stopped"
        flag.write_text("Claude")
        with patch.object(state, "store", Mock(add=add)), patch.object(background, "_shown_flags", set()):
            with self.assertRaises(OSError):
                background._show_flags(folder)
            self.assertTrue(flag.exists())
            with patch.object(Path, "unlink", side_effect=PermissionError):
                for _ in range(3):
                    with self.assertRaises(PermissionError):
                        background._show_flags(folder)
            background._show_flags(folder)
        self.assertFalse(flag.exists())
        self.assertEqual(add.call_count, 2)
        self.assertIn("Claude closed twice", add.call_args.args[1])


class Mentions(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unread.json"
        self.now = 50.0

    def watch(self):
        found = MentionWatch(clock=lambda: self.now)
        found.keep_in(self.path)
        return found

    def test_a_restart_of_the_app_keeps_what_was_not_read(self):
        first = self.watch()
        first.note("claude", "general", 7)
        first.note("codex", "general", 7)
        first.read("codex", "general")
        second = self.watch()
        self.assertEqual(second.waiting_agents(), {"claude"})
        self.now += 100
        self.assertEqual(second.due(lambda a: False), [("claude", "general")])
        third = self.watch()
        self.assertEqual(third.due(lambda a: False), [])  # not reminded again for the same step

    def test_an_agent_that_starts_much_later_is_asked_then(self):
        """The chat said: it gets your message when it starts."""
        watch = self.watch()
        watch.note("claude", "general", 7)
        for self.now in range(60, 8000, 30):
            self.assertEqual(watch.due(lambda a: False, lambda a: False), [])
        self.assertEqual(watch.due(lambda a: False, lambda a: True), [("claude", "general")])

    def test_sleep_keeps_it_and_a_stop_by_a_person_does_not(self):
        watch = self.watch()
        with patch.multiple(mcp_bridge, mentions=watch, _save_cursors=lambda: None, _save_roles=lambda: None):
            watch.note("claude", "general", 7)
            mcp_bridge.purge_identity("claude", back=True)
            self.assertEqual(watch.waiting_agents(), {"claude"})
            mcp_bridge.purge_identity("claude")
            self.assertEqual(watch.waiting_agents(), set())

    def test_a_damaged_or_unwritable_file_stops_nothing(self):
        for text in ("{broken", "[]", '{"claude": {"general": {"id": "x"}}}'):
            self.path.write_text(text)
            self.watch().note("claude", "general", 7)
            self.assertEqual(self.watch().waiting_agents(), {"claude"})
        with patch("os.replace", side_effect=FULL):
            self.watch().note("codex", "general", 8)


class Queue(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "claude_queue.jsonl"

    def test_a_busy_file_of_permissions_does_not_drop_the_request(self):
        db = self.folder / "member-agents.sqlite3"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("""CREATE TABLE chosen(token, channel, name); CREATE TABLE delivery(ticket, token, writer, expires);
                INSERT INTO chosen VALUES('t','shared-1','claude');""")
            conn.execute("INSERT INTO delivery VALUES('k','t','w',?)", (time.time() + 60,))
            conn.commit()
        entry = dict(channel="shared-1", member_ticket="k")
        self.assertTrue(wrapper._selected_entry(self.path, entry))
        with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(OSError):
                wrapper._selected_entry(self.path, entry)
        with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("unable to open database file")):
            self.assertFalse(wrapper._selected_entry(self.path, entry))

    def test_a_team_channel_out_of_reach_does_not_hold_up_private_work(self):
        append(self.path, dict(channel="team", selection_version="v1", text="a"))
        append(self.path, dict(channel="general", text="maya: @claude hi"))
        stop, prompts, reach = threading.Event(), [], [False]
        def deliver(prompt):
            prompts.append(prompt)
            if reach[0]:
                stop.set()
            reach[0] = True
            return True
        def rules(port, token, channel, job):
            data = dict(epoch=1, rules=[])
            if channel == "team":
                return dict(data, room="r1") if reach[0] else None
            return data
        timer = threading.Timer(20, stop.set)
        timer.start()
        with patch.object(wrapper, "_fetch_role", return_value=""), patch.object(wrapper, "_fetch_active_rules", side_effect=rules), \
                patch.object(wrapper, "_selected_entry", return_value=True), patch.object(wrapper, "_report_rule_sync"), \
                patch.object(wrapper, "SETTLE", 0):
            wrapper._queue_watcher(lambda: ("claude", self.path), deliver, agent_name="claude", stop_event=stop)
        timer.cancel()
        self.assertEqual(["#general" in prompts[0], "#team" in prompts[1]], [True, True])


if __name__ == "__main__":
    unittest.main()
