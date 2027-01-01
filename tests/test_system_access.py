"""Full system access between the members' apps: every action with it and again after its end, and what is back then."""
import asyncio
import time
import unittest
from contextlib import closing
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from tests import test_workspace_access as base
from wingsdesk.server import system_access, workspaces
from wingsdesk.server.changes import ChangesError

READ = dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])
REFUSED = (HTTPException, ChangesError)


class SystemAccess(unittest.TestCase):
    app, run_, settle = base.AccessTest.app, base.AccessTest.run_, base.AccessTest.settle

    def setUp(self):
        self.enterContext(patch.dict(system_access._ends, clear=True))  # each test is an app of its own
        base.AccessTest.setUp(self)

    async def give(self, maya, minutes=15, member="b"):
        done = await maya.system_give("launch", self.id, member, {"minutes": minutes})
        await self.settle()
        return done["system"]

    async def copy(self, app):
        await self.settle()
        return (await app.view("launch"))["workspaces"][0]["copies"][0]

    async def grants(self, maya):
        return {g["member"]: g for g in (await maya.view("launch"))["workspaces"][0]["grants"]}

    def change(self, app, path="new.txt", **file):
        return app.change("launch", self.id, "owner", [dict(path=path, op="create", version="", text="x\n") | file])

    async def every_action(self, ben):
        """The name of each action that was refused."""
        refused = []
        here = (self.shop / "a.txt")
        for name, work in {
            "files": lambda: ben.files("launch", self.id, "owner"),
            "read": lambda: ben.read("launch", self.id, "owner", "a.txt"),
            "changes": lambda: ben.changes("launch", self.id, "owner"),
            "find": lambda: ben.find("launch", self.id, "owner", "a"),
            "search": lambda: ben.search("launch", self.id, "owner", "one"),
            "names": lambda: ben.names("launch", self.id, "owner"),
            "create": lambda: self.change(ben, f"n{time.monotonic_ns()}.txt"),
        }.items():
            try:
                done = await work()
                if name == "create" and done["status"] != "applied":
                    refused.append(name)
            except REFUSED as error:
                self.said = getattr(error, 'detail', str(error))
                refused.append(name)
        self.assertEqual(here.read_text(), "one\n")
        return refused

    def test_each_action_with_it_and_after_it(self):
        async def work(maya, ben, carol):
            everything = await self.every_action(ben)
            self.assertEqual(len(everything), 7)
            await self.give(maya)
            self.assertEqual(await self.every_action(ben), [], getattr(self, 'said', ''))
            self.assertEqual(await self.every_action(carol), everything)
            copy = await self.copy(ben)
            self.assertEqual((copy["state"], copy["rights"]["review"], copy["system_ask"]), ("allowed", "full", ""))
            self.assertTrue(copy["system"]["id"])
            self.assertEqual(await ben.ask("launch", self.id, "owner"), {"state": "allowed"})  # nothing more to ask for
            await maya.system_end("launch", "b")
            self.assertEqual(await self.every_action(ben), everything)
            copy = await self.copy(ben)
            self.assertEqual((copy["state"], copy["rights"], copy["system"]), ("none", None, None))
            self.assertEqual(await self.grants(maya), {})
        self.run_(work)

    def test_read_only_before_is_read_only_after(self):
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", READ)
            await self.settle()
            before = await self.grants(maya)
            await self.give(maya, 0)
            row = (await self.grants(maya))["b"]
            self.assertEqual((row["system"]["until"], row["review"], row["modify"]), (0, "before", False))
            self.assertEqual((await self.change(ben))["status"], "applied")
            await ben.system_end("launch", "owner")  # the holder can end it too
            await self.settle()
            after = await self.grants(maya)
            self.assertEqual(after["b"].pop("open"), 1)  # what was written stays on the owner's list
            before["b"].pop("open")
            self.assertEqual(after, before)
            self.assertEqual(await self.every_action(ben), ["create"])
            self.assertEqual((await self.copy(ben))["rights"]["review"], "before")
        self.run_(work)

    def test_a_read_that_began_under_it_does_not_go_on_after_it(self):
        async def work(maya, ben, carol):
            await maya.answer("launch", self.id, "b", READ)
            await self.give(maya)
            with maya.gate.reading(self.link, "b") as tx:
                tx.rights("b")
                ticket = tx.ticket
            maya.gate.recheck(self.link, ticket)
            await maya.system_end("launch", "b")
            with self.assertRaises(ChangesError):
                maya.gate.recheck(self.link, ticket)
        self.run_(work)

    def test_open_files_learn_the_start_and_the_end(self):
        async def work(maya, ben, carol):
            maya.on_rights = AsyncMock()
            await self.give(maya)
            self.assertEqual(maya.on_rights.await_count, 1)
            await maya.system_end("launch", "b")
            self.assertEqual(maya.on_rights.await_count, 2)
        self.run_(work)

    def test_the_members_agents_get_nothing(self):
        async def work(maya, ben, carol):
            await self.give(maya)
            token = system_access.AGENT.set(True)
            try:
                self.assertEqual(len(await self.every_action(ben)), 7)
                self.assertEqual((await self.copy(ben))["state"], "none")
            finally:
                system_access.AGENT.reset(token)
            with self.assertRaises(REFUSED):  # an agent named in the letter, by an app that doesn't mark it
                await ben.change("launch", self.id, "owner", [dict(path="z.txt", op="create", version="", text="z")], "", "codex")
            self.assertEqual(await self.every_action(ben), [], getattr(self, 'said', ''))
        self.run_(work)

    def test_asking_shows_whether_the_other_app_knows_it(self):
        async def work(maya, ben, carol):
            with patch.object(maya, "system_letter", AsyncMock(return_value=False)):  # an older app leaves the letter alone
                self.assertEqual(await ben.ask("launch", self.id, "owner", "please", "system"), {"state": "sent"})
                self.assertEqual((await self.copy(ben))["system_ask"], "sent")
            self.assertEqual((await maya.view("launch"))["workspaces"][0]["asks"], [])
            await ben.ask("launch", self.id, "owner", "please", "system")
            self.assertEqual((await self.copy(ben))["system_ask"], "waiting")
            ask, = (await maya.view("launch"))["workspaces"][0]["asks"]
            self.assertEqual((ask["want"], ask["member"], ask["note"]), ("system", "b", "please"))
            await maya.answer("launch", self.id, "b", None)  # no
            self.assertEqual((await self.copy(ben))["system_ask"], "")
            self.assertEqual((await maya.view("launch"))["workspaces"][0]["asks"], [])
        self.run_(work)

    def test_a_look_that_began_before_an_end_leaves_nothing_in_memory(self):
        async def work(maya, ben, carol):
            with patch.dict(system_access._ends, clear=True), closing(workspaces.database(maya.folder)) as db:
                for _ in range(30):
                    await self.give(maya)
                    row, = system_access.running(db)
                    await maya.system_end("launch", "b", "given")
                    system_access.reason(db, row)  # the row was read before the end
                    self.assertLessEqual(len(system_access._ends), 2)
                system_access.running(db)
                self.assertEqual(system_access._ends, {})
        self.run_(work)

    def test_an_ordinary_ask_answered_with_it_can_be_asked_again_later(self):
        async def work(maya, ben, carol):
            await ben.ask("launch", self.id, "owner")
            await self.give(maya)
            await maya.system_end("launch", "b", "given")
            self.assertEqual((await self.copy(ben))["state"], "none")
            self.assertEqual(await ben.ask("launch", self.id, "owner"), {"state": "waiting"})
        self.run_(work)

    def test_only_between_the_host_and_a_member(self):
        async def work(maya, ben, carol):
            for who in (ben.system_give("launch", self.id, "c", {"minutes": 5}), carol.ask("launch", self.id, "b", "", "system")):
                with self.assertRaises(HTTPException) as refused:
                    await who
                self.assertIn(refused.exception.status_code, (403, 404))
            with self.assertRaisesRegex(HTTPException, "hosts this channel"):
                await ben.system_give("launch", self.id, "c", {"minutes": 5})
            self.assertIsNone(ben.system_now("launch", "c"))
        self.run_(work)

    def test_a_late_end_of_an_old_one_leaves_the_new_one(self):
        async def work(maya, ben, carol):
            old = await self.give(maya)
            new = await self.give(maya)
            self.assertNotEqual(old["id"], new["id"])
            await maya.write("launch", "b", "system", step="end", id=old["id"], workspace=self.id)
            self.assertEqual((await self.copy(ben))["system"]["id"], new["id"])
        self.run_(work)

    def test_the_time_ends_it_everywhere_without_anybody_looking(self):
        async def work(maya, ben, carol):
            given = await self.give(maya, 1)
            later = time.time() + 61
            with patch.object(system_access, "time", unittest.mock.Mock(time=lambda: later, monotonic=time.monotonic)):
                self.assertIsNone(maya.system_now("launch", "b"))
                self.assertEqual(len(await self.every_action(ben)), 7)
                await asyncio.wait_for(maya.watching, 5)  # it stops when nothing is left to watch
                await self.settle()
            self.assertIn(("owner", "workspace_access"), self.events)
            self.assertIsNone((await self.copy(ben))["system"])
            self.assertNotIn(given["id"], system_access._ends)
        self.run_(work)

    def test_a_member_who_was_not_reached_is_told_later(self):
        async def work(maya, ben, carol):
            await self.give(maya)
            sent = maya.execute
            maya.execute = AsyncMock(side_effect=HTTPException(503, "away"))
            await maya.system_end("launch", "b")
            self.assertIsNone(maya.system_now("launch", "b"))  # ended here at once
            maya.execute = sent
            with closing(workspaces.database(maya.folder)) as db:
                owed, = system_access.owed(db)
            await maya.system_tell(owed)
            self.assertIsNone((await self.copy(ben))["system"])
        self.run_(work)

    def test_an_order_counts_for_its_message_agent_and_grant_only(self):
        async def work(maya, ben, carol):
            first = await self.give(maya)
            ok = lambda key, number=7, agent="codex", member="b": maya.system_name("launch", member, key, number, agent)  # noqa: E731
            self.assertTrue(maya.system_order("launch", "b", 7, "codex", first["id"]))
            self.assertEqual(ok(first["id"]), "ben")
            for wrong in (dict(number=8), dict(agent="claude"), dict(member="c"), dict(member="owner")):
                self.assertEqual(ok(first["id"], **wrong), "", wrong)
            self.assertFalse(maya.system_order("launch", "c", 9, "codex", first["id"]))
            second = await self.give(maya)
            self.assertEqual((ok(first["id"]), ok(second["id"])), ("", ""))  # sent before the later one
            self.assertFalse(maya.system_order("launch", "b", 10, "codex", first["id"]))
        self.run_(work)


if __name__ == "__main__":
    unittest.main()
