"""MC22: the host keeps who is in a channel in memory (Host.roster) for every live message. Every change of the members
must show at once in who() and in the quick messages: a removed member must never stay "in"."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from wingsdesk.server import state
from wingsdesk.server.routes import workspace_use
from wingsdesk.server.store import MessageStore
from wingsdesk.sharing.host import ChannelJoin, Host, InviteOptions


class Roster(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="mc22-roster-"))
        self.settings = dict(channels=["alpha", "beta"], username="Asha")
        (self.home / "owner").mkdir()
        self.host = Host(self.home / "owner", MessageStore(str(self.home / "log")), self.settings, set)
        self.addAsyncCleanup(self.host.close)
        patcher = patch.object(state, "sharing", self.host)
        patcher.start()
        self.addCleanup(patcher.stop)

    def join(self, channel, name):
        secret = self.host.invite(channel, InviteOptions(uses=1), lan=True)["invite"]
        return self.host.join(ChannelJoin(invite=secret, name=name), lan=True)["member_id"]

    def people(self, channel):
        return workspace_use.who(channel)[2]

    async def reachable(self, channel, member):
        """Whether the host takes a quick message for this member (Quick.send asks the roster)."""
        room = self.host.rooms[channel]
        await self.host.quick.take(room, member, "", 0, lambda: None)  # the member's box exists, as when it polls
        try:
            self.host.quick.send(room, "owner", {"to": member, "body": {"live": "x"}})
            return True
        except HTTPException as error:
            return error.status_code != 404

    async def test_join_shows_at_once(self):
        a = self.join("alpha", "ben")
        self.assertIn(a, self.people("alpha"))
        b = self.join("alpha", "cy")  # the roster was read before: the second join must not be missing
        self.assertEqual({"owner", a, b}, set(self.people("alpha")))
        self.assertTrue(await self.reachable("alpha", b))

    async def test_member_leaves_or_is_removed(self):
        a, b = self.join("alpha", "ben"), self.join("alpha", "cy")
        self.assertIn(a, self.people("alpha"))
        self.host.revoke("alpha", a)  # left by itself (POST /leave)
        self.assertNotIn(a, self.people("alpha"))
        self.assertFalse(await self.reachable("alpha", a))
        self.host.revoke("alpha", b, cancel_invites=True)  # removed by the owner
        self.assertNotIn(b, self.people("alpha"))
        self.assertFalse(await self.reachable("alpha", b))

    async def test_failed_revoke_and_failed_join_change_nothing(self):
        a = self.join("alpha", "ben")
        self.people("alpha")
        with self.assertRaises(HTTPException):
            self.host.revoke("alpha", "nobody")
        with self.assertRaises(HTTPException):
            self.host.join(ChannelJoin(invite="not-an-invite", name="eve"))
        self.assertEqual({"owner", a}, set(self.people("alpha")))

    async def test_channel_deleted(self):
        a = self.join("alpha", "ben")
        room = self.host.rooms["alpha"]
        self.assertIn(a, self.host.roster(room))
        self.host.delete("alpha")
        self.assertNotIn(a, self.host.roster(room))
        with self.assertRaises(HTTPException):
            workspace_use.who("alpha")

    async def test_channel_off_the_list_and_renamed(self):
        a = self.join("alpha", "ben")
        self.people("alpha")
        self.settings["channels"].remove("alpha")  # unshared from the list: who() refuses, as host.info() did
        with self.assertRaises(HTTPException):
            workspace_use.who("alpha")
        self.settings["channels"].append("alpha")
        self.assertIn(a, self.people("alpha"))

    async def test_rooms_apart_and_owner_rename(self):
        a, b = self.join("alpha", "ben"), self.join("beta", "cy")
        self.assertNotIn(b, self.people("alpha"))
        self.assertNotIn(a, self.people("beta"))
        self.assertEqual("Asha", self.people("alpha")["owner"])
        self.settings["username"] = "Asha K"
        self.assertEqual("Asha K", self.people("alpha")["owner"])

    async def test_read_only(self):
        self.join("alpha", "ben")
        with self.assertRaises(TypeError):
            self.people("alpha")["eve"] = "Eve"

    async def test_restart_reads_again(self):
        a = self.join("alpha", "ben")
        await self.host.close()
        self.host = Host(self.home / "owner", MessageStore(str(self.home / "log")), self.settings, set)
        with patch.object(state, "sharing", self.host):
            self.assertIn(a, workspace_use.who("alpha")[2])


if __name__ == "__main__":
    unittest.main()


from tests import test_sharing_host as base  # noqa: E402
from wingsdesk.server.routes.workspace_use import who  # noqa: E402


class Through(base.Sharing):
    """Codex's review of ef82477d, through the real routes: every path, and the callbacks during a join."""

    async def test_paths(self):
        code = await self.invite(uses=4)
        h = state.sharing
        room = h.rooms["one"]
        names = h.roster(room)
        self.assertIs(names, who("one")[2])
        with self.assertRaises(TypeError):
            names["x"] = "X"
        a = await self.join(code)
        self.assertEqual(dict(who("one")[2]), {"owner": "Maya", a: "Sam"})
        self.assertEqual((await self.guest.post("join", json=dict(invite=code, name="Sam"))).status_code, 409)
        self.assertEqual(who("one")[2][a], "Sam")
        b = await self.join(await self.invite("two"), "Kate")
        self.assertNotIn(b, h.roster(room))
        self.settings["username"] = "Maya2"
        self.assertEqual(who("one")[2]["owner"], "Maya2")
        self.settings["username"] = "Maya"
        h.revoke("one", a, cancel_invites=True)
        self.assertNotIn(a, who("one")[2])
        with self.assertRaises(HTTPException) as e:
            h.quick.send(room, "owner", dict(to=a, body={}))
        self.assertEqual(e.exception.status_code, 404)
        self.assertIn(b, who("two")[2])
        h.revoke("two", b)
        self.assertNotIn(b, who("two")[2])
        c = await self.join(await self.invite("one"), "Sam")
        self.assertNotEqual(a, c)
        self.assertNotIn(a, h.roster(room))
        self.assertIn(c, h.roster(room))
        h.delete("one")
        self.assertNotIn(c, h.roster(room))
        with self.assertRaises(HTTPException):
            who("one")

    async def test_callbacks_see_the_new_roster_and_one_mapping_per_room(self):
        code = await self.invite(uses=4)
        h = state.sharing
        room = h.rooms["one"]
        h.roster(room)  # warm
        seen, old = [], h.policy.changed

        def callback(channel):
            seen.append(dict(who(channel)[2]))
            return old(channel)
        with patch.object(h.policy, "changed", side_effect=callback):
            a = await self.join(code)
            self.assertTrue(seen and all(a in m for m in seen), "policy.changed during the join saw the old roster")
            seen.clear()
            h.revoke("one", a)
            self.assertTrue(seen and all(a not in m for m in seen), "policy.changed during the revoke saw the old roster")
        for k in range(50):
            self.settings["username"] = f"Owner{k}"
            self.assertEqual(h.roster(room)["owner"], self.settings["username"])
        self.assertEqual(1, len(h._roster), "one mapping per room, also after owner renames")
