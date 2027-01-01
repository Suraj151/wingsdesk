"""A request for access, for full system access or for a terminal never vanishes on its way: every point where one could is forced here.
And what an app reads from the host of a joined channel: equal reads are one, and "too many requests" is obeyed."""
import asyncio
import sqlite3
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from tests import test_workspace_access as base
from wingsdesk.server import system_access
from wingsdesk.server.routes import workspace_use
from wingsdesk.sharing.guest import Refused
from wingsdesk.sharing.reads import Reads, seconds

SDP = "v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"


class Arrive(unittest.TestCase):
    app, run_, settle = base.AccessTest.app, base.AccessTest.run_, base.AccessTest.settle

    def setUp(self):
        self.enterContext(patch.dict(system_access._ends, clear=True))
        self.enterContext(patch.dict(workspace_use._looking, clear=True))
        self.enterContext(patch.dict(workspace_use._fetched, clear=True))
        base.AccessTest.setUp(self)

    def send(self, kind="ask", **body):
        """A letter of ben that waits at the host: nobody has told maya's app yet."""
        return self.box.send("r", "b", {"to": "owner", "kind": kind, "body": {"workspace": self.id, "mark": f"{time.time_ns()}", **body}})

    async def asks(self, maya):
        return [(a["name"], a["want"]) for a in maya.db.execute("SELECT 'ben' AS name,'' AS want FROM asks UNION ALL SELECT 'ben','system' FROM system_asks")]

    async def look(self, maya, seconds=6):
        """The host says once that a letter waits. Then nobody touches anything."""
        with patch.object(workspace_use, "access", lambda: maya):
            workspace_use.letters("launch")
            end = time.monotonic() + seconds
            while not await self.asks(maya) and time.monotonic() < end:
                await asyncio.sleep(.02)
            return await self.asks(maya)

    def fails(self, app, *errors):
        """The next reads of the letters fail, one after the other. -> when each read was made"""
        real, errors, reads = app.execute, list(errors), []

        async def execute(channel, method, path, data=None, **more):
            if method == "GET" and path == "letters":
                reads.append(time.monotonic())
                if errors:
                    raise errors.pop(0)
            return await real(channel, method, path, data, **more)
        app.execute = execute
        return reads

    def test_the_host_is_away_or_refuses_while_it_is_fetched(self):
        for error in (HTTPException(503, "away"), HTTPException(502, "busy"), HTTPException(429, "Too many"), sqlite3.OperationalError("database is locked")):
            for kind, body, want in (("ask", {}, ""), ("system", {"step": "ask"}, "system")):
                with self.subTest(error=str(error), kind=kind):
                    async def work(maya, ben, carol):
                        with maya.db:
                            maya.db.executescript("DELETE FROM asks; DELETE FROM system_asks")
                        self.fails(maya, error)
                        self.send(kind, **body)
                        self.assertEqual(await self.look(maya), [("ben", want)])
                        self.assertIn(("owner", "workspace_access"), self.events)  # and the open page is told
                    self.run_(work)

    def test_something_here_was_busy_while_it_was_handled(self):
        async def work(maya, ben, carol):
            real, times = maya.handle, []

            async def handle(*args):
                times.append(1)
                if len(times) == 1:
                    raise sqlite3.OperationalError("database is locked")
                return await real(*args)
            maya.handle = handle
            self.send()
            self.assertEqual(await self.look(maya), [("ben", "")])
        self.run_(work)

    def test_right_after_a_start_the_members_are_not_known_yet(self):
        async def work(maya, ben, carol):
            who = maya.who
            maya.who = lambda channel: ("r", "owner", {})
            self.send()
            asyncio.get_running_loop().call_later(.3, setattr, maya, "who", who)
            self.assertEqual(await self.look(maya), [("ben", "")])
        self.run_(work)

    def test_a_put_off_read_waits_as_long_as_the_host_says(self):
        async def work(maya, ben, carol):
            reads = self.fails(maya, HTTPException(429, "Too many", {"Retry-After": "2"}))
            self.send()
            self.assertEqual(await self.look(maya), [("ben", "")])
            self.assertGreaterEqual(reads[1] - reads[0], 1.95)
        self.run_(work)

    def test_news_during_a_look_starts_no_second_one_and_is_not_forgotten(self):
        async def work(maya, ben, carol):
            going, most, real = 0, 0, maya.collect

            async def collect(channel):
                nonlocal going, most
                going += 1
                most = max(most, going)
                await asyncio.sleep(.05)
                try:
                    return await real(channel)
                finally:
                    going -= 1
            maya.collect = collect
            with patch.object(workspace_use, "access", lambda: maya):
                workspace_use.letters("launch")
                await asyncio.sleep(.08)
                self.send()
                for _ in range(20):
                    workspace_use.letters("launch")
                await asyncio.sleep(.4)
            self.assertEqual((await self.asks(maya), most, workspace_use._looking), ([("ben", "")], 1, {}))
        self.run_(work)

    def test_a_clear_no_ends_the_look(self):
        async def work(maya, ben, carol):
            reads = self.fails(maya, *[HTTPException(status, "no") for status in (404, 403)] * 4)
            for n in (1, 2):
                with patch.object(workspace_use, "access", lambda: maya):
                    workspace_use.letters("launch")
                    await asyncio.sleep(1.2 if n == 1 else .1)
                self.assertEqual((len(reads), workspace_use._looking), (n, {}))
        self.run_(work)

    def test_an_answer_that_overtakes_the_request_is_not_written_over(self):
        async def work(maya, ben, carol):
            real = ben.write

            async def write(channel, to, kind, **body):
                sent = await real(channel, to, kind, **body)
                if kind == "ask" or body.get("step") == "ask":  # the owner is quicker than the host's word that it has the letter
                    await self.settle()
                    await (maya.system_give("launch", self.id, "b", {"minutes": 15}) if kind == "system" else maya.answer("launch", self.id, "b", None))
                    await self.settle()
                return sent
            ben.write = write
            state = lambda: ben.db.execute("SELECT state FROM mine").fetchone()[0]  # noqa: E731
            await ben.ask("launch", self.id, "owner")
            self.assertEqual(state(), "declined")
            await ben.ask("launch", self.id, "owner", want="system")
            self.assertEqual(ben.system_mine("r", "owner")["state"], "given")
        self.run_(work)

    def test_a_request_that_was_not_sent_leaves_what_was_there(self):
        async def work(maya, ben, carol):
            real, ben.write = ben.write, AsyncMock(side_effect=HTTPException(429, "Too many"))
            for want in ("", "system"):
                with self.assertRaises(HTTPException):
                    await ben.ask("launch", self.id, "owner", want=want)
            copy = (await ben.view("launch"))["workspaces"][0]["copies"][0]
            self.assertEqual((copy["state"], copy["system_ask"]), ("none", ""))
            ben.write = real
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            await maya.answer("launch", self.id, "b", None)
            await self.settle()
            ben.write = AsyncMock(side_effect=HTTPException(503, "away"))
            with self.assertRaises(HTTPException):
                await ben.ask("launch", self.id, "owner")
            self.assertEqual((await ben.view("launch"))["workspaces"][0]["copies"][0]["state"], "declined")
        self.run_(work)

    def test_the_end_of_the_old_access_does_not_take_the_new_request_away(self):
        """The time is over, the member asks at once, and only then the owner's app tells of the end."""
        async def work(maya, ben, carol):
            shown = await maya.system_give("launch", self.id, "b", {"minutes": 15})
            await self.settle()
            with ben.db:
                ben.db.execute("UPDATE system_mine SET until=1")  # over here first: the clocks differ
            with patch.object(maya, "system_now", lambda channel, member: None):
                await ben.ask("launch", self.id, "owner", want="system")
                await self.settle()
            grant = dict(id=shown["system"]["id"], scope="host:r", room="r", member="b", workspace=self.id)
            with patch("wingsdesk.server.workspaces.scope_channel", lambda scope: "launch"):
                await maya.system_tell(grant)
            await self.settle()
            self.assertEqual((ben.system_mine("r", "owner")["state"], await self.asks(maya)), ("waiting", [("ben", "system")]))
        self.run_(work)

    def test_a_request_nobody_can_answer_any_more_says_so(self):
        async def work(maya, ben, carol):
            real = maya.entries

            async def entries(channel):
                return [dict(w, linked=False, link_id=None) for w in await real(channel)]
            maya.entries = entries
            for want in ("", "system"):
                await ben.ask("launch", self.id, "owner", want=want)
                await self.settle()
            copy = (await ben.view("launch"))["workspaces"][0]["copies"]
            self.assertEqual([(c["state"], c["system_ask"]) for c in copy], [("removed", "")] if copy else [])
            self.assertEqual(ben.db.execute("SELECT state FROM mine").fetchone()[0], "removed")
            self.assertIsNone(ben.system_mine("r", "owner"))
        self.run_(work)

    # --- A terminal: the request is only kept in memory, for three minutes ---

    def offer(self, letter="d", **more):
        return dict(dict(step="offer", id=letter * 32, workspace=self.id, sdp=SDP), **more)

    def test_a_terminal_request_waits_for_a_page_that_opens(self):
        async def work(maya, ben, carol):
            await ben.pairings.signal("launch", "owner", self.offer())
            await self.settle()
            with patch.object(workspace_use, "_access", maya):
                [event] = workspace_use.waiting()
                asked = event["request"]
                self.assertEqual((event["type"], asked["step"], asked["member"], asked["name"], asked["sdp"], asked["id"]), ("terminal_pair", "offer", "b", "ben", SDP, "d" * 32))
                self.assertTrue(170 < asked["seconds"] <= 180, asked)
                self.assertNotIn("standing", asked)  # it still needs the owner's yes
                maya.pairings.items["d" * 32].expires = 0
                self.assertEqual(workspace_use.waiting(), [])
                await ben.pairings.signal("launch", "owner", self.offer(step="end"))
                await ben.pairings.signal("launch", "owner", self.offer("e"))
                await self.settle()
                self.assertEqual([e["request"]["id"] for e in workspace_use.waiting()], ["e" * 32])
                await maya.pairings.signal("launch", "b", self.offer("e", step="answer", offer=SDP, minutes=5))
                self.assertEqual(workspace_use.waiting(), [], "answered: no page may answer it again")
            with patch.object(workspace_use, "_access", ben):
                self.assertEqual(workspace_use.waiting(), [], "never the own requests")
        self.run_(work)

    def test_who_left_waits_for_no_page(self):
        async def work(maya, ben, carol):
            await ben.pairings.signal("launch", "owner", self.offer())
            await self.settle()
            maya.who = lambda channel: ("r", "owner", {"owner": "maya"})
            self.assertEqual(maya.pairings.waiting(), [])
        self.run_(work)

    def test_asked_again_after_the_end_was_lost(self):
        async def work(maya, ben, carol):
            for letter in "de":
                self.send("termpair", **self.offer(letter))
                await maya.collect("launch")
            self.assertEqual(list(maya.pairings.items), ["e" * 32])
            await maya.pairings.signal("launch", "b", self.offer("e", step="answer", offer=SDP, minutes=5))
            self.send("termpair", **self.offer("f"))
            await maya.collect("launch")
            self.assertEqual(list(maya.pairings.items), ["e" * 32], "a running session is not pushed out")
        self.run_(work)

    def test_a_terminal_request_that_could_not_be_looked_at_waits(self):
        async def work(maya, ben, carol):
            real, times = maya.row, []

            async def row(channel, workspace):
                times.append(1)
                if len(times) == 1:
                    raise HTTPException(429, "Too many")
                return await real(channel, workspace)
            maya.row = row
            self.send("termpair", **self.offer())
            self.assertIs(await maya.collect("launch"), False)
            self.assertEqual(list(maya.pairings.items), [])
            await maya.collect("launch")
            self.assertEqual(list(maya.pairings.items), ["d" * 32])
        self.run_(work)

    def test_a_person_who_looks_sees_a_permission_the_host_has_not_told_of_yet(self):
        """The host's word that a letter waits is late (a slow connection). The page of who asked for access is opened."""
        async def work(maya, ben, carol):
            await ben.ask("shared-x", self.id, "owner")
            await maya.collect("launch")
            await self.settle()
            late = Mock(status="live", channel_id="r", letters=0)
            with patch.object(workspace_use, "access", lambda: ben), patch.object(workspace_use, "who"), \
                    patch.object(workspace_use, "reserved_channel", lambda c: True), patch.object(workspace_use.shared, "guest", Mock(current=lambda c: late)):
                await workspace_use.view("shared-x")
                await maya.answer("launch", self.id, "b", {"read": True, "review": "before"})
                got = await workspace_use.view("shared-x")
                self.assertEqual([c["state"] for w in got["workspaces"] for c in w["copies"] if c["member"] == "owner"], ["allowed"])
        self.run_(work)

    def test_the_page_asks_for_no_letters_when_the_host_said_there_are_none(self):
        async def work(maya, ben, carol):
            member = Mock(status="live", channel_id="r", letters=0)
            collect = AsyncMock(return_value=True)
            with patch.object(workspace_use, "access", lambda: Mock(collect=collect, view=AsyncMock(return_value={}))), \
                    patch.object(workspace_use, "who"), patch.object(workspace_use, "reserved_channel", lambda c: True), \
                    patch.object(workspace_use.shared, "guest", Mock(current=lambda c: member)):
                async def reads():
                    before = collect.await_count
                    await workspace_use.view("shared-x", news=True)
                    return collect.await_count - before
                self.assertEqual(await reads(), 0)
                member.letters = 7
                self.assertEqual([await reads(), await reads()], [1, 0])
                member.letters = 8
                collect.return_value = False  # it could not be handled: the next look asks again
                self.assertEqual([await reads(), await reads()], [1, 1])
                collect.return_value = True
                self.assertEqual([await reads(), await reads()], [1, 0])
                member.letters = 5  # the host went back to an older copy
                self.assertEqual(await reads(), 1)
                member.status = "offline"
                self.assertEqual(await reads(), 1)
        self.run_(work)


