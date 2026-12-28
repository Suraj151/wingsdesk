"""The host's own message in a team channel is as long as every member can read, or it is not sent and the page gets it back.

Before, the host's page showed a longer one as sent, and every member's app left it out without a word.
"""
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests.sharing_room import Room
from wingsdesk.message_limits import MESSAGE_CHARS, TOO_LONG
from wingsdesk.server import background, state
from wingsdesk.server.routes import ws
from wingsdesk.server.schedules import MAX_PROMPT, ScheduleStore
from wingsdesk.sharing.guest import _message

UID = "11111111-1111-4111-8111-11111111111"


class LongTeamMessage(Room):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.multiple(state, router=Mock(get_targets=lambda *a, **k: []), jobs=None, create=True))
        self.sam = await self.member(await self.invite(), "Sam")

    async def write(self, text, channel="one", n=0, **more):
        """As the message box of the host's own page sends it. The answer to that page."""
        page = AsyncMock()
        await ws._on_event(page, dict(type="message", text=text, sender="Maya", channel=channel, uid=f"{UID}{n}", **more))
        return [c.args[0] for c in page.send_json.await_args_list]

    async def got(self, who):
        """What the member's app shows of everything it is sent, also after being away."""
        rows = (await who.get("sync", params={"since": 0})).json()["messages"]
        return [m["text"] for m in (_message(r, "one") for r in rows) if m and m["kind"] == "person"]

    def kept(self, channel="one"):
        return [m["text"] for m in self.store.get_recent(channel=channel) if m["type"] == "chat"]

    async def test_the_longest_arrives_and_one_more_is_not_sent(self):
        for n, letter in enumerate(("x", "\U0001f600")):  # whole characters count, on both sides
            longest = letter * MESSAGE_CHARS
            self.assertEqual(await self.write(longest, n=n), [])
            self.assertEqual((await self.got(self.sam))[-1], longest)
        before = self.kept()
        for length in (MESSAGE_CHARS + 1, 70000):
            self.assertEqual(await self.write("x" * length, n=5), [dict(type="error", text=f"Not sent. {TOO_LONG}", unsent=UID + "5")])
        self.assertEqual(self.kept(), before, "not shown as sent on the host's page")
        self.assertEqual(await self.write("short", n=6), [])
        self.assertEqual((await self.got(self.sam))[-1], "short")

    async def test_whatever_the_host_sent_reaches_a_member_who_was_away(self):
        for n, length in enumerate((1, MESSAGE_CHARS - 1, MESSAGE_CHARS, MESSAGE_CHARS + 1, 70000, 3)):
            await self.write(str(n) * length, n=n)
        self.assertEqual(await self.got(self.sam), self.kept(), "nothing is only on the host's page")

    async def test_a_reply_and_a_command(self):
        await self.write("first")
        first = self.store.get_recent(channel="one")[-1]["id"]
        for text in ("x" * 70000, "/artchallenge " + "x" * 70000):
            self.assertEqual([a["unsent"] for a in await self.write(text, n=1, reply_to=first)], [UID + "1"])
        self.assertEqual(await self.write("answer", n=2, reply_to=first), [])
        self.assertEqual(self.store.get_recent(channel="one")[-1]["reply_to"], first)
        self.assertEqual(self.kept(), ["first", "answer"])

    async def test_its_files_can_still_be_sent_with_a_shorter_text(self):
        room = state.sharing.rooms["one"]
        up = await self.owner.post("one/upload", files={"file": ("a.txt", b"words", "text/plain")})
        up.raise_for_status()
        file = up.json()["file"]
        self.assertEqual([a["unsent"] for a in await self.write("x" * 70000, attachments=[file])], [UID + "0"])
        self.assertEqual(len(state.sharing.files.drafts(room, "owner", [file["file_id"]], "one")), 1, "the file still waits")
        self.assertEqual(await self.write("with a file", n=1, attachments=[file]), [])
        self.assertEqual(await self.got(self.sam), ["with a file"])

    async def test_a_private_channel_has_no_such_limit(self):
        self.assertEqual(await self.write("x" * 70000, channel="two"), [])
        self.assertEqual(self.kept("two"), ["x" * 70000])

    async def test_the_longest_scheduled_message_fits(self):
        store = ScheduleStore(str(self.home / "schedules.json"))
        store.create("x" * MAX_PROMPT, ["claude"], "one", one_shot=True, send_at=time.time() + .01, created_by="Maya")
        time.sleep(.05)
        background._dispatch_due(store, self.store)
        state.sharing.record(self.store.get_recent(channel="one")[-1])  # as dispatch.py does for each new message
        self.assertEqual(await self.got(self.sam), ["@claude " + "x" * MAX_PROMPT])


if __name__ == "__main__":
    unittest.main()
