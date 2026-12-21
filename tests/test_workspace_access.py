"""Letters between members' apps, and what an owner's app does with them. The host is a small stand-in here."""
import time
import asyncio
import sqlite3
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from fastapi import HTTPException

from wingsdesk.server.changes import ChangesError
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
