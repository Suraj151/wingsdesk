"""The host is killed, closed and started again while the owner and a co-owner answer: nothing said to be saved is lost, and no
question gets two answers. Against a real app in a process of its own."""
import asyncio
import json
import os
import random
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from tests import co_owner_load
from tests.sharing_server import Client, Door
from tests.test_system_wire import FULL, USE
from wingsdesk.sharing import network


class Restart(unittest.IsolatedAsyncioTestCase):
    async def test_killed_while_answers_are_on_their_way(self):
        self.enterContext(patch.object(network, "private", lambda ip: ip == "127.0.0.1"))
        for name, value in (("CARDS", 120), ("CHANNELS", 4)):
            self.enterContext(patch.object(co_owner_load, name, value))
        load = co_owner_load.Load("prepare")
        load.addCleanup, load.enterContext = self.addCleanup, self.enterContext  # it never runs as a test itself: this one stops the app
        door = await asyncio.to_thread(load.prepare)
        host, ben = load.host, Client(door)
        said = (await ben.call("POST", "/join", dict(invite=door.invite, name="ben")))[1]
        ben.token = said["token"]
        load.cards = {}
        with patch.object(co_owner_load, "Host", co_owner_load.Host):
            await asyncio.to_thread(load.fill)
        await asyncio.to_thread(host.api, "POST", USE + "/answer", dict(channel="one", workspace=load.shop, member=said["member_id"], rights=FULL,
                                                                        ack_full=True, system={"minutes": 0}, ack_system=True))
        cards = (await ben.call("GET", "/sync"))[1]["cards"]
        self.assertEqual(len(cards), 30)
        rnd, acknowledged, lost = random.Random(5), {}, 0
        todo = [c["id"] for c in cards]
        for turn in range(6):
            async def kill():
                await asyncio.sleep(rnd.random() * .05)
                if turn % 2:
                    host.process.kill()
                    host.process.wait()
                else:
                    await asyncio.to_thread(host.stop)
            ending = asyncio.create_task(kill())
            for number in todo[turn * 5:]:
                try:
                    status, answer = await ben.call("POST", f"/messages/{number}/decide", {"choice": "Yes"}, seconds=10)
                except (OSError, TimeoutError, asyncio.TimeoutError):
                    lost += 1
                    break
                if status == 200:
                    acknowledged[number] = answer["chosen"]
                else:
                    self.assertIn(status, (429, 503), answer)
                    break
            await ending
            await asyncio.to_thread(host.start)
        for number in todo:  # the page sends again what it heard nothing of: the access outlived the restarts
            for _ in range(40):
                status, answer = await ben.call("POST", f"/messages/{number}/decide", {"choice": "No"})
                if status != 429:
                    break
                await asyncio.sleep(2)
            self.assertEqual(status, 200, answer)
            if number in acknowledged:
                self.assertEqual((answer["chosen"], answer["already"]), ("Yes", True), "said to be saved, so it is")
        rows = [json.loads(line) for line in load.log.read_text().splitlines()]
        asked = {r["id"] for r in rows if r["type"] == "decision" and r["channel"] == "one"}
        answers = Counter(r["reply_to"] for r in rows if r.get("reply_to") in asked)
        self.assertEqual(answers, Counter(dict.fromkeys(asked, 1)), "each question exactly one answer")
        print(f"\n6 restarts, 3 of them by kill: {len(acknowledged)} answers heard before, {lost} connections lost on the way")
        self.assertGreater(lost, 0, "control: answers really were interrupted")


if __name__ == "__main__":
    unittest.main()
