"""What a person is left with after a failure: nothing lost without being told, and a way out that the page shows."""
import json
import sqlite3
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from tests import test_channel_lan, test_shared_guest, test_sharing_stress
from tests.sharing_room import Room
from wingsdesk.server import state, work_store
from wingsdesk.server.routes import sharing
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.summaries import SummaryStore
from wingsdesk.sharing import guest as module, safe_db

FULL = sqlite3.OperationalError("database or disk is full")


class HostDisk(Room):
    async def test_post_again_after_the_feed_could_not_be_written(self):
        """The chat line fitted on the disk, the list of shared messages did not. The guest's app sends it again."""
        ben = await self.member(await self.invite(), "Ben")
        with patch.object(state.sharing, "record", side_effect=FULL):
            with self.assertRaises(Exception):
                (await self.say(ben, "hello", "x1")).raise_for_status()
        (await self.say(ben, "hello", "x1")).raise_for_status()
        self.assertEqual([m["text"] for m in self.store.get_recent(50, "one")].count("hello"), 1)

    async def test_the_app_starts_with_a_doubled_line_in_the_chat(self):
        ben = await self.member(await self.invite(), "Ben")
        (await self.say(ben, "hello", "x1")).raise_for_status()
        msg = next(m for m in self.store.get_recent(50, "one") if m["text"] == "hello")
        await sharing.shutdown()
        twin = {k: msg[k] for k in ("origin", "member_id", "shared_channel_id", "client_id")}
        self.store.add("Ben", "hello", channel="one", sharing=twin)
        state.store = MessageStore(str(self.home / "log"))
        await sharing.startup()
        self.assertEqual([m["text"] for m in (await ben.get("sync")).json()["messages"]].count("hello"), 1)

    async def test_files_stay_when_the_chat_file_is_lost(self):
        ben = await self.member(await self.invite(), "Ben")
        file = (await ben.post("upload", files={"file": ("plan.txt", b"plan")})).json()["file"]["file_id"]
        (await self.say(ben, "look", file_ids=[file])).raise_for_status()
        await sharing.shutdown()
        (self.home / "log").write_bytes(b"\0" * 400)
        state.store = MessageStore(str(self.home / "log"))
        await sharing.startup()
        self.assertTrue((self.home / "shared-files" / file).exists())


class SavedList(test_shared_guest.Case):
    def setUp(self):
        self.enterContext(patch.object(safe_db, "damaged", []))

    async def test_a_damaged_list_is_kept_and_told(self):
        room, key = await self.member()
        await self.guest.close()
        index = self.root / "data/shared_channels.json"
        raw = index.read_bytes()[:-9]
        index.write_bytes(raw)
        other = await self.open()
        await other.save_index()
        self.assertTrue(safe_db.damaged)
        self.assertIn(raw, [p.read_bytes() for p in index.parent.glob("shared_channels.json*")])

    async def test_a_channel_whose_key_is_gone_is_told(self):
        for spoil in ("unlink", "damage"):
            room, key = await self.member()
            await self.guest.close()
            safe_db.damaged.clear()
            file = self.guest.credentials(key).path
            file.unlink() if spoil == "unlink" else file.write_text("{")
            self.guest = await self.open()
            self.assertTrue(safe_db.damaged, spoil)


class WayBack(test_channel_lan.Channels):
    """Removed while the guest's app was closed. Then the last member is gone, so the host's port is closed too."""

    async def removed_away(self, name="Bob"):
        key = (await self.guest.join(await self.invite(), name))["channel"]["key"]
        bob = self.guest.get(key)
        await self.reach(lambda: bob.status == "live")
        await bob.stop()  # Bob's computer sleeps
        bob.status = "offline"
        self.host.revoke("alpha", bob.member_id, cancel_invites=True)
        return key, bob

    async def reach(self, check, seconds=6):
        import asyncio
        async with asyncio.timeout(seconds):
            while not check():
                await asyncio.sleep(.02)

    async def test_a_new_code_works_at_once_for_somebody_who_was_removed(self):
        key, bob = await self.removed_away()
        new = await self.guest.join(await self.invite(), "Bob")
        self.assertNotEqual(new["channel"]["key"], key)
        self.assertEqual(bob.status, "removed")

    async def test_enter_a_new_code_says_that_they_were_removed(self):
        key, bob = await self.removed_away()
        with self.assertRaises(test_channel_lan.SharedError) as told:
            await self.guest.reconnect(key, await self.invite())
        self.assertIn("Join channel", str(told.exception))
        self.assertEqual(bob.status, "removed")

    async def test_a_member_in_doubt_can_enter_a_new_code(self):
        key = (await self.guest.join(await self.invite(), "Bob"))["channel"]["key"]
        bob = self.guest.get(key)
        await self.reach(lambda: bob.status == "live")
        await bob.stop()
        bob.doubt, bob.status = time.monotonic(), "offline"
        await self.guest.reconnect(key, await self.invite())
        await self.reach(lambda: bob.status == "live")

    async def test_still_a_member(self):
        key = (await self.guest.join(await self.invite(), "Bob"))["channel"]["key"]
        with self.assertRaises(test_channel_lan.SharedError) as told:
            await self.guest.join(await self.invite(), "Bob2")
        self.assertEqual((told.exception.status, told.exception.more), (409, {"reason": "member"}))
        self.assertIn(key, self.guest.all)


for name in dir(test_channel_lan.Channels):
    if name.startswith("test_") and name not in WayBack.__dict__:
        setattr(WayBack, name, None)

del Room
if __name__ == "__main__":
    unittest.main()
