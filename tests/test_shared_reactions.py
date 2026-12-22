"""Reactions in a shared channel: what the host keeps, what a member's sync brings, what a member may send."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_sharing_host as base  # noqa: E402

from wingsdesk.sharing import guest  # noqa: E402


class Reactions(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = base.Sharing.asyncSetUp
    invite = base.Sharing.invite
    join = base.Sharing.join

    async def start(self):
        self.shown = []
        await self.join(await self.invite())
        from wingsdesk.server import state
        state.sharing.reaction_came = lambda channel, number, reactions: self.shown.append((channel, number, dict(reactions)))
        sent = (await self.guest.post("messages", json=dict(client_id="a", text="hello"))).json()["message"]
        return state.sharing, sent["id"]

    async def sync(self, revision=None):
        params = {} if revision is None else {"revision": revision}
        return (await self.guest.get("sync", params=params)).json()

    async def react(self, number, emoji):
        return await self.guest.post("react", json={"id": number, "emoji": emoji})

    async def test_a_member_reacts_switches_and_takes_it_back(self):
        host, number = await self.start()
        first = await self.sync()
        self.assertNotIn(str(number), first["reactions"])
        res = await self.react(number, "👍")
        self.assertEqual(res.json(), {"reactions": {"Sam": "👍"}})
        after = await self.sync(first["revision"])
        self.assertEqual(after["reactions"], {str(number): {"Sam": "👍"}})
        self.assertEqual(next(m for m in after["messages"] if m["id"] == number)["reactions"], {"Sam": "👍"})
        self.assertEqual((await self.sync(after["revision"]))["reactions"], {})  # nothing new since
        self.assertEqual((await self.react(number, "❤️")).json(), {"reactions": {"Sam": "❤️"}})
        self.assertEqual((await self.react(number, "❤️")).json(), {"reactions": {}})
        last = await self.sync(after["revision"])
        self.assertEqual(last["reactions"], {str(number): {}})
        local = next(m for m in self.store.get_recent(10, "one") if m["text"] == "hello")
        self.assertNotIn("reactions", local)
        self.assertEqual([s[2] for s in self.shown], [{"Sam": "👍"}, {"Sam": "❤️"}, {}])
        self.assertEqual({s[:2] for s in self.shown}, {("one", local["id"])})

    async def test_the_owner_reaction_reaches_the_member(self):
        host, number = await self.start()
        first = await self.sync()
        local = next(m for m in self.store.get_recent(10, "one") if m["text"] == "hello")
        reactions, why = self.store.react(local["id"], "Maya", "😂")
        self.assertIsNone(why)
        host.reacted_changed(self.store.get_by_id(local["id"]))
        self.assertEqual((await self.sync(first["revision"]))["reactions"], {str(number): {"Maya": "😂"}})

    async def test_refused(self):
        host, number = await self.start()
        self.assertEqual((await self.react(number, "hello")).status_code, 422)
        self.assertEqual((await self.react(number, "1")).status_code, 422)
        self.assertEqual((await self.react(999999, "👍")).status_code, 404)
        self.assertEqual((await self.guest.post(f"messages/{number}/remove", json={})).status_code, 200)
        self.assertEqual((await self.react(number, "👍")).status_code, 404)
        self.assertEqual(self.shown, [])


class MemberSide(unittest.TestCase):
    def test_bad_reactions_are_left_out(self):
        raw = {"id": 3, "sender": "Maya", "text": "hi", "time": "10:00:00", "kind": "person",
               "reactions": {"Sam": "👍", "Bo": "hello", "": "😂", 5: "❤️", "Al": None, "Li": "🙏"}}
        self.assertEqual(guest._message(raw, "one")["reactions"], {"Sam": "👍", "Li": "🙏"})
        self.assertNotIn("reactions", guest._message(dict(raw, reactions="👍"), "one"))
        self.assertNotIn("reactions", guest._message(dict(raw, kind="system"), "one"))
        many = {f"p{i}": "👍" for i in range(80)}
        self.assertEqual(len(guest._message(dict(raw, reactions=many), "one")["reactions"]), 50)


if __name__ == "__main__":
    unittest.main()
