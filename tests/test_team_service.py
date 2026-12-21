import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from wingsdesk.team import service as team_service


class TeamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "room.db"
        self.app = team_service.create_app(self.db, "Test", "Raj")
        self.host = self.client(self.app.state.owner_token)
        self.public = self.client()

    def client(self, token=None):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="https://test",
                                   headers={"Authorization": f"Bearer {token}"} if token else {})
        self.addAsyncCleanup(client.aclose)
        return client

    async def invite(self):
        return (await self.host.post("/invites")).json()["invite"]

    async def join(self):
        response = await self.public.post("/join", json={"invite": await self.invite(), "name": "Maya"})
        return self.client(response.json()["token"])

    async def test_invite_race_expiry(self):
        self.assertEqual((await self.public.get("/info")).json(), {"room": "Test"})
        self.assertEqual((await self.public.get("/sync")).status_code, 401)
        code = await self.invite()
        with patch.object(team_service, "INVITE_SECONDS", 0):
            expired = await self.invite()
        self.assertEqual((await self.public.post("/join", json={"invite": expired, "name": "M"})).status_code, 403)
        self.assertEqual((await self.public.post("/join", json={"invite": code, "name": "raj"})).status_code, 409)
        responses = await asyncio.gather(*(self.public.post("/join", json={"invite": code, "name": n})
                                           for n in ["Maya", "Alice"]))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 403])
        member = next(r.json() for r in responses if r.status_code == 200)
        for secret in [code, member["token"], self.app.state.owner_token]:
            self.assertNotIn(secret.encode(), self.db.read_bytes())

    async def test_concurrent_messages_keep_separate_results_and_page_order(self):
        def send(client, key, text):
            return client.post("/messages", json={"client_id": key, "text": text})
        await send(self.host, "existing", "unchanged")
        replies = await asyncio.gather(
            send(self.public, "no-auth", "private"),
            send(self.host, "existing", "conflict"),
            send(self.host, "blank", " "),
            *(send(self.host, str(i), str(i)) for i in range(105)))
        self.assertEqual([r.status_code for r in replies[:3]], [401, 409, 422])
        self.assertTrue(all(r.status_code == 200 for r in replies[3:]))
        first = (await self.host.get("/sync")).json()
        self.assertTrue(first["more"])
        second = (await self.host.get("/sync", params={"since": first["messages"][-1]["id"]})).json()
        rows = first["messages"] + second["messages"]
        self.assertEqual(len(rows), 106)
        self.assertEqual({row["text"] for row in rows}, {"unchanged", *map(str, range(105))})
        self.assertEqual([row["id"] for row in rows], sorted(set(row["id"] for row in rows)))

    async def test_resume(self):
        user = await self.join()
        msg = dict(text="@all /stop", client_id="one")
        self.assertEqual((await user.post("/messages", json=dict(msg, name="Raj"))).status_code, 422)
        first = (await user.post("/messages", json=msg)).json()
        self.assertEqual(first["name"], "Maya")
        self.assertEqual((await user.post("/messages", json=msg)).json(), first)
        self.assertEqual((await user.post("/messages", json=dict(msg, text="changed"))).status_code, 409)
        second = (await self.host.post("/messages", json=msg)).json()
        self.app = team_service.create_app(self.db)
        host = self.client(self.host.headers["authorization"].split()[1])
        with patch.object(team_service, "PAGE", 1):
            result = (await host.get("/sync")).json()
            self.assertTrue(result["more"])
            self.assertEqual(result["messages"], [first])
            self.assertEqual((await host.get("/sync", params={"since":first["id"]})).json()["messages"], [second])

    async def test_restart_does_not_republish_old_agent_grants(self):
        user = await self.join()
        await user.put("/agents", json={"agents": ["codex"]})
        self.app = team_service.create_app(self.db)
        resumed = self.client(user.headers["authorization"].split()[1])
        roster = (await resumed.get("/sync")).json()["members"]
        self.assertFalse(any(m["agents"] for m in roster))

    async def test_presence_and_revoke(self):
        user = await self.join()
        self.assertEqual((await user.post("/invites")).status_code, 403)
        mid = (await user.get("/sync")).json()["member_id"]
        self.assertEqual((await user.put("/agents", json={"agents":["codex"]})).status_code, 200)
        def handles(response):
            return {m["member_id"]: m["agents"] for m in response.json()["members"]}
        self.assertEqual(handles(await self.host.get("/sync"))[mid], ["codex"])
        pending = asyncio.create_task(user.get("/sync?wait=10"))
        await asyncio.sleep(.05)
        self.assertEqual((await self.host.post("/revoke", json={"member_id": mid})).status_code, 200)
        self.assertEqual((await asyncio.wait_for(pending, 2)).status_code, 401)
        self.assertNotIn(mid, handles(await self.host.get("/sync")))
        self.assertEqual((await user.put("/agents", json={"agents":[]})).status_code, 401)

    async def test_revoke_with_concurrent_snapshots_and_publish(self):
        user = await self.join()
        mid = (await user.get("/sync")).json()["member_id"]
        self.assertFalse(self.app.state.published)
        await user.put("/agents", json={"agents": ["codex"]})
        self.assertIn(mid, self.app.state.published)
        responses = await asyncio.gather(
            *(user.get("/sync") for _ in range(4)),
            self.host.post("/revoke", json={"member_id": mid}),
            *(user.put("/agents", json={"agents": ["codex"]}) for _ in range(4)))
        self.assertEqual(responses[4].status_code, 200)
        self.assertTrue(all(r.status_code in (200, 401) for r in responses))
        self.assertFalse(self.app.state.published)
        self.assertEqual((await user.get("/sync")).status_code, 401)
        replacement = await self.join()
        self.assertNotEqual((await replacement.get("/sync")).json()["member_id"], mid)
        self.assertFalse(self.app.state.published)

    async def test_presence_expiration_unpublish_and_leave(self):
        user = await self.join()
        mid = (await user.get("/sync")).json()["member_id"]
        await user.put("/agents", json={"agents": ["codex"]})
        self.app.state.published[mid] -= 91
        roster = (await user.get("/sync")).json()["members"]
        self.assertFalse(any(m["agents"] for m in roster))
        self.assertFalse(self.app.state.published)
        await user.put("/agents", json={"agents": ["codex"]})
        await user.put("/agents", json={"agents": []})
        self.assertFalse(self.app.state.published)
        await user.put("/agents", json={"agents": ["codex"]})
        self.assertEqual((await user.post("/leave")).status_code, 200)
        self.assertFalse(self.app.state.published)

    async def test_people_change_between_polls_returns_at_once(self):
        user = await self.join()
        mid = (await user.get("/sync")).json()["member_id"]
        async def poll(people, wait=10):
            return (await asyncio.wait_for(self.host.get(
                "/sync", params={"wait": wait, "people": people}), 2)).json()
        seen = (await self.host.get("/sync")).json()["people"]
        for change in (lambda: user.put("/agents", json={"agents": ["codex"]}),
                       lambda: self.host.post("/revoke", json={"member_id": mid}), self.join):
            await change()
            reply = await poll(seen)
            self.assertNotEqual(reply["people"], seen)
            seen = reply["people"]
            # The new version waits again, so a client cannot spin.
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(self.host.get("/sync", params={"wait": 10, "people": seen}), .2)
        self.app = team_service.create_app(self.db)
        self.host = self.client(self.host.headers["authorization"].split()[1])
        self.assertNotEqual((await poll(seen))["people"], seen)

    async def test_old_client_without_people_version_still_waits_and_wakes(self):
        user = await self.join()
        pending = asyncio.create_task(self.host.get("/sync?wait=10"))
        await asyncio.sleep(.2)
        self.assertFalse(pending.done())
        await user.put("/agents", json={"agents": ["codex"]})
        roster = (await asyncio.wait_for(pending, 2)).json()["members"]
        self.assertIn(["codex"], [m["agents"] for m in roster])
