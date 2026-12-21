import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch
from fastapi import HTTPException

from tests import test_channel_work, test_reviews
from wingsdesk.server import changes, mcp_bridge, reviews, state, workspaces as ws
from wingsdesk.server.routes import overview


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        fixture = test_reviews.Reviews()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.config = fixture.f.config
        self.folder = ws.directory(self.config)
        self.entry = ws.local(self.config, "general", "Simulator")[0]

    def test_lookup(self):
        with self.assertRaises(HTTPException):
            ws.local(self.config, "general", "SIMULATOR")
        with self.assertRaises(HTTPException):
            ws.local(self.config, "general", "../other")
        self.assertEqual(ws.local(self.config, "other"), [])
        self.assertEqual(ws.resolve([self.entry], "#simulator"), self.entry)
        self.assertEqual(ws.resolve([self.entry], ""), self.entry)
        self.assertEqual(ws.resolve([self.entry], self.entry["id"]), self.entry)
        with self.assertRaises(changes.ChangesError):
            ws.resolve([self.entry], "sim")
        with self.assertRaises(changes.ChangesError):
            ws.resolve([self.entry, self.entry], "Simulator")

    def test_changes(self):
        f = self.fixture
        request = Mock(headers={"x-session-token":"test"})
        request.is_disconnected = AsyncMock(return_value=False)
        request.client.host = "127.0.0.1"
        def view(**args):
            return asyncio.run(overview.folder_changes(request, workspace=self.entry["id"], channel="general", **args))
        with patch.multiple(state, config=self.config, session_token="test", sharing=None,
                            room_settings={"channels":["general"]}, registry=Mock(get_all=lambda: {})):
            self.assertEqual(view().status_code, 409)
            ws.link(self.folder, self.entry["link_id"], f.f.root)
            self.assertEqual(json.loads(view().body)["agent"], self.entry["id"])
            self.assertIn("+after", json.loads(view(path="script").body)["diff"])
            self.assertEqual(json.loads(view(status=True).body)["unstaged"], 1)
            self.assertEqual(json.loads(view(scope="staged").body)["files"], [])
            self.assertEqual(view(agent="a").status_code, 400)
            self.assertEqual(view(path="../private").status_code, 404)

    def test_mcp(self):
        f = self.fixture
        ctx = Mock()
        ctx.request_context.request.headers = {"authorization": "Bearer test"}
        registry = Mock(get_all=lambda: f.f.instances)
        registry.resolve_token.return_value = dict(name="a")
        def invoke(value):
            return asyncio.run(mcp_bridge.chat_show_changes(ctx=ctx, workspace=value, **f.tool))
        with patch.object(mcp_bridge, "registry", registry), patch.object(mcp_bridge, "config", self.config):
            self.assertIn("no folder", invoke("Simulator"))
            ws.link(self.folder, self.entry["link_id"], f.f.root)
            ws.local(self.config, "general", "Simulator2")
            self.assertIn("#Simulator2", invoke(""))
            self.assertIn("Error", invoke("unknown"))
            for value in ("Simulator", self.entry["id"]):
                self.assertIn("saved", invoke(value))
            card = reviews.cards(self.config, "general")[0]
            self.assertEqual(card["workspace"]["id"], self.entry["id"])
            detail = reviews.get(*f.args, card["id"])
            self.assertNotIn(self.entry["link_id"], json.dumps(detail))
            ws.link(self.folder, self.entry["link_id"], None)
            with self.assertRaises(changes.ChangesError):
                reviews.get(*f.args, card["id"])


class WorkspaceSharing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fx = test_channel_work.Work()
        self.fx.addAsyncCleanup = self.addAsyncCleanup
        self.fx.enterAsyncContext = self.enterAsyncContext
        self.fx.enterContext = self.enterContext
        await self.fx.asyncSetUp()
        self.fx.client._transport.app.include_router(overview.routes)
        self.fx.client.base_url = "http://localhost/"

    async def test_shared(self):
        client = self.fx.client
        def url(channel):
            return "/api/workspaces?channel=" + channel
        reply = await client.post(url(self.fx.key), json={"name":"Board", "folder":"/private"})
        self.assertEqual(reply.status_code, 409, "a path from the page is never used")
        reply = await client.post(url(self.fx.key), json={"name":"Board"})
        self.assertEqual(reply.status_code, 200, reply.text)
        guest = reply.json()
        ws.link(self.fx.root, guest["link_id"], self.fx.root)
        host = (await client.get(url("alpha"))).json()["workspaces"][0]
        self.assertEqual(host["id"], guest["id"])
        self.assertNotEqual(host["link_id"], guest["link_id"])
        self.assertFalse(host["linked"])
        self.assertTrue((await client.get(url(self.fx.key))).json()["workspaces"][0]["linked"])
        self.assertEqual((await client.get(url("beta"))).json()["workspaces"], [])
        self.assertEqual((await client.get(url("alpha"),headers={"x-session-token":"bad"})).status_code,403)
        # "All workspaces" also has those of the other channels, each with its channel and this computer's own folder.
        async def elsewhere(channel):
            rows = (await client.get("/api/workspaces/elsewhere?channel=" + channel)).json()["workspaces"]
            return [(r["channel"], r["name"], r["linked"]) for r in rows]
        with patch.object(test_channel_work.shared, "guest", self.fx.guest):
            self.assertEqual(await elsewhere("beta"), [("alpha", "Board", False), (self.fx.key, "Board", True)])
            self.assertEqual(await elsewhere("alpha"), [(self.fx.key, "Board", True)], "not those of the open channel")
            self.assertEqual((await client.get("/api/workspaces/elsewhere?channel=beta", headers={"x-session-token": "bad"})).status_code, 403)
            real = ws.entries
            async def away(channel, new=None):
                if channel == self.fx.key:
                    raise HTTPException(503, "The host is away")
                return await real(channel, new)
            with patch.object(ws, "entries", away):
                self.assertEqual(await elsewhere("beta"), [("alpha", "Board", False)], "a host who is away does not hide the others")
        remote = await self.fx.m.link.call("POST", "/work", dict(method="GET", path="workspaces", data={}))
        self.assertEqual(remote["result"], [dict(id=guest["id"], name="Board", copies=[])])
        result = await client.delete("/api/workspaces/" + guest["id"] + "/link?channel=" + self.fx.key)
        self.assertEqual(result.status_code, 200)
        self.assertFalse((await client.get(url(self.fx.key))).json()["workspaces"][0]["linked"])