class SharedReads(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.reads, self.asked, self.answer = Reads(lambda wait: Refused(429, wait)), 0, {"result": [{"id": 1}]}

    async def ask(self):
        self.asked += 1
        await asyncio.sleep(.01)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def get(self, path="workspaces", known=(1,), **data):
        return self.reads.get(path, data, known, self.ask)

    async def test_equal_reads_are_one_and_each_has_its_own_rows(self):
        rows = await asyncio.gather(*(self.get() for _ in range(8)))
        rows[0]["result"][0]["id"] = 2
        self.assertEqual((self.asked, rows[1], await self.get()), (1, self.answer, self.answer))

    async def test_anything_new_is_read_anew(self):
        await self.get()
        await self.get(known=(2,))
        self.reads.writes += 1
        await self.get(known=(2,))
        with patch("wingsdesk.sharing.reads.AGE", 0):
            await self.get(known=(2,))
        self.assertEqual(self.asked, 4)

    async def test_an_answer_from_before_is_not_shown_to_who_looks_again(self):
        await self.get()
        await asyncio.sleep(.4)  # the host has changed meanwhile, but its news is late: the same is known as before
        self.answer = {"result": [{"id": 2}]}
        self.assertEqual(await self.get(), self.answer)

    async def test_news_that_comes_while_one_is_on_its_way(self):
        first = asyncio.create_task(self.get())
        await asyncio.sleep(0)
        await self.get(known=(2,))
        await first
        self.assertEqual(self.asked, 2)

    async def test_letters_are_never_shared(self):
        await asyncio.gather(*(self.get("letters", after=1) for _ in range(3)))
        self.assertEqual(self.asked, 3)

    async def test_who_gives_up_does_not_end_it_for_the_others(self):
        first, second = asyncio.create_task(self.get()), asyncio.create_task(self.get())
        await asyncio.sleep(.001)
        first.cancel()
        self.assertEqual(await second, self.answer)

    async def test_a_failed_one_is_not_kept(self):
        self.answer = Refused(403)
        for _ in range(2):
            with self.assertRaises(Refused):
                await self.get()
        self.assertEqual(self.asked, 2)

    async def test_nobody_asks_before_the_host_said(self):
        self.answer = Refused(429, 1)
        with self.assertRaises(Refused):
            await self.get()
        for path in ("workspaces", "team", "", "letters"):
            with self.assertRaises(Refused) as no:
                await self.get(path)
            self.assertEqual((no.exception.status, no.exception.retry_after), (429, 1))
        self.assertEqual(self.asked, 1)
        self.answer = {"result": []}
        await asyncio.sleep(1.05)
        self.assertEqual(await self.get(), self.answer)

    async def test_an_older_host_does_not_say(self):
        self.answer, waits = Refused(429), []
        for _ in range(6):
            with self.assertRaises(Refused):
                await self.get()
            waits.append(round(self.reads.until - time.monotonic()))
            self.reads.until = 0
        self.assertEqual(waits, [1, 2, 4, 8, 10, 10])

    def test_what_the_other_computer_says_is_bounded(self):
        self.assertEqual([seconds(v) for v in ("5", "99999", "0", "-1", "9" * 30, "1.5", "Fri, 1 Jan", None, "٣")], [5, 60, 0, None, None, None, None, None, 3])


if __name__ == "__main__":
    unittest.main()
