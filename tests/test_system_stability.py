"""Full system access under load, after a crash and with broken data: it always ends up closed."""
import asyncio
from contextlib import closing
import sqlite3
import time
import unittest
from unittest.mock import patch

from tests.test_system_attack_grant import SystemFixture
from wingsdesk.server import system_access, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import workspace_use


class Stability(SystemFixture):
    def restart(self):
        """What a new start of the app begins with: the files, and nothing in memory."""
        workspace_use._access = None
        system_access._ends.clear()

    def now(self):
        return self.access().system_now("alpha", self.member)

    async def test_a_hundred_times_in_a_row(self):
        member = workspace_use.access()
        for n in range(100):
            await self.given(n % 3)
            self.assertIsNotNone(self.now(), n)
            self.assertEqual((await self.end()).status_code, 200, n)
            self.assertIsNone(self.now(), n)
            await member.collect(self.fx.key)  # the member's app fetches its letters, as in use
        self.assertEqual(self.sql("SELECT count(*) FROM system_grants WHERE ended IS NULL"), [(0,)])
        self.assertLessEqual(len(system_access._ends), 1)

    async def test_a_member_whose_box_is_full(self):
        """The member's app fetches nothing: an answer of the owner says what is true, and End always ends."""
        self.fx.host.rate = lambda *a: None
        try:
            for n in range(150):
                await self.access().write("alpha", self.member, "result", workspace=self.id)
        except Exception as error:
            self.assertEqual(getattr(error, "status_code", None), 413)
        response = await self.give()
        self.assertEqual(response.status_code == 200, self.now() is not None, (response.status_code, response.text))
        self.assertEqual((await self.end()).status_code, 200)
        self.assertIsNone(self.now())

    async def test_end_counts_although_it_cannot_be_saved(self):
        await self.given(0)
        with patch.object(system_access, "end", side_effect=sqlite3.OperationalError("disk full")):
            response = await self.end()
            self.assertLess(response.status_code, 500)
            self.assertIsNone(self.now())
            self.assertFalse(self.access().gate.allowed(self.link, self.member)["delete"])
        for _ in range(100):  # saved as soon as it is possible, so that it holds after a restart too
            if self.sql("SELECT count(*) FROM system_grants WHERE ended IS NULL") == [(0,)]:
                break
            await asyncio.sleep(.1)
        system_access.over.clear()
        self.restart()
        self.assertIsNone(self.now())

    async def test_the_log_has_a_limit(self):
        with patch.object(system_access, "LOGGED", 20):
            for n in range(30):
                await self.given()
                await self.end()
        self.assertLessEqual(self.sql("SELECT count(*) FROM system_log")[0][0], 20)

    async def test_many_members(self):
        with closing(workspaces.database(self.root)) as db:
            scope = db.execute("SELECT scope FROM links WHERE token=?", (self.link,)).fetchone()[0]
            grants = [system_access.give(db, link=self.link, room="r", me="owner", member=f"m{n}", name=f"N{n}", channel="alpha",
                                         workspace=self.id, minutes=5) for n in range(200)]
            self.enterContext(patch.dict(system_access.present, {k: lambda grant: ("", False) for k in system_access.present}))
            for n, grant in enumerate(grants):
                self.assertEqual(system_access.live(db, scope, f"m{n}")["id"], grant["id"])
            self.assertTrue(system_access.end(db, grants[7]["id"], "test"))
            self.assertFalse(system_access.end(db, grants[7]["id"], "test"))
            self.assertIsNone(system_access.live(db, scope, "m7"))
            self.assertIsNotNone(system_access.live(db, scope, "m8"))

    async def test_restart(self):
        grant = await self.given()
        self.restart()
        self.assertEqual(self.now()["id"], grant["id"])
        await self.end()
        self.restart()
        self.assertIsNone(self.now())

    async def test_it_runs_out_and_stays_out(self):
        await self.given(1)
        real = time.time
        with patch.object(system_access.time, "time", lambda: real() + 61):
            self.assertIsNone(self.now())
            await self.assert_none()

    async def test_clock_set_back(self):
        await self.given(1)
        self.assertIsNotNone(self.now())
        clock, mono = time.time, time.monotonic
        with patch.object(system_access.time, "time", lambda: clock() - 3600):
            self.assertIsNone(self.now(), "before it was given")
        with patch.object(system_access.time, "monotonic", lambda: mono() + 61):
            self.assertIsNone(self.now(), "the clock stands still, the time is over all the same")

    async def test_broken_records_open_nothing(self):
        await self.given(0)
        self.assertIsNotNone(self.now(), "control")
        for column, value in (("until", "never"), ("until", -1), ("until", b"\xff"), ("made", "x"), ("made", 9e18), ("folder", ""), ("folder", "/"),
                              ("link", "x"), ("scope", "host:x"), ("scope", ""), ("room", "x"), ("me", "x"), ("name", "x"), ("member", "owner"), ("ended", 0)):
            with self.subTest(column=column, value=value):
                old = self.sql(f"SELECT {column} FROM system_grants")[0][0]
                self.sql(f"UPDATE system_grants SET {column}=?", value)
                self.assertIsNone(self.now())
                self.assertIsNone(self.access().system_now("alpha", "owner"))
                self.assertEqual((await self.client.get("/api/workspace-use?channel=alpha")).status_code, 200)
                self.sql(f"UPDATE system_grants SET {column}=?,ended=NULL,why=NULL", old)
                system_access._ends.clear()

    async def test_no_table_no_access(self):
        await self.given(0)
        self.sql("DROP TABLE system_grants")
        self.assertIsNone(self.now())
        self.assertFalse(self.access().gate.allowed(self.link, self.member)["delete"])

    async def test_a_locked_database_gives_no_access(self):
        await self.given(0)
        with closing(sqlite3.connect(self.root / "workspaces.sqlite3")) as other:
            other.execute("DELETE FROM system_log")
            with patch.object(workspaces, "BUSY", .05):
                try:
                    got = self.now()
                except Exception as error:
                    self.fail(f"system_now must answer: {error!r}")
            other.rollback()
        self.assertTrue(got is None or got["member"] == self.member)

    async def test_an_old_backup_does_not_bring_it_back_after_the_time(self):
        await self.given(1)
        with closing(sqlite3.connect(self.root / "workspaces.sqlite3")) as db, closing(sqlite3.connect(":memory:")) as copy:
            db.backup(copy)
            await self.end()
            copy.backup(db)
        self.restart()
        real = time.time
        with patch.object(system_access.time, "time", lambda: real() + 61):
            self.assertIsNone(self.now())

    async def test_reads_and_ends_together(self):
        await self.given(0)
        gate = self.access().gate

        def look():
            seen = []
            for _ in range(20):
                try:
                    seen.append(gate.allowed(self.link, self.member)["delete"])
                except ChangesError as error:  # it ended while this was read
                    self.assertEqual(error.status, 403)
                    seen.append(False)
            return seen
        looks = [asyncio.to_thread(look) for _ in range(8)]
        await asyncio.gather(self.end(), *looks)
        self.assertFalse(any(look()))


if __name__ == "__main__":
    unittest.main()
