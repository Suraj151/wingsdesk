"""Work that must stay small. These count calls, not time, so a busy computer does not fail them."""
import socket
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import run
from wingsdesk.sharing import live


class Start(unittest.TestCase):
    def test_no_wait_once_the_agent_ports_answer(self):
        with socket.create_server(("127.0.0.1", 0)) as a, socket.create_server(("127.0.0.1", 0)) as b, \
                patch.object(run.time, "sleep") as sleep:
            run._wait_for_ports(a.getsockname()[1], b.getsockname()[1])
        sleep.assert_not_called()

    def test_start_goes_on_without_the_agent_ports(self):
        with socket.create_server(("127.0.0.1", 0)) as closed:
            port = closed.getsockname()[1]
        started = time.monotonic()
        run._wait_for_ports(port, port, limit=.05)
        self.assertLess(time.monotonic() - started, 5)


class SharedChannels(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        people = [dict(member_id="owner", name="host", agents=[])] + [dict(member_id=str(i), name=f"p{i}", agents=[]) for i in range(300)]
        self.host = SimpleNamespace(rooms={"one": "room"}, presence_versions={}, relay=SimpleNamespace(signals={}), notify=Mock(),
                                    info=Mock(return_value={"members": people}), policy=SimpleNamespace(added=lambda room: {}))
        self.feed = live.Live.__new__(live.Live)  # without its task: each test ticks by itself
        self.feed.guest, self.feed.host = SimpleNamespace(all={}, send=AsyncMock()), lambda: self.host
        self.feed.progress = SimpleNamespace(rows={})
        self.feed.typing, self.feed.sent, self.feed.shown, self.feed.pending, self.feed.windows = {}, {}, {}, {}, {}

    async def test_a_quiet_channel_costs_nothing(self):
        for _ in range(60):
            await self.feed.tick()
        self.host.info.assert_not_called()
        self.assertLessEqual(self.host.notify.call_count, 1)
        self.assertLessEqual(self.feed.guest.send.await_count, 1)

    async def test_typing_is_repeated_before_guests_forget_it_but_not_every_second(self):
        await self.feed.tick()
        self.host.notify.reset_mock()
        with patch.object(live.time, "monotonic") as clock:
            for now in range(100, 130):
                clock.return_value = now
                self.host.relay.signals["room"]["7"] = (now, dict(typing=True, agents=[]))
                before = self.host.notify.call_count
                await self.feed.tick()
                if now == 100:
                    self.assertEqual(self.host.notify.call_count, before + 1)  # at once when somebody starts
            self.assertIn(self.host.notify.call_count, range(6, 12))
            before = self.host.notify.call_count
            self.host.relay.signals["room"]["7"] = (now, dict(typing=False, agents=[]))
            await self.feed.tick()
            self.assertEqual(self.host.notify.call_count, before + 1)  # and when they stop
        self.assertEqual(self.feed.guest.send.await_args.args[0]["typing"], [])


if __name__ == "__main__":
    unittest.main()
