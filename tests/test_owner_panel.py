"""Synthetic in-memory broker tests. No CLI or production endpoint involved."""
import asyncio
import unittest
import httpx
from wingsdesk.approvals.owner_panel import create_panel, ORIGIN


class OwnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_panel("test-pair", 2)), base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)
        self.body = dict(provider="codex", tool="Mock", detail="Synthetic action only",
                         request_id="stub")
        self.headers = {"Origin": ORIGIN}

    async def pair(self):
        r = await self.client.post("/pair", json={"code":"test-pair"}, headers=self.headers)
        self.headers["x-owner"] = r.json()["owner"]

    async def test_fail_closed(self):
        self.assertEqual((await self.client.get("/pending")).status_code, 403)
        self.assertEqual((await self.client.post("/request", json=self.body)).json()["decision"], "defer")
        self.assertEqual((await self.client.post("/pair", json={"code":"test-pair"})).status_code, 403)
        await self.pair()
        self.assertEqual((await self.client.post("/pair", json={"code":"test-pair"}, headers=self.headers)).status_code, 403)
        self.assertEqual((await self.client.post("/request", json=self.body, headers=self.headers)).status_code, 403)
        self.assertEqual((await self.client.post("/decide", json={"id":"old"}, headers=self.headers)).status_code, 409)

    async def test_single_use(self):
        await self.pair()
        for choice in ("deny", "defer", "allow"):
            task = asyncio.create_task(self.client.post("/request", json=self.body))
            for _ in range(25):
                await asyncio.sleep(.01)
                records = (await self.client.get("/pending", headers=self.headers)).json()
                if records:
                    break
            self.assertEqual(len(records), 1)
            decision = dict(id=records[0]["id"], decision=choice,
                            feedback="Revise" if choice=="deny" else "")
            self.assertEqual((await self.client.post("/decide", json=decision)).status_code,403)
            self.assertEqual((await self.client.post("/decide", json=decision, headers=self.headers)).status_code,200)
            self.assertEqual((await task).json()["decision"], choice)
            self.assertEqual((await self.client.post("/decide", json=decision, headers=self.headers)).status_code,409)
