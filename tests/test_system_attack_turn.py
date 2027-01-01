"""Attacks on the stop at End: other people's messages in the holder's turn, the owner's button, and false reports."""
import threading
import time
import unittest
from unittest.mock import patch

from tests import test_system_attack_grant as base
from wingsdesk.agents import order_guard
from wingsdesk.server.routes import workspace_use


def guards():
    return [t for t in threading.enumerate() if t.name == "order-guard"]


class Turn(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(order_guard, LOOK=.05, LATE=1, GONE=1.5, WAIT=5, AGAIN=.2))
        self.busy, self.valid, self.reports, self.stops, self.back = False, {"g1", "g2"}, [], 0, []
        self.guard = order_guard.OrderGuard(self, lambda e: e["system_grant"] in self.valid, self.report, again=self.again)
        self.addCleanup(self.leave)

    def leave(self):
        self.guard.stop.set()
        self.until(lambda: not guards())

    def until(self, what):
        end = time.monotonic() + 20
        while not what() and time.monotonic() < end:
            time.sleep(.01)
        self.assertTrue(what())

    def report(self, entry, result):
        self.reports.append((entry["n"], result))
        return False

    def again(self, entries):
        self.back += entries
        return []

    def working(self):
        return self.busy

    def interrupt(self):
        self.stops += 1
        self.busy = False
        return True

    def order(self, n=1, grant="g1"):
        entry = dict(system_grant=grant, n=n, others=True)
        self.guard.begin(entry, self.guard.wait_idle(entry)).set()
        self.busy = True
        self.until(lambda: self.guard._in(self.guard.worked, entry))
        return entry

    def end(self, grant="g1"):
        self.valid.discard(grant)
        self.until(lambda: self.reports)

    def test_a_flood_does_not_push_out_the_owners_request(self):
        self.order()
        self.guard.other([dict(text="the owner's")])
        for n in range(500):
            self.guard.other([dict(others=True, n=n)])
        self.end()
        time.sleep(.5)
        self.assertEqual((self.stops, set(self.reports), self.back), (0, {(1, "mixed")}, []))

    def test_a_queue_that_cannot_be_written(self):
        """The owner is told at once, and what others wrote comes again when there is space."""
        full = [True]

        def again(entries):
            if full[0]:
                raise OSError("disk is full")
            return self.again(entries)
        self.guard.again = again
        self.order()
        self.guard.other([dict(others=True, n="m")])
        self.end()
        self.assertEqual((self.stops, self.reports, self.back), (1, [(1, "stopped")], []))
        time.sleep(.5)
        self.assertEqual(self.back, [])
        full[0] = False
        self.until(lambda: self.back)
        self.assertEqual([e["n"] for e in self.back], ["m"])

    def test_a_queue_that_takes_only_a_part(self):
        self.guard.again = lambda entries: self.back.append(entries[0]) or entries[1:]
        self.order()
        for n in range(3):
            self.guard.other([dict(others=True, n=n)])
        self.end()
        self.until(lambda: len(self.back) >= 3)
        time.sleep(.5)
        self.assertEqual([e["n"] for e in self.back], [0, 1, 2])

    def test_the_finished_order_of_another_holder_is_not_done_again(self):
        self.order(1, "g2")
        self.busy = False
        self.order(2, "g1")
        self.end("g1")
        time.sleep(.3)
        self.assertEqual((self.stops, self.reports, self.back), (1, [(2, "stopped")], []))

    def test_a_finished_turn_leaves_nothing(self):
        self.order()
        self.guard.other([dict(others=True, n="m")])
        self.busy = False
        self.until(lambda: not guards())
        self.assertEqual((self.guard.entries, self.guard.turn, self.reports), ([], [], []))

    def test_an_agent_that_begins_late(self):
        """End comes first, or after the time in which most agents begin."""
        for begins, ends in ((.3, .05), (.6, .8)):
            with self.subTest(begins=begins):
                self.busy, self.valid, self.reports, self.stops = False, {"g1"}, [], 0
                start = time.monotonic()
                self.guard.begin(dict(system_grant="g1", n=1), True).set()
                for at, act in sorted([(begins, lambda: setattr(self, "busy", True)), (ends, self.valid.clear)], key=lambda x: x[0]):
                    time.sleep(max(0, start + at - time.monotonic()))
                    act()
                self.until(lambda: self.reports)
                self.assertEqual((self.stops, self.reports), (1, [(1, "stopped")]))


