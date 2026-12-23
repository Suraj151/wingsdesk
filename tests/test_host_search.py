"""A guest looks for a host that is gone: one search at a time, and its answer counts for everybody who waited for it.

Before, every request of the guest that queued behind a search searched again by itself, a few seconds each, so the
channel's own reading learnt that the host was gone only after all of them (shared_live "host away is said", over
60 s on a busy computer)."""
import asyncio
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from wingsdesk.sharing import network


class HostSearch(unittest.IsolatedAsyncioTestCase):
    def transport(self):
        route = network.Direct("192.168.77.7", 40999)
        return network.PinnedTransport(SimpleNamespace(routes=[route], pin="0" * 64, service="gone"))

    async def test_requests_that_wait_for_a_failed_search_fail_with_it(self):
        searches, lock = [], threading.Lock()

        def nobody(route, pin):
            with lock:
                searches.append(route.origin)
            time.sleep(.3)
            raise OSError("refused")
        t = self.transport()
        with patch.object(network, "pinned_context", nobody), patch.object(network, "discover", lambda service: []):
            started = time.monotonic()
            results = await asyncio.gather(*(t.connect() for _ in range(6)), return_exceptions=True)
            took = time.monotonic() - started
            self.assertTrue(all(isinstance(r, httpx.ConnectError) for r in results), results)
            self.assertEqual(len(searches), 1, "one search for all six")
            self.assertLess(took, 1.2, "nobody searched again one after another")
            # The next request after that searches anew: a host that came back is found.
            with self.assertRaises(httpx.ConnectError):
                await t.connect()
            self.assertEqual(len(searches), 2)

    async def test_a_host_that_is_back_is_found_by_the_next_request(self):
        calls = []

        def found(route, pin):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("not yet")
            return network.ssl.create_default_context()
        t = self.transport()
        with patch.object(network, "pinned_context", found), patch.object(network, "discover", lambda service: []):
            with self.assertRaises(httpx.ConnectError):
                await t.connect()
            route, _ = await t.connect()
            self.assertEqual(route.port, 40999)
            await t.aclose()

    async def test_a_wrong_host_is_still_told_as_wrong_to_everybody_who_waited(self):
        def stranger(route, pin):
            time.sleep(.2)
            raise network.Mismatch("The host certificate has changed.")
        t = self.transport()
        with patch.object(network, "pinned_context", stranger), patch.object(network, "discover", lambda service: []):
            results = await asyncio.gather(*(t.connect() for _ in range(3)), return_exceptions=True)
            self.assertTrue(all(isinstance(r, network.Mismatch) for r in results), results)
            self.assertTrue(t.mismatch)


if __name__ == "__main__":
    unittest.main()
