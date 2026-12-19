"""Each channel has its own rules. A rule without a channel holds in all of them."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from wingsdesk.server import mcp_bridge, state
from wingsdesk.server.rules import RuleStore
from wingsdesk.sharing.work import Actor, LocalChannel


class RuleChannels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "rules.json")
        self.rules = RuleStore(self.path)
        change = patch.object(state, "room_settings", {"channels": ["general", "shop"]}, create=True)
        change.start()
        self.addCleanup(change.stop)
        self.act = lambda **data: LocalChannel(None, self.rules).apply_rule(Actor("owner", "maya"), data)
        for text, channel in (("everywhere", ""), ("in general", "general"), ("in shop", "shop")):
            made = self.act(action="propose", text=text, channel=channel)
            self.act(action="activate", id=made["id"])

    def told(self, channel):
        return self.rules.active_list(channel)["rules"]

    def test_a_channel_has_its_own_rules_and_the_common_ones(self):
        self.assertEqual(self.told("general"), ["everywhere", "in general"])
        self.assertEqual(self.told("shop"), ["everywhere", "in shop"])
        self.assertEqual(self.told(""), ["everywhere"], "shared channels get only the common ones")
        self.assertEqual(RuleStore(self.path).active_list("shop")["rules"], ["everywhere", "in shop"], "also after a restart")

    def test_old_rules_hold_everywhere(self):
        Path(self.path).write_text('{"epoch": 4, "rules": [{"id": 1, "text": "old", "status": "active"}]}')
        self.assertEqual(RuleStore(self.path).active_list("shop")["rules"], ["old"])

    def test_move_rename_and_delete_a_channel(self):
        epoch = self.rules.epoch
        self.act(action="move", id=2, channel="")
        self.assertGreater(self.rules.epoch, epoch, "agents hear of it")
        self.assertEqual(self.told("shop"), ["everywhere", "in general", "in shop"])
        self.act(action="move", id=2, channel="general")
        with self.assertRaises(HTTPException):
            self.act(action="move", id=2, channel="nowhere")
        self.rules.rename_channel("shop", "store")
        self.assertEqual(self.told("store"), ["everywhere", "in shop"])
        self.rules.delete_channel("store")
        self.assertEqual(self.told("store"), ["everywhere"])
        kept = self.rules.get(3)
        self.assertEqual((kept["status"], kept["channel"], kept["text"]), ("archived", "", "in shop"), "it can still be read")

    def test_an_agent_lists_the_rules_of_the_channel(self):
        with patch.object(mcp_bridge, "rules", self.rules), patch.object(mcp_bridge, "shared_destination", return_value=False):
            said = mcp_bridge.chat_rules("list", "", channel="shop")
        self.assertIn("in shop", said)
        self.assertIn("everywhere", said)
        self.assertNotIn("in general", said)


if __name__ == "__main__":
    unittest.main()
