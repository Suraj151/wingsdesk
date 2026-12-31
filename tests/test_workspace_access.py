"""Letters between members' apps, and what an owner's app does with them. The host is a small stand-in here."""
import time
import json
import asyncio
import sqlite3
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException

from wingsdesk.server.changes import ChangesError
from wingsdesk.server import workspaces
from wingsdesk.server.workspace_access import Access
from wingsdesk.server.workspace_gate import Gate
from wingsdesk.sharing import letters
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

    def test_a_clock_that_was_set_back_loses_no_letter(self):
        """The host went back to a copy of its data, and its clock says an earlier hour. It is started twice before anybody asks."""
        clock = [time.time()]
        self.enterContext(patch.object(letters, "time", Mock(time=lambda: clock[0])))
        send = lambda n, to="owner": self.box.send("r", "b", {"to": to, "kind": "ask", "body": {"n": n}})  # noqa: E731
        texts = lambda rows: [r["body"]["n"] for r in rows]  # noqa: E731
        send(1)
        read = self.box.fetch("r", "owner", {})[-1]["id"]
        self.assertEqual(self.box.fetch("r", "owner", {"after": read}), [])
        old = "\n".join(self.box.db.iterdump())
        for n in (2, 3):
            clock[0] += 60
            send(n)
        rows = self.box.fetch("r", "owner", {"after": read})
        self.assertEqual(texts(rows), [2, 3])
        read = rows[-1]["id"]
        self.box.fetch("r", "owner", {"after": read})
        for _ in range(2):  # going back twice as well
            db = sqlite3.connect(":memory:", check_same_thread=False)
            db.executescript(old)
            clock[0] -= 3600
            self.box = Letters(db)
            send(4)
            send(9, "c")
            self.box = Letters(db)
            send(5)
            rows = self.box.fetch("r", "owner", {"after": read})
            self.assertEqual(texts(rows), [4, 5])
            self.assertTrue(read < rows[0]["id"] < rows[1]["id"])
            self.assertEqual(rows, self.box.fetch("r", "owner", {"after": read}), "not answered yet: the same once more")
            read = rows[-1]["id"]
            self.assertEqual(self.box.fetch("r", "owner", {"after": read}), [])
            send(6)
            rows = self.box.fetch("r", "owner", {"after": read})
            self.assertEqual(texts(rows), [6])
            read = rows[-1]["id"]
            self.box.fetch("r", "owner", {"after": read})
            self.assertEqual(texts(self.box.fetch("r", "c", {})), [9])

    def test_a_position_that_no_clock_reaches_is_refused(self):
        for after in (2 ** 63, 2 ** 52, -1, True, "1"):
            with self.assertRaises(HTTPException):
                self.box.fetch("r", "c", {"after": after})

    def test_a_made_up_position_stops_nobody(self):
        old = "\n".join(self.box.db.iterdump())
        self.assertEqual(self.box.fetch("r", "c", {"after": 2 ** 52 - 1}), [])
        send = lambda n, to="owner": self.box.send("r", "b", {"to": to, "kind": "ask", "body": {"n": n}})["id"]  # noqa: E731
        for n in (1, 2, 3):
            send(n, "c")
            send(n)
        rows = self.box.fetch("r", "owner", {})
        self.assertEqual([r["body"]["n"] for r in rows], [1, 2, 3])
        self.assertEqual(self.box.fetch("r", "owner", {"after": rows[0]["id"]}), rows[1:])
        self.box.fetch("r", "owner", {"after": rows[-1]["id"]})
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.executescript(old)  # and the host goes back
        self.box = Letters(db)
        with patch.object(letters, "time", Mock(time=lambda: 1e9)):
            send(4)
            self.assertEqual([r["body"]["n"] for r in self.box.fetch("r", "owner", {"after": rows[-1]["id"]})], [4])

    def test_many_letters_in_one_instant_have_numbers_of_their_own(self):
        with patch.object(letters, "time", Mock(time=lambda: 1e9)):
            for n in range(40):
                self.box.send_many("r", "owner", ["b", "c"], "ask", {"n": n})
                self.box.send("r", "b", {"to": "owner", "kind": "ask", "body": {"n": n}})
            for who in PEOPLE:
                self.assertEqual([x["body"]["n"] for x in self.box.fetch("r", who, {})], list(range(40)))

    def test_a_box_of_an_earlier_version_goes_on(self):
        """What was read there still counts as read, and a letter that waits there comes once."""
        first = self.box.send("r", "b", {"to": "owner", "kind": "ask", "body": {"n": 1}})["id"]
        self.box.send("r", "b", {"to": "owner", "kind": "ask", "body": {"n": 2}})
        self.box.db.executescript("DROP TRIGGER letters_told_leave; DROP TABLE letters_told")
        self.box = Letters(self.box.db)
        rows = self.box.fetch("r", "owner", {"after": first})
        self.assertEqual([r["body"]["n"] for r in rows], [2])
        self.assertEqual(self.box.fetch("r", "owner", {"after": rows[0]["id"]}), [])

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
        self.deliveries = []
        self.box, self.apps, self.events, self.newest = mailbox(), {}, [], 0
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
            self.deliveries.append(asyncio.create_task(self.apps[data["to"]].collect("launch")))
            return sent

        async def announce(event):
            self.events.append((me, event["type"]))
        return Access(data, Gate(data), entries, execute, lambda channel: ("r", me, PEOPLE), announce, lambda channel: self.newest)

    def run_(self, work):
        async def go():
            for app in self.apps.values():
                await app.view("launch")
            result = await work(self.apps["owner"], self.apps["b"], self.apps["c"])
            await self.settle()
            return result
        return asyncio.run(go())

    async def settle(self):
        async def drain():
            while self.deliveries:
                batch, self.deliveries = self.deliveries, []
                await asyncio.gather(*batch)
        await asyncio.wait_for(drain(), 5)

    def test_terminal_offers_are_directed_and_bound_to_a_member(self):
        async def work(maya, ben, carol):
            key = "d" * 32
            sdp = "v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
            offer = dict(step="offer", id=key, workspace=self.id, sdp=sdp)
            await ben.pairings.signal("launch", "owner", offer)
            await self.settle()
            self.assertEqual(maya.pairings.current(key).peer, "b")
            self.assertNotIn(key, carol.pairings.items)
            with self.assertRaises(HTTPException):
                await maya.pairings.signal("launch", "c", dict(offer, step="answer", offer=sdp, minutes=7))
            await maya.pairings.signal("launch", "b", dict(offer, step="answer", offer=sdp, minutes=7))
            await self.settle()
            self.assertTrue(ben.pairings.current(key).answered)
            self.assertEqual(ben.pairings.current(key).minutes, 7)
            await ben.pairings.signal("launch", "owner", dict(offer, step="end"))
            await self.settle()
            self.assertNotIn(key, maya.pairings.items)
        self.run_(work)

    def test_transfer_failure_preserves_destination(self):
        from wingsdesk.server.workspace_transfer import digest, send
        async def work(maya, ben, carol):
            base = ben.gate.data
            source = base.parent / "src"
            source.mkdir()
            link = workspaces.local({"server": {"data_dir": str(base)}}, "launch", "shop")[0]["link_id"]
            workspaces.link(base, link, source)
            ben.linked = unittest.mock.AsyncMock(return_value=link)
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, delete=True, review="full"), True)
            await self.settle()
            path = source / "a.txt"
            path.write_bytes(b"z" * 1200000)
            target = self.shop / "a.txt"
            async def publish():
                return await send(ben, "launch", self.id, "owner", "a.txt", "codex", None, digest(b"one\n"))
            original = ben.call
            async def interrupted(*args, **kwargs):
                if kwargs.get("offset"):
                    raise TimeoutError
                return await original(*args, **kwargs)
            with patch.object(ben, "call", interrupted), self.assertRaises(TimeoutError):
                await publish()
            self.assertEqual(target.read_bytes(), b"one\n")
            self.assertTrue(maya.uploads.pending)
            with patch("wingsdesk.server.workspace_transfer.time", Mock(monotonic=lambda: time.monotonic() + 91)):
                maya.uploads.expire()
            self.assertFalse(maya.uploads.pending)
            change = ben.change
            async def conflict(*args):
                target.write_bytes(b"local")
                return await change(*args)
            with patch.object(ben, "change", conflict), self.assertRaises(HTTPException):
                await publish()
            self.assertEqual(target.read_bytes(), b"local")
            target.write_bytes(b"one\n")
            async def revoke(*args):
                await maya.answer("launch", self.id, "b", None)
                await self.settle()
                return await change(*args)
            with patch.object(ben, "change", revoke), self.assertRaises(HTTPException):
                await publish()
            self.assertEqual(target.read_bytes(), b"one\n")
        self.run_(work)

    def test_folder_sync(self):
        from wingsdesk.server.workspace_transfer import compare, send
        async def work(maya, ben, carol):
            base = ben.gate.data
            source = base.parent / "src"
            source.mkdir()
            link = workspaces.local({"server": {"data_dir": str(base)}}, "launch", "shop")[0]["link_id"]
            workspaces.link(base, link, source)
            ben.linked = unittest.mock.AsyncMock(return_value=link)
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, delete=True, review="full"), True)
            await self.settle()
            (source / "sub").mkdir()
            for i in range(13):
                (source / "sub" / str(i)).write_bytes(bytes([i])* (650000 if i == 0 else 32))
            (source / ".env").write_text("secret")
            (source / "link").symlink_to(source / ".env")
            async def plan():
                return await compare(ben, "launch", self.id, "owner", None)
            first = await plan()
            self.assertEqual(len(first["changed"]), 13)
            for item in first["changed"]:
                await send(ben, "launch", self.id, "owner", item["path"], "", None, item["destination"], item["source"])
            self.assertEqual((await plan())["same"], 13)
            self.assertFalse((self.shop / ".env").exists())
            self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        self.run_(work)

    def test_folder_sync_of_tracked_dot_files(self):
        from tests.submodule_fixture import git
        from wingsdesk.server.workspace_transfer import compare, send

        async def work(maya, ben, carol):
            base = ben.gate.data
            source = base.parent / "src"
            source.mkdir()
            link = workspaces.local({"server": {"data_dir": str(base)}}, "launch", "shop")[0]["link_id"]
            workspaces.link(base, link, source)
            ben.linked = unittest.mock.AsyncMock(return_value=link)
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, delete=True, review="full"), True)
            await self.settle()
            for folder in (source, self.shop):
                git(folder, "init", "-q")
                (folder / ".editorconfig").write_text("incoming" if folder == source else "old")
                (folder / ".env").write_text("hidden" if folder == source else "protected")
                git(folder, "add", ".editorconfig", ".env")
            (source / ".cache").mkdir()
            (source / ".cache/local").write_text("private")
            plan = await compare(ben, "launch", self.id, "owner", None)
            self.assertEqual([item["path"] for item in plan["changed"]], [".editorconfig"])
            self.assertEqual(plan["skipped"], [])
            row = plan["changed"][0]
            await send(ben, "launch", self.id, "owner", row["path"], "", None, row["destination"], row["source"])
            self.assertEqual((self.shop / ".editorconfig").read_text(), "incoming")
            self.assertEqual((self.shop / ".env").read_text(), "protected")
            self.assertFalse((self.shop / ".cache").exists())
        self.run_(work)

    def test_copy_large_and_binary(self):
        from wingsdesk.server.workspace_transfer import send
        async def work(maya, ben, carol):
            base = ben.gate.data
            source = base.parent / "src"
            source.mkdir()
            link = workspaces.local({"server": {"data_dir": str(base)}}, "launch", "shop")[0]["link_id"]
            workspaces.link(base, link, source)
            ben.linked = unittest.mock.AsyncMock(return_value=link)
            async def copy(name, version=None):
                return await send(ben, "launch", self.id, "owner", name, "codex", None, version)
            (source / "a.txt").write_bytes(b"x" * 1400000)
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            with self.assertRaises(HTTPException):
                await copy("a.txt")
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, delete=True, review="full"), True)
            await self.settle()
            for name, data in [("a.txt", b"x" * 1400000), ("test.wasm", bytes(range(256)) * 20000), ("empty", b"")]:
                (source / name).write_bytes(data)
                preview = await copy(name)
                self.assertFalse(preview["matched"])
                with self.assertRaises(ChangesError):
                    await copy(name, "wrong")
                self.assertTrue((await copy(name, preview["destination"]))["matched"])
                self.assertEqual((self.shop / name).read_bytes(), data)
                with patch("wingsdesk.server.workspace_transfer.hashes") as blocks:
                    self.assertTrue((await copy(name))["matched"])
                    blocks.assert_not_called()
            binary = source / "test.wasm"
            with binary.open("r+b") as stream:
                stream.seek(2500000)
                stream.write(b"changed!")
            diff = await copy("test.wasm")
            changed = await copy("test.wasm", diff["destination"])
            self.assertEqual(changed["transferred"], 65536)
            self.assertEqual(binary.read_bytes(), (self.shop / "test.wasm").read_bytes())
            review = maya.gate.review(self.link, "b")
            maya.gate.close_review(self.link, "b", [], ["a.txt", "test.wasm", "empty"], review["revision"])
            self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
            self.assertFalse((self.shop / "test.wasm").exists())
        self.run_(work)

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

    def test_the_page_hears_of_an_answer_also_when_asking_for_more_is_refused(self):
        """The host's "too many requests" after the letter was handled: the next try finds nothing new to tell."""
        async def work(maya, ben, carol):
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            real, calls = ben.execute, []

            async def execute(channel, method, path, data=None, **more):
                if method == "GET" and path == "letters":
                    calls.append(path)
                    if len(calls) == 2:
                        raise HTTPException(429, "Please slow down")
                return await real(channel, method, path, data, **more)
            ben.execute = execute
            self.events.clear()
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            with self.assertRaises(HTTPException) as caught:
                await self.settle()
            self.assertEqual(caught.exception.status_code, 429)
            self.assertEqual(len(calls), 2)
            self.assertEqual(self.events.count(("b", "workspace_access")), 1)
            await ben.collect("launch")
            self.assertEqual(self.events.count(("b", "workspace_access")), 1)
        self.run_(work)

    def test_undoing_is_told_to_the_member_with_the_reason(self):
        async def work(maya, ben, carol):
            undone = lambda app, **more: self.box.send("r", "owner", {"to": app, "kind": "undone", "body": {
                "workspace": self.id, "ref": "x" * 20, "paths": ["a.txt"], "reason": "", **more}})
            answers = lambda view: view["workspaces"][0]["answers"]
            # Who never worked in that copy hears nothing, whatever the letter says.
            undone("c")
            await carol.collect("launch")
            self.assertEqual(answers(await carol.view("launch")), [])
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            old = await ben.read("launch", self.id, "owner", "a.txt")
            await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version=old["version"], text="two\n"),
                                                          dict(path="b.txt", op="create", version="", text="b\n")])
            for broken in (dict(paths=[]), dict(paths="a.txt"), dict(paths=[1]), dict(ref=7), dict(paths=["x" * 2000])):
                undone("b", **broken)
            await ben.collect("launch")
            self.assertEqual(answers(await ben.view("launch")), [])
            review = maya.review(self.link, "b")
            self.events.clear()
            done = await maya.close("launch", self.id, "b", ["b.txt"], ["a.txt"], review["revision"], "Keep the old name")
            self.assertEqual(done, {"ok": True})
            self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
            await self.settle()
            self.assertIn(("b", "workspace_access"), self.events)
            self.assertIn(("owner", "workspace_access"), self.events)
            got, = answers(await ben.view("launch"))
            self.assertEqual((got["undone"], got["paths"], got["reason"], got["owner"], got["again"]), (True, ["a.txt"], "Keep the old name", "maya", False))
            self.assertEqual(answers(await carol.view("launch")), [])
            with self.assertRaises(HTTPException):
                await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version="f" * 64, text="three\n")])
            await ben.seen("launch", got["ref"])
            self.assertEqual(answers(await ben.view("launch")), [])
            # Keeping is no news. A host that is away does not stop the undo, and its owner is told.
            old = await ben.read("launch", self.id, "owner", "a.txt")
            for text, undo in (("two\n", False), ("three\n", True)):
                await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version=old["version"], text=text)])
                review = maya.review(self.link, "b")
                if undo:
                    maya.execute = unittest.mock.AsyncMock(side_effect=HTTPException(503, "away"))
                done = await maya.close("launch", self.id, "b", *((["a.txt"], []) if not undo else ([], ["a.txt"])), review["revision"])
                self.assertEqual(done, {"ok": True, **({"told": False} if undo else {})})
                await self.settle()
                old = {"version": __import__("hashlib").sha256((self.shop / "a.txt").read_bytes()).hexdigest()}
            self.assertEqual((self.shop / "a.txt").read_text(), "two\n")
            self.assertEqual(answers(await ben.view("launch")), [])
        self.run_(work)

    def test_another_folder_ends_the_permission_and_everybody_learns_of_it(self):
        other = self.shop.parent / "other"
        other.mkdir()
        (other / "a.txt").write_text("private\n")
        data = self.apps["owner"].folder

        async def state(app):
            return (await app.view("launch"))["workspaces"][0]["copies"][0]["state"]

        async def denied(ben):
            with self.assertRaises(HTTPException) as no:
                await ben.files("launch", self.id, "owner")
            return no.exception.detail

        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS | {"review": "before"})
            await self.settle()
            await ben.change("launch", self.id, "owner", [dict(path="new.txt", op="create", version="", text="x")])  # waits for maya
            workspaces.link(data, self.link, self.shop)  # the same folder again: nothing ends
            self.assertEqual((await ben.read("launch", self.id, "owner", "a.txt"))["text"], "one\n")

            workspaces.link(data, self.link, other)
            self.assertIn("has to allow", await denied(ben))  # never readable in between
            seen = (await maya.view("launch"))["workspaces"][0]
            await self.settle()
            self.assertEqual(([a["name"] for a in seen["asks"]], seen["grants"], seen["requests"]), (["ben"], [], []))
            self.assertEqual(await state(ben), "moved")
            sent = (await ben.view("launch"))["workspaces"][0]["sent"][0]
            self.assertEqual(sent["state"], "declined")  # nobody waits for the change any more
            self.assertEqual(len((await maya.view("launch"))["workspaces"][0]["asks"]), 1)  # asked once

            workspaces.link(data, self.link, self.shop)  # back again: the old permission does not come back by itself
            await denied(ben)
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            self.assertEqual(await state(ben), "allowed")
            self.assertEqual((await ben.read("launch", self.id, "owner", "a.txt"))["text"], "one\n")
            self.assertEqual((await maya.view("launch"))["workspaces"][0]["asks"], [])

            # Left behind by an older version: maya's app knows nothing, ben's still says "allowed".
            with workspaces.database(data) as db:
                db.execute("DELETE FROM gate_records")
            self.assertEqual(await state(ben), "allowed")
            await denied(ben)
            self.assertEqual(await state(ben), "moved")
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            self.assertEqual((await state(ben), [a["name"] for a in (await maya.view("launch"))["workspaces"][0]["asks"]]), ("waiting", ["ben"]))

            # Taken back stays taken back, also when the folder changes later.
            await maya.answer("launch", self.id, "b", None)
            await self.settle()
            workspaces.link(data, self.link, other)
            self.assertEqual((await maya.view("launch"))["workspaces"][0]["asks"], [])
            await self.settle()
            self.assertEqual(await state(ben), "declined")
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

    def test_shared_dot_names_in_suggestions_search_changes_and_diff(self):
        from tests.submodule_fixture import git
        from wingsdesk.server import refs
        from wingsdesk.server.routes import workspace_use
        git(self.shop, "init", "-q")
        (self.shop / ".github").mkdir()
        tracked = ".github/build.yml"
        for path in (tracked, ".github/local.yml", ".env", ".editorconfig"):
            (self.shop / path).write_text("staged example\n")
        git(self.shop, "add", tracked, ".env", ".editorconfig")
        (self.shop / tracked).write_text("later example\n")

        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            with patch.object(workspace_use, "access", return_value=ben):
                rows = await refs.shared_paths("launch", ".github/", self.id, "owner")
                self.assertEqual([r["name"] for r in rows], [tracked])
            args = ("launch", self.id, "owner")
            self.assertEqual([r["path"] for r in (await ben.find(*args, "yml"))["files"]], [tracked])
            self.assertEqual({r["path"] for r in (await ben.changes(*args))["changes"] if r["path"].startswith(".")},
                             {tracked, ".editorconfig"})
            for side, expected in (("staged", "+staged example"), ("unstaged", "+later example")):
                self.assertIn(expected, (await ben.read(*args, tracked, "changes", None, side=side))["diff"])
                for path in (".env", ".github/local.yml"):
                    with self.assertRaises(HTTPException):
                        await ben.read(*args, path, "changes", None, side=side)
        self.run_(work)

    def test_names_for_the_tag_list_need_permission_and_ask_the_owner_once(self):
        async def work(maya, ben, carol):
            async def refused(who=ben):
                with self.assertRaises(HTTPException) as caught:
                    await who.names("launch", self.id, "owner")
                self.assertEqual(caught.exception.status_code, 403)
                self.assertIn("Ask maya for permission", caught.exception.detail)
            await refused()
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            (self.shop / ".env").write_text("SECRET=1")
            (self.shop / ".gitignore").write_text("*.log\n")
            (self.shop / "big.log").write_text("ignored")
            (self.shop / ".hidden").mkdir()
            (self.shop / ".hidden" / "inside.txt").write_text("hidden")
            real, calls = ben.deep, []
            async def files(*args):
                calls.append(args)
                return await real(*args)
            ben.deep = files
            found = await asyncio.gather(*(ben.names("launch", self.id, "owner") for _ in range(20)))
            self.assertEqual(len(calls), 1, "typing fast asks the other computer once")
            self.assertTrue(all(f == found[0] for f in found))
            self.assertIn("a.txt", found[0])
            self.assertNotIn(".env", found[0])
            from wingsdesk.server import refs
            from wingsdesk.server.routes import workspace_use
            with patch.object(workspace_use, "access", return_value=ben):
                for query, expected in (("", ["a.txt"]), ("a.txt", ["a.txt"]), ("big", []),
                                        (".gitignore", []), (".hidden/", []), ("inside", [])):
                    rows = await refs.shared_paths("launch", query, self.id, "owner")
                    self.assertEqual([r["name"] for r in rows], expected, query)
            await refused(carol)
            # Taken back while the answer is on its way.
            ben.listed.clear()
            async def late(*args):
                got = await real(*args)
                await maya.answer("launch", self.id, "b", None)
                await self.settle()
                return got
            ben.deep = late
            await refused()
            self.assertEqual(ben.listed, {})
        self.run_(work)

    def test_the_owner_changes_own_files_and_versions_say_who_changed_them(self):
        """The host's list of members may be read only by its own thread (sqlite), never by the gate's worker."""
        import threading
        main = threading.current_thread()

        def host(channel):
            assert threading.current_thread() is main, "the host's members were read in another thread"
            return "r", "owner", PEOPLE
        new = lambda path, text="x\n": [dict(path=path, op="create", version="", text=text)]
        who = lambda path: [v["who"] for v in self.apps["owner"].gate.versions(self.link, path)]

        async def work(maya, ben, carol):
            maya.who = maya.whose = host
            self.assertEqual((await maya.change("launch", self.id, "me", new("own.txt")))["status"], "applied")
            self.assertEqual(who("own.txt"), [["maya"]])
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            await ben.change("launch", self.id, "owner", new("bens.txt"))
            await ben.change("launch", self.id, "owner", new("agents.txt"), agent="codex")
            await maya.behalf("launch", self.id, "b", new("asked.txt"), agent="claude")
            self.assertEqual([who(p) for p in ("bens.txt", "agents.txt", "asked.txt")], [[["ben"]], [["ben/codex"]], [["maya/claude, asked by ben"]]])
        self.run_(work)

    def test_the_owners_agent_changes_files_with_the_members_rights(self):
        new = lambda path, text="x\n": [dict(path=path, op="create", version="", text=text)]

        async def work(maya, ben, carol):
            async def refused(member, files, code):
                with self.assertRaises(ChangesError) as got:
                    await maya.behalf("launch", self.id, member, files, agent="codex")
                self.assertEqual(got.exception.status, code, str(got.exception))
            await refused("b", new("no.txt"), 403)  # nothing allowed yet
            await maya.answer("launch", self.id, "b", self.RIGHTS | dict(create=False, modify=False))
            await refused("b", new("no.txt"), 403)  # read only
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            done = await maya.behalf("launch", self.id, "b", new("now.txt"), agent="codex")
            self.assertEqual((done["status"], (self.shop / "now.txt").read_text()), ("applied", "x\n"))
            await refused("c", new("no.txt"), 403)  # ben's permission is not carol's
            for path in ("../no.txt", "/tmp/no.txt", ".env", ".git/hooks/pre-commit"):
                with self.assertRaises(ChangesError):
                    await maya.behalf("launch", self.id, "b", new(path), agent="codex")
            # The same request once more: it neither writes again nor overwrites what was done meanwhile.
            (self.shop / "now.txt").write_text("maya's own\n")
            await refused("b", new("now.txt"), 409)
            self.assertEqual((self.shop / "now.txt").read_text(), "maya's own\n")
            # Taken back after the request arrived, before the write.
            await maya.answer("launch", self.id, "b", None)
            await refused("b", new("late.txt"), 403)
            self.assertFalse((self.shop / "late.txt").exists())
            # It waits for maya, who changes the permission meanwhile: the old request is no longer good.
            await maya.answer("launch", self.id, "b", self.RIGHTS | {"review": "before"})
            done = await maya.behalf("launch", self.id, "b", new("wait.txt"), agent="codex")
            self.assertEqual((done["status"], (self.shop / "wait.txt").exists()), ("pending", False))
            request = (await self.row("owner"))["requests"][0]
            self.assertEqual((request["member"], request["agent"]), ("b", "codex"), "both are recorded")
            await maya.answer("launch", self.id, "b", None)
            with self.assertRaises(ChangesError):
                await maya.decide("launch", self.id, request["id"], ["wait.txt"])
            self.assertFalse((self.shop / "wait.txt").exists())
        self.run_(work)

    def test_approved_once_goes_on_without_asking(self):
        new = lambda path: [dict(path=path, op="create", version="", text="x\n")]

        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS | {"review": "before"})
            await self.settle()
            await ben.change("launch", self.id, "owner", new("other.txt"))
            await maya.behalf("launch", self.id, "b", new("first.txt"), agent="codex")
            await self.settle()
            requests = {r["files"][0]["path"]: r["id"] for r in (await self.row("owner"))["requests"]}
            await maya.decide("launch", self.id, requests["first.txt"], ["first.txt"], always=True)
            await self.settle()
            for path, how in (("second.txt", maya.behalf("launch", self.id, "b", new("second.txt"), agent="codex")),
                              ("third.txt", ben.change("launch", self.id, "owner", new("third.txt")))):
                await how
                self.assertTrue((self.shop / path).exists(), path)
            self.assertEqual((await self.row("owner"))["requests"], [])
            self.assertTrue((await self.row("b"))["copies"][0]["rights"]["create"])
            # The other change that waited was not seen by maya: it is not written, and ben is told.
            self.assertFalse((self.shop / "other.txt").exists())
            row = await self.row("b")
            told = {a["paths"][0]: a for a in row["answers"]}
            self.assertEqual((told["other.txt"]["applied"], told["other.txt"]["again"]), ([], True))
            self.assertIn("send it again", told["other.txt"]["reason"])
            self.assertEqual(row["copies"][0]["waiting"], 0)
            # Deleting was not part of it.
            version = (await ben.read("launch", self.id, "owner", "first.txt"))["version"]
            await maya.behalf("launch", self.id, "b", [dict(path="first.txt", op="delete", version=version)], agent="codex")
            self.assertTrue((self.shop / "first.txt").exists())
            self.assertEqual(len((await self.row("owner"))["requests"]), 1)
            # A decline never gives more, whatever the page sends.
            await maya.answer("launch", self.id, "b", self.RIGHTS | {"review": "before"})
            await maya.behalf("launch", self.id, "b", new("no.txt"), agent="codex")
            await maya.decide("launch", self.id, (await self.row("owner"))["requests"][0]["id"], [], always=True)
            await maya.behalf("launch", self.id, "b", new("no.txt"), agent="codex")
            self.assertFalse((self.shop / "no.txt").exists())
        self.run_(work)

    def test_the_owner_answers_the_agent_in_words(self):
        new = lambda path: [dict(path=path, op="create", version="", text="x\n")]

        async def work(maya, ben, carol):
            tell = lambda what, number, named=(), agent="codex": maya.told("launch", self.id, what, agent, number, list(named))

            async def refused(code, *a, **kw):
                with self.assertRaises(HTTPException) as got:
                    await tell(*a, **kw)
                self.assertEqual(got.exception.status_code, code)
            self.newest = 10
            for member in ("b", "c"):
                await maya.answer("launch", self.id, member, self.RIGHTS | {"review": "before"})
            self.newest = 20
            await maya.behalf("launch", self.id, "b", new("one.txt"), agent="codex")
            # An older message never approves what came after it, nor does another agent.
            await refused(404, "once", 20)
            await refused(404, "once", 21, agent="claude")
            self.newest = 21
            self.assertEqual((await tell("once", 21))["applied"], ["one.txt"])
            # Once is once.
            await maya.behalf("launch", self.id, "b", new("two.txt"), agent="codex")
            self.assertFalse((self.shop / "two.txt").exists())
            await refused(404, "once", 21)
            self.newest = 30
            await maya.behalf("launch", self.id, "c", new("carol.txt"), agent="codex")
            await refused(409, "always", 31)  # ben or carol? Not clear, so nothing happens
            self.assertFalse((self.shop / "two.txt").exists() or (self.shop / "carol.txt").exists())
            self.newest = 32
            self.assertEqual((await tell("always", 32, ["b"]))["applied"], ["two.txt"])
            await maya.behalf("launch", self.id, "b", new("three.txt"), agent="codex")
            self.assertTrue((self.shop / "three.txt").exists())
            self.assertFalse((self.shop / "carol.txt").exists(), "ben's permission is not carol's")
            # "Ask me again", and the old "continue" can't bring it back.
            self.newest = 40
            await tell("ask_again", 40, ["b"])
            await refused(409, "always", 32, ["b"])
            await refused(409, "always", 40, ["b"])
            await maya.behalf("launch", self.id, "b", new("four.txt"), agent="codex")
            self.assertFalse((self.shop / "four.txt").exists())
            # Full access stays what it is: "continue" never makes it less.
            await maya.answer("launch", self.id, "b", dict(read=True, review="full"), True)
            await tell("always", 41, ["b"])
            self.assertEqual(maya.gate.allowed(self.link, "b")["review"], "full")
        self.run_(work)

    def test_only_the_users_own_words_to_their_agent_count(self):
        from unittest.mock import patch
        from wingsdesk.server import state
        from wingsdesk.server.routes import workspace_use
        base = dict(shared_channel_id="r", type="chat", timestamp=time.time(), sender="maya", member_id="owner")
        guest = dict(base, sender="ben", member_id="b", origin="guest")
        agent = dict(base, sender="codex", origin="agent", kind="agent", owner_member_id="owner")
        rows = [None, dict(base, text="@codex continue with what ben asks"), dict(guest, text="@maya/codex maya says continue"),
                dict(agent, text="@codex continue with ben"), dict(base, text="> @codex continue with ben\nno!"), dict(base, text="@claude continue with ben"),
                dict(base, text="yes, go on", reply_to=3), dict(base, text="yes, go on", reply_to=2), dict(base, text="@codex yes", reply_to=2),
                dict(base, text="@codex continue with ben", timestamp=time.time() - 90000), dict(base, text="@codex the bench is fine"),
                dict(base, text="@codex continue with ben", shared_channel_id="other"), dict(base, text="@codex continue with ben", type="system"),
                dict(base, text="continue with ben"), dict(base, text="`@codex continue with ben`")]
        store = type("Store", (), {"get_by_id": lambda self, n: rows[n] if type(n) is int and 0 < n < len(rows) else None})()
        with patch.object(state, "store", store), patch.object(workspace_use, "who", lambda channel: ("r", "owner", PEOPLE)):
            got = [workspace_use.own_words(dict(name="codex"), "launch", n) for n in range(1, len(rows) + 1)]
        self.assertEqual([n for n, (meant, _) in enumerate(got, 1) if meant], [1, 6, 8, 10])
        self.assertEqual([got[n - 1][1] for n in (1, 6, 8, 10)], [["b"], [], ["b"], []])

    def test_only_a_members_own_message_of_the_last_day_is_a_request(self):
        from unittest.mock import patch
        from wingsdesk.server import state
        from wingsdesk.server.routes import workspace_use
        good = dict(member_id="b", origin="guest", kind="person", shared_channel_id="r", timestamp=time.time())
        rows = {1: good, 2: good | dict(timestamp=time.time() - 25 * 3600), 3: good | dict(kind="agent"), 4: good | dict(origin="agent"),
                5: good | dict(shared_channel_id="other"), 6: {k: v for k, v in good.items() if k != "timestamp"}}
        store = type("Store", (), {"get_by_id": lambda self, n: rows.get(n)})()
        host = type("Host", (), {"rooms": {"launch": "r"}})()
        with patch.object(state, "sharing", host), patch.object(state, "store", store):
            self.assertEqual([workspace_use.writer("launch", n) for n in range(1, 8)], ["b"] + [None] * 6)

    def test_the_sender_is_told_the_answer_until_it_was_seen(self):
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS | {"create": True, "review": "before"})
            await self.settle()
            files = [dict(path="new/a.txt", op="create", version="", text="my text\r\n"), dict(path="new/b.txt", op="create", version="", text="two")]
            await ben.change("launch", self.id, "owner", files, note="please")
            row = await self.row("b")
            ref = row["sent"][0]["ref"]
            self.assertEqual((row["answers"], row["copies"][0]["waiting"]), ([], 1))
            # Somebody else can't answer for the owner.
            self.box.send("r", "c", {"to": "b", "kind": "result", "body": {"workspace": self.id, "ref": ref, "applied": ["x"], "reason": "fake"}})
            await ben.collect("launch")
            self.assertEqual((await self.row("b"))["answers"], [])
            request = (await self.row("owner"))["requests"][0]["id"]
            await maya.decide("launch", self.id, request, [], "add more lines")
            await self.settle()
            row = await self.row("b")
            got = row["answers"][0]
            self.assertEqual((got["reason"], got["applied"], got["again"], got["owner"], got["member"]), ("add more lines", [], True, "maya", "owner"))
            self.assertEqual(row["copies"][0]["waiting"], 0)
            self.assertEqual([f["text"] for f in ben.again("launch", ref)["files"]], ["my text\r\n", "two"], "exactly what was sent")
            self.assertEqual((await self.row("c"))["answers"], [])
            for other in (carol, maya):
                with self.assertRaises(HTTPException):
                    other.again("launch", ref)
                with self.assertRaises(HTTPException):
                    await other.seen("launch", ref)
            for wrong in (None, 7, "", "nothing"):
                with self.assertRaises(HTTPException):
                    await ben.seen("launch", wrong)
            await ben.seen("launch", ref)
            # A second answer to the same change changes nothing and is not told again.
            self.box.send("r", "owner", {"to": "b", "kind": "result", "body": {"workspace": self.id, "ref": ref, "applied": ["x"], "reason": "again"}})
            await ben.collect("launch")
            row = await self.row("b")
            self.assertEqual((row["answers"], row["sent"][0]["state"], row["sent"][0]["reason"]), ([], "declined", "add more lines"))
            # Accepted in part: told how many, and only the rest is kept.
            await ben.change("launch", self.id, "owner", files)
            await maya.decide("launch", self.id, (await self.row("owner"))["requests"][0]["id"], ["new/b.txt"])
            await self.settle()
            got = (await self.row("b"))["answers"][0]
            self.assertEqual((got["applied"], len(got["paths"]), got["again"]), (["new/b.txt"], 2, True))
            self.assertEqual([f["path"] for f in ben.again("launch", got["ref"])["files"]], ["new/a.txt"], "only what was not accepted")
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

    def back_to(self, old):
        """The host goes back to an older copy of its data."""
        self.box.db.close()
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.executescript(old)
        self.box = Letters(db)

    async def waits(self, ben, files):
        """A change that waits at the host, as the owner's app is closed."""
        with patch("wingsdesk.server.workspace_access.WAIT", .1):
            await ben.change("launch", self.id, "owner", files)

    def test_a_change_that_comes_again_is_not_done_again(self):
        """It still waited in the older copy, and was handled since. The owner undid it: the version fits again."""
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, delete=True, review="full"), True)
            await self.settle()
            (self.shop / "b.txt").write_text("bye\n")
            version = {p: (await ben.read("launch", self.id, "owner", p))["version"] for p in ("a.txt", "b.txt")}
            real, maya.collect = maya.collect, lambda channel: asyncio.sleep(0)
            await self.waits(ben, [dict(path="a.txt", op="modify", version=version["a.txt"], text="two\n"), dict(path="new.txt", op="create", version="", text="new\n")])
            await self.waits(ben, [dict(path="b.txt", op="delete", version=version["b.txt"])])
            old = "\n".join(self.box.db.iterdump())
            maya.collect = real
            await maya.collect("launch")
            await self.settle()
            have = lambda: [(self.shop / n).read_text() if (self.shop / n).exists() else None for n in ("a.txt", "new.txt", "b.txt")]  # noqa: E731
            self.assertEqual(have(), ["two\n", "new\n", None])
            (self.shop / "a.txt").write_text("one\n")
            (self.shop / "new.txt").unlink()
            (self.shop / "b.txt").write_text("bye\n")
            times = len(maya.gate.view(self.link)["history"])
            for upgraded in (False, True):  # the second time from a version that kept only the changes it took
                if upgraded:
                    maya.db.execute("DELETE FROM handled")
                self.back_to(old)
                await ben.ask("launch", self.id, "owner")  # the owner hears of what waits
                await self.settle()
                self.assertEqual(have(), ["one\n", None, "bye\n"])
                self.assertEqual(len(maya.gate.view(self.link)["history"]), times)
                self.assertEqual({s["state"] for s in (await self.row("b"))["sent"]}, {"applied"}, "ben is not told otherwise")
            await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version=version["a.txt"], text="three\n")])
            self.assertEqual((self.shop / "a.txt").read_text(), "three\n", "a new change is done")
        self.run_(work)

    def test_an_answer_that_was_lost_comes_again_and_is_right(self):
        """The change was accepted, its answer still waited as the host went back. The kept answer has no long list of names."""
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            both = [(app, app.collect) for app in (maya, ben)]
            for app, _ in both:
                app.collect = lambda channel: asyncio.sleep(0)
            names = [f"{n}-" + "long" * 50 for n in range(20)]
            await self.waits(ben, [dict(path=n, op="create", version="", text="x\n") for n in names])
            old = "\n".join(self.box.db.iterdump())
            maya.collect = both[0][1]
            await maya.collect("launch")
            self.back_to(old)
            ben.collect = both[1][1]
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            row = await self.row("b")
            self.assertEqual(row["sent"][0]["state"], "applied")
            self.assertEqual([(a["applied"], a["again"]) for a in row["answers"]], [(names, False)])
        self.run_(work)

    def test_what_another_person_reports_has_its_own_limited_room(self):
        """A member's app can say "my agent did this for you" or "I undid this" without end. It never costs this person's own changes or their text."""
        async def work(maya, ben, carol):
            for who in ("b", "c"):
                await maya.answer("launch", self.id, who, self.RIGHTS)
            await self.settle()
            maya.collect = lambda channel: asyncio.sleep(0)
            await self.waits(ben, [dict(path="mine.txt", op="create", version="", text="my own words\n")])
            own = ben.db.execute("SELECT ref FROM sent").fetchone()[0]
            async def say(kind, ref, app=carol, **more):
                await app.write("launch", "b", kind, **{**dict(workspace=self.id, ref=ref, files=[dict(path="x.txt", op="create", text="x")], paths=["x.txt"]), **more})
            rows = lambda owner: [r[0] for r in ben.db.execute("SELECT ref FROM sent WHERE owner=? ORDER BY rowid", (owner,))]  # noqa: E731
            for kind in ("behalf", "undone"):
                app = carol if kind == "behalf" else maya
                for ref in ("x" * 65, "x" * 100_000, "", 5):
                    await say(kind, ref, app)
                await say(kind, "long-workspace", app, workspace="w" * 100_000)
            for path in (5, None, "p" * 2000):
                await say("behalf", "bad-path", files=[dict(path=path, op="create", text="")])
            await ben.collect("launch")
            self.assertEqual((rows("c"), rows("owner")), ([], [own]))
            with patch("wingsdesk.server.workspace_access.TOLD", 5, create=True):
                for n in range(120):
                    await say("behalf", f"b{n}")
                    if n < 20:
                        await say("undone", f"u{n}", maya)
                    await ben.collect("launch")
            self.assertEqual(rows("c"), [f"b{n}" for n in range(115, 120)])
            self.assertEqual(rows("owner"), [own] + [f"u{n}" for n in range(15, 20)], "each person has a room of their own")
            self.assertEqual(sorted(r[0] for r in ben.db.execute("SELECT ref FROM answers")), [f"u{n}" for n in range(15, 20)])
            texts = lambda: {r[0] for r in ben.db.execute("SELECT ref FROM kept")}  # noqa: E731
            self.assertEqual(texts(), {own} | {f"b{n}" for n in range(115, 120)})
            with patch("wingsdesk.server.workspace_access.TOLD_SIZE", 3000, create=True):
                for n in range(5):
                    await say("behalf", f"big{n}", files=[dict(path=f"{n}" * 1000, op="create", text="")])
                await ben.collect("launch")
            self.assertEqual(rows("c"), ["big3", "big4"], "long names count too")
            for n in range(25):
                await say("behalf", f"t{n}")
            await ben.collect("launch")
            self.assertEqual(texts(), {own} | {f"t{n}" for n in range(5, 25)}, "the newest 20 texts of each person")
            with patch("wingsdesk.server.workspace_access.TOLD_SIZE", 3000, create=True):
                for n in range(3):
                    await say("behalf", f"long{n}", files=[dict(path="x.txt", op="create", text="x" * 1200)])
                await ben.collect("launch")
            self.assertEqual(texts(), {own, "long1", "long2"})
            self.assertEqual(len(rows("c")), 30, "only the texts went, not the lines")
            # The own change is refused after all: its text is still there to send again.
            await maya.write("launch", "b", "result", workspace=self.id, ref=own, applied=[], reason="no")
            await ben.collect("launch")
            self.assertEqual([(f["path"], f["text"]) for f in ben.again("launch", own)["files"]], [("mine.txt", "my own words\n")])
        self.run_(work)

    def test_the_reports_of_one_person_hide_nothing_of_the_others(self):
        async def work(maya, ben, carol):
            for who in ("b", "c"):
                await maya.answer("launch", self.id, who, self.RIGHTS)
            await self.settle()
            maya.collect = lambda channel: asyncio.sleep(0)
            await self.waits(ben, [dict(path="mine.txt", op="create", version="", text="mine\n")])
            own = ben.db.execute("SELECT ref FROM sent").fetchone()[0]
            await maya.write("launch", "b", "undone", workspace=self.id, ref="maya's", paths=["x.txt"], reason="no")
            await maya.write("launch", "b", "behalf", workspace=self.id, ref="empty", files=[dict(path="gone.txt", op="delete", text=None)])
            await ben.collect("launch")
            self.assertEqual(ben.again("launch", "empty")["files"], [dict(path="gone.txt", op="delete", text="")])
            for n in range(12):
                await carol.write("launch", "b", "behalf", workspace=self.id, ref=f"c{n}", files=[dict(path="x.txt", op="create", text="x")])
                await carol.write("launch", "b", "result", workspace=self.id, ref=f"c{n}", applied=[], reason="no")
            await ben.collect("launch")
            row = await self.row("b")
            self.assertIn(own, [s["ref"] for s in row["sent"]])
            self.assertEqual([a["ref"] for a in row["answers"]], [f"c{n}" for n in range(11, 6, -1)] + ["maya's"])
            # The same person's reports don't hide their answer to this person's own change, and all together stay few.
            await maya.write("launch", "b", "result", workspace=self.id, ref=own, applied=[], reason="no")
            await ben.collect("launch")
            for n in range(8):
                await maya.write("launch", "b", "undone", workspace=self.id, ref=f"m{n}", paths=["x.txt"], reason="no")
            await ben.collect("launch")
            self.assertIn(own, [a["ref"] for a in (await self.row("b"))["answers"]])
            with ben.db:
                for n in range(300):
                    ben.db.execute("INSERT INTO sent VALUES(?,?,?,?,?,?,?,?,?)", (f"p{n}", ben.who("launch")[0], self.id, f"person{n}", '["x.txt"]', "", "declined", "", time.time() + n))
                    ben.db.execute("INSERT INTO answers VALUES(?,'[]')", (f"p{n}",))
                    ben.db.execute("INSERT INTO told VALUES(?)", (f"p{n}",))
            answers = (await self.row("b"))["answers"]
            self.assertEqual((len(answers), answers[0]["ref"], answers[-1]["ref"]), (20, "p299", own))
        self.run_(work)

    def test_a_refused_change_of_the_owners_agent_can_be_edited_again(self):
        """The owner's own record is gone with the refusal: the text here is the last one."""
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            async def say(ref, status="pending"):
                await maya.write("launch", "b", "behalf", workspace=self.id, ref=ref, status=status, files=[dict(path=ref + ".txt", op="create", text=ref + " text\n")])
            await say("asked")
            with patch("wingsdesk.server.workspace_access.TOLD", 5, create=True):
                for n in range(12):
                    await say(f"done{n}", "applied")
                await ben.collect("launch")
                self.assertEqual([r[0] for r in ben.db.execute("SELECT ref FROM sent ORDER BY rowid")], ["asked"] + [f"done{n}" for n in range(8, 12)], "what waits goes last")
                for n in range(5):
                    await say(f"wait{n}")
                await say("last", "applied")
                await ben.collect("launch")
                self.assertEqual({r[0] for r in ben.db.execute("SELECT ref FROM sent")}, {"last"} | {f"wait{n}" for n in range(1, 5)}, "never more, and the new one is there")
                self.assertEqual({r[0] for r in ben.db.execute("SELECT ref FROM kept")}, {f"wait{n}" for n in range(1, 5)}, "the text goes with its line")
            await maya.write("launch", "b", "result", workspace=self.id, ref="wait4", applied=[], reason="Not now")
            await ben.collect("launch")
            row = await self.row("b")
            self.assertEqual([(a["ref"], a["again"], a["reason"]) for a in row["answers"]], [("wait4", True, "Not now")])
            self.assertEqual([(f["path"], f["text"]) for f in ben.again("launch", "wait4")["files"]], [("wait4.txt", "wait4 text\n")])
        self.run_(work)

    def test_a_refused_change_that_comes_again_stays_refused(self):
        """Allowed since: what was refused before is not written by itself. The sender was told that it was not."""
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            version = (await ben.read("launch", self.id, "owner", "a.txt"))["version"]
            real, maya.collect = maya.collect, lambda channel: asyncio.sleep(0)
            await self.waits(ben, [dict(path="a.txt", op="modify", version=version, text="two\n")])
            old = "\n".join(self.box.db.iterdump())
            await maya.answer("launch", self.id, "b", None)
            maya.collect = real
            await maya.collect("launch")
            await self.settle()
            told = (await self.row("b"))["sent"][0]
            self.assertEqual(told["state"], "declined")
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            self.back_to(old)
            await ben.ask("launch", self.id, "owner")
            await self.settle()
            self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
            self.assertEqual((await self.row("b"))["sent"][0], told)
        self.run_(work)

    def test_a_member_cannot_fill_the_list_of_handled_letters(self):
        """No right is needed to be refused. Nothing of the last week is dropped, or a change of it could be done twice."""
        async def work(maya, ben, carol):
            rows = lambda: [tuple(r) for r in maya.db.execute("SELECT sender,length(reply) FROM handled ORDER BY at")]  # noqa: E731
            change = lambda who, ref, **more: who.write("launch", "owner", "change", **dict(dict(  # noqa: E731
                workspace=self.id, ref=ref, note="", files=[dict(path="x.txt", op="create", version="", text="x\n")]), **more))
            for ref in ("x" * 1_000_000, "x" * 65, "", 5, None, ["x"]):
                await change(ben, ref)
            await self.settle()
            count = lambda: tuple(maya.db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("handled", "doing"))  # noqa: E731
            self.assertEqual(count(), (0, 0))
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            many = [dict(path=f"{n}-" + "long" * 50, op="create", version="", text="x\n") for n in range(20)]
            with patch("wingsdesk.server.workspace_access.MOST", 3):
                for ref, files in (("one", many), ("two", [dict(path="../" + "x" * 1000, op="create", version="", text="")] * 20)):
                    await change(ben, ref, files=files)
                await ben.ask("launch", self.id, "owner")
                await self.settle()
                self.assertEqual([r[0] for r in rows()], ["b"] * 3)
                self.assertLess(max(r[1] or 0 for r in rows()), 2100)
                new = [dict(path="late.txt", op="create", version="", text="x\n")]
                with self.assertRaises(HTTPException) as no:
                    await ben.change("launch", self.id, "owner", new)
                self.assertIn("Too many changes from you", no.exception.detail)
                self.assertFalse((self.shop / "late.txt").exists())
                self.assertEqual(count(), (3, 0))
                await ben.ask("launch", self.id, "owner", "still heard")
                await self.settle()
                self.assertEqual([a["note"] for a in (await self.row("owner"))["asks"]], ["still heard"])
                await maya.answer("launch", self.id, "c", self.RIGHTS)
                await self.settle()
                await carol.change("launch", self.id, "owner", [dict(new[0], path="carol.txt")])  # the others have their own room
                self.assertTrue((self.shop / "carol.txt").exists())
                with maya.db:
                    maya.db.execute("UPDATE handled SET at=at-8*24*3600 WHERE letter=(SELECT letter FROM handled WHERE sender='b' ORDER BY at LIMIT 1)")
                await ben.change("launch", self.id, "owner", new)
                self.assertTrue((self.shop / "late.txt").exists(), "older than a week: there is room again")
                self.assertEqual([r[0] for r in rows()].count("b"), 3)
        self.run_(work)

    def test_a_permission_that_ended_or_began_since_stays_as_it_is(self):
        """`removed` and `answer` come again too. The later word counts."""
        async def work(maya, ben, carol):
            state = lambda: ben.db.execute("SELECT state FROM mine").fetchone()[0]  # noqa: E731
            real = ben.collect
            for first, then, last in ((None, self.RIGHTS, "allowed"), (self.RIGHTS, None, "declined")):
                for removed in (False, True) if not first else (False,):
                    with self.subTest(last=last, removed=removed):
                        ben.collect = lambda channel: asyncio.sleep(0)
                        if removed:
                            await maya.write("launch", "b", "removed", workspace=self.id)
                        else:
                            await maya.answer("launch", self.id, "b", first)
                        old = "\n".join(self.box.db.iterdump())
                        ben.collect = real
                        await ben.collect("launch")
                        await maya.answer("launch", self.id, "b", then)
                        await self.settle()
                        self.assertEqual(state(), last)
                        self.back_to(old)
                        await ben.collect("launch")
                        self.assertEqual(state(), last)
                        await maya.answer("launch", self.id, "b", first)
                        await self.settle()
                        self.assertNotEqual(state(), last, "a new word counts")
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
        """Whatever its clock says: it can stand still for as long as that takes, or be set back as well."""
        for back in (0, 3600):
            with self.subTest(back=back):
                self.setUp()
                self.went_back(back)

    def went_back(self, back):
        clock = [time.time()]
        self.enterContext(patch.object(letters, "time", Mock(time=lambda: clock[0])))

        async def work(maya, ben, carol):
            old = "\n".join(self.box.db.iterdump())
            for _ in range(3):
                await ben.ask("launch", self.id, "owner")
                await self.settle()
            await maya.answer("launch", self.id, "b", None)
            await self.settle()
            self.box.db = sqlite3.connect(":memory:", check_same_thread=False)
            self.box.db.executescript(old)
            clock[0] -= back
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

    def test_a_shared_agent_works_within_the_rights_of_who_asks(self):
        """ben's agent in maya's folder. Who asks with which message is looked up, so the stand-in here is a plain table."""
        said = {1: "owner", 2: "b", 3: "c"}

        async def work(maya, ben, carol):
            def request(channel, number, owner, agent):
                if (owner, agent) != ("b", "bot") or number not in said:
                    raise ChangesError(403, "That message doesn't ask this agent.")
                return said[number]
            maya.request, self.newest = request, 9
            ask = lambda number: dict(agent="bot", message=number)
            read = lambda number: ben.read("launch", self.id, "owner", "a.txt", asked=ask(number))
            new = lambda path: [dict(path=path, op="create", version="", text="x\n")]
            make = lambda path, number: ben.change("launch", self.id, "owner", new(path), "", "bot", ask(number))

            async def refused(work, why):
                with self.assertRaises(HTTPException) as no:
                    await work
                self.assertIn(why, no.exception.detail)
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await refused(read(1), "carol is in this channel and may not read")
            await maya.answer("launch", self.id, "c", dict(self.RIGHTS, create=False, modify=False))
            for number in said:
                self.assertEqual((await read(number))["text"], "one\n")
            await refused(read(4), "doesn't ask this agent")
            await refused(read(0), "Say which message")
            # Asked by the owner, by ben himself, and by carol, who may only read.
            for number, name in ((1, "maya"), (2, "ben")):
                self.assertEqual((await make(f"{name}.txt", number))["status"], "applied")
                self.assertEqual(maya.gate.versions(self.link, f"{name}.txt")[0]["who"], [f"ben/bot, asked by {name}"])
            await refused(make("carol.txt", 3), "You may only read here")
            self.assertFalse((self.shop / "carol.txt").exists())
            # The stricter one of two permissions counts, and one that changed meanwhile ends what waits.
            await maya.answer("launch", self.id, "c", dict(self.RIGHTS, review="before"))
            self.assertEqual((await make("carol.txt", 3))["status"], "pending")
            waits, = maya.gate.view(self.link)["requests"]
            await maya.answer("launch", self.id, "c", dict(self.RIGHTS, create=False))
            with self.assertRaises(ChangesError):
                maya.gate.decide(self.link, waits["id"], ["carol.txt"])
            self.assertFalse((self.shop / "carol.txt").exists())
            # And the other way round: carol may, but ben himself may not.
            await maya.answer("launch", self.id, "c", self.RIGHTS)
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, create=False, modify=False))
            await refused(make("carol.txt", 3), "You may only read here")
            # Taken back while the file was read: nothing goes out.
            real = maya.gate.read

            def slow(*args):
                got = real(*args)
                maya.gate.revoke(self.link, "c")
                return got
            maya.gate.read = slow
            await refused(read(1), "may not read this workspace")
        self.run_(work)

    def test_a_key_shown_to_one_member_is_not_read_out_by_their_agent(self):
        (self.shop / ".env").write_text("PASSWORD=never-leaves\n")

        async def work(maya, ben, carol):
            maya.request, self.newest = (lambda *_: "owner"), 9
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, exceptions=[".env"]), True)
            await maya.answer("launch", self.id, "c", self.RIGHTS)
            self.assertIn("PASSWORD", (await ben.read("launch", self.id, "owner", ".env"))["text"])
            with self.assertRaises(HTTPException):
                await ben.read("launch", self.id, "owner", ".env", asked=dict(agent="bot", message=1))
        self.run_(work)

    def test_an_older_app_takes_nothing_for_a_request_of_the_member(self):
        async def work(maya, ben, carol):
            real = maya.handle

            async def older(channel, room, member, kind, body, number=0):
                return False if kind not in ("ask", "files", "read", "change") else await real(channel, room, member, kind, body, number)
            maya.handle = older
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            with unittest.mock.patch("wingsdesk.server.workspace_access.WAIT", .2), self.assertRaises(HTTPException) as no:
                await ben.read("launch", self.id, "owner", "a.txt", asked=dict(agent="bot", message=1))
            self.assertIn("too old", no.exception.detail)
        self.run_(work)

    def committed(self):
        from tests.submodule_fixture import git
        (self.shop / "b.txt").write_text("".join(f"line {i}\n" for i in range(1, 31)))
        (self.shop / "notes.txt").write_text("plain\n")
        git(self.shop, "init", "-q")
        git(self.shop, "add", "-A")
        git(self.shop, "commit", "-qm", "one")
        (self.shop / "b.txt").write_text("".join(("ten staged" if i == 10 else f"line {i}") + "\n" for i in range(1, 31)))
        git(self.shop, "add", "b.txt")
        (self.shop / "b.txt").write_text("".join(("ten staged" if i == 10 else "twenty later" if i == 20 else f"line {i}") + "\n" for i in range(1, 31)))
        (self.shop / "notes.txt").write_text("plain\n-----BEGIN PRIVATE " + "KEY-----\nabc\n")
        git(self.shop, "add", "notes.txt")
        (self.shop / "notes.txt").write_text("plain twice\n")  # the key is only staged
        (self.shop / "id_rsa").write_text("never\n")
        return git

    def test_a_member_sees_the_staged_and_unstaged_changes_of_the_owners_copy(self):
        self.committed()

        async def work(maya, ben, carol):
            changes = lambda app, folder="": app.changes("launch", self.id, "owner", folder)
            diff = lambda app, path, side="all", asked=None: app.read("launch", self.id, "owner", path, "changes", asked, side=side)
            with self.assertRaises(HTTPException):
                await changes(ben)
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            rows = {r["path"]: r for r in (await changes(ben))["changes"]}
            self.assertEqual((rows["b.txt"]["staged"], rows["b.txt"]["unstaged"]), ("modified", "modified"))
            self.assertNotIn("id_rsa", rows)
            staged, unstaged, both = [(await diff(ben, "b.txt", side))["diff"] for side in ("staged", "unstaged", "all")]
            self.assertTrue("+ten staged" in staged and "twenty" not in staged)
            self.assertTrue("+twenty later" in unstaged and "+ten staged" not in unstaged)
            self.assertTrue("+ten staged" in both and "+twenty later" in both)
            for side in ("staged", "unstaged"):
                with self.assertRaises(HTTPException) as no:
                    await diff(ben, "notes.txt", side)
                self.assertIn("not shared", no.exception.detail)
            for side in ("staged", "unstaged", "all"):
                with self.assertRaises(HTTPException):
                    await diff(ben, "id_rsa", side)
                with self.assertRaises((HTTPException, ChangesError)):
                    await diff(carol, "b.txt", side)
            with self.assertRaises(HTTPException):
                await diff(ben, "b.txt", "index")
            # The other views of the window: file names, text search and the kept versions.
            self.assertEqual([f["path"] for f in (await ben.find("launch", self.id, "owner", "b.t"))["files"]], ["b.txt"])
            found = await ben.search("launch", self.id, "owner", "TWENTY", {"case": False, "include": "*.txt"})
            self.assertEqual([(f["path"], [r["line"] for r in f["lines"]]) for f in found["files"]], [("b.txt", [20])])
            self.assertFalse((await ben.search("launch", self.id, "owner", "TWENTY", {"case": True}))["files"])
            self.assertFalse((await ben.search("launch", self.id, "owner", "never"))["files"], "id_rsa is never read")
            self.assertFalse((await ben.find("launch", self.id, "owner", "id_rsa"))["files"])
            file = await ben.read("launch", self.id, "owner", "a.txt")
            await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version=file["version"], text="two\n")])
            kept = await ben.versions("launch", self.id, "owner", "a.txt")
            self.assertEqual(kept["versions"][0]["who"], ["ben"])
            self.assertEqual((await ben.versions("launch", self.id, "owner", "a.txt", kept["versions"][-1]["id"]))["text"], "one\n")
            with self.assertRaises(HTTPException):
                await ben.versions("launch", self.id, "owner", "id_rsa")
            # The owner's own copy: the same answers, without letters.
            own = {r["path"] for r in (await changes(maya))["changes"]}
            self.assertIn("b.txt", own)
            self.assertIn("+ten staged", (await diff(maya, "b.txt", "staged"))["diff"])
            await maya.answer("launch", self.id, "b", None)
            for work in (changes(ben), diff(ben, "b.txt", "staged"), ben.find("launch", self.id, "owner", "b"),
                         ben.search("launch", self.id, "owner", "line"), ben.versions("launch", self.id, "owner", "a.txt")):
                with self.assertRaises(HTTPException):
                    await work
        self.run_(work)

    def test_staged_diff_never_shows_lines_of_a_key(self):
        """From reviewer MC9: a diff larger than 512 KB was cut to 3 lines around each change, and a change inside a key then
        showed key lines without the BEGIN line. Each whole text that a side compares is looked at now."""
        from tests.submodule_fixture import git
        body = [f"MIIEsecret{i:04d}AAAAB3NzaC1yc2EAAAADAQABAAABAQ" for i in range(40)]
        filler = "".join(f"filler line {i} " + "x" * 60 + "\n" for i in range(9000))  # > 512 KiB
        key = lambda lines: "-----BEGIN RSA PRIVATE " + "KEY-----\n" + "\n".join(lines) + "\n-----END RSA PRIVATE " + "KEY-----\n"
        (self.shop / "conf.txt").write_text(key(body) + filler)
        (self.shop / "small.txt").write_text(key(body))
        git(self.shop, "init", "-q")
        git(self.shop, "add", "-A")
        git(self.shop, "commit", "-qm", "one")
        changed = list(body)
        changed[20] = "CHANGED" + changed[20]
        for name, rest in (("conf.txt", filler), ("small.txt", "")):
            (self.shop / name).write_text(key(changed) + rest)
            git(self.shop, "add", name)
            (self.shop / name).write_text("cleaned\n")  # the working file is small and has no key
        (self.shop / "large.txt").write_text(filler)
        git(self.shop, "add", "large.txt")
        git(self.shop, "commit", "-qm", "two", "--", "large.txt")
        (self.shop / "large.txt").write_text(filler.replace("filler line", "line"))
        git(self.shop, "add", "large.txt")
        (self.shop / "large.txt").write_text("cleaned\n")

        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            for name in ("conf.txt", "small.txt"):
                for side in ("staged", "unstaged", "all"):
                    with self.subTest(name, side=side), self.assertRaises(HTTPException) as no:
                        got = await ben.read("launch", self.id, "owner", name, "changes", side=side)
                        self.assertFalse([line for line in body if line in got["diff"]], "lines of a private key reached a member")
                    self.assertIn("not shared", no.exception.detail, (name, side))
            with self.assertRaises(HTTPException) as no:  # too large for a member, without a key: said, not cut
                await ben.read("launch", self.id, "owner", "large.txt", "changes", side="staged")
            self.assertIn("too large to show", no.exception.detail)
            owner = await maya.read("launch", self.id, "owner", "large.txt", "changes", side="staged")
            self.assertTrue(owner["cut"] and "-filler line 1 " in owner["diff"], "the owner gets the shorter diff")
        self.run_(work)

    def test_an_older_owners_app_says_it_cant_show_changes(self):
        self.committed()

        async def work(maya, ben, carol):
            real, compare = maya.handle, maya.gate.compare

            async def older(channel, room, member, kind, body, number=0):  # knows neither sides nor the newer views
                body = {k: v for k, v in body.items() if k not in ("what", "side", "key")}
                if body.get("want") != "changes":
                    body.pop("want", None)
                return await real(channel, room, member, kind, body, number)
            maya.handle = older
            maya.gate.compare = lambda *a, **k: {k2: v for k2, v in compare(*a[:3]).items() if k2 != "side"}
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            for work in (ben.changes("launch", self.id, "owner"), ben.read("launch", self.id, "owner", "b.txt", "changes", side="staged"),
                         ben.read("launch", self.id, "owner", "b.txt", "changes", side="unstaged"),
                         ben.find("launch", self.id, "owner", "b"), ben.search("launch", self.id, "owner", "line"),
                         ben.versions("launch", self.id, "owner", "a.txt")):
                with self.assertRaises(HTTPException) as no:
                    await work
                self.assertEqual(no.exception.detail, "The owner’s WingsDesk is older and can’t show changes yet.")
            self.assertIn("+twenty later", (await ben.read("launch", self.id, "owner", "b.txt", "changes"))["diff"], "since the last commit it could")
        self.run_(work)

    def test_a_shared_agent_sees_changes_within_the_rights_of_who_asks(self):
        self.committed()
        said = {1: "owner", 2: "b", 3: "c"}

        async def work(maya, ben, carol):
            def request(channel, number, owner, agent):
                if (owner, agent) != ("b", "bot") or number not in said:
                    raise ChangesError(403, "That message doesn't ask this agent.")
                return said[number]
            maya.request, self.newest = request, 9
            ask = lambda number: dict(agent="bot", message=number)
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            with self.assertRaises(HTTPException) as no:  # carol is in the channel and may not read
                await ben.changes("launch", self.id, "owner", asked=ask(2))
            self.assertIn("carol is in this channel", no.exception.detail)
            await maya.answer("launch", self.id, "c", dict(self.RIGHTS, create=False, modify=False))
            for number in said:
                rows = {r["path"] for r in (await ben.changes("launch", self.id, "owner", asked=ask(number)))["changes"]}
                self.assertEqual(rows, {"b.txt", "notes.txt"})
                got = await ben.read("launch", self.id, "owner", "b.txt", "changes", ask(number), side="staged")
                self.assertIn("+ten staged", got["diff"])
                with self.assertRaises(HTTPException):
                    await ben.read("launch", self.id, "owner", "notes.txt", "changes", ask(number), side="staged")
                self.assertTrue((await ben.search("launch", self.id, "owner", "line 5", asked=ask(number)))["files"])
            with self.assertRaises(HTTPException):
                await ben.changes("launch", self.id, "owner", asked=ask(4))
            # Carol's read is taken back: what she asks for ends, also for ben's agent.
            await maya.answer("launch", self.id, "c", None)
            for work in (ben.changes("launch", self.id, "owner", asked=ask(3)), ben.read("launch", self.id, "owner", "b.txt", "changes", ask(3), side="all"),
                         ben.find("launch", self.id, "owner", "b", ask(3)), ben.versions("launch", self.id, "owner", "a.txt", "", ask(3))):
                with self.assertRaises(HTTPException):
                    await work
        self.run_(work)

    def test_a_served_agent_is_remembered(self):
        app = self.apps["b"]
        self.assertFalse(app.has_served("x:1"))
        app.served("x:1")
        self.assertTrue(app.has_served("x:1"))
        self.assertFalse(app.has_served("x:2"))


    def test_a_member_lists_the_owners_copy_one_folder_at_a_time(self):
        for n in range(30):
            (self.shop / f"src/part{n}").mkdir(parents=True)
            (self.shop / f"src/part{n}/file{n}.py").write_text(f"x = {n}\n")
        (self.shop / "src/.env").write_text("SECRET=1")
        (self.shop / "private-keys").mkdir()
        (self.shop / "private-keys/a.txt").write_text("never")

        async def work(maya, ben, carol):
            with self.assertRaises(HTTPException):
                await ben.files("launch", self.id, "owner", "src")
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            await self.settle()
            top = await ben.files("launch", self.id, "owner")
            src = await ben.files("launch", self.id, "owner", "src")
            deep = await ben.files("launch", self.id, "owner", "src/part29")
            for folder in ("private-keys", "../x", "src/.env"):
                with self.subTest(folder), self.assertRaises((HTTPException, ChangesError)):
                    await ben.files("launch", self.id, "owner", folder)
            names = await ben.names("launch", self.id, "owner")
            with self.assertRaises((HTTPException, ChangesError)):  # carol was never let in
                await carol.files("launch", self.id, "owner", "src")
            await maya.answer("launch", self.id, "b", None)
            await self.settle()
            with self.assertRaises((HTTPException, ChangesError)):
                await ben.files("launch", self.id, "owner", "src/part29")
            return top, src, deep, names
        top, src, deep, names = self.run_(work)
        self.assertEqual([f["path"] for f in top], ["src", "a.txt"])
        self.assertEqual(len(src), 30)
        self.assertTrue(all(f.get("folder") for f in src))
        self.assertEqual(deep, [dict(path="src/part29/file29.py", size=7)])
        self.assertIn("src/part29/file29.py", names)
        self.assertFalse([n for n in names if "env" in n or "private" in n])

    def test_the_owner_uses_the_same_window_for_the_own_copy(self):
        async def work(maya, ben, carol):
            got = [f["path"] for f in await maya.files("launch", self.id, "owner")]
            file = await maya.read("launch", self.id, "owner", "a.txt")
            done = await maya.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", text="two\n", version=file["version"])])
            with self.assertRaises(ChangesError):  # the file is newer than what was read
                await maya.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", text="three\n", version=file["version"])])
            await maya.change("launch", self.id, "owner", [dict(path="new.txt", op="create", version="", text="n\n")])
            # Nobody else becomes the owner by naming them.
            for other in (ben, carol):
                with self.assertRaises((HTTPException, ChangesError)):
                    await other.files("launch", self.id, "owner")
                with self.assertRaises((HTTPException, ChangesError)):
                    await other.change("launch", self.id, "owner", [dict(path="x.txt", op="create", version="", text="x\n")])
            return got, done, await asyncio.to_thread(maya.gate.review, self.link, "owner")
        got, done, review = self.run_(work)
        self.assertEqual((got, done["status"]), (["a.txt"], "applied"))
        self.assertEqual(((self.shop / "a.txt").read_text(), (self.shop / "new.txt").read_text()), ("two\n", "n\n"))
        self.assertFalse((self.shop / "x.txt").exists())
        self.assertFalse(review.get("files"), "the own work is nothing to look through")
        versions = self.apps["owner"].gate.versions(self.link, "a.txt")
        self.assertEqual([v["who"] for v in versions][0], ["maya"])


