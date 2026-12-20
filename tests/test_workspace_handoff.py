"""A different member cannot borrow the requester's rights through their agent."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tests import test_workspace_tags
from wingsdesk.server import mcp_bridge as bridge, state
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
