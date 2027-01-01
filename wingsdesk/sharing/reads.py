"""What this app reads from the host of a joined channel, for every page and part that asks: one place, so one request.

One change makes several parts ask for the same list. While nothing new is known of the channel, they share one answer. And
after "too many requests" nobody asks again before the host said it is possible: the host counts all of them together, so each
early try would only make the others wait longer. The limit itself is the host's and stays as it is.
"""
import asyncio
import copy
import json
import time

SHARED = ("workspaces", "team")  # lists whose changes the host announces with the sync (work_version, team, revision)
AGE = .3  # seconds an answer is used at most: the parts of a page ask within this time, and a person's next click comes later.
# The host's news of a change can be late (a slow connection), so an older answer is never shown for a new look
LONGEST = 60  # a host's limits count one minute


def seconds(value):
    """A Retry-After in seconds, or None. It comes from another computer."""
    return min(int(value), LONGEST) if isinstance(value, str) and value.isdecimal() and len(value) < 6 else None


class Reads:
    def __init__(self, refused):
        """`refused(seconds)`: makes the error for a read that has to wait."""
        self.refused = refused
        self.kept = {}  # path -> (what was known when it was asked, when, its task)
        self.until, self.tries = 0.0, 0
        self.writes = 0  # what this app itself changed there is known at once, not only with the next sync

    async def get(self, path, data, known, ask):
        """`known`: what the sync last said of the channel. An answer asked for under the same is as new as another would be."""
        left = self.until - time.monotonic()
        if left > 0:
            raise self.refused(max(1, round(left + .5)))
        if path not in SHARED or data:
            return await self.once(ask)
        known = *known, self.writes
        old = self.kept.get(path)
        if old and old[0] == known and time.monotonic() - old[1] < AGE and not (old[2].done() and (old[2].cancelled() or old[2].exception())):
            task = old[2]
        else:
            task = asyncio.create_task(self.once(ask))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # also when nobody waits for it any more
            self.kept[path] = known, time.monotonic(), task
        return copy.deepcopy(await asyncio.shield(task))  # each caller works on its own rows

    async def once(self, ask):
        try:
            answer = await ask()
        except Exception as error:
            if getattr(error, "status", None) == 429:
                wait = getattr(error, "retry_after", None)
                if wait is None:  # an older host does not say: a little longer each time
                    wait = min(2 ** self.tries, 10)
                self.tries += 1
                self.until = max(self.until, time.monotonic() + wait)
            raise
        self.tries = 0
        return answer