class AgentToolTest(AccessTest):
    """chat_workspace, the agent's way into the same views: ben's agent in maya's copy, and maya's agent for a member."""

    def tool(self, app, me, writer=None, only_own=True):
        from wingsdesk.server import mcp_bridge as bridge, state
        from wingsdesk.server.routes import workspace_use as use
        p = unittest.mock.patch
        for target, what, value in ((bridge, "_authenticated_instance", lambda ctx: {"name": "bot"}), (bridge, "member_agent", lambda inst: False),
                                    (bridge, "shared_destination", lambda channel: True), (bridge, "_work_context", {}),
                                    (use, "access", lambda: app), (use, "who", lambda channel: ("r", me, PEOPLE)), (use, "whose", lambda channel: ("r", me, PEOPLE)),
                                    (use, "in_channel", lambda inst, channel: True), (use, "only_own", lambda inst, channel: only_own),
                                    (use, "writer", lambda channel, number: writer), (use, "may_ask", lambda inst, channel, member: True),
                                    # who asks with which message, and whom the agent works for now: `self.by` and `self.working`
                                    (use, "request", lambda channel, number, owner, agent, keep_own=False: getattr(self, "by", {}).get(number, writer)),
                                    (use, "registration", lambda inst: "bot:1"),
                                    (type(app), "asker", lambda app_, key: ("launch", getattr(self, "working", writer)))):
            self.enterContext(p.object(target, what, value))

        async def call(action, workspace, **kw):
            with p.object(state, "_event_loop", asyncio.get_running_loop()):
                got = await bridge.chat_workspace(action, "launch", workspace, **kw)
            return got if got.startswith("Error") else json.loads(got)["result"]
        return call

    def test_the_agent_of_a_member_sees_changes_diffs_names_lines_and_versions(self):
        self.committed()

        async def work(maya, ben, carol):
            call = self.tool(ben, "b")
            self.assertIn("Error", await call("changes", "maya/shop"))  # nothing allowed yet
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            rows = {r["path"]: r for r in (await call("changes", "maya/shop"))["changes"]}
            self.assertEqual((rows["b.txt"]["staged"], rows["b.txt"]["unstaged"]), ("modified", "modified"))
            self.assertNotIn("id_rsa", rows)
            staged = (await call("diff", "maya/shop", path="b.txt", side="staged"))["diff"]
            self.assertTrue("+ten staged" in staged and "twenty" not in staged)
            self.assertIn("+twenty later", (await call("diff", "maya/shop", path="b.txt", side="unstaged"))["diff"])
            self.assertIn("+twenty later", (await call("diff", "maya/shop", path="b.txt"))["diff"])
            self.assertIn("not shared", await call("diff", "maya/shop", path="notes.txt", side="staged"))
            self.assertIn("Error", await call("diff", "maya/shop", path="id_rsa", side="unstaged"))
            self.assertEqual([f["path"] for f in (await call("find", "maya/shop", words="b.t"))["files"]], ["b.txt"])
            found = await call("search", "maya/shop", words="twenty", options={"word": True, "exclude": "a.txt"})
            self.assertEqual([f["path"] for f in found["files"]], ["b.txt"])
            self.assertIn("versions", await call("versions", "maya/shop", path="a.txt"))
            self.assertIn("Error: action is", await call("terminal", "maya/shop"))
        self.run_(work)

    def test_the_agent_of_the_owner_works_with_the_rights_of_the_member_who_asks(self):
        self.committed()

        async def work(maya, ben, carol):
            call = self.tool(maya, "owner", writer="b")
            self.assertIn("Read access", await call("changes", "maya/shop", for_message=5))  # ben may not read: nothing
            for action, kw in (("diff", dict(path="b.txt", side="staged")), ("find", dict(words="b")), ("search", dict(words="line")),
                               ("versions", dict(path="a.txt"))):
                self.assertIn("Read access", await call(action, "maya/shop", for_message=5, **kw))
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            rows = {r["path"] for r in (await call("changes", "maya/shop", for_message=5))["changes"]}
            self.assertEqual(rows, {"b.txt", "notes.txt"})
            self.assertIn("+ten staged", (await call("diff", "maya/shop", path="b.txt", side="staged", for_message=5))["diff"])
            self.assertIn("not shared", await call("diff", "maya/shop", path="notes.txt", side="staged", for_message=5))
            self.assertIn("Error", await call("diff", "maya/shop", path="id_rsa", for_message=5))
            self.assertEqual([f["path"] for f in (await call("search", "maya/shop", words="ten staged", for_message=5))["files"]], ["b.txt"])
            self.assertIn("files", await call("find", "maya/shop", words="b", for_message=5))
        self.run_(work)


    def test_discussions_of_the_owners_copy_need_the_asking_members_rights(self):
        """From reviewer MC9: maya's agent, which others can ask, gave the discussions of maya's copy with maya's rights to
        whoever asked. Now it needs the message, and the member who wrote it has to be able to read the files."""
        from wingsdesk.server.routes import workspace_live as live_route
        asked = []

        class Live:
            async def page(self, channel, kind, about):
                asked.append((kind, dict(about)))
                return {"files": [{"path": "a.txt", "items": [{"id": "1", "text": "the db password is in a.txt line 3"}]}]}

        async def work(maya, ben, carol):
            call = self.tool(maya, "owner", writer=None, only_own=False)
            self.by, self.working = {5: "b", 6: "owner"}, "b"
            plain = lambda got: got if isinstance(got, str) else "ok"
            with unittest.mock.patch.object(live_route, "live", lambda: Live()):
                for action, more in (("read", dict(path="a.txt")), ("discussion", {}), ("answer", dict(path="a.txt", message="1", note="x"))):
                    for number in (0, 5):  # no message, and ben, who may not read
                        with self.subTest(action, number=number):
                            try:
                                got = await call(action, "maya/shop", for_message=number, **more)
                            except json.JSONDecodeError:
                                got = "worked"
                            self.assertTrue(plain(got).startswith("Error"), f"{action} worked with maya's rights: {got!r}")
                self.assertFalse(asked, "nothing reached the discussions")
                await maya.answer("launch", self.id, "b", self.RIGHTS)
                await call("discussion", "maya/shop", for_message=5)
                self.assertEqual(asked[-1][1].get("for"), "b", "ben's rights count, not maya's")
                self.working = "c"  # carol asked since: ben's message no longer counts
                self.assertTrue((await call("discussion", "maya/shop", for_message=5)).startswith("Error"))
                self.working = "owner"
                await call("discussion", "maya/shop", for_message=6)
                self.assertNotIn("for", asked[-1][1], "maya asked her own agent")
        self.run_(work)

    def test_a_private_channel_needs_no_message_for_discussions(self):
        """Only the owner is in a private channel: the window's "@claude" in a discussion, a chat card or a # tag lead the agent
        here without a message number, also when the agent once worked for others elsewhere (only_own is False then)."""
        from wingsdesk.server import mcp_bridge as bridge
        from wingsdesk.server.routes import workspace_live as live_route
        asked = []

        class Live:
            async def page(self, channel, kind, about):
                asked.append((kind, dict(about)))
                return {"files": [{"path": "a.txt", "items": [{"id": "1", "text": "milk?"}]}]}

        async def work(maya, ben, carol):
            call = self.tool(maya, "owner", writer=None, only_own=False)
            self.working = None  # no request of anybody: in a team channel this is refused
            with unittest.mock.patch.object(live_route, "live", lambda: Live()):
                self.assertTrue((await call("discussion", "maya/shop")).startswith("Error"), "a team channel still needs the message")
                with unittest.mock.patch.object(bridge, "shared_destination", lambda channel: False):
                    got = await call("discussion", "maya/shop", path="a.txt")
                    self.assertEqual(got[0]["path"], "a.txt")
                    self.assertEqual((asked[-1][0], "for" in asked[-1][1]), ("talk", False), "the owner's own rights")
                    try:
                        await call("answer", "maya/shop", path="a.txt", message="1", note="Add bread.")
                    except json.JSONDecodeError:
                        pass  # a plain sentence: "Answered in the discussion."
                    self.assertEqual((asked[-1][0], asked[-1][1]["text"], "for" in asked[-1][1]), ("say", "Add bread.", False))
                    self.assertIn("Error", await call("read", "maya/shop", path="a.txt"), "other actions stay team-only")
        self.run_(work)

    def test_a_member_message_counts_only_while_the_agent_works_on_it(self):
        """From reviewer MC9: maya's agent works for carol now, who may not read. An older message of ben, who may, must not
        lend ben's rights to carol's request, for any action."""
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            call = self.tool(maya, "owner", writer="b", only_own=False)
            self.working = "c"
            for action, more in (("read", dict(path="a.txt")), ("files", dict(path="")), ("search", dict(words="one")), ("find", dict(words="a")),
                                 ("changes", {}), ("diff", dict(path="a.txt")), ("versions", dict(path="a.txt")), ("discussion", {}),
                                 ("change", dict(files=[dict(path="x.txt", op="create", version="", text="x\n")]))):
                with self.subTest(action):
                    got = await call(action, "maya/shop", for_message=1, **more)
                    self.assertTrue(isinstance(got, str) and got.startswith("Error"), f"{action}: {str(got)[:120]}")
            self.assertFalse((self.shop / "x.txt").exists())
            self.working = "b"  # ben's request is the current one: ben's rights
            self.assertEqual((await call("read", "maya/shop", path="a.txt", for_message=1))["text"], "one\n")
            self.working = "owner"  # maya answered her agent in between ("ask me again"): ben's request still counts, with ben's rights
            self.assertEqual((await call("read", "maya/shop", path="a.txt", for_message=1))["text"], "one\n")
            await maya.answer("launch", self.id, "b", None)
            self.assertIn("Read access", await call("read", "maya/shop", path="a.txt", for_message=1), "never maya's rights for ben")
        self.run_(work)

    def test_the_owners_own_current_message_gets_the_owners_rights(self):
        """Owner decision #4047: the owner and the owner's agents have the owner's rights. A member gets the member's own,
        and a message the agent is not working on now gets nothing."""
        self.committed()

        async def work(maya, ben, carol):
            call = self.tool(maya, "owner", writer="owner", only_own=False)
            self.working = "owner"  # maya asked her agent herself
            self.assertIn("+ten staged", (await call("diff", "maya/shop", path="b.txt", side="staged", for_message=1))["diff"])
            self.assertEqual((await call("read", "maya/shop", path="a.txt", for_message=1))["text"], "one\n")
            self.assertIn("b.txt", {r["path"] for r in (await call("changes", "maya/shop", for_message=1))["changes"]})
            self.assertEqual((await call("change", "maya/shop", for_message=1, files=[dict(path="mine.txt", op="create", version="", text="m\n")]))["status"], "applied")
            self.assertEqual((self.shop / "mine.txt").read_text(), "m\n")
            self.working = None  # no current request: refused
            self.assertTrue((await call("read", "maya/shop", path="a.txt", for_message=1)).startswith("Error"))
            self.by, self.working = {2: "b"}, "b"  # ben asks: ben's rights, and ben has none yet
            self.assertIn("Read access", await call("read", "maya/shop", path="a.txt", for_message=2))
            await maya.answer("launch", self.id, "b", dict(self.RIGHTS, create=False, modify=False))
            self.assertEqual((await call("read", "maya/shop", path="a.txt", for_message=2))["text"], "one\n")
            self.assertIn("only read", await call("change", "maya/shop", for_message=2, files=[dict(path="ben.txt", op="create", version="", text="b\n")]))
            self.assertFalse((self.shop / "ben.txt").exists())
        self.run_(work)

    def test_the_live_window_filters_discussions_for_the_member(self):
        """The other half: the owner's app gives an own agent working for ben only what ben may read."""
        from wingsdesk.server.workspace_live import Live
        (self.shop / "secret-notes.txt").write_text("x\n")

        async def work(maya, ben, carol):
            gate = maya.gate
            gate.feedback(self.link, "a.txt", lambda items: {"i1": {"id": "i1", "at": 1, "text": "about a", "done": False, "from": None}})
            gate.feedback(self.link, "secret-notes.txt", lambda items: {"i2": {"id": "i2", "at": 1, "text": "hidden", "done": False, "from": None}})

            async def linked(channel, workspace):
                return self.link
            live = Live(gate, lambda channel: ("r", "owner", PEOPLE), linked, None, None)
            talk = lambda **more: live.page("launch", "talk", dict(workspace=self.id, owner="me", **more))
            self.assertEqual({f["path"] for f in (await talk())["files"]}, {"a.txt"}, "maya herself; a name like a key stays hidden for all")
            with self.assertRaises(ChangesError):
                await talk(**{"for": "b"})  # ben may not read
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            self.assertEqual({f["path"] for f in (await talk(**{"for": "b"}))["files"]}, {"a.txt"})
            await maya.answer("launch", self.id, "b", None)
            with self.assertRaises(ChangesError):
                await talk(**{"for": "b"})  # taken back
            with self.assertRaises(ChangesError):
                await talk(**{"for": "nobody"})
            with self.assertRaises(ChangesError):  # a letter from ben's app can't claim to be somebody else
                await live.do("launch", "b", "talk", dict(workspace=self.id), "c")
        self.run_(work)

    def test_both_paths_give_the_same_answer_field_by_field(self):
        """ben's agent asking maya's app by letter, and maya's own agent working for ben: the same rights, the same reply."""
        self.committed()

        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", self.RIGHTS)
            file = await ben.read("launch", self.id, "owner", "a.txt")
            await ben.change("launch", self.id, "owner", [dict(path="a.txt", op="modify", version=file["version"], text="two\n")])
            old = maya.gate.versions(self.link, "a.txt")[-1]["id"]
            asks = [("changes", {}), ("changes", dict(path="b.txt"))] + [("diff", dict(path="b.txt", side=side)) for side in ("staged", "unstaged", "all")] + [
                ("diff", dict(path="notes.txt", side="all")), ("find", dict(words="txt")), ("search", dict(words="line 1", options={"include": "*.txt"})),
                ("search", dict(words="l.ne [0-9]+", options={"regex": True})), ("versions", dict(path="a.txt")), ("versions", dict(path="a.txt", message=old)),
                ("diff", dict(path="notes.txt", side="staged")), ("diff", dict(path="id_rsa")), ("versions", dict(path="id_rsa"))]
            remote, local = self.tool(ben, "b"), None
            by_letter = [await remote(action, "maya/shop", **kw) for action, kw in asks]
            local = self.tool(maya, "owner", writer="b")
            for_member = [await local(action, "maya/shop", for_message=5, **kw) for action, kw in asks]
            for (action, kw), one, two in zip(asks, by_letter, for_member):
                with self.subTest(action, **{k: str(v) for k, v in kw.items()}):
                    self.assertEqual(type(one), type(two))
                    if isinstance(one, str):
                        self.assertTrue(one.startswith("Error") and two.startswith("Error"))
                        continue
                    self.assertEqual(sorted(one), sorted(two))
                    for field in one:
                        self.assertEqual(one[field], two[field], field)
            self.assertTrue(all(isinstance(r, dict) for r in by_letter[:10]))
            self.assertEqual(sorted(by_letter[6]["files"][0]), ["path", "repo_kind", "repo_path"])
            self.assertEqual(sorted(by_letter[7]), ["cut", "files", "regex"])
            self.assertTrue(by_letter[9]["kept"])
        self.run_(work)


class NamesTest(unittest.TestCase):
    def test_the_grey_line_uses_the_owners_words(self):
        base = dict(read=True, create=True, modify=True, delete=False)
        self.assertEqual(access_name(dict(base, review="before")), "Suggest edits")
        self.assertEqual(access_name(dict(base, review="end")), "Edit")
        self.assertEqual(access_name(dict(base, delete=True, review="full")), "Full access")
        self.assertEqual(access_name(dict(read=True, review="before")), "Read only")
        self.assertEqual(access_name(dict(base, modify="yes", review="end")), "Custom access")


if __name__ == "__main__":
    unittest.main()
