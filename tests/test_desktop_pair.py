import asyncio
import unittest
from unittest.mock import AsyncMock, patch
import httpx
from wingsdesk.approvals.setup import action
from wingsdesk.approvals.owner_panel import ORIGIN, create_panel, desktop_auth


class DesktopTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.auth = AsyncMock(return_value=True)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_panel("unused", authenticate=self.auth)), base_url=ORIGIN,
            headers={"Origin": ORIGIN})
        self.addAsyncCleanup(self.client.aclose)

    async def pair(self):
        return await self.client.post("/pair-desktop", json={"pair": True})

    async def test_cancel_and_cooldown(self):
        self.auth.return_value = False
        self.assertEqual((await self.pair()).status_code, 403)
        blocked = await self.pair()
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json()["reason"], "cooldown")
        self.assertTrue(1 <= blocked.json()["seconds"] <= 10)
        self.assertEqual((await self.client.get("/pending")).status_code, 403)
        self.auth.assert_awaited_once()

    async def test_origin_and_pin_disabled(self):
        self.assertTrue((await self.client.get("/pair-mode")).json()["desktop"])
        self.assertEqual((await self.client.post("/pair", json={"code":"unused"})).status_code, 403)
        self.client.headers["Origin"] = "http://127.0.0.1:8300"
        self.assertEqual((await self.pair()).status_code, 403)
        self.auth.assert_not_called()

    async def test_overlap_and_expiry(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def confirm():
            entered.set()
            await release.wait()
            return True
        self.auth.side_effect = confirm
        task = asyncio.create_task(self.pair())
        await asyncio.wait_for(entered.wait(), 2)
        self.assertEqual((await self.pair()).status_code, 429)
        self.assertEqual((await self.client.get("/pair-mode")).json()["reason"], "prompt")
        release.set()
        self.client.headers["X-Owner"] = (await task).json()["owner"]
        self.assertEqual((await self.client.get("/pending")).status_code, 200)
        with patch("wingsdesk.approvals.owner_panel.time") as clock:
            clock.monotonic.return_value = 10**12
            self.assertEqual((await self.client.get("/pending")).status_code, 403)

    async def test_pending_blocks_without_exposing_or_replacing_request(self):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_panel(None, timeout=1, authenticate=self.auth)), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)
        origin = {"Origin": ORIGIN}
        response = await client.post("/pair-desktop", json={"pair":True}, headers=origin)
        owner = response.json()["owner"]
        task = asyncio.create_task(client.post("/request", json={
            "provider":"codex", "tool":"synthetic", "detail":"private"}))
        for _ in range(50):
            mode = (await client.get("/pair-mode")).json()
            if mode.get("reason") == "request":
                break
            await asyncio.sleep(.01)
        self.assertTrue(1 <= mode.pop("seconds") <= 30)
        self.assertEqual(mode, {"desktop":True, "reason":"request"})
        result = await client.post("/pair-desktop", json={"pair":True}, headers=origin)
        self.assertEqual(result.status_code, 429)
        self.assertEqual(result.json()["reason"], "request")
        self.auth.assert_awaited_once()
        self.assertEqual((await task).json(), {"decision":"defer"})
        self.assertEqual((await client.get("/pending", headers={"X-Owner":owner})).status_code, 200)
        with patch("wingsdesk.approvals.owner_panel.time") as clock:
            clock.monotonic.return_value = 10**12
            self.assertNotIn("reason", (await client.get("/pair-mode")).json())

    async def test_recover_after_missing_checkins(self):
        import time
        with patch("wingsdesk.approvals.owner_panel.time", wraps=time) as clock:
            start = time.monotonic()
            clock.monotonic.return_value = start
            old = {"X-Owner": (await self.pair()).json()["owner"]}
            hook = httpx.AsyncClient(transport=self.client._transport, base_url=ORIGIN)
            self.addAsyncCleanup(hook.aclose)
            task = asyncio.create_task(hook.post("/request", json={
                "provider":"codex", "tool":"synthetic", "detail":"sample"}))
            for _ in range(50):
                records = (await self.client.get("/pending", headers=old)).json()
                if records:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(len(records), 1)
            clock.monotonic.return_value = start + 29
            self.assertEqual((await self.pair()).status_code, 429)
            self.auth.assert_awaited_once()
            clock.monotonic.return_value = start + 31
            self.auth.return_value = False
            self.assertEqual((await self.pair()).status_code, 403)
            self.assertFalse(task.done())
            async def resume():
                self.assertEqual((await self.client.get("/pending", headers=old)).json(), records)
                return True
            self.auth.side_effect = resume
            clock.monotonic.return_value = start + 42
            self.assertEqual((await self.pair()).status_code, 403)
            clock.monotonic.return_value = start + 71
            self.assertEqual((await self.pair()).status_code, 429)
            clock.monotonic.return_value = start + 73
            self.auth.side_effect = None
            self.auth.return_value = True
            new = {"X-Owner": (await self.pair()).json()["owner"]}
            self.assertEqual(self.auth.await_count, 4)
            self.assertNotEqual(new, old)
            self.assertEqual((await self.client.get("/pending", headers=old)).status_code, 403)
            answer = {"id": records[0]["id"], "decision":"deny"}
            self.assertEqual((await self.client.post("/decide", headers=old, json=answer)).status_code, 403)
            self.assertEqual((await self.client.get("/pending", headers=new)).json(), records)
            self.assertFalse(task.done())
            self.assertEqual((await self.client.post("/decide", headers=new, json=answer)).status_code, 200)
            self.assertEqual((await asyncio.wait_for(task, 2)).json()["decision"], "deny")

    async def test_depart_reload_recover(self):
        import time
        with patch("wingsdesk.approvals.owner_panel.time", wraps=time) as clock:
            start = time.monotonic()
            clock.monotonic.return_value = start
            old = {"X-Owner": (await self.pair()).json()["owner"]}
            hook = httpx.AsyncClient(transport=self.client._transport, base_url=ORIGIN)
            self.addAsyncCleanup(hook.aclose)
            body = {"provider":"codex", "tool":"synthetic", "detail":"sample"}
            task = asyncio.create_task(hook.post("/request", json=body))
            for _ in range(50):
                records = (await self.client.get("/pending", headers=old)).json()
                if records:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(len(records), 1)
            clock.monotonic.return_value = start + 12
            self.assertEqual((await self.client.post("/depart", json={})).status_code, 403)
            self.assertEqual((await self.client.get("/pair-mode")).json()["reason"], "request")
            self.assertEqual((await self.client.post("/depart", headers=old, json={})).status_code, 204)
            self.assertEqual((await hook.post("/request", json=body)).json()["decision"], "defer")
            self.assertEqual((await self.client.get("/pending", headers=old)).json(), records)
            self.assertEqual((await self.pair()).status_code, 429)
            await self.client.post("/depart", headers=old, json={})
            new = {"X-Owner": (await self.pair()).json()["owner"]}
            self.assertEqual((await self.client.post("/depart", headers=old, json={})).status_code, 403)
            self.assertEqual((await self.client.get("/pending", headers=new)).json(), records)
            self.assertFalse(task.done())
            await self.client.post("/decide", headers=new, json={"id":records[0]["id"],"decision":"deny"})
            self.assertEqual((await asyncio.wait_for(task, 2)).json()["decision"], "deny")
            clock.monotonic.return_value = start + 43
            self.assertEqual((await hook.post("/request", json=body)).json()["decision"], "defer")

    async def test_browser_cannot_pair_or_use_a_session(self):
        import hmac
        secret = b"x" * 32
        app = create_panel(None, key=secret, authenticate=self.auth)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=ORIGIN, headers={"Origin":ORIGIN}) as client:
            for path in ("/", "/?desktop=1", "/assets/owner.js", "/pair-mode", "/pending"):
                r = await client.get(path)
                self.assertEqual(r.status_code, 403)
                self.assertIn("desktop app", r.text)
            for path in ("/pair", "/pair-desktop", "/depart", "/decide", "/request"):
                self.assertEqual((await client.post(path, json={"pair":True})).status_code, 403)
            proof = "X-WingsDesk-Owner-App"
            self.assertEqual((await client.post("/pair-desktop", json={"pair":True},
                                                headers={proof:"wrong"})).status_code, 403)
            self.auth.assert_not_awaited()
            native = {proof:hmac.digest(secret, b"WingsDesk desktop owner v1", "sha256").hex()}
            r = await client.post("/pair-desktop", headers=native, json={"pair":True})
            self.auth.assert_awaited_once()
            owner = {"X-Owner":r.json()["owner"]}
            self.assertEqual((await client.get("/pending", headers=owner)).status_code, 403)
            self.assertEqual((await client.get("/pending", headers=native | owner)).status_code, 200)
            self.assertEqual((await client.post("/decide", headers=owner, json={})).status_code, 403)

    async def test_system_rejection(self):
        with patch("wingsdesk.approvals.owner_panel.asyncio.create_subprocess_exec", new_callable=AsyncMock) as launch:
            launch.return_value.wait.return_value = 1
            self.assertFalse(await desktop_auth())
            self.assertEqual(launch.call_args.args[:3], ("/usr/bin/pkcheck", "--action-id", action()))


