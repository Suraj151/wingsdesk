"""Old orders stay bound to the membership and permission at receipt."""
from wingsdesk.agents.trigger_queue import append
from tests.test_system_revoke import DeliveryFixture, GrantFixture
from wingsdesk.server import system_access as access


class Regrant(DeliveryFixture):
    def test_rejoin_does_not_reactivate_old_order(self):
        append(self.path, self.order)
        with self.db:
            self.db.execute("UPDATE channel_agents SET version='v2'")
        self.assertEqual(self.poll(), [])
        append(self.path, dict(self.order, selection_version="v2", system_grant="g2"))
        self.assertEqual(len(self.poll()), 1)
        self.assertEqual(self.poll(), [])

    def test_same_member_new_grant(self):
        append(self.path, self.order)
        self.active_id = "g2"
        append(self.path, dict(self.order, system_grant="g2", system_message=102, text="Alex: @bot new"))
        old, new = self.poll()
        self.assertIn("shared workspace only", old.lower())
        self.assertNotIn("has full system access", old.lower())
        self.assertIn("Alex has Full system access", new)
        self.assertIn("Message #102", new)
        self.assertNotIn("Message #101", new)
        self.assertEqual([call[2]["grant"] for call in self.calls], [["g1"], ["g1"], ["g2"], ["g2"]])
        self.assertEqual(self.poll(), [])

    def test_ordinary_order_stays_ordinary(self):
        append(self.path, dict(channel="one", sender="Alex", text="Alex: @bot old",
                               selection_version="v1"))
        prompt, = self.poll()
        self.assertIn("shared workspace only", prompt.lower())
        self.assertEqual(self.calls, [])


class Renewals(GrantFixture):
    def test_replacement_invalidates_previous_orders(self):
        previous = self.give()
        for number in range(2, 102):
            current = self.give(number)
            self.assertNotEqual(previous["id"], current["id"])
            self.assertFalse(access.ordered(self.db, "one", number - 1, "bot", "user1"))
            previous = current
        self.assertEqual(len(access.running(self.db)), 1)
        self.assertLessEqual(len(access._ends), 1, "replaced grants kept their timers")
