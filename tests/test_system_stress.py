"""Full system access under stress: kill -9 during writes, damaged files, two writers, a disk that is full, many grants
and terminals in a row. Always: it refuses when in doubt, nothing is invented or comes back, nothing is left open."""
import asyncio
from contextlib import closing
import gc
import os
from pathlib import Path
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tracemalloc
import unittest
from unittest.mock import AsyncMock, patch

from tests import test_system_attack_terminal as terminals
from tests.test_system_attack_grant import SystemFixture
from wingsdesk.agents import trigger_queue
from wingsdesk.server import system_access, workspaces
from wingsdesk.server.routes import workspace_use

ROOT = Path(__file__).resolve().parents[1]
# Gives, notes an order and ends without a pause. A line is printed only after the change is committed.
WRITER = """
import sys
from contextlib import closing
from pathlib import Path
from wingsdesk.server import system_access as access, workspaces
folder, member, rounds = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
for n in range(rounds):
    with closing(workspaces.database(folder)) as db:
        grant = access.give(db, link="a", room="room", me="owner", member=member, name="N", channel="one", workspace="A", minutes=5)
        print("gave", grant["id"], flush=True)
        access.order(db, grant["id"], "one", n, "bot")
        if n % 2:
            access.end(db, grant["id"], "test")
            print("ended", grant["id"], flush=True)
"""


def store(test):
    folder = Path(test.enterContext(tempfile.TemporaryDirectory()))
    with closing(workspaces.database(folder)) as db, db:
        db.execute("INSERT INTO links VALUES('a','host:room','A',?)", (str(folder),))
    workspaces.release(folder / "workspaces.sqlite3")
    return folder


