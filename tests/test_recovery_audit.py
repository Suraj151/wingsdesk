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

    async def test_removal_is_complete_when_its_line_cannot_be_saved(self):
        ben = await self.member(await self.invite(), "Ben")
        told = Mock()
        state.sharing.policy.changed = told
        with patch.object(MessageStore, "_append", side_effect=OSError(28, "No space left on device")):
            answer = await self.owner.post("one/revoke", json={"member_id": ben.id})
        self.assertEqual(answer.status_code, 200)
        told.assert_called_with("one")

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

    async def test_the_host_went_back_to_an_older_copy(self):
        room, key = await self.member()
        for n in range(5):
            self.host.say(room, "Asha", f"old {n}")
        await self.until(lambda: "old 4" in self.arrived(key))
        kept = room.messages[:2], self.host.last - 3, room.revision - 3
        room.messages, self.host.last, room.revision = list(kept[0]), kept[1], kept[2]
        self.host.say(room, "Asha", "after the restore")
        await self.until(lambda: "after the restore" in self.arrived(key), 4)


class GuestDisk(test_sharing_stress.Drops):
    async def test_messages_reach_the_page_when_the_agents_file_cannot_be_written(self):
        m = await self.joined(["bot"])
        real = self.guest.local.db
        broken = Mock(wraps=real)
        broken.__enter__ = lambda s: real.__enter__()
        broken.__exit__ = lambda s, *a: real.__exit__(*a)

        def execute(sql, *a):
            if sql.lstrip().startswith(("DELETE", "INSERT", "UPDATE")):
                raise FULL
            return real.execute(sql, *a)
        broken.execute = execute
        self.guest.local.db = broken
        self.addCleanup(setattr, self.guest.local, "db", real)
        await self.say(self.ben, "@all during the full disk")
        await self.until(lambda: "@all during the full disk" in self.shown(), 5)
        self.guest.local.db = real

    async def test_still_asks_the_host_after_a_full_disk(self):
        """The host went away while this computer's disk was full. Both are fine again later."""
        m = await self.joined(["bot"])
        with patch.object(module, "SURE", .1):
            with patch.object(self.guest.local, "reset", side_effect=FULL):
                self.cut.plan = {"/sync": "before"}
                await self.say(self.ben, "end this question")
                await self.until(lambda: m.status == "offline")
                await __import__("asyncio").sleep(.3)
            self.cut.plan = {}
            await self.until(lambda: m.status == "live", 15)


for name in dir(test_sharing_stress.Drops):  # only the new one
    if name.startswith("test_") and name not in GuestDisk.__dict__:
        setattr(GuestDisk, name, None)


class Stores(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def full(self):
        return patch.object(work_store.os, "fsync", side_effect=OSError(28, "No space left on device"))

    def same(self, make, act):
        """What was refused is not there, in memory or after the next start."""
        store, look = make()
        before = look(store)
        with self.full(), self.assertRaises(OSError):
            act(store)
        self.assertEqual(look(store), before)
        self.assertEqual(look(make()[0]), before)

    def schedules(self):
        return ScheduleStore(str(self.home / "s.json")), lambda s: json.dumps(s.list_all())

    def test_schedules(self):
        row = self.schedules()[0].create("hi", ["claude"], interval_seconds=3600)
        for act in (lambda s: s.create("two", ["claude"], interval_seconds=60), lambda s: s.toggle(row["id"]),
                    lambda s: s.delete(row["id"]), lambda s: s.delete_channel("general")):
            self.same(self.schedules, act)

    def test_a_sent_message_does_not_come_back_with_the_next_refused_change(self):
        store = self.schedules()[0]
        once = store.create("only once", ["claude"], interval_seconds=60, one_shot=True)
        with patch("wingsdesk.server.schedules.write_json", side_effect=OSError("full")):
            for act in (lambda: store.sent(once), lambda: store.create("two", ["claude"], interval_seconds=60)):
                with self.assertRaises(OSError):
                    act()
        self.assertEqual(store.list_all(), [])

    def test_summaries(self):
        def make():
            return SummaryStore(str(self.home / "u.json")), lambda s: s.get_all()
        make()[0].write("general", "old", "claude")
        for act in (lambda s: s.write("general", "new", "claude"), lambda s: s.delete("general"), lambda s: s.rename_channel("general", "x")):
            self.same(make, act)

    def test_sessions(self):
        (self.home / "t").mkdir()
        (self.home / "t/a.json").write_text(json.dumps(dict(id="a", name="A", phases=[dict(name="p", participants=["x"])])))

        def make():
            return SessionStore(str(self.home / "r.json"), str(self.home / "t")), lambda s: json.dumps(s.list_all())
        self.same(make, lambda s: s.create("a", "general", {"x": "claude"}, "me"))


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
        self.assertIn("Join a team channel", str(told.exception))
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
