"""Exercise desktop bridge lifetimes with an in-process host and no network."""
import asyncio
from contextlib import AsyncExitStack
import gc
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import weakref

import httpx
from fastapi import FastAPI

from wingsdesk.team import bridge as team_bridge
from wingsdesk.team.service import create_app


class PollTransport(httpx.ASGITransport):
    """Delay selected requests before dispatch to model a stalled upstream."""
    def __init__(self, app):
        super().__init__(app=app)
        self.active = 0
        self.started = asyncio.Queue()

    async def handle_async_request(self, request):
        if request.url.params.get("wait") == "15":
            self.active += 1
            self.started.put_nowait(True)
            try:
                await asyncio.Event().wait()
            finally:
                self.active -= 1
        return await super().handle_async_request(request)


class BridgeLifetime(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = AsyncExitStack()
        self.addAsyncCleanup(stack.aclose)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(Path, "home", return_value=root))
        self.host = create_app(root / "db")
        self.upstream = PollTransport(self.host)
        app = FastAPI()
        team_bridge.install(app, lambda request: True, lambda: ({}, {}), lambda: root,
                            transport=self.upstream)
        self.server = await stack.enter_async_context(AsyncExitStack())
        await self.server.enter_async_context(app.router.lifespan_context(app))
        self.client = await stack.enter_async_context(httpx.AsyncClient(
            base_url="http://desktop/api/team/", transport=httpx.ASGITransport(app=app)))

    async def connect(self):
        response = await self.client.post("host", json={"token": self.host.state.owner_token})
        self.assertEqual(response.status_code, 200)

    async def poll(self):
        task = asyncio.create_task(self.client.get("sync?wait=15"))
        await asyncio.wait_for(self.upstream.started.get(), 3)
        return task

    async def test_repeated_connections_and_cancellations(self):
        clients = weakref.WeakSet()
        original = team_bridge.Connection

        class Tracked(original):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                clients.add(self.client)

        with patch.object(team_bridge, "Connection", Tracked):
            for _ in range(20):
                await self.connect()
                for _ in range(3):
                    task = await self.poll()
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    del task
                self.assertEqual(self.upstream.active, 0)
                self.assertEqual((await self.client.get("sync")).status_code, 200)
                self.assertEqual((await self.client.post("leave")).status_code, 200)
                self.assertEqual((await self.client.get("sync")).status_code, 409)
                self.assertTrue(all(c.is_closed for c in clients))
        await asyncio.sleep(0)
        gc.collect()
        self.assertFalse(clients)

    async def check_pending(self, shutdown):
        await self.connect()
        polls = [await self.poll() for _ in range(5)]
        try:
            if shutdown:
                await self.server.aclose()
            else:
                self.assertEqual((await self.client.post("leave")).status_code, 200)
                await self.connect()
            _, pending = await asyncio.wait(polls, timeout=1)
            self.assertEqual(len(pending), 0)
            self.assertEqual(self.upstream.active, 0)
            self.assertEqual([p.result().status_code for p in polls], [409] * len(polls))
        finally:
            for task in polls:
                task.cancel()
            await asyncio.gather(*polls, return_exceptions=True)

    async def test_leave_drains_stalled_polls_before_reconnect(self):
        await self.check_pending(False)

    async def test_shutdown_drains_stalled_polls(self):
        await self.check_pending(True)
