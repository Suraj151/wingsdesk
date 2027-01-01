"""Letters of somebody this app does not list yet: kept unread, done once the sender is listed, and never more than that."""
import sqlite3
import time
import unittest
from unittest.mock import patch

from tests import test_workspace_access as base
from wingsdesk.server import workspace_access

PEOPLE = base.PEOPLE


class UnlistedTest(unittest.TestCase):
    RIGHTS = base.AccessTest.RIGHTS
    run_, settle = base.AccessTest.run_, base.AccessTest.settle

    def setUp(self):
        self.lists = {me: dict(PEOPLE) for me in PEOPLE}  # what each app knows of the members
        base.AccessTest.setUp(self)

    def app(self, me, data):
        app = base.AccessTest.app(self, me, data)
        app.who = app.whose = lambda channel: ("r", me, self.lists[me])
        return app

    def asks(self, app):
        return [tuple(r) for r in app.db.execute("SELECT member,note FROM asks ORDER BY at")]

    def kept(self, app):
        return app.db.execute("SELECT count(*) FROM unlisted").fetchone()[0]

    def send(self, sender, kind="ask", **body):
        return self.box.send("r", sender, {"to": "owner", "kind": kind, "body": {"workspace": self.id, "mark": f"{time.time_ns()}", **body}})

    def test_an_ask_of_a_member_who_just_joined_waits_until_they_are_listed(self):
        async def work(maya, ben, carol):
            del self.lists["owner"]["c"]
            await carol.ask("launch", self.id, "owner", "please")
            await self.settle()
            self.assertEqual((await maya.view("launch"))["workspaces"][0]["asks"], [])
            self.lists["owner"]["c"] = "carol"
            self.events.clear()
            await maya.collect("launch")
            self.assertEqual([(a["name"], a["note"]) for a in (await maya.view("launch"))["workspaces"][0]["asks"]], [("carol", "please")])
            self.assertIn(("owner", "workspace_access"), self.events)  # the open page learns it
        self.run_(work)

    def test_the_app_knows_when_it_has_to_look_again(self):
        async def work(maya, ben, carol):
            del self.lists["owner"]["c"]
            self.send("c")
            await maya.collect("launch")
            self.assertFalse(maya.ready("launch"))
            self.lists["owner"]["c"] = "carol"
            self.assertTrue(maya.ready("launch"))
            await maya.collect("launch")
            self.assertFalse(maya.ready("launch"))
        self.run_(work)

    def test_nothing_is_fetched_before_the_member_list_is_here(self):
        """Right after a start: the list is empty, and every letter would be a stranger's, the host's too."""
        async def work(maya, ben, carol):
            self.lists["owner"] = {}
            self.send("b", note="first")
            self.send("c", note="second")
            await maya.collect("launch")
            self.assertEqual(self.asks(maya), [])
            maya.db.execute("INSERT INTO doing VALUES('r',1,'b','{\"ref\": \"x\"}')")
            await maya.collect("launch")
            self.assertEqual(maya.db.execute("SELECT count(*) FROM doing").fetchone()[0], 1)  # nor is an answer dropped
            self.lists["owner"] = dict(PEOPLE)
            await maya.collect("launch")
            self.assertEqual(self.asks(maya), [("b", "first"), ("c", "second")])
        self.run_(work)

    def test_the_others_do_not_wait_and_the_order_of_one_sender_stays(self):
        async def work(maya, ben, carol):
            del self.lists["owner"]["c"]
            self.send("c", note="old")
            self.send("b", note="ben")
            await maya.collect("launch")
            self.assertEqual(self.asks(maya), [("b", "ben")])
            self.send("c", note="new")
            self.lists["owner"]["c"] = "carol"
            done = []
            handle = maya.handle

            async def noted(channel, room, member, kind, body, number=0):
                done.append(body["note"])
                return await handle(channel, room, member, kind, body, number)
            with patch.object(maya, "handle", noted):
                await maya.collect("launch")
            self.assertEqual(done, ["old", "new"])
        self.run_(work)

    def test_the_list_that_comes_while_letters_are_fetched_counts(self):
        async def work(maya, ben, carol):
            del self.lists["owner"]["c"]
            self.send("c", note="x")
            fetch = maya.execute

            async def execute(channel, method, path, data=None, **more):
                rows = await fetch(channel, method, path, data, **more)
                self.lists["owner"] = dict(PEOPLE)  # a new list, as guest.take() makes one
                return rows
            self.lists["owner"] = {k: v for k, v in PEOPLE.items() if k != "c"}
            with patch.object(maya, "execute", execute):
                await maya.collect("launch")
            self.assertEqual(self.asks(maya), [("c", "x")])
        self.run_(work)

    def test_it_is_done_once(self):
        """Also if the host went back to an older copy and gives it again, and if the app is closed in between."""
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "c", self.RIGHTS)
            await self.settle()
            del self.lists["owner"]["c"]
            change = dict(ref="r1", note="", files=[dict(path="new.txt", op="create", version="", text="x\n")])
            for _ in range(2):  # the second time under another number
                self.send("c", "change", **change)
                await maya.collect("launch")
            again = self.app("owner", maya.folder)  # closed and started anew
            self.apps["owner"] = again
            self.lists["owner"]["c"] = "carol"
            done, handle = [], again.handle

            async def counted(*args):
                done.append(args[3])
                return await handle(*args)
            again.handle = counted
            seen = again.db.execute("SELECT number FROM seen").fetchone()[0]
            for _ in range(2):
                await again.collect("launch")
                await self.settle()
                self.assertEqual((done, self.kept(again), (self.shop / "new.txt").read_text()), (["change"], 0, "x\n"))
            self.assertEqual(again.db.execute("SELECT number FROM seen").fetchone()[0], seen)  # the position never goes back
        self.run_(work)

    def test_a_full_disk_keeps_it(self):
        async def work(maya, ben, carol):
            del self.lists["owner"]["c"]
            self.send("c", note="x")
            await maya.collect("launch")
            self.lists["owner"]["c"] = "carol"
            self.send("b", note="behind")
            with patch.object(maya, "handle", side_effect=sqlite3.OperationalError("database or disk is full")):
                await maya.collect("launch")
            self.assertEqual((self.asks(maya), self.kept(maya)), ([], 1))
            await maya.collect("launch")
            self.assertEqual((self.asks(maya), self.kept(maya)), ([("c", "x"), ("b", "behind")], 0))
        self.run_(work)

    def test_strangers_can_not_fill_the_store_or_push_others_out(self):
        async def work(maya, ben, carol):
            made = iter(range(10 ** 6))

            async def flood(senders, size=10):
                rows = [{"id": next(made) + 1, "from": s, "kind": "ask", "body": {"workspace": self.id, "note": "x" * size}} for s in senders]

                async def execute(channel, method, path, data=None, **_):
                    return [r for r in rows if r["id"] > data["after"]][:50] if method == "GET" else {}
                with patch.object(maya, "execute", execute):
                    await maya.collect("launch")
            await flood(["x"] * 200)
            self.assertEqual(self.kept(maya), workspace_access.STRANGER_LETTERS)
            await flood(["y"])
            self.assertEqual(self.kept(maya), workspace_access.STRANGER_LETTERS + 1)  # one leaves room for the others
            await flood([f"z{n}" for n in range(500)])
            self.assertEqual(self.kept(maya), workspace_access.UNLISTED_LETTERS)
            with maya.db:
                maya.db.execute("DELETE FROM unlisted")
            await flood([f"z{n}" for n in range(10)], 2_000_000)
            size = maya.db.execute("SELECT sum(length(body)) FROM unlisted").fetchone()[0]
            self.assertTrue(0 < size <= workspace_access.UNLISTED_BYTES, size)
            self.assertEqual(self.asks(maya), [])
            self.assertEqual((await maya.view("launch"))["workspaces"][0]["grants"], [])
        self.run_(work)

    def test_who_is_never_listed_is_forgotten_and_gains_nothing(self):
        async def work(maya, ben, carol):
            for at in (-workspace_access.UNLISTED_AGE - 1, 3600):  # over, or the clock was set back
                del self.lists["owner"]["c"]
                self.send("c", note="x")
                self.send("c", "answer", rights=self.RIGHTS)
                self.send("c", "files", ref="f1")
                await maya.collect("launch")
                self.assertEqual((self.kept(maya), self.asks(maya)), (3, []))
                self.assertEqual(maya.db.execute("SELECT count(*) FROM mine").fetchone()[0], 0)
                with maya.db:
                    maya.db.execute("UPDATE unlisted SET at=?", (time.time() + at,))
                self.lists["owner"]["c"] = "carol"
                self.assertFalse(maya.ready("launch"))
                await maya.collect("launch")
                self.assertEqual((self.kept(maya), self.asks(maya)), (0, []))
        self.run_(work)

    def test_odd_letters_are_left_out(self):
        async def work(maya, ben, carol):
            rows = [{"id": 1, "from": ["c"], "kind": "ask", "body": {}}, {"id": 2, "from": "s", "kind": ["ask"], "body": {}},
                    {"id": 3, "from": "s", "kind": "ask", "body": 5}, {"id": 4, "from": None, "kind": "ask", "body": {}},
                    {"id": 5, "from": "b", "kind": "ask", "body": {"workspace": self.id, "note": "ben"}}]

            async def execute(channel, method, path, data=None, **_):
                return [r for r in rows if r["id"] > data["after"]] if method == "GET" else {}
            with patch.object(maya, "execute", execute):
                await maya.collect("launch")
            self.assertEqual((self.kept(maya), self.asks(maya)), (0, [("b", "ben")]))
        self.run_(work)


if __name__ == "__main__":
    unittest.main()