class Card(base.SystemFixture):
    """What the owner sees of work that goes on, and who may press or report."""
    CODEX = {"name": "codex"}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.grant = await self.given()
        self.assertTrue(workspace_use.access().system_order("alpha", self.member, 7, "codex", self.grant["id"]))

    async def tell(self, result="mixed", who=CODEX, path="system-stopped", **more):
        body = dict(channel="alpha", grant=self.grant["id"], number=7, result=result) | more
        with patch("wingsdesk.server.security._resolve_authenticated_agent", lambda request: who):
            return (await self.client.post("/api/rules/" + path, json=body)).json()

    async def press(self, headers=None, **more):
        body = dict(channel="alpha", grant=self.grant["id"], number=7, agent="codex") | more
        return (await self.client.post(base.USE + "system-stop", headers=headers, json=body)).status_code

    async def card(self):
        view = (await self.client.get("/api/workspace-use?channel=alpha")).json()
        return [s["result"] for s in view["workspaces"][0]["system_stops"]]

    async def test_who_may_press(self):
        self.assertEqual(await self.press(), 404, "nothing goes on yet")
        self.assertEqual(await self.tell(), {"ok": True, "stop": False})
        for headers in (base.CLOSED, {"x-session-token": "wrong"}, {"x-session-token": ""}):
            self.assertEqual(await self.press(headers), 403, headers)
        for wrong in (dict(number=8), dict(grant="x"), dict(grant=None), dict(agent="claude"), dict(agent=None), dict(number="7"),
                      dict(number=True), dict(number=2**70), dict(channel="beta")):
            self.assertIn(await self.press(**wrong), (400, 403, 404, 422), wrong)
        code, _ = await self.raw("POST", base.USE + "system-stop", dict(channel="alpha", grant=self.grant["id"], number=7, agent="codex"))
        self.assertNotEqual(code, 200, "from the member's connection")
        self.assertFalse((await self.tell())["stop"])
        self.assertEqual(await self.press(), 200)
        self.assertTrue((await self.tell())["stop"])
        self.assertEqual(await self.press(), 404, "twice")

    async def test_it_stays_on_the_card_for_as_long_as_it_runs(self):
        await self.tell()
        self.sql("UPDATE system_stops SET at=at-3700")  # an hour of work
        await self.tell()
        self.assertEqual(await self.card(), ["mixed"])
        self.assertEqual(await self.press(), 200)

    async def test_many_finished_ones_do_not_push_it_out(self):
        await self.tell()
        for n in range(100, 140):
            self.sql("INSERT INTO system_stops SELECT grant_id,?,agent,'stopped',at+1 FROM system_stops WHERE number=7", n)
        self.assertEqual((await self.card()).count("mixed"), 1)
        self.assertEqual(await self.press(), 200)

    async def test_another_agent_cannot_report(self):
        await self.tell()
        for who in ({"name": "claude"}, None):
            self.assertFalse((await self.tell("done", who))["ok"])
        self.assertEqual(await self.card(), ["mixed"])

    async def test_the_agent_says_itself_that_it_is_done(self):
        """It has the same key as its wrapper. The guard, which looks at the terminal, reports again and is believed."""
        for lie in ("done", "stopped", "failed"):
            with self.subTest(lie=lie):
                await self.tell()
                await self.tell(lie)
                self.assertFalse((await self.tell())["stop"])  # the guard, a second later
                self.assertEqual(await self.card(), ["mixed"])
                self.assertEqual(await self.press(), 200)
                self.assertTrue((await self.tell())["stop"])
                self.sql("DELETE FROM system_stops")

    async def test_a_stop_that_failed_is_not_hidden_afterwards(self):
        for lie in ("done", "stopped"):
            await self.tell("failed")
            await self.tell(lie)
            self.assertEqual(await self.card(), ["failed"], lie)

    async def test_asking_for_a_new_ticket(self):
        for who, code in ((None, 403), (self.CODEX, 200)):
            with patch("wingsdesk.server.security._resolve_authenticated_agent", lambda request: who):
                for body in ({}, dict(tickets="x"), dict(tickets=[1]), dict(tickets=["x"] * 101), dict(tickets=["x"]), None):
                    self.assertEqual((await self.client.post("/api/rules/again", json=body)).status_code, code, body)
                with patch("wingsdesk.server.routes.shared.guest") as guest:
                    for body in ([], "x", 7):  # no object: the app's own check refuses it for everybody, before the route
                        self.assertEqual((await self.client.post("/api/rules/again", json=body)).status_code, 400, body)
                    guest.local.again.assert_not_called()  # no ticket was made
                    await self.client.post("/api/rules/again", json=dict(tickets=["x"]))
                    self.assertEqual(guest.local.again.call_count, int(who is not None))


if __name__ == "__main__":
    unittest.main()
