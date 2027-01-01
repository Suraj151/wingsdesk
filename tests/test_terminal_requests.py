import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException

from wingsdesk.server.terminal_requests import Pairings
from wingsdesk.server.routes.workspace_terminal import Opened


class Sessions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.people = {"owner": "Owner", "a": "Alice", "b": "Bob"}
        access = Mock(who=lambda channel: ("room", "owner", self.people),
                      row=AsyncMock(return_value=dict(linked=True, link_id="link", name="Project", copies=["a"])),
                      write=AsyncMock(), announce=AsyncMock())
        self.s = Pairings(access)
        self.key = "a" * 32
        self.offer = dict(id=self.key, workspace="w", step="offer", sdp="v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n")
        self.answer = dict(self.offer, step="answer", minutes=15, offer=self.offer["sdp"])
        await self.s.signal("team", "a", self.offer, incoming=True)

    async def test_agent_cannot_request_or_approve(self):
        from wingsdesk.server.routes import workspace_terminal
        for incoming in (True, False):
            with self.assertRaises(HTTPException) as denied:
                await self.s.signal("team", "Alice/codex", self.offer, incoming)
            self.assertEqual(denied.exception.status_code, 403)
        for body in (self.offer, self.answer):
            with self.assertRaises(HTTPException) as denied:
                await workspace_terminal.pair(Mock(cookies={}), dict(body, channel="team", member="a"))
            self.assertEqual(denied.exception.status_code, 403)
        self.assertFalse(self.s.items[self.key].answered)

    async def test_named_person_only(self):
        opened = Opened("team", "link")
        for channel, peer, body, incoming in [
                ("team", "b", self.answer, False), ("other", "a", self.answer, False),
                ("team", "a", self.answer, True), ("team", "a", dict(self.answer, offer="other"), False),
                ("team", "a", dict(self.answer, workspace="wrong"), False)]:
            with self.assertRaises(HTTPException):
                await self.s.signal(channel, peer, body, incoming)
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "w", opened)
        await self.s.signal("team", "a", self.answer)
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "w", Opened("team", "relinked"))
        watch = self.s.bind(self.key, "team", "w", opened)
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "w", opened)
        with self.assertRaises(HTTPException):
            await self.s.signal("team", "a", self.answer)
        del self.people["a"]
        await asyncio.wait_for(watch, 2)
        self.assertTrue(opened.why)

    async def test_third_party_host_and_stale_binding(self):
        self.s.access.who = lambda channel: ("room", "b", self.people)
        for incoming in (False, True):
            with self.assertRaises(HTTPException) as refused:
                await self.s.signal("team", "a", dict(self.offer, id="c"*32, sdp=self.offer["sdp"]+"a=altered"), incoming)
            self.assertEqual(refused.exception.status_code, 403)
        self.s.access.who = lambda channel: ("room", "owner", self.people)
        await self.s.signal("team", "a", self.answer)
        item = self.s.items[self.key]
        item.expires -= 25
        end = item.expires
        opened = Opened("team", "link")
        watcher = self.s.bind(self.key, "team", "w", opened)
        self.assertEqual(item.expires, end)
        item.deadline = 1
        await watcher
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "w", Opened("team", "link"))

    async def test_owner_duration(self):
        for bad in (None, True, 0, -1, 1.5, "2", 1441):
            with self.assertRaises(HTTPException):
                await self.s.signal("team", "a", dict(self.answer, minutes=bad))
        await self.s.signal("team", "a", dict(self.answer, minutes=7))
        self.assertEqual(self.s.access.write.call_args.kwargs["minutes"], 7)
        opened = Opened("team", "link")
        watch = self.s.bind(self.key, "team", "w", opened)
        self.assertAlmostEqual(self.s.items[self.key].expires - asyncio.get_running_loop().time(), 420, delta=1)
        self.s.items[self.key].expires = 0
        await watch
        self.assertTrue(opened.why)

    async def test_end_and_expiry(self):
        await self.s.signal("team", "a", self.answer)
        opened = Opened("team", "link")
        watch = self.s.bind(self.key, "team", "w", opened)
        await self.s.signal("team", "a", dict(self.offer, step="end"))
        await watch
        self.assertTrue(opened.why)
        await self.s.signal("team", "a", self.offer, incoming=True)
        self.s.items[self.key].expires = 0
        with self.assertRaises(HTTPException):
            await self.s.signal("team", "a", self.answer)

    async def test_tabs_share_deadline_and_revoke_together(self):
        from wingsdesk.server.terminal_requests import MAX_SHELLS
        await self.s.signal("team", "a", self.answer)
        item = self.s.current(self.key)
        deadline = item.expires, item.deadline
        tabs = [Opened("team", "link") for _ in range(MAX_SHELLS)]
        watches = [self.s.bind(self.key, "team", "w", tab) for tab in tabs]
        extra = Opened("team", "link")
        with self.assertRaises(HTTPException) as full:
            self.s.bind(self.key, "team", "w", extra)
        self.assertEqual(full.exception.status_code, 409)
        self.s.release(self.key, tabs.pop())
        watches.append(self.s.bind(self.key, "team", "w", extra))
        self.assertEqual((item.expires, item.deadline), deadline)
        self.assertFalse(any(tab.why for tab in tabs))
        await self.s.signal("team", "a", dict(self.offer, step="end"))
        self.assertTrue(all(tab.why for tab in tabs + [extra]))
        await asyncio.gather(*watches)

    async def test_idle_pair_survives_close_but_not_folder_move(self):
        from unittest.mock import patch
        from wingsdesk.server.routes import workspace_terminal, workspace_use
        await self.s.signal("team", "a", self.answer)
        for _ in range(2):
            tab = Opened("team", "link")
            watch = self.s.bind(self.key, "team", "w", tab)
            self.s.release(self.key, tab)
            self.assertFalse(watch.done())
            self.assertFalse(self.s.current(self.key).opened)
        with patch.object(workspace_use, "_access", Mock(pairings=self.s)):
            workspace_terminal.folder_moved("team", "link", "old", "new")
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "w", Opened("team", "link"))

    async def test_independent_workspace_approvals(self):
        await self.s.signal("team", "a", self.answer)
        other = dict(self.offer, workspace="other", id="b"*32)
        await self.s.signal("team", "a", other, incoming=True)
        await self.s.signal("team", "a", dict(self.answer, workspace="other", id=other["id"]))
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "other", Opened("team", "link"))
        self.s.drop(self.key)
        self.assertTrue(self.s.current(other["id"]).answered)

    async def test_remove_member_access_ends_only_their_shells(self):
        from unittest.mock import MagicMock
        from wingsdesk.server.workspace_access import Access
        access = self.s.access
        access.pairings = self.s
        access.linked = AsyncMock(return_value="link")
        access.db = MagicMock()
        access.system_end = AsyncMock()
        access.gate.revoke.return_value = {"dropped": []}
        await self.s.signal("team", "a", self.answer)
        other = "b" * 32
        await self.s.signal("team", "b", dict(self.offer, id=other), incoming=True)
        await self.s.signal("team", "b", dict(self.answer, id=other))
        tabs = [Opened("team", "link") for _ in range(3)]
        for key, tab in zip((self.key, self.key, other), tabs):
            self.s.bind(key, "team", "w", tab)
        access.announce.reset_mock()
        await Access.answer(access, "team", "w", "a", None)
        self.assertNotIn(self.key, self.s.items)
        self.assertTrue(tabs[0].why and tabs[1].why)
        self.assertFalse(tabs[2].why)
        self.assertIn(tabs[2], self.s.current(other).opened)
        event = access.announce.await_args_list[0].args[0]
        self.assertEqual(event["type"], "terminal_pair")
        self.assertEqual(event["request"]["id"], self.key)
        self.assertEqual(event["request"]["step"], "end")

    async def test_idle_approval_expires_without_an_open_shell(self):
        await self.s.signal("team", "a", self.answer)
        item = self.s.current(self.key)
        item.deadline = 1
        await asyncio.wait_for(item.watch, 2)
        self.assertNotIn(self.key, self.s.items)
        with self.assertRaises(HTTPException):
            self.s.bind(self.key, "team", "w", Opened("team", "link"))
