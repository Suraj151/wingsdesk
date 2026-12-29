"""A reply the app refused because the agent's turn belongs to another channel must not be forgotten.

Red until built. Expected shape (name it otherwise and tell me, the behaviour is what counts):
    wingsdesk.server.owed_replies
        note(folder, agent_key, channel, message_id, now, room="", job=0)   one line, never the text
        listed(folder, agent_key, channel, room="", job=0)                  [{"message_id": n, "since": t}], oldest first
        clear(folder, agent_key, channel, message_id, room="", job=0)
    A line is noted only for a request already issued to that agent in that room or job
    (expectations.assigned / pending_tasks of the right ledger), never for any message found in the store.
    mcp_bridge.chat_send / chat_expect call note() where they refuse for the channel of the turn,
    and clear() when a reply with that reply_to (or no_work for that message) goes through in its channel.
Pattern followed: an outbox that keeps the address, not the letter. No automatic sending.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server import mcp_bridge as bridge, state
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.store import MessageStore


def owed():
    from wingsdesk.server import owed_replies
    return owed_replies


class Router:
    """Only what the bridge asks of it."""

    def is_agent(self, name):
        return name in ("claude", "codex")

    def get_targets(self, *a, **k):
        return []

    def human_targets(self, *a, **k):
        return []


class Policy:
    def guest_elsewhere(self, name):
        return False


KEY = ("i", 1)
INST = dict(name="claude", identity_id="i", epoch=1)


class Kept(unittest.TestCase):
    """The record itself."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir="/dev/shm"))

    def test_one_line_per_message_oldest_first(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        owed().note(self.folder, KEY, "general", 9, 200.0)
        self.assertEqual([row["message_id"] for row in owed().listed(self.folder, KEY, "general")], [7, 9])

    def test_two_refusals_for_one_message_are_one_line_with_the_first_time(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        owed().note(self.folder, KEY, "general", 7, 300.0)
        self.assertEqual(owed().listed(self.folder, KEY, "general"), [dict(message_id=7, since=100.0)])

    def test_each_channel_and_each_agent_has_its_own(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        self.assertEqual(owed().listed(self.folder, KEY, "team"), [])
        self.assertEqual(owed().listed(self.folder, ("other", 1), "general"), [])

    def test_a_channel_made_again_under_the_same_name_and_a_job_do_not_mix(self):
        owed().note(self.folder, KEY, "team", 7, 100.0, room="room-a")
        owed().note(self.folder, KEY, "team", 8, 100.0, room="room-a", job=5)
        self.assertEqual(owed().listed(self.folder, KEY, "team", room="room-b"), [])
        self.assertEqual([row["message_id"] for row in owed().listed(self.folder, KEY, "team", room="room-a")], [7])
        self.assertEqual([row["message_id"] for row in owed().listed(self.folder, KEY, "team", room="room-a", job=5)], [8])
        owed().clear(self.folder, KEY, "team", 7, room="room-b")
        self.assertEqual([row["message_id"] for row in owed().listed(self.folder, KEY, "team", room="room-a")], [7])

    def test_clearing_one_leaves_the_other(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        owed().note(self.folder, KEY, "general", 9, 200.0)
        owed().clear(self.folder, KEY, "general", 7)
        self.assertEqual([row["message_id"] for row in owed().listed(self.folder, KEY, "general")], [9])

    def test_it_is_still_there_after_the_app_starts_again(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        import importlib
        importlib.reload(owed())
        self.assertEqual([row["message_id"] for row in owed().listed(self.folder, KEY, "general")], [7])

    def test_a_damaged_file_does_not_stop_the_app_and_is_kept_aside(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        for file in self.folder.rglob("*"):
            if file.is_file():
                file.write_text("{not json")
        self.assertEqual(owed().listed(self.folder, KEY, "general"), [])
        self.assertTrue(any("damaged" in file.name or "bad" in file.name for file in self.folder.rglob("*")))

    def test_no_text_of_any_reply_is_on_disk(self):
        owed().note(self.folder, KEY, "general", 7, 100.0)
        self.assertEqual(set(owed().listed(self.folder, KEY, "general")[0]), {"message_id", "since"})


class Refused(unittest.TestCase):
    """Where the send tool refuses: the turn belongs to a team channel, the answer was meant for another one."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir="/dev/shm"))
        self.store = MessageStore(str(self.folder / "m"))
        self.asked = ExpectationStore(self.folder / "e" / "expectations.json")
        first = self.store.add("suraj", "@all please report", channel="general")
        second = self.store.add("suraj", "and the open items", channel="general")
        other = self.store.add("suraj", "@codex only for you", channel="general")
        for message in (first, second):
            self.asked.assigned("general", message, "claude")
        self.asked.assigned("general", other, "codex")
        self.first, self.second, self.others = first["id"], second["id"], other["id"]
        self.elsewhere = self.store.add("suraj", "team words", channel="team")["id"]
        self.unasked = self.store.add("suraj", "small talk to nobody", channel="general")["id"]
        held = patch.object(state, "expectations", self.asked, create=True)
        held.start()
        self.addCleanup(held.stop)

    def bridge(self, scope):
        settings = dict(channels=["general", "team"])
        return patch.multiple(bridge, room_settings=settings, store=self.store, _cursors={}, _save_cursors=lambda: None,
                              _work_context={KEY: scope} if scope else {}, _authenticated_instance=lambda ctx: INST,
                              _resolve_tool_identity=lambda *a, **k: ("claude", None),
                              shared_destination=lambda channel: channel == "team", router=Router(),
                              registry=None, jobs=None)  # what an earlier test left on the bridge is not this test's

    def listed(self, channel="general"):
        return [row["message_id"] for row in owed().listed(bridge.owed_folder(), KEY, channel)]

    def refuse(self, reply_to, text="SECRET answer"):
        with self.bridge(("team", 0, "room")), patch.object(bridge, "owed_folder", lambda: self.folder, create=True):
            answer = bridge.chat_send("claude", text, channel="general", choices=[], reply_to=reply_to)
            self.assertTrue(answer.startswith("Error"), answer)
            return self.listed()

    def test_a_refused_reply_is_remembered_for_its_channel(self):
        self.assertEqual(self.refuse(self.first), [self.first])

    def test_two_pending_messages_are_kept_apart(self):
        self.refuse(self.first)
        self.assertEqual(self.refuse(self.second), [self.first, self.second])

    def test_the_text_is_not_kept_and_nothing_is_sent(self):
        self.refuse(self.first)
        self.assertFalse(any("SECRET" in file.read_text(errors="replace") for file in self.folder.rglob("*")
                             if file.is_file() and "m" not in file.relative_to(self.folder).parts[:1]))
        self.assertFalse(any("SECRET" in row["text"] for row in self.store.get_recent(50)))

    def test_a_reply_to_a_message_of_another_channel_is_not_noted_here(self):
        self.assertEqual(self.refuse(self.elsewhere), [])

    def test_a_message_never_assigned_to_this_agent_is_not_noted(self):
        self.assertEqual(self.refuse(self.unasked), [])
        self.assertEqual(self.refuse(self.others), [])

    def test_a_request_already_classed_no_work_is_not_noted(self):
        self.asked.no_work("general", self.first, "claude", "a reminder")
        self.assertEqual(self.refuse(self.first), [])

    def test_the_second_guard_notes_it_too(self):
        """chat_expect refuses on its own line while the turn belongs to a team channel."""
        with self.bridge(("team", 0, "room")), patch.object(bridge, "owed_folder", lambda: self.folder, create=True):
            for action, more in (("no_work", dict(proof="a reminder")), ("report", dict(id=1, state="delivered", proof="seen"))):
                answer = bridge.chat_expect(action, "claude", channel="general", message_id=self.second, **more)
                self.assertTrue(answer.startswith("Error"), answer)
            self.assertEqual(self.listed(), [self.second])
        self.assertTrue(any(row["request"] == self.second for row in self.asked.pending_tasks("general", "claude")))

    def test_no_work_in_its_own_channel_clears_the_line(self):
        self.refuse(self.first)
        with self.bridge(None), patch.object(bridge, "owed_folder", lambda: self.folder, create=True), \
                patch.multiple(state, room_settings=dict(channels=["general", "team"]), sharing=None):
            bridge.chat_expect("no_work", "claude", channel="general", message_id=self.first, proof="a reminder")
            self.assertEqual(self.listed(), [])

    def test_add_or_report_accepted_in_its_own_channel_clears_what_a_refused_one_noted(self):
        """Finding 1 of the review: noted on add, report and no_work, so each of them clears."""
        for action, more in (("add", dict(points=[dict(words="please report", when="this report", kind="do", scope="task")])),
                             ("report", dict(id=1, state="not_tested", proof=""))):
            with self.bridge(("team", 0, "room")), patch.object(bridge, "owed_folder", lambda: self.folder, create=True):
                bridge.chat_expect(action, "claude", channel="general", message_id=self.first, **more)
                self.assertEqual(self.listed(), [self.first], action)
            with self.bridge(None), patch.object(bridge, "owed_folder", lambda: self.folder, create=True), \
                    patch.multiple(state, room_settings=dict(channels=["general", "team"]), sharing=None):
                answer = bridge.chat_expect(action, "claude", channel="general", message_id=self.first, **more)
                if not answer.startswith("Error"):
                    self.assertEqual(self.listed(), [], f"{action}: {answer}")

    def test_lines_of_requests_no_longer_open_are_removed_not_only_hidden(self):
        self.refuse(self.first)
        self.asked.no_work("general", self.first, "claude", "answered by hand")
        with self.bridge(None), patch.object(bridge, "owed_folder", lambda: self.folder, create=True), \
                patch.multiple(state, room_settings=dict(channels=["general", "team"]), sharing=None):
            self.assertEqual(bridge.owed_for_prompt(INST, "general"), [])
            self.assertEqual(self.listed(), [])

    def test_a_reminder_that_cannot_be_written_never_breaks_the_refusal(self):
        with self.bridge(("team", 0, "room")), patch.object(bridge, "owed_folder", lambda: self.folder, create=True):
            usual = bridge.chat_send("claude", "x", channel="general", choices=[], reply_to=self.first)
            self.assertTrue(usual.startswith("Error"), usual)
            with patch.object(owed(), "note", side_effect=RuntimeError("disk")) as tried:
                self.assertEqual(bridge.chat_send("claude", "x", channel="general", choices=[], reply_to=self.first), usual)
                self.assertTrue(tried.called)

    def test_a_reply_to_nothing_or_to_a_message_that_does_not_exist_is_not_noted(self):
        self.assertEqual(self.refuse(-1), [])
        self.assertEqual(self.refuse(99999), [])

    def test_the_answer_in_its_own_channel_clears_only_that_line(self):
        self.refuse(self.first)
        self.refuse(self.second)
        with self.bridge(None), patch.object(bridge, "owed_folder", lambda: self.folder, create=True), \
                patch.multiple(state, room_settings=dict(channels=["general", "team"]), sharing=None):
            self.assertIn("Sent", bridge.chat_send("claude", "here it is", channel="general", choices=[], reply_to=self.first))
            self.assertEqual(self.listed(), [self.second])

    def test_an_agent_taken_out_of_the_channel_is_not_reminded_of_it(self):
        self.refuse(self.first)
        with self.bridge(None), patch.object(bridge, "owed_folder", lambda: self.folder, create=True), \
                patch.multiple(state, room_settings=dict(channels=["general", "team"], channel_agents={"general": ["codex"]}), sharing=None):
            self.assertEqual(bridge.owed_for_prompt(INST, "general"), [])

    def test_the_next_prompt_of_that_channel_names_it_first(self):
        self.refuse(self.first)
        with self.bridge(None), patch.object(bridge, "owed_folder", lambda: self.folder, create=True), \
                patch.multiple(state, room_settings=dict(channels=["general", "team"]), sharing=None):
            self.assertEqual([row["message_id"] for row in bridge.owed_for_prompt(INST, "general")], [self.first])
            self.assertEqual(bridge.owed_for_prompt(INST, "team"), [])


class PrivateTurn(unittest.TestCase):
    """The other direction: the agent is private for this turn (added Tools), the request waits in a team channel.
    The room of a team channel is taken from state.sharing.rooms[channel]; tell me if the app reads it elsewhere."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir="/dev/shm"))
        self.store = MessageStore(str(self.folder / "m"))
        self.asked = ExpectationStore(self.folder / "e" / "expectations.json")
        asked = self.store.add("suraj", "@all report here", channel="team")
        self.asked.ledger("team", "room-a", 0).assigned("team", asked, "claude")
        self.request = asked["id"]
        self.private_twin = self.store.add("suraj", "@all same number game", channel="general")["id"]
        held = patch.object(state, "expectations", self.asked, create=True)
        held.start()
        self.addCleanup(held.stop)

    def turn(self, room, private=True):
        inst = dict(INST, private_tools=private)
        selection = type("Selection", (), dict(includes=staticmethod(lambda room, name: True)))()
        sharing = type("Sharing", (), dict(rooms={"team": room}, policy=Policy(), selection=selection))()
        return patch.multiple(bridge, room_settings=dict(channels=["general", "team"]), store=self.store, _cursors={},
                              _save_cursors=lambda: None, _work_context={}, _authenticated_instance=lambda ctx: inst,
                              _resolve_tool_identity=lambda *a, **k: ("claude", None),
                              shared_destination=lambda channel: channel == "team",
                              owed_folder=lambda: self.folder, router=Router(), registry=None, jobs=None, create=True), patch.object(state, "sharing", sharing)

    def listed(self, room):
        return [row["message_id"] for row in owed().listed(self.folder, KEY, "team", room=room)]

    def refuse(self, room="room-a", reply_to=None):
        one, two = self.turn(room)
        with one, two:
            answer = bridge.chat_send("claude", "SECRET answer", channel="team", choices=[], reply_to=reply_to or self.request)
            self.assertEqual(answer, bridge.PRIVATE_ONLY)

    def test_a_reply_refused_while_private_is_remembered_for_the_team_room(self):
        self.refuse()
        self.assertEqual(self.listed("room-a"), [self.request])
        self.assertFalse(any("SECRET" in row["text"] for row in self.store.get_recent(50)))

    def test_a_channel_made_again_under_the_same_name_gets_no_line_and_no_reminder(self):
        self.refuse()
        self.assertEqual(self.listed("room-b"), [])
        one, two = self.turn("room-b", private=False)
        with one, two:
            self.assertEqual(bridge.owed_for_prompt(INST, "team"), [])

    def test_refused_in_the_new_room_the_old_rooms_request_is_not_noted(self):
        self.refuse(room="room-b")
        self.assertEqual(self.listed("room-b"), [])
        self.assertEqual(self.listed("room-a"), [])

    def test_the_private_ledger_is_not_asked_for_a_team_message(self):
        """A private message whose number is not this team request must not make a line."""
        self.refuse(reply_to=self.private_twin)
        self.assertEqual(self.listed("room-a"), [])

    def test_the_next_team_prompt_names_it_and_the_private_prompt_does_not(self):
        self.refuse()
        one, two = self.turn("room-a", private=False)
        with one, two:
            self.assertEqual([row["message_id"] for row in bridge.owed_for_prompt(INST, "team")], [self.request])
            self.assertEqual(bridge.owed_for_prompt(INST, "general"), [])


if __name__ == "__main__":
    unittest.main()
