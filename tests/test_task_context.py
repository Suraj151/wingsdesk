"""One authenticated prompt at a time, across private, hosted and joined channels."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wingsdesk.server import mcp_bridge as bridge, state, workspaces
from wingsdesk.server.task_context import describe


class TaskContext(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = {"server": {"data_dir": str(self.root)}}
        self.inst = dict(name="codex")
        self.skills = Mock()
        self.skills.for_channel.return_value = [dict(name="review", body="secret")]
        self.enterContext(patch.multiple(state, config=self.config, sharing=None,
            skills=self.skills, room_settings={"username": "Alice"}))

    def test_names_without_paths_or_skill_contents(self):
        self.assertFalse(workspaces.local_prompt_names(self.config, "one"))
        self.assertFalse(list(self.root.iterdir()))
        workspaces.local(self.config, "one", "shop")
        workspaces.local(self.config, "two", "private")
        info = describe(self.inst, "one", 0, None)
        self.assertEqual(info, dict(agent="codex", owner="Alice", skills=["review"], workspaces=["shop"]))
        self.skills.for_channel.assert_called_once_with("one", active_only=True)
        self.assertNotIn(str(self.root), json.dumps(info))

    def test_job_and_reply_must_match_channel(self):
        jobs, store = Mock(), Mock()
        jobs.get.return_value = dict(channel="two", title="hidden")
        parent = dict(id=1, channel="two", sender="Alice", text="hidden", type="chat")
        store.get_by_id.return_value = parent
        waiting = dict(messages='[{"id": 2, "reply_to": 1}]')
        with patch.multiple(bridge, jobs=jobs, store=store), patch.object(bridge, "_by_person", return_value=True):
            self.assertNotIn("job", describe(self.inst, "one", 7, None))
            self.assertNotIn("reply_to", describe(self.inst, "one", 0, None, waiting))
            parent.update(channel="one", text="parent")
            self.assertEqual(describe(self.inst, "one", 0, None, waiting)["reply_to"], [1, "Alice", "parent"])
            parent.update(deleted=True)
            self.assertNotIn("reply_to", describe(self.inst, "one", 0, None, waiting))

    def test_host_and_member_have_no_private_context(self):
        host = SimpleNamespace(owner="Alice", rooms={"one":"id"}, selection=Mock(includes=lambda *a: True))
        with patch.object(state, "sharing", host):
            self.assertEqual(describe(self.inst, "one", 0, "id", shared_names=["shop","../secret",None]),
                             dict(agent="Alice/codex", host="Alice", team_workspaces=["shop"]))
            names = ["Alice/codex", "Alice/helper", "../bad", "Ben/agent", "private", None, "past/limit"]
            self.assertEqual(describe(self.inst, "one", 0, "id", team=names)["team"], ["Alice/helper", "Ben/agent"])
            self.assertEqual(describe(self.inst, "one", 0, "old", team=names), {})
        member = SimpleNamespace(channel_id="id", name="Ben", owner="Alice")
        with patch("wingsdesk.server.routes.shared.guest", Mock(current=lambda key: member)):
            self.assertEqual(describe(self.inst, "shared-one", 8, "id"), dict(agent="Ben/codex", host="Alice"))
            self.assertEqual(describe(self.inst, "shared-one", 8, "old"), {})
        self.skills.for_channel.assert_not_called()

    def test_removed_agent(self):
        state.room_settings["channel_agents"] = {"one": ["claude"]}
        self.assertEqual(describe(self.inst, "one", 0, None), {})
        self.skills.for_channel.assert_not_called()
