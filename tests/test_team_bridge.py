import asyncio
from contextlib import AsyncExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
import httpx

from wingsdesk.team.bridge import install
from wingsdesk.team.credentials import CredentialStore
import ssl
from wingsdesk.team import host as team_host
from wingsdesk.team.service import create_app


class Network(httpx.ASGITransport):
    """The team service, or the failure or answer set in `fault`."""
    fault = None

    async def handle_async_request(self, request):
        if isinstance(self.fault, Exception):
            raise self.fault
        return self.fault or await super().handle_async_request(request)


class Collaboration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(Path, "home", return_value=self.root))
        self.stack.enter_context(patch.object(team_host, "DEFAULT_DIR", self.root / "own-team"))
        self.host = create_app(self.root / "team.db")
        self.network = Network(app=self.host)
        self.instance = dict(identity_id="123", state="active", label="Local Codex")
        self.owner = await self.desktop("owner")
        self.member = await self.desktop("member")

    async def desktop(self, scope):
        app = FastAPI()
        install(app, lambda r: r.headers.get("x-session-token") == scope,
                lambda: ({"codex": self.instance}, {"codex": {"available": True}}),
                lambda: self.root / scope, transport=self.network)
        await self.stack.enter_async_context(app.router.lifespan_context(app))
        return await self.stack.enter_async_context(httpx.AsyncClient(
            base_url="http://desktop/api/team/", transport=httpx.ASGITransport(app=app),
            headers={"x-session-token": scope}))

    async def test_two_desktops(self):
        result = await self.owner.post("host", json={"token": self.host.state.owner_token})
        self.assertTrue(result.json()["owner"])
        invite = (await self.owner.post("invites")).json()["invite"]
        self.assertIn("#", invite)
        preview = await self.member.post("join/preview", json={"invite": invite})
        self.assertEqual(preview.json()["room"]["name"], "Team")
        join = await self.member.post("join", json={"invite": invite, "name": "Raj"})
        self.assertNotIn("token", join.json())
        mid = join.json()["member_id"]
        self.assertFalse((await self.member.get("agents")).json()["agents"][0]["shared"])
        share = await self.member.put("agents", json={"agents": ["codex"]})
        self.assertTrue(share.json()["agents"][0]["shared"])
        roster = (await self.owner.get("sync")).json()["members"]
        self.assertEqual(next(m for m in roster if m["member_id"] == mid)["agents"], ["codex"])
        self.instance["identity_id"] = "replacement"
        await self.member.get("sync")
        self.assertFalse((await self.member.get("agents")).json()["agents"][0]["shared"])
        poll = asyncio.create_task(self.owner.get("sync?wait=3"))
        await asyncio.sleep(0.05)
        data = {"client_id": "1", "text": "@all hello", "name": "Host"}
        sent = await self.member.post("messages", json=data)
        self.assertEqual(sent.json()["name"], "Raj")
        self.assertEqual((await asyncio.wait_for(poll, 2)).json()["messages"], [sent.json()])
        self.assertEqual((await self.member.post("messages", json=data)).json(), sent.json())
        resumed = await self.desktop("member")
        self.assertEqual((await resumed.get("sync?since=1")).json()["messages"], [])
        self.assertEqual((await self.member.post("invites")).status_code, 403)
        await self.owner.post("revoke", json={"member_id": mid})
        self.assertEqual((await self.member.get("sync")).status_code, 401)
        self.assertTrue((await self.member.post("leave")).json()["ok"])
        self.assertEqual((await self.member.get("sync")).status_code, 409)

    async def test_leave_wakes_roster_and_frees_name(self):
        await self.owner.post("host", json={"token": self.host.state.owner_token})
        async def join():
            invite = (await self.owner.post("invites")).json()["invite"]
            return (await self.member.post("join", json={"invite": invite, "name": "Raj"})).json()["member_id"]
        mid = await join()
        poll = asyncio.create_task(self.owner.get("sync?wait=4"))
        await asyncio.sleep(.1)
        self.assertEqual((await self.member.post("leave")).status_code, 200)
        roster = (await asyncio.wait_for(poll, 2)).json()["members"]
        self.assertNotIn(mid, [m["member_id"] for m in roster])
        self.assertNotEqual(await join(), mid)
        self.assertEqual((await self.owner.post("leave")).status_code, 200)
        result = await self.owner.post("host", json={"token": self.host.state.owner_token})
        self.assertTrue(result.json()["owner"])

    async def test_private_boundary(self):
        for url in ("http://remote", "https://user@remote", "https://remote/path",
                    "https://remote?query", "file:///tmp", "http://127.0.0.1.evil"):
            response = await self.member.post("join/preview", json={"invite": url + "#code"})
            self.assertEqual(response.status_code, 400)
        response = await self.member.get("agents", headers={"x-session-token": "wrong"})
        self.assertEqual(response.status_code, 403)

    def saved(self, scope):
        return CredentialStore(str((self.root / scope).resolve())).read()

    async def join_member(self):
        await self.owner.post("host", json={"token": self.host.state.owner_token})
        invite = (await self.owner.post("invites")).json()["invite"]
        return await self.member.post("join", json={"invite": invite, "name": "Raj"})

    async def test_forget_unreachable_team_only_after_second_confirmation(self):
        await self.join_member()
        for fresh in (False, True):  # Also after WingsDesk was restarted while the team is gone.
            if fresh:
                self.member = await self.desktop("member")
            self.network.fault = httpx.ConnectTimeout("gone") if fresh else httpx.ConnectError("gone")
            for body in (None, {}, {"forget": "yes"}):
                reply = await self.member.post("leave", json=body)
                self.assertEqual((reply.status_code, reply.json()["unreachable"]), (502, True))
                self.assertTrue(self.saved("member"))
        self.assertEqual((await self.member.post("leave", json={"forget": True})).json(), {"ok": True})
        self.assertIsNone(self.saved("member"))
        self.network.fault = None
        self.assertEqual((await self.member.get("sync")).status_code, 409)
        self.assertEqual(len((await self.owner.get("sync")).json()["members"]), 2)

    async def test_an_answer_or_failed_identity_check_is_not_a_gone_team(self):
        await self.join_member()
        untrusted = httpx.ConnectError("certificate")
        untrusted.__cause__ = ssl.SSLCertVerificationError("untrusted")
        for fault in (untrusted, httpx.RemoteProtocolError("bad answer"), httpx.Response(403, json={}),
                      httpx.Response(503, json={}), httpx.Response(302, headers={"location": "https://other"}),
                      httpx.Response(200, text="not a team")):
            self.network.fault = fault
            reply = await self.member.post("leave", json={"forget": True})
            self.assertGreaterEqual(reply.status_code, 400)
            self.assertNotIn("unreachable", reply.json())
            self.assertTrue(self.saved("member"))

    async def test_owner_cannot_forget_own_team(self):
        own = team_host.owner_token(team_host.DEFAULT_DIR)
        self.network.app = create_app(self.root / "own.db", owner_token=own)
        await self.owner.post("host", json={"token": own})
        self.network.fault = httpx.ConnectError("gone")
        for desktop in (self.owner, await self.desktop("owner")):
            reply = await desktop.post("leave", json={"forget": True})
            self.assertEqual(reply.status_code, 502)
            self.assertNotIn("unreachable", reply.json())
            self.assertEqual(self.saved("owner")["token"], own)

    async def test_people_version_passes_through(self):
        await self.join_member()
        seen = (await self.owner.get("sync")).json()["people"]
        await self.member.get("agents")
        self.assertEqual((await self.member.put("agents", json={"agents": ["codex"]})).status_code, 200)
        reply = await asyncio.wait_for(self.owner.get("sync", params={"wait": 10, "people": seen}), 2)
        self.assertIn(["codex"], [m["agents"] for m in reply.json()["members"]])
