import time
import unittest
from pydantic import ValidationError

from wingsdesk.sharing.live import Live, Signal, member_states


class Presence(unittest.TestCase):
    def test_status_is_closed_and_identity_is_not_a_client_field(self):
        for extra in ({"presence": "other"}, {"member_id": "owner"}, {"presence": {"name":"Ben"}}):
            with self.assertRaises(ValidationError):
                Signal(typing=False, agents=[], **extra)
        self.assertIsNone(Signal(typing=False, agents=[]).presence)

    def test_window_activity_and_disconnect(self):
        live = Live.__new__(Live)
        live.windows, live.shown = {}, {}
        self.assertEqual(live.status(), "offline")
        live.presence(1, "away")
        live.presence(2, "active")
        self.assertEqual(live.status(), "active")
        live.presence(1, "busy")
        live.presence(2, "invalid")
        self.assertEqual(live.status(), "busy")
        del live.windows[1]
        self.assertEqual(live.status(), "active")

    def test_room_scope_and_stale_members(self):
        from wingsdesk.sharing.relay import Relay
        relay = Relay.__new__(Relay)
        now = time.monotonic()
        relay.seen = {"ben": now, "sam": now-41}
        relay.signals = {"a": {"owner": (now, {"presence":"away"}),
                               "ben": (now, {"presence":"busy", "typing":False}),
                               "sam": (now, {"presence":"active"})},
                         "b": {"other": (now, {"presence":"active"})}}
        self.assertEqual(member_states(relay, "a"), {"owner":"away", "ben":"busy"})
        self.assertEqual(member_states(relay, "unknown"), {})
