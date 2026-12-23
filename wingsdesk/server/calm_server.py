"""uvicorn's server, without its ten wake-ups a second.

uvicorn.Server.main_loop sleeps 0.1 s at a time to see whether it should stop. The app runs several servers (the page,
the two MCP servers, and when sharing the LAN and nearby listeners), so an idle app woke about 34 times a second, about
70 % of its idle processor time (measured, O2). Here the loop waits for a stop or one second: the Date header still
changes every second, and setting should_exit (signals, Listener.stop) ends the wait at once.
"""
import asyncio

import uvicorn

TICK = 1.0  # seconds between two looks when nothing asks the server to stop


class Calm(uvicorn.Server):
    _wake = None  # (loop, event) while main_loop runs

    @property
    def should_exit(self):
        return self.__dict__.get("_should_exit", False)

    @should_exit.setter
    def should_exit(self, value):
        self.__dict__["_should_exit"] = value
        wake = self._wake
        if value and wake:
            try:
                wake[0].call_soon_threadsafe(wake[1].set)
            except RuntimeError:  # its loop has ended already
                pass

    async def main_loop(self):
        wake = self._wake = (asyncio.get_running_loop(), asyncio.Event())
        counter = 0
        should_exit = await self.on_tick(counter)
        while not should_exit:
            counter = (counter + 10) % 864000  # on_tick renews the Date header when counter % 10 == 0: every look
            try:
                await asyncio.wait_for(wake[1].wait(), TICK)
            except TimeoutError:
                pass
            should_exit = await self.on_tick(counter)
        self._wake = None
