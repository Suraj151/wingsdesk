"""Letters between members' apps, and what an owner's app does with them. The host is a small stand-in here."""
import time
import asyncio
import sqlite3
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from fastapi import HTTPException

from wingsdesk.server import workspaces
from wingsdesk.server.workspace_access import Access
from wingsdesk.server.workspace_gate import Gate
from wingsdesk.sharing.letters import SIZE, WAITING, Letters
from wingsdesk.sharing.work import access_name

PEOPLE = {"owner": "maya", "b": "ben", "c": "carol"}


def mailbox():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("CREATE TABLE members(id TEXT PRIMARY KEY, room TEXT)")
    db.executemany("INSERT INTO members VALUES(?,'r')", [("b",), ("c",)])
    return Letters(db)


class LettersTest(unittest.TestCase):
    def setUp(self):
        self.box = mailbox()

    def test_only_the_addressee_reads_a_letter_until_it_is_handled(self):
        n = self.box.send("r", "b", {"to": "owner", "kind": "ask", "body": {"x": 1}})["id"]
        self.assertEqual(self.box.newest("r", "owner"), n)
        self.assertEqual(self.box.newest("r", "c"), 0)
        self.assertEqual(self.box.fetch("r", "c", {}), [])
        self.assertEqual(self.box.fetch("r", "owner", {}), [{"id": n, "from": "b", "kind": "ask", "body": {"x": 1}}])
        self.assertEqual(self.box.fetch("r", "owner", {"after": n}), [])
        self.assertEqual(self.box.newest("r", "owner"), 0)

    def test_refuses_strangers_oneself_bad_kinds_and_too_much(self):
        for data in ({"to": "b"}, {"to": "x"}, {"to": "c", "kind": "Bad kind"}, {"to": "c", "kind": "ask", "body": []},
                     {"to": "c", "kind": "ask", "body": {"t": "x" * SIZE}}):
            with self.assertRaises(HTTPException):
                self.box.send("r", "b", {"kind": "ask", "body": {}, **data})
        for sender in ("b", "owner"):  # each may take half of the box
            for _ in range(WAITING // 2):
                self.box.send("r", sender, {"to": "c", "kind": "ask", "body": {}})
            with self.assertRaises(HTTPException):
                self.box.send("r", sender, {"to": "c", "kind": "ask", "body": {}})

    def test_leaving_removes_letters_and_copies(self):
        self.box.db.execute("INSERT INTO workspace_names VALUES(?,'r','shop')", ("a" * 32,))
        self.box.offer("r", "b", {"ids": ["a" * 32, "f" * 32]})
        self.assertEqual(self.box.copies("r"), {"a" * 32: ["b"]})
        self.box.send("r", "b", {"to": "c", "kind": "ask", "body": {}})
        self.box.db.execute("DELETE FROM members WHERE id='b'")
        self.assertEqual((self.box.copies("r"), self.box.fetch("r", "c", {})), ({}, []))


class AccessTest(unittest.TestCase):
    """Three apps on one host. Only maya has a folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.shop = root / "shop"
        self.shop.mkdir()
        (self.shop / "a.txt").write_text("one\n")
        self.box, self.apps, self.events = mailbox(), {}, []
        for me in PEOPLE:
            data = root / me
            data.mkdir()
            made = workspaces.local({"server": {"data_dir": str(data)}}, "launch", "shop")[0] if me == "owner" else None
            if made:
                self.link, self.id = made["link_id"], made["id"]
                workspaces.link(data, self.link, self.shop)
                self.box.db.execute("INSERT INTO workspace_names VALUES(?,'r','shop')", (self.id,))
            self.apps[me] = self.app(me, data)

    def app(self, me, data):
        async def entries(channel):
            return [{"id": self.id, "name": "shop", "linked": me == "owner", "link_id": self.link if me == "owner" else None,
                     "copies": self.box.copies("r").get(self.id, [])}]

        async def execute(channel, method, path, data=None, **_):
            if path == "copies":
                return self.box.offer("r", me, data)
            if method == "GET":
                return self.box.fetch("r", me, data)
            sent = self.box.send("r", me, data)
            asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self.apps[data["to"]].collect("launch")))
            return sent

        async def announce(event):
            self.events.append((me, event["type"]))
        return Access(data, Gate(data), entries, execute, lambda channel: ("r", me, PEOPLE), announce)

    def run_(self, work):
        async def go():
            for app in self.apps.values():
                await app.view("launch")
            return await work(self.apps["owner"], self.apps["b"], self.apps["c"])
        return asyncio.run(go())

    async def settle(self):
        for _ in range(20):
            await asyncio.sleep(.01)

    RIGHTS = dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])

    def test_nothing_without_an_answer_and_nothing_for_others(self):
        async def work(maya, ben, carol):
            with self.assertRaises(HTTPException):
                await ben.read("launch", self.id, "owner", "a.txt")
            self.events.clear()
            await ben.ask("launch", self.id, "owner")
            self.assertIn(("b", "workspace_access"), self.events)  # an agent may have asked: ben's own page learns of it
            await self.settle()
            self.assertEqual([a["name"] for a in (await maya.view("launch"))["workspaces"][0]["asks"]], ["ben"])
            self.events.clear()
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            self.assertIn(("owner", "workspace_access"), self.events)  # and maya's second window that it is answered
            await self.settle()
            self.assertEqual((await ben.read("launch", self.id, "owner", "a.txt"))["text"], "one\n")
            with self.assertRaises(HTTPException):
                await carol.read("launch", self.id, "owner", "a.txt")
            await maya.answer("launch", self.id, "b", None)
            await self.settle()
            with self.assertRaises(HTTPException):
                await ben.read("launch", self.id, "owner", "a.txt")
        self.run_(work)

    def test_an_answer_nobody_asked_for_gives_the_sender_nothing(self):
        async def work(maya, ben, carol):
            self.box.send("r", "c", {"to": "owner", "kind": "answer", "body": {"workspace": self.id, "rights": self.RIGHTS}})
            await maya.collect("launch")
            with self.assertRaises(HTTPException):
                await carol.read("launch", self.id, "owner", "a.txt")
        self.run_(work)

    def test_broken_letters_do_not_stop_the_next_one(self):
        async def work(maya, ben, carol):
            for kind, body in (("ask", {}), ("change", {"workspace": self.id, "files": 7, "ref": []}), ("files", {"workspace": ["x"]}), ("other", {"workspace": self.id})):
                self.box.send("r", "c", {"to": "owner", "kind": kind, "body": body})
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            self.assertEqual([a["name"] for a in (await maya.view("launch"))["workspaces"][0]["asks"]], ["ben"])
        self.run_(work)

    def test_an_answer_that_is_too_large_is_said(self):
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            (self.shop / "odd.txt").write_text("\x01" * 512 * 1024)  # six times as long on its way
            with self.assertRaises(HTTPException) as caught:
                await ben.read("launch", self.id, "owner", "odd.txt")
            self.assertIn("too much at once", caught.exception.detail)
            self.assertEqual((await ben.read("launch", self.id, "owner", "a.txt"))["text"], "one\n")
        self.run_(work)

    def test_a_closed_app_is_said_and_a_late_change_is_still_written_once(self):
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            version = (await ben.read("launch", self.id, "owner", "a.txt"))["version"]
            real, maya.collect = maya.collect, lambda channel: asyncio.sleep(0)
            with unittest.mock.patch("wingsdesk.server.workspace_access.WAIT", .1):
                said = await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version=version, text="two\n")])
            self.assertIn("waits there", said["said"])
            self.assertEqual((await ben.view("launch"))["workspaces"][0]["sent"][0]["state"], "waiting")
            maya.collect = real
            await maya.collect("launch")
            await maya.collect("launch")
            self.assertEqual((self.shop / "a.txt").read_text(), "two\n")
            self.assertEqual(len(maya.gate.view(self.link)["history"]), 1)
            await self.settle()
            self.assertEqual((await ben.view("launch"))["workspaces"][0]["sent"][0]["state"], "applied")
        self.run_(work)

    # --- The app ends, or the disk is full, while a letter is handled ---

    async def stopped(self, me, part, work):
        """`me`'s app ends inside `part`, and is started again on the same data."""
        class Killed(BaseException):
            pass
        app, gone = self.apps[me], lambda channel: asyncio.sleep(0)
        collect, app.collect = app.collect, gone  # the letter waits at the host
        with unittest.mock.patch("wingsdesk.server.workspace_access.WAIT", .05):
            await work()
        await asyncio.sleep(.02)
        with unittest.mock.patch.object(app, part, side_effect=Killed), self.assertRaises(Killed):
            await collect("launch")
        app.db.close()
        self.apps[me] = self.app(me, app.folder)
        await self.apps[me].collect("launch")
        await self.settle()
        return self.apps[me]

    async def row(self, me):
        return (await self.apps[me].view("launch"))["workspaces"][0]

    def test_a_question_and_its_answer_survive_a_stop(self):
        async def work(maya, ben, carol):
            await self.stopped("owner", "handle", lambda: ben.ask("launch", self.id, "owner"))
            self.assertEqual([a["name"] for a in (await self.row("owner"))["asks"]], ["ben"])
            await self.stopped("b", "handle", lambda: self.apps["owner"].answer("launch", self.id, "b", self.RIGHTS))
            self.assertEqual((await self.row("b"))["copies"][0]["state"], "allowed")
        self.run_(work)

    def test_a_question_waits_while_the_disk_is_full(self):
        async def work(maya, ben, carol):
            with unittest.mock.patch.object(maya, "handle", side_effect=sqlite3.OperationalError("database or disk is full")):
                await ben.ask("launch", self.id, "owner")
                await self.settle()
            await maya.collect("launch")
            self.assertEqual([a["name"] for a in (await self.row("owner"))["asks"]], ["ben"])
        self.run_(work)

    def changed(self, part):
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            version = (await ben.read("launch", self.id, "owner", "a.txt"))["version"]
            maya = await self.stopped("owner", part, lambda: ben.change(
                "launch", self.id, "owner", [dict(path="a.txt", op="modify", version=version, text="two\n")]))
            await maya.collect("launch")
            return (await self.row("b"))["sent"][0], (self.shop / "a.txt").read_text(), len(maya.gate.view(self.link)["history"])
        return self.run_(work)

    def test_a_change_that_a_stop_interrupted_is_said(self):
        sent, text, times = self.changed("handle")
        self.assertEqual((sent["state"], text, times), ("declined", "one\n", 0))
        self.assertIn("send it again", sent["reason"])

    def test_a_change_that_was_written_before_the_stop_is_said_and_not_written_twice(self):
        sent, text, times = self.changed("write")
        self.assertEqual((sent["state"], text, times), ("applied", "two\n", 1))

    def test_letters_arrive_after_the_host_went_back_to_an_older_copy(self):
        async def work(maya, ben, carol):
            old = "\n".join(self.box.db.iterdump())
            for _ in range(3):
                await ben.ask("launch", self.id, "owner")
                await self.settle()
            await maya.answer("launch", self.id, "b", None)
            await self.settle()
            self.box.db = sqlite3.connect(":memory:", check_same_thread=False)
            self.box.db.executescript(old)
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            self.assertEqual([a["name"] for a in (await self.row("owner"))["asks"]], ["ben"])
        self.run_(work)

    def test_numbers_are_never_given_twice(self):
        """The host went back, and others got letters first: the new one for the owner must not count as read."""
        old = "\n".join(self.box.db.iterdump())
        room = next(iter(r[0] for r in self.box.db.execute("SELECT room FROM members")))
        people = [m for m in self.box.members(room) if m != "owner"]
        read = [self.box.send(room, people[0], dict(to="owner", kind="ask", body={}))["id"] for _ in range(3)][-1]
        self.box.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.box.db.executescript(old)
        time.sleep(.02)  # going back takes longer than a letter
        new = self.box.send(room, people[0], dict(to="owner", kind="ask", body={"new": 1}))["id"]
        for _ in range(3):
            self.box.send(room, "owner", dict(to=people[0], kind="ask", body={}))
        self.assertEqual([l["id"] for l in self.box.fetch(room, "owner", {"after": read})], [new])

    def test_a_served_agent_is_remembered(self):
        app = self.apps["b"]
        self.assertFalse(app.has_served("x:1"))
        app.served("x:1")
        self.assertTrue(app.has_served("x:1"))
        self.assertFalse(app.has_served("x:2"))


class NamesTest(unittest.TestCase):
    def test_the_grey_line_uses_the_owners_words(self):
        base = dict(read=True, create=True, modify=True, delete=False)
        self.assertEqual(access_name(dict(base, review="before")), "Suggest edits")
        self.assertEqual(access_name(dict(base, review="end")), "Edit and review later")
        self.assertEqual(access_name(dict(base, delete=True, review="full")), "Full access")
        self.assertEqual(access_name(dict(read=True, review="before")), "Read only")
        self.assertEqual(access_name(dict(base, modify="yes", review="end")), "Custom access")


if __name__ == "__main__":
    unittest.main()
