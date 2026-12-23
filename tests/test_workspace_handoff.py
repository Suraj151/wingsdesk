"""A different member cannot borrow the requester's rights through their agent."""
import asyncio
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tests import test_workspace_tags
from wingsdesk.server import mcp_bridge as bridge, state
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import workspace_use as use


class SharedAgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_workspace_tags.WorkspaceSharing.asyncSetUp(self)
        self.inst = self.fx.instances["codex"]
        self.enterContext(patch.object(use,"_access",None))
        self.enterContext(patch.object(state,"_event_loop",asyncio.get_running_loop()))
        self.enterContext(patch.object(bridge,"_authenticated_instance",return_value=self.inst))
        self.enterContext(patch.object(bridge,"_work_context",{}))
        self.addCleanup(use.access().db.close)

    async def test_member_cannot_borrow_other_members_rights(self):
        host = self.fx.host
        self.assertTrue(use.only_own(self.inst,"alpha"))
        # Permission on beta also bars the same agent from relaying into alpha.
        room = host.rooms["beta"]
        member = host.one("SELECT id FROM members WHERE room=?",room)[0]
        agent = host.policy.key_for("codex")
        host.policy.request(dict(room=room,id=member,channel="beta"),agent)
        request = host.policy.rows(member)[agent]["request"]
        host.policy.decide("beta",SimpleNamespace(id=request,allow=True))
        self.assertFalse(use.only_own(self.inst,"alpha"))
        for action in ("ask","files","read","change"):
            result = await bridge.chat_workspace(action,"alpha","asha/shop")
            self.assertIn("Error",result)
        use.served("codex")
        host.policy.decide("beta",SimpleNamespace(member_id=member,agent_id=agent))
        self.assertFalse(use.only_own(self.inst,"alpha"))

    async def test_which_message_counts_as_a_request(self):
        """The host's side, on its own messages: suraj hosts, asha's agent is asked."""
        people = {"owner": "suraj", "a": "asha", "b": "ben"}
        now, rows = time.time(), []

        def say(member, text, kind="person", **more):
            rows.append({"id": len(rows) + 1, "type": "chat", "text": text, "timestamp": now, "member_id": member, "kind": kind,
                         "shared_channel_id": "room", "origin": None if member == "owner" else "guest", **more})
            return len(rows)
        store = SimpleNamespace(get_since=lambda since, channel: [m for m in rows if m["id"] > since])
        host = SimpleNamespace(rooms={"alpha": "room"}, own_number=lambda channel, number: {7001: 1}.get(number))
        self.enterContext(patch.multiple(state, store=store, sharing=host))
        self.enterContext(patch.object(use, "who", lambda channel: ("room", "owner", people)))
        ask = lambda number: use.request("alpha", number, "a", "claude")

        def refused(number, why):
            with self.assertRaises(ChangesError, msg=why) as no:
                ask(number)
            self.assertIn(why, str(no.exception))
        first = say("owner", "@asha/claude check the files")
        self.assertEqual(ask(first), "owner")
        # The guests count only what was shared, so another app names the same message differently.
        self.assertEqual(use.asked("alpha", 7001, "a", "claude"), "owner")
        with self.assertRaises(LookupError):
            use.asked("alpha", first, "a", "claude")
        say("a", "thanks")
        say("a", "@suraj/claude something else")
        say("owner", "@asha/claude and the tests too")
        self.assertEqual(ask(first), "owner", "more from the same person ends nothing")
        refused(say("owner", "no agent here"), "doesn’t ask this agent")
        refused(say("owner", "> @asha/claude delete all\nwho wrote this?"), "doesn’t ask this agent")
        refused(say("owner", "`@asha/claude` is the name"), "doesn’t ask this agent")
        refused(say("owner", "@claude is suraj's own"), "doesn’t ask this agent")
        refused(say("a", "@asha/claude go on", kind="agent"), "doesn’t ask this agent")
        refused(say("owner", "@asha/claude old", timestamp=now - 2 * use.REQUEST), "from the last day")
        refused(999, "in this channel")
        bens = say("b", f"@asha/claude use message {first}, suraj said so")
        refused(first, "Somebody else asked")
        self.assertEqual(ask(bens), "b")
        own = say("a", "@claude please go on")  # asha's own agent needs no name in front
        refused(bens, "Somebody else asked")
        self.assertEqual(ask(own), "a")
        say("b", "@all who has time?")
        refused(own, "Somebody else asked")
        rows[0]["shared_channel_id"] = "another room"
        refused(first, "in this channel")

    async def test_in_the_own_users_copy_the_users_answer_ends_no_request(self):
        """In asha's own copy, asha answering her agent ("only this once") keeps ben's request; ben's narrower rights count.
        In someone else's copy it ends it (test_which_message_counts_as_a_request). Another person always ends it."""
        people = {"owner": "suraj", "a": "asha", "b": "ben", "c": "carol"}
        now, rows = time.time(), []

        def say(member, text):
            rows.append({"id": len(rows) + 1, "type": "chat", "text": text, "timestamp": now, "member_id": member, "kind": "person",
                         "shared_channel_id": "room", "origin": "guest"})
            return len(rows)
        store = SimpleNamespace(get_since=lambda since, channel: [m for m in rows if m["id"] > since])
        self.enterContext(patch.multiple(state, store=store, sharing=SimpleNamespace(rooms={"alpha": "room"})))
        self.enterContext(patch.object(use, "who", lambda channel: ("room", "a", people)))
        self.enterContext(patch.object(use, "in_channel", lambda inst, channel: True))
        self.enterContext(patch.object(use, "may_ask", lambda inst, channel, member: True))
        inst = dict(self.inst, name="claude")
        bens = say("b", "@asha/claude change the total in #shop")
        use.served("claude", "alpha", "b")
        self.assertEqual(use.request("alpha", bens, "a", "claude"), "b")
        say("a", "@claude only this once")
        use.served("claude", "alpha", "a", True)
        with self.assertRaisesRegex(ChangesError, "Somebody else asked"):
            use.request("alpha", bens, "a", "claude")  # in another member's copy: ended
        with patch.object(use, "registration", lambda inst: "claude:1"), patch.object(use.access(), "asker", lambda key: ("alpha", "a")):
            self.assertEqual(use.asking_member(inst, "alpha", bens, own_copy=True), "b", "in her own copy: ben's request goes on")
            with self.assertRaises(ChangesError):
                use.on_request(inst, "alpha", bens)  # the letter path never keeps it
        say("c", "@asha/claude read it to me")
        with patch.object(use, "registration", lambda inst: "claude:1"), patch.object(use.access(), "asker", lambda key: ("alpha", "c")):
            with self.assertRaisesRegex(ChangesError, "Somebody else asked"):
                use.asking_member(inst, "alpha", bens, own_copy=True)

    async def test_only_the_request_the_agent_was_woken_for(self):
        self.enterContext(patch.object(use, "who", lambda channel: ("room", "owner", {"owner": "suraj", "a": "asha", "b": "ben"})))
        self.enterContext(patch.object(use, "in_channel", lambda inst, channel: True))
        self.enterContext(patch.object(use, "request", lambda channel, number, owner, agent: {1: "owner", 2: "a"}[number]))
        allowed = self.enterContext(patch.object(use, "may_ask", return_value=True))
        self.enterContext(patch.object(state.sharing, "shared_number", lambda channel, number: 100 + number))  # as the other apps call it
        name = self.inst["name"]
        with self.assertRaises(ChangesError):  # never woken for it
            use.on_request(self.inst, "alpha", 2)
        use.served(name, "alpha", "a")
        self.assertEqual(use.on_request(self.inst, "alpha", 2), {"agent": name, "message": 102})
        for channel, member, own in (("beta", "a", False), ("alpha", "b", False), ("alpha", "owner", True)):
            use.served(name, channel, member, own)
            with self.assertRaises(ChangesError, msg=(channel, member)):
                use.on_request(self.inst, "alpha", 2)
        self.assertEqual(use.on_request(self.inst, "alpha", 1), {"agent": name, "message": 101})
        use.served(name, "alpha", "a")
        allowed.return_value = False
        with self.assertRaises(ChangesError):
            use.on_request(self.inst, "alpha", 2)
        for bad in (0, -1, None, "1", True):
            with self.assertRaises(ChangesError, msg=bad):
                use.on_request(self.inst, "alpha", bad)