class HeldBeforePairingTests(unittest.IsolatedAsyncioTestCase):
    """A request that arrives while an open desktop is not yet paired waits for pairing.

    Contract (owner_panel): only the native app (owner-app proof) can announce standby, via
    GET /pair-mode with X-Pair-Standby: 1, and it sees only a count. The announcement lasts 12 s.
    Without a fresh announcement an unpaired panel defers at once. A held request is decided only
    by the session paired afterwards, and still defers to the terminal at its deadline.
    """

    SECRET = b"k" * 32
    DETAIL = "rm -rf build/held-request-sample"

    async def asyncSetUp(self):
        import hmac
        self.hmac = hmac
        self.auth = AsyncMock(return_value=True)
        self.timeout = 300

    def panel(self, timeout=300):
        app = create_panel(None, timeout=timeout, key=self.SECRET, authenticate=self.auth)
        transport = httpx.ASGITransport(app=app)
        proof = self.hmac.digest(self.SECRET, b"WingsDesk desktop owner v1", "sha256").hex()
        desk = httpx.AsyncClient(transport=transport, base_url=ORIGIN,
                                 headers={"Origin": ORIGIN, "X-WingsDesk-Owner-App": proof})
        hook = httpx.AsyncClient(transport=transport, base_url=ORIGIN)
        self.addAsyncCleanup(desk.aclose)
        self.addAsyncCleanup(hook.aclose)
        return desk, hook

    def signed(self, hook, body):
        import json, secrets
        raw = json.dumps(body).encode()
        nonce = secrets.token_hex(24)
        sig = self.hmac.digest(self.SECRET, nonce.encode() + raw, "sha256").hex()
        return hook.post("/request", content=raw, headers={
            "Content-Type": "application/json", "X-Nonce": nonce, "X-Signature": sig})

    def body(self, **extra):
        return {"provider": "claude", "tool": "Bash", "detail": self.DETAIL, **extra}

    async def standby(self, desk):
        r = await desk.get("/pair-mode", headers={"X-Pair-Standby": "1"})
        self.assertEqual(r.status_code, 200)
        return r

    async def wait_count(self, desk, n):
        for _ in range(100):
            r = await self.standby(desk)
            if r.json().get("waiting") == n:
                return r
            await asyncio.sleep(.01)
        self.fail(f"waiting never reached {n}: {r.json()}")

    async def test_no_standby_defers_immediately(self):
        desk, hook = self.panel()
        r = await asyncio.wait_for(self.signed(hook, self.body()), 2)
        self.assertEqual(r.json(), {"decision": "defer"})

    async def test_held_request_shown_after_pairing_and_decided(self):
        desk, hook = self.panel()
        await self.standby(desk)
        task = asyncio.create_task(self.signed(hook, self.body()))
        seen = await self.wait_count(desk, 1)
        # Before authentication: a count only, never the request itself.
        for secret in (self.DETAIL, "Bash", "claude"):
            self.assertNotIn(secret, seen.text)
        self.assertEqual((await desk.get("/pending")).status_code, 403)
        self.assertFalse(task.done())
        owner = {"X-Owner": (await desk.post("/pair-desktop", json={"pair": True})).json()["owner"]}
        records = (await desk.get("/pending", headers=owner)).json()
        self.assertEqual([(r["tool"], r["detail"]) for r in records], [("Bash", self.DETAIL)])
        ok = await desk.post("/decide", headers=owner, json={"id": records[0]["id"], "decision": "allow"})
        self.assertEqual(ok.status_code, 200)
        reply = await asyncio.wait_for(task, 2)
        self.assertEqual(reply.json()["decision"], "allow")
        self.assertIn("X-Reply", reply.headers)

    async def test_held_request_cannot_be_decided_without_the_new_session(self):
        desk, hook = self.panel()
        await self.standby(desk)
        task = asyncio.create_task(self.signed(hook, self.body()))
        await self.wait_count(desk, 1)
        for headers in ({}, {"X-Owner": "guess"}):
            r = await desk.post("/decide", headers=headers, json={"id": "x", "decision": "allow"})
            self.assertEqual(r.status_code, 403)
        # A browser or any client without the owner-app proof cannot announce standby either.
        async with httpx.AsyncClient(transport=desk._transport, base_url=ORIGIN,
                                     headers={"Origin": ORIGIN}) as browser:
            self.assertEqual((await browser.get("/pair-mode", headers={"X-Pair-Standby": "1"})).status_code, 403)
        self.assertFalse(task.done())
        task.cancel()

    async def test_unproven_standby_does_not_hold(self):
        desk, hook = self.panel()
        async with httpx.AsyncClient(transport=desk._transport, base_url=ORIGIN,
                                     headers={"Origin": ORIGIN}) as browser:
            await browser.get("/pair-mode", headers={"X-Pair-Standby": "1"})
        r = await asyncio.wait_for(self.signed(hook, self.body()), 2)
        self.assertEqual(r.json(), {"decision": "defer"})

    async def test_standby_expires_after_12_seconds(self):
        import time
        desk, hook = self.panel()
        with patch("wingsdesk.approvals.owner_panel.time", wraps=time) as clock:
            start = time.monotonic()
            clock.monotonic.return_value = start
            await self.standby(desk)
            clock.monotonic.return_value = start + 13
            r = await asyncio.wait_for(self.signed(hook, self.body()), 2)
            self.assertEqual(r.json(), {"decision": "defer"})

    async def test_unpaired_hold_fails_closed_at_deadline(self):
        desk, hook = self.panel(timeout=1)
        await self.standby(desk)
        task = asyncio.create_task(self.signed(hook, self.body()))
        await self.wait_count(desk, 1)
        reply = await asyncio.wait_for(task, 5)
        self.assertEqual(reply.json()["decision"], "defer")  # to the terminal, never allowed
        self.auth.assert_not_awaited()

    async def test_masked_request_is_held_for_private_review(self):
        desk, hook = self.panel()
        await self.standby(desk)
        detail = "curl -H 'Authorization: [masked]' https://example.invalid"
        task = asyncio.create_task(self.signed(hook, self.body(provider="codex", detail=detail, review=True)))
        seen = await self.wait_count(desk, 1)
        self.assertNotIn("Authorization", seen.text)
        owner = {"X-Owner": (await desk.post("/pair-desktop", json={"pair": True})).json()["owner"]}
        record = (await desk.get("/pending", headers=owner)).json()[0]
        self.assertTrue(record["review"])
        allow = await desk.post("/decide", headers=owner, json={"id": record["id"], "decision": "allow"})
        self.assertEqual(allow.status_code, 400)  # masked: no plain Allow
        ok = await desk.post("/decide", headers=owner, json={"id": record["id"], "decision": "review"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual((await asyncio.wait_for(task, 2)).json()["decision"], "review")
