"""Each page connection has one writer: messages keep their order, a broadcast never
waits on a slow page, and a page that stops reading is closed."""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from wingsdesk.server import broadcast, state  # noqa: E402
from wingsdesk.server.routes import ws as ws_routes  # noqa: E402


class FakeSocket:
    def __init__(self, delay=0.0, block=False):
        self.sent, self.delay, self.block, self.closed = [], delay, block, None

    async def send_text(self, data):
        if self.block:
            await asyncio.Event().wait()  # a page that never reads
        await asyncio.sleep(self.delay)
        self.sent.append(data)

    async def close(self, code=1000, reason=""):
        self.closed = code


class PageWriterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        state.ws_clients.clear()

    @staticmethod
    async def until(ready):
        while not ready():
            await asyncio.sleep(0.01)

    async def test_messages_keep_their_order(self):
        ws = FakeSocket(delay=0.001)
        task = ws_routes._attach_page_writer(ws)
        for i in range(50):
            await ws.send_text(str(i))
        # Stopping queues after the last message: when the writer ends, all of them were written, however busy the machine.
        ws._page_writer_stop()
        await asyncio.wait_for(task, 30)
        self.assertEqual(ws.sent, [str(i) for i in range(50)])

    async def test_a_slow_page_does_not_hold_up_a_broadcast_to_others(self):
        slow, fast = FakeSocket(block=True), FakeSocket()
        for ws in (slow, fast):
            ws_routes._attach_page_writer(ws)
            state.ws_clients.add(ws)
        # The slow page never reads: a broadcast that waited on it would never end. 5 s only bounds a busy machine.
        await asyncio.wait_for(broadcast.broadcast({"id": 1, "text": "hi"}), 5)
        await asyncio.wait_for(self.until(lambda: fast.sent), 5)
        self.assertEqual(len(fast.sent), 1)

    async def test_large_frames_bound_a_stalled_page(self):
        ws = FakeSocket(block=True)
        task = ws_routes._attach_page_writer(ws)
        with patch.object(ws_routes, "_PAGE_QUEUE_BYTES", 1024):
            await ws.send_text("x" * 800)
            await asyncio.sleep(0)
            with self.assertRaises(RuntimeError):
                await ws.send_text("x" * 800)
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(ws.closed, 1013)

    async def test_history_drains_between_large_batches(self):
        ws = FakeSocket(delay=.001)
        task = ws_routes._attach_page_writer(ws)
        with patch.object(ws_routes, "_PAGE_QUEUE_BYTES", 1024):
            for size in (200, 1200, 800) * 4:
                await ws._send_history("x" * size)
            ws._page_writer_stop()
            await task
        self.assertEqual(len(ws.sent), 12)
        self.assertIsNone(ws.closed)

    async def test_a_page_that_stops_reading_is_closed(self):
        ws = FakeSocket(block=True)
        ws_routes._attach_page_writer(ws)
        state.ws_clients.add(ws)
        limit = ws_routes._PAGE_QUEUE_LIMIT
        ws_routes._PAGE_QUEUE_LIMIT = 5
        try:
            with self.assertRaises(RuntimeError):
                for i in range(10):
                    await ws.send_text(str(i))
        finally:
            ws_routes._PAGE_QUEUE_LIMIT = limit
        self.assertEqual(ws.closed, 1013)
        self.assertNotIn(ws, state.ws_clients)


if __name__ == "__main__":
    unittest.main()
