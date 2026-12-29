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