def writer(folder, member, rounds=100000):
    return subprocess.Popen([sys.executable, "-B", "-c", WRITER, str(folder), member, str(rounds)], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


class Crashes(unittest.TestCase):
    def check(self, folder, gave, ended, members):
        with closing(sqlite3.connect(folder / "workspaces.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            rows = dict(db.execute("SELECT id, ended IS NULL FROM system_grants"))
            running = db.execute("SELECT member FROM system_grants WHERE ended IS NULL").fetchall()
            self.assertEqual(len(running), len(set(running)), "two running grants for one member")
            self.assertLessEqual({m for m, in running}, members)
            self.assertEqual(db.execute("SELECT count(*) FROM system_orders WHERE grant_id NOT IN (SELECT id FROM system_grants)").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT count(*) FROM links").fetchone(), (1,), "a workspace was lost or invented")
        self.assertEqual(gave - set(rows), set(), "a confirmed grant was lost")
        self.assertEqual({g for g in ended if rows.get(g)}, set(), "an ended grant came back")

    def test_killed_during_writes(self):
        folder, gave, ended = store(self), set(), set()
        for _ in range(30):
            child = writer(folder, "b")
            first = child.stdout.readline()
            try:
                out, errors = child.communicate(timeout=random.uniform(0, .08))
            except subprocess.TimeoutExpired:
                child.kill()
                out, errors = child.communicate()
            self.assertTrue(first, errors)
            for line in (first + out).split("\n")[:-1]:
                what, key = line.split()
                (gave if what == "gave" else ended).add(key)
            self.check(folder, gave, ended, {"b"})

    def test_two_processes_writing(self):
        folder, gave, ended = store(self), set(), set()
        children = [writer(folder, "b", 150), writer(folder, "b", 150), writer(folder, "c", 150)]
        for child in children:
            out, errors = child.communicate(timeout=60)
            self.assertEqual(child.returncode, 0, errors[-1500:])
            for line in out.splitlines():
                what, key = line.split()
                (gave if what == "gave" else ended).add(key)
        self.assertEqual(len(gave), 450)
        self.check(folder, gave, ended, {"b", "c"})


class Damage(unittest.TestCase):
    def test_truncated_and_bit_flipped_file_gives_nothing_new(self):
        """The one grant is over. No damage may make it, or another one, count again."""
        folder = store(self)
        path = folder / "workspaces.sqlite3"
        with closing(workspaces.database(folder)) as db:
            grant = system_access.give(db, link="a", room="room", me="owner", member="b", name="N", channel="one", workspace="A", minutes=5)
            system_access.end(db, grant["id"], "test")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        workspaces.release(path)
        whole, rng = path.read_bytes(), random.Random(7)
        damaged = [whole[:int(len(whole) * part)] for part in (0, .001, .1, .25, .5, .75, .9, .999)]
        for _ in range(300):
            data = bytearray(whole)
            for _ in range(rng.choice((1, 4, 32))):
                data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
            damaged.append(bytes(data))
        came_back = []
        for number, data in enumerate(damaged):
            for side in ("-wal", "-shm"):
                path.with_name(path.name + side).unlink(missing_ok=True)
            path.write_bytes(data)
            try:
                with closing(sqlite3.connect(path)) as db:
                    if system_access.live(db, "host:room", "b"):
                        came_back.append((number, db.execute("PRAGMA integrity_check").fetchone()[0][:80]))
            except sqlite3.Error:
                pass  # refused
        self.assertEqual(came_back, [])


class FullDisk(SystemFixture):
    def block(self, event):
        self.sql(f"CREATE TRIGGER full BEFORE {event} ON system_grants BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END")

    async def answered(self, call):
        try:
            return (await call).status_code
        except sqlite3.Error:
            return 500

    async def test_nothing_is_given(self):
        await self.given()
        await self.end()
        self.block("INSERT")
        self.assertNotEqual(await self.answered(self.give()), 200)
        await self.assert_none()

    async def test_end_that_cannot_be_written_still_refuses(self):
        await self.given()
        self.block("UPDATE")
        await self.answered(self.end())
        self.assertIsNone(self.access().system_now("alpha", self.member), "End failed to write and the access stayed")

    async def test_an_end_that_cannot_be_written_holds_after_a_restart(self):
        await self.given()
        self.block("UPDATE")
        await self.answered(self.end())
        workspace_use._access = None  # what a new start of the app begins with: the files, nothing in memory
        system_access._ends.clear()
        system_access.over.clear()
        self.assertIsNone(self.access().system_now("alpha", self.member))


class Marks(SystemFixture):
    """The file beside the database that says a grant may still count."""

    def mark(self, grant):
        return self.root / "system-live" / grant["id"]

    def restart(self):
        workspace_use._access = None
        system_access._ends.clear()
        system_access.over.clear()

    def now(self):
        return self.access().system_now("alpha", self.member)

    async def test_without_its_mark_a_grant_is_over_and_the_member_is_told(self):
        """A data folder that was moved, copied or restored without the marks."""
        grant = await self.given()
        self.restart()
        self.assertEqual(self.now()["id"], grant["id"], "control: a restart alone ends nothing")
        self.mark(grant).unlink()
        self.assertIsNone(self.now())
        self.access().watch()
        for _ in range(100):
            if self.sql("SELECT ended IS NOT NULL,told FROM system_grants") == [(1, 1)]:
                break
            await asyncio.sleep(.1)
        self.assertEqual(self.sql("SELECT ended IS NOT NULL,told FROM system_grants"), [(1, 1)])

    async def test_a_planted_mark_revives_nothing(self):
        grant = await self.given()
        await self.end()
        for key in (grant["id"], "0" * 32, "x", "../x"):
            path = self.root / "system-live" / key
            path.touch()
            self.restart()
            self.assertIsNone(self.now(), key)
        self.assertEqual(self.sql("SELECT count(*) FROM system_grants WHERE ended IS NULL"), [(0,)])

    async def test_a_stop_between_the_mark_and_the_database(self):
        class Stopped(BaseException):
            pass
        grant = await self.given()
        with closing(workspaces.database(self.root)) as db, patch.object(system_access.time, "time", side_effect=Stopped), self.assertRaises(Stopped):
            system_access.end(db, grant["id"], "test")  # the mark is gone, the database was not reached
        self.assertEqual(self.sql("SELECT count(*) FROM system_grants WHERE ended IS NULL"), [(1,)])
        self.restart()
        self.assertIsNone(self.now())
        self.assertEqual((await self.end()).status_code, 200)
        with patch.object(system_access, "note", side_effect=Stopped), closing(workspaces.database(self.root)) as db, self.assertRaises(Stopped):
            system_access.give(db, link=self.link, room=grant["room"] if "room" in grant else "r", me="owner", member=self.member, name="Asha",
                               channel="alpha", workspace=self.id, minutes=5)  # the mark is there, the grant is not saved
        self.restart()
        self.assertIsNone(self.now())
        left, = (self.root / "system-live").iterdir()
        os.utime(left, (1, 1))
        await self.given()
        self.assertFalse(left.exists())

    async def test_neither_the_mark_nor_the_database_can_be_changed(self):
        """The access ends at once, and the owner is told that it could come back."""
        await self.given()
        self.sql("CREATE TRIGGER full BEFORE UPDATE ON system_grants BEGIN SELECT RAISE(ABORT, 'disk is full'); END")
        real = os.unlink

        def refused(path, *a, **k):
            if "system-live" in str(path):
                raise PermissionError(path)
            return real(path, *a, **k)
        with patch.object(system_access.os, "unlink", refused):
            for _ in range(2):  # also the second time
                response = await self.end()
                self.assertEqual(response.status_code, 507, response.text)
                self.assertIn("could not save", response.text)
                self.assertIsNone(self.now())
            answer = await self.client.post("/api/workspace-use/answer", json=self.files_only())
            self.assertEqual(answer.status_code, 507, answer.text)
        self.sql("DROP TRIGGER full")
        for _ in range(100):  # the watcher saves it as soon as it can
            if self.sql("SELECT count(*) FROM system_grants WHERE ended IS NULL") == [(0,)]:
                break
            await asyncio.sleep(.1)
        self.restart()
        self.assertIsNone(self.now())

    async def test_the_database_cannot_even_be_opened(self):
        grant = await self.given()
        with patch.object(system_access, "end", side_effect=sqlite3.OperationalError("unable to open database file")):
            self.assertEqual((await self.end()).status_code, 200)
        self.assertFalse(self.mark(grant).exists())

    async def test_no_mark_can_be_made(self):
        with patch.object(system_access.os, "makedirs", side_effect=PermissionError):
            try:
                self.assertNotEqual((await self.give()).status_code, 200)
            except PermissionError:
                pass
        self.assertIsNone(self.now())
        self.assertEqual(self.sql("SELECT count(*) FROM system_grants"), [(0,)])

    async def test_no_mark_stays_of_replaced_moved_and_ended_ones(self):
        for _ in range(5):
            grant = await self.given()
        self.assertEqual([p.name for p in (self.root / "system-live").iterdir() if p.name != grant["id"]][1:], [])
        other = self.shop.with_name(self.shop.name + "-2")
        other.mkdir()
        self.addCleanup(other.rmdir)
        workspaces.link(self.root, self.link, other)
        with closing(workspaces.database(self.root)) as db:
            system_access.running(db)
        self.assertEqual(list((self.root / "system-live").iterdir()), [])


class MemberAway(SystemFixture):
    async def test_a_give_that_is_refused_gives_nothing(self):
        """The member does not fetch: after many letters the host takes no more, and the owner is told it failed."""
        for _ in range(150):
            answer = await self.give(0)
            if answer.status_code != 200:
                return await self.assert_none(f"the owner was told {answer.status_code}: {answer.text}")
            await self.end()


class DamagedQueue(unittest.TestCase):
    def read(self, files):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        queue = folder / "bot_queue.jsonl"
        for suffix, data in files.items():
            Path(str(queue) + suffix).write_bytes(data)
        got = []
        with trigger_queue.pickup(queue) as snapshot:
            for end, entries in snapshot.batches(lambda path, item: True, lambda item: item.get("channel", "general")):
                snapshot.skip(end)
                got += [e.get("text") for e in entries]
        return got, [p.name for p in folder.iterdir()]

    def test_a_damaged_line_is_kept_aside_and_the_others_arrive(self):
        good = b'{"channel":"two","text":"good"}\n'
        for bad in (b'{"channel":5}', b'{"channel":["x"]}', b'{"job_id":[1]}', b'{"pending_ids":5}', b'{"deadline_events":5}',
                    b"[" * 200000, b"\xff{", b'{"channel":"gen'):
            with self.subTest(bad=bad[:30]):
                got, names = self.read({"": bad + b"\n" + good})
                self.assertEqual(got, ["good"])
                self.assertTrue([n for n in names if ".damaged-" in n], names)

    def test_a_damaged_cursor_keeps_everything_aside(self):
        rows = b'{"text":"a"}\n{"text":"b"}\n'
        for cursor in (b'{"done":"x"}', b'{"done":999}', b'{"done":-5}', b'{"done":1,"attempt":"a"}', b"[1]", b'{"done": 1, "att'):
            with self.subTest(cursor=cursor):
                got, names = self.read({".pending": rows, ".cursor": cursor})
                self.assertEqual(got, [])
                self.assertTrue([n for n in names if ".uncertain-" in n], names)


class InARow(SystemFixture):
    async def test_two_hundred_leave_nothing_behind(self):
        self.enterContext(patch.object(self.access(), "write", AsyncMock()))  # no letters: the member is not here to fetch them
        def count():
            gc.collect()
            return (len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else 0,
                    threading.active_count(), len(asyncio.all_tasks()))

        async def some(n):
            for _ in range(n):
                await self.given(0)
                self.assertEqual((await self.end()).status_code, 200)
            await asyncio.sleep(1.2)  # the watcher stops when nothing runs

        await some(20)
        before = count()
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        await some(20)
        first = tracemalloc.get_traced_memory()[0]
        await some(180)
        gc.collect()
        grown = tracemalloc.get_traced_memory()[0] - first
        after = count()
        await self.assert_none()
        for name, a, b in zip(("open files", "threads", "tasks"), before, after):
            self.assertLessEqual(b, a + 3, f"{name}: {a} -> {b}")
        self.assertLess(grown, 4_000_000, f"memory grew by {grown} bytes in 180 grants")


@unittest.skipUnless(os.name == "posix" and os.path.isdir("/proc/self/fd"), "Linux")
class Terminals(unittest.TestCase):
    setUp = terminals.TerminalAttacks.setUp
    stop, run_, give, offer, answer, connect, opened, type, until, pid = (terminals.TerminalAttacks.__dict__[n] for n in (
        "stop", "run_", "give", "offer", "answer", "connect", "opened", "type", "until", "pid"))

    def end(self):
        self.run_(self.access.system_end, "general", "b")

    def gone(self, pid):
        for _ in range(100):
            if not terminals.alive(pid):
                return True
            threading.Event().wait(.05)
        return False

    def test_fifty_terminals_opened_and_closed(self):
        self.give()
        pids, before = [], None
        for n in range(50):
            key = self.opened()
            with self.connect(key) as ws:
                pids.append(self.pid(ws))
            self.run_(self.access.pairings.signal, "general", "b", dict(id=key, workspace=self.row["id"], step="end"))
            if n == 4:
                before = len(os.listdir("/proc/self/fd"))
        self.assertEqual([p for p in pids if not self.gone(p)], [])
        gc.collect()
        self.assertLessEqual(len(os.listdir("/proc/self/fd")), before + 5)
        self.assertEqual(len(self.access.pairings.items), 0)

    def test_end_during_a_paste_flood(self):
        for _ in range(5):
            self.give()
            key = self.opened()
            with self.connect(key) as ws:
                pid = self.pid(ws)
                ws.send_json(dict(type="input", data="cat >/dev/null\r"))
                for _ in range(100):
                    ws.send_json(dict(type="input", data="x" * 1000 + "\r"))
                self.end()
                self.assertTrue(self.gone(pid), "the shell lived on after End")
            self.assertNotEqual(self.answer(key).status_code, 200)


if __name__ == "__main__":
    unittest.main()
