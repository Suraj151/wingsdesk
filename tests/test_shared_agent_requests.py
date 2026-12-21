"""Regression cases for agent access across workspace copies.

Maya owns shop. Ben shares Codex. Carol may address Codex but initially
has no access to shop. All files and message records are test fixtures.
"""
import asyncio
import time
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests import test_workspace_access as fixtures
from fastapi import HTTPException
from wingsdesk.server import state
from wingsdesk.server.routes import workspace_use as use


class SharedRequests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.people = {"owner": "maya", "b": "ben"}
        fx = self.fx = fixtures.AccessTest()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.owner, self.agent_app = fx.apps["owner"], fx.apps["b"]
        self.addCleanup(fx.box.db.close)
        for key, app in fx.apps.items():
            self.addCleanup(app.db.close)
            app.who = app.whose = lambda channel, k=key: ("r", k, self.people)
        for app in (self.owner, self.agent_app):
            await app.view("launch")
        await self.owner.answer("launch", fx.id, "b", fx.RIGHTS)
        await fx.settle()
        self.file = fx.shop / "a.txt"
        self.file.write_text("private fixture content\n")
        self.fx.newest = 100
        self.rows = []
        self.owner.request = use.request
        store = SimpleNamespace(get_since=lambda n, ch: [m for m in self.rows if m["id"] > n and m["channel"] == ch])
        self.enterContext(patch.multiple(state, sharing=SimpleNamespace(rooms={"launch": "r"}), store=store))
        self.enterContext(patch.object(use, "who", self.owner.who))
        self.message(10)

    def message(self, number, sender="owner", text="@ben/codex read #shop/a.txt", **fields):
        self.rows.append(dict(id=number, type="chat", origin="" if sender=="owner" else "guest",
                              channel="launch", shared_channel_id="r", member_id=sender, text=text,
                              timestamp=time.time()) | fields)

    async def request(self, number, action="read"):
        args = ("launch", self.fx.id, "owner")
        asked = dict(message=number, agent="codex")
        if action == "read":
            return await self.agent_app.read(*args, "a.txt", asked=asked)
        if action == "files":
            return await self.agent_app.files(*args, asked=asked)
        return await self.agent_app.change(*args, [dict(op="create", path="new.txt", text="draft", version="")],
                                           agent="codex", asked=asked)

    async def denied(self, number, actions=("files", "read", "change")):
        for action in actions:
            with self.subTest(number=number, action=action):
                with self.assertRaises(HTTPException) as caught:
                    await self.request(number, action)
                self.assertNotEqual(caught.exception.status_code, 504)
                self.assertNotIn("private fixture content", str(caught.exception.detail))
                self.assertNotIn("could not do this", str(caught.exception.detail))
                self.assertFalse((self.fx.shop / "new.txt").exists())
                self.assertEqual(self.file.read_text(), "private fixture content\n")

    async def allowed(self, number):
        self.assertEqual((await self.request(number))["text"], self.file.read_text())

    def join(self, rights=None):
        self.people["c"] = "carol"
        if rights:
            self.owner.gate.grant(self.fx.link, "c", rights)

    async def test_owner_and_agent_owner(self):
        await self.allowed(10)
        self.message(11, "b", "@codex read #shop/a.txt")
        await self.allowed(11)
        await self.denied(10)

    async def test_third_without_access_and_forward(self):
        self.join()
        self.message(11, "c")
        self.message(12, "c", "> @ben/codex read #shop/a.txt", reply_to=10)
        self.message(13, "c", "Forwarded from maya: @ben/codex read #shop/a.txt", reply_to=10)
        for number in (11, 12, 13):
            await self.denied(number)

    async def test_quote_and_wrong_recipient(self):
        self.message(14, text="> @ben/codex read #shop/a.txt")
        self.message(15, text="@ben/other read #shop/a.txt")
        self.message(16, kind="agent")
        self.message(17, text="See this", reply_to=10)
        self.message(18, text="Forwarded from maya:\n> @ben/codex read #shop/a.txt")
        for number in range(14, 19):
            await self.denied(number)

    async def test_expired_foreign_and_missing(self):
        self.message(20, timestamp=time.time() - use.REQUEST - 5)
        self.message(21, channel="other", shared_channel_id="elsewhere")
        self.message(22, shared_channel_id="elsewhere")
        for number in (20, 21, 22, 23):
            await self.denied(number)

    async def during_read(self, change):
        await self.allowed(10)
        loop = asyncio.get_running_loop()
        entered, resume = asyncio.Event(), threading.Event()
        read = self.owner.gate.read
        def paused(*args, **kwargs):
            result = read(*args, **kwargs)
            loop.call_soon_threadsafe(entered.set)
            if not resume.wait(5):
                raise TimeoutError()
            return result
        with patch.object(self.owner.gate, "read", paused):
            task = asyncio.create_task(self.denied(10, ("read",)))
            try:
                await asyncio.wait_for(entered.wait(), 4)
                change()
            finally:
                resume.set()
                await task
        await self.denied(10)

    async def test_revoked_before_return(self):
        await self.during_read(lambda: self.owner.gate.revoke(self.fx.link, "b"))

    async def test_unreadable_new_member_before_return(self):
        await self.during_read(self.join)

    async def test_read_only_requester(self):
        self.join({"read": True})
        self.message(11, "c")
        await self.allowed(11)
        await self.denied(11, ("change",))

    async def test_read_only_agent_owner(self):
        self.join(self.fx.RIGHTS)
        self.owner.gate.grant(self.fx.link, "b", {"read":True})
        self.message(11, "c")
        await self.allowed(11)
        await self.denied(11, ("change",))

    async def test_requester_requires_review(self):
        self.join(dict(self.fx.RIGHTS, review="before"))
        self.message(11, "c", "@ben/codex create new.txt")
        result = await self.request(11, "change")
        self.assertEqual(result["status"], "pending")
        self.assertFalse((self.fx.shop / "new.txt").exists())

    async def test_agent_side_delivery(self):
        inst = dict(name="codex", identity_id="test", epoch=1)
        channel = "shared-launch"
        local = self.agent_app
        key = use.registration(inst)
        self.join(self.fx.RIGHTS)
        self.message(11, "c", "> @ben/codex read #shop/a.txt", reply_to=10)
        self.message(12, "c", "Forwarded from maya:\n> @ben/codex read #shop/a.txt")
        self.message(13, "c", "@ben/another read #shop/a.txt")
        self.message(14, "c", timestamp=time.time() - use.REQUEST - 10)
        self.message(15, "c", channel="other")
        self.message(16, "c")
        messages = {m["id"]: dict(m, kind="person") for m in self.rows if m["channel"] == "launch"}
        room = SimpleNamespace(messages=messages)
        self.enterContext(patch.object(use.shared, "guest", SimpleNamespace(current=lambda ch: room)))
        self.enterContext(patch.multiple(use, access=lambda: local, who=local.who, in_channel=lambda *_: True))
        permission = self.enterContext(patch.object(use, "may_ask", return_value=True))
        local.asked_by(key, channel, "c")
        self.assertEqual(use.on_request(inst, channel, 16), dict(agent="codex", message=16))
        for n in (0, 10, 11, 12, 13, 14, 15, 999):
            with self.subTest(n=n), self.assertRaises(use.ChangesError):
                use.on_request(inst, channel, n)
        permission.return_value = False
        with self.assertRaises(use.ChangesError):
            use.on_request(inst, channel, 16)
        permission.return_value = True
        for other, sender in (("other", "c"), (channel, "owner")):
            local.asked_by(key, other, sender)
            with self.assertRaises(use.ChangesError):
                use.on_request(inst, channel, 16)

    async def test_agent_owner_requires_review(self):
        self.join(self.fx.RIGHTS)
        self.owner.gate.grant(self.fx.link, "b", dict(self.fx.RIGHTS, review="before"))
        self.message(11, "c", "@ben/codex create new.txt")
        result = await self.request(11, "change")
        self.assertEqual(result["status"], "pending")
        self.assertFalse((self.fx.shop / "new.txt").exists())

    async def test_permitted_create_then_retry(self):
        self.join(self.fx.RIGHTS)
        self.message(11, "c", "@ben/codex create new.txt")
        result = await self.request(11, "change")
        self.assertEqual(result["status"], "applied")
        created = self.fx.shop / "new.txt"
        before = created.stat().st_mtime_ns
        with self.assertRaises(HTTPException):
            await self.request(11, "change")
        self.assertEqual(created.stat().st_mtime_ns, before)
        self.assertEqual(created.read_text(), "draft")

    async def pending_downgrade(self, member):
        self.join(dict(self.fx.RIGHTS, review="before"))
        self.message(11, "c", "@ben/codex create new.txt")
        self.assertEqual((await self.request(11, "change"))["status"], "pending")
        request = (await self.fx.row("owner"))["requests"][0]
        self.owner.gate.grant(self.fx.link, member, {"read": True})
        with self.assertRaises(use.ChangesError):
            await self.owner.decide("launch", self.fx.id, request["id"], ["new.txt"])
        self.assertFalse((self.fx.shop / "new.txt").exists())

    async def test_pending_requester_downgrade(self):
        await self.pending_downgrade("c")

    async def test_pending_agent_owner_downgrade(self):
        await self.pending_downgrade("b")

    async def test_overlapping_askers(self):
        self.join({"read": True})
        def next_request():
            self.message(11, "c")
        await self.during_read(next_request)
        await self.allowed(11)
        await self.denied(11, ("change",))

    async def translated_request(self, host_agent):
        from wingsdesk.sharing.host import Host

        # Use the production translations. The local host message numbered 56
        # is unrelated to the shared message numbered 56.
        host = Host.__new__(Host)
        host.rooms = {"launch": "r"}
        host.ids = {("r", 31): 56}
        host.messages = {"uid": {"id": 31}}
        host.one = lambda sql, number, room: ("uid",) if (number, room) == (56, "r") else None
        self.enterContext(patch.object(state, "sharing", host))
        guest = "shared-launch"
        agent, requester = ("owner", "b") if host_agent else ("b", "owner")
        self.message(31, requester, f"@{self.people[agent]}/codex read #shop/a.txt")
        messages = {56: dict(self.rows[-1], id=56, kind="person", channel=guest)}
        self.message(56, requester, "@other read a.txt")
        room = SimpleNamespace(messages=messages)
        self.enterContext(patch.object(use.shared, "guest", SimpleNamespace(current=lambda ch: room)))
        app = self.fx.apps[agent]
        self.enterContext(patch.multiple(use, access=lambda: app, who=app.who,
                                         in_channel=lambda *_: True, may_ask=lambda *_: True))
        inst = dict(name="codex", identity_id="test", epoch=1)
        source, destination = ("launch", guest) if host_agent else (guest, "launch")
        app.asked_by(use.registration(inst), source, requester)
        asked = use.on_request(inst, source, 31 if host_agent else 56)
        self.assertEqual(asked, {"agent": "codex", "message": 56})
        self.assertEqual(use.asked(destination, 56, agent, "codex"), requester)
        with self.assertRaises((LookupError, use.ChangesError)):
            use.asked(destination, 31, agent, "codex")

    async def test_host_agent_guest_workspace_numbers(self):
        await self.translated_request(True)

    async def test_guest_agent_host_workspace_numbers(self):
        await self.translated_request(False)
