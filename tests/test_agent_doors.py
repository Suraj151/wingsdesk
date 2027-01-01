"""Presence and sign-off belong to the agent itself."""
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.server import mcp_bridge, state
from wingsdesk.server.routes import agents


class Doors(unittest.TestCase):
    """The two calls that need no page: only for an agent with its own token, or anybody on this computer could fill the
    app's memory with names, or show somebody as present."""
    def test_presence_and_sign_off_need_the_agents_own_token(self):
        app = FastAPI()
        app.include_router(agents.routes)
        known = dict(name="codex", state="active")
        registry = Mock(resolve_token=lambda t: known if t == "right" else None, is_agent_family=lambda n: n == "codex", deregister=Mock(return_value={}),
                        resolve_name=lambda n: n, get_instance=lambda n: known if n == "codex" else None, get_family_instance=lambda n: None)
        with patch.object(state, "registry", registry), patch.multiple(mcp_bridge, _presence={}, _activity={}), \
                patch.object(agents, "broadcast_status", AsyncMock()):
            page = TestClient(app)
            for name in ("stranger", "codex", "x" * 4000):
                for path in ("heartbeat", "deregister"):
                    self.assertEqual(page.post(f"/api/{path}/{name}", json={"active": True}).status_code, 403, (path, name[:9]))
            self.assertEqual((mcp_bridge._presence, mcp_bridge._activity), ({}, {}))
            registry.deregister.assert_not_called()
            mine = {"authorization": "Bearer right"}
            self.assertEqual(page.post("/api/heartbeat/codex", json={}, headers=mine).json()["name"], "codex")
            self.assertEqual(page.post("/api/heartbeat/codex", json={}, headers={"authorization": "Bearer old"}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
