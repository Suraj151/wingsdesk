"""Guest side of shared channels, against a small stand-in host (shared_host.py)."""
import ast
import asyncio
import json
import logging
from pathlib import Path
import secrets
import stat
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.responses import JSONResponse, RedirectResponse, Response
import httpx

from tests.shared_host import FakeHost, PORT
from wingsdesk.sharing import guest as module
from wingsdesk.sharing.guest import Guest, SharedError

ROOT = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (128).to_bytes(4) * 2 + b"\x08\x06\0\0\0picture"


class Network(httpx.ASGITransport):
    """The stand-in host, or nobody when `down`."""
    down = False

    async def handle_async_request(self, request):
        if self.down:
            raise httpx.ConnectError("refused")
        return await super().handle_async_request(request)


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for target in (patch.object(Path, "home", return_value=self.root), patch.object(module, "WAIT", 1),
                       patch.object(module, "RETRY_MAX", .05), patch.object(module, "SURE", .1)):
            target.start()
            self.addCleanup(target.stop)
        self.host = FakeHost()
        self.network = Network(app=self.host.app)
        self.events, self.own_picture = [], None
        self.guest = await self.open()

    async def open(self):
        async def send(event):
            self.events.append(json.loads(json.dumps(event)))
        guest = Guest(self.root / "data", send, transport=self.network, picture=lambda: self.own_picture)
        self.addAsyncCleanup(guest.close)
        await guest.open()
        return guest

    async def until(self, check, seconds=8):
        end = time.monotonic() + seconds
        while not (value := check()):
            self.assertLess(time.monotonic(), end, "waited too long")
            await asyncio.sleep(.01)
        return value

    async def member(self, room=None, name="Ravi"):
        room = room or self.host.room()
        key = (await self.guest.join(self.host.invite(room), name))["channel"]["key"]
        await self.until(lambda: self.guest.all[key].status == "live")
        return room, key

    def arrived(self, key):
        return [m["text"] for e in self.events if e["type"] == "shared_messages" and e["key"] == key
                for m in e["messages"]]

    async def refuses(self, status, work):
        with self.assertRaises(SharedError) as caught:
            await work
        self.assertEqual(caught.exception.status, status)
        self.assertNotIn("SECRET", str(caught.exception))
        return caught.exception


class Channels(Case):
    async def test_preview_join_talk_rename_delete_and_leave(self):
        room = self.host.room()
        self.host.say(room, "Asha", "Welcome")
        invite = self.host.invite(room)
        self.assertEqual(await self.guest.preview(invite), {"channel": "design", "owner": "Asha", "member_count": 1})
        self.assertFalse(room.people)
        channel = (await self.guest.join(invite, "Ravi"))["channel"]
        key = channel["key"]
        self.assertRegex(key, r"^shared-[0-9a-f]{16}$")
        self.assertIn(channel["status"], ("connecting", "live"))  # not "offline": nothing has failed
        self.assertEqual(set(channel), {"key", "channel", "owner", "me", "members", "allow_agents", "agent_tags", "agent_access", "status", "live", "unsure", "deleted", "cards", "own", "own_version"})
        self.assertEqual([m["text"] for m in (await self.guest.history(key, None, 100))["messages"]], ["Welcome"])
        sent = (await self.guest.post(key, "Hello <b>all</b>", "c1"))["message"]
        self.assertEqual((sent["sender"], sent["text"]), ("Ravi", "Hello <b>all</b>"))
        self.assertAlmostEqual(sent["timestamp"], time.time(), delta=5)
        await self.until(lambda: self.arrived(key) == ["Welcome", "Hello <b>all</b>"])
        room.channel = "design-new"
        self.host.delete(room, sent["id"])
        await self.until(lambda: {"type": "shared_removed", "key": key, "ids": [sent["id"]]} in self.events)
        self.assertEqual(self.guest.channels()[0]["channel"], "design-new")
        self.assertEqual([p["name"] for p in self.guest.channels()[0]["members"]], ["Asha", "Ravi"])
        self.assertEqual(len((await self.guest.history(key, None, 100))["messages"]), 1)
        self.assertEqual(await self.guest.leave(key), {"ok": True})
        self.assertFalse(room.people)
        self.assertEqual(self.events[-1], {"type": "shared_channels", "channels": []})
        self.assertEqual(list((self.root / ".local/state/wingsdesk/team-credentials").iterdir()), [])
        await self.refuses(404, self.guest.post(key, "late", "c2"))

    async def test_old_and_offline_hosts_do_not_receive_deletion(self):
        room, key = await self.member()
        member = self.guest.current(key)
        with patch.object(member.link, "call", new_callable=AsyncMock) as request:
            refused = await self.refuses(409, self.guest.remove_message(key, 1))
            self.assertIn("update", str(refused))
            member.status, member.own_delete = "offline", True
            refused = await self.refuses(409, self.guest.remove_message(key, 1))
            self.assertIn("Reconnect", str(refused))
            request.assert_not_called()

    async def test_a_channel_with_the_longest_name(self):
        from wingsdesk.channel_name import MOST
        room = self.host.room()
        room.channel = "a" * MOST
        invite = self.host.invite(room)
        self.assertEqual((await self.guest.preview(invite))["channel"], "a" * MOST)
        key = (await self.guest.join(invite, "Ravi"))["channel"]["key"]
        self.host.say(room, "Asha", "Welcome")
        await self.until(lambda: self.arrived(key) == ["Welcome"])
        self.assertEqual(self.guest.channels()[0]["status"], "live")
        room.channel = "b" * MOST
        self.host.say(room, "Asha", "It has another name now")
        await self.until(lambda: self.guest.channels()[0]["channel"] == "b" * MOST)
        self.assertEqual(self.guest.channels()[0]["status"], "live")

    async def test_invites_and_addresses(self):
        room = self.host.room()
        invite, port = self.host.invite(room), f":{PORT}"
        for bad in (None, 5, "", "hello", invite.replace("127.0.0.1", "example.com"), invite.replace("127.0.0.1", "10.0.0.2"),
                    invite.replace("127.0.0.1", "localhost"), invite.replace("http:", "https:"),
                    invite.replace("//", "//user:pass@"), invite.replace("/#", "/x#"), invite.replace("/#", "/?a=1#"),
                    invite.replace(port, ""), invite.replace(port, ":99999"), invite.split("#")[0],
                    invite + "\u00e9", invite + "\nHost: x", "http://127.0.0.1:1/#" + "a" * 600):
            await self.refuses(400, self.guest.join(bad, "Ravi"))
            await self.refuses(400, self.guest.name(bad, "Ravi"))
        self.assertEqual(self.host.requests, [])
        await self.member(room)
        again = await self.refuses(409, self.guest.join(self.host.invite(room), "Other"))
        self.assertEqual(again.more, {"reason": "member"})
        self.assertEqual(len(room.people), 1)
        for work in (self.guest.preview, lambda i: self.guest.name(i, "Ravi"), lambda i: self.guest.join(i, "Ravi")):
            await self.refuses(410, work(f"http://127.0.0.1{port}/#" + "x" * 43))
        with patch.object(module, "CHANNELS", 1):
            await self.refuses(409, self.guest.join(self.host.invite(self.host.room()), "Ravi"))

    async def test_usernames(self):
        room = self.host.room()
        invite = self.host.invite(room)
        for bad in (None, 5, "", " ", "a b", "a.b", "a@b", "a/b", "a\nb", "a\n", "_a", "-a", "x" * 33, "\u202eabc", "\u00e9a"):
            self.assertEqual(await self.guest.name(invite, bad), {"available": False, "reason": "invalid"})
            self.assertEqual((await self.refuses(422, self.guest.join(invite, bad))).more, {"reason": "name"})
        self.assertEqual(self.host.requests, [])
        self.assertEqual(await self.guest.name(invite, "x" * 32), {"available": True})
        self.assertEqual(await self.guest.name(invite, "asha"), {"available": False, "reason": "taken", "suggestion": "asha2"})
        self.assertEqual(await self.guest.name(invite, "codex"), {"available": False, "reason": "reserved"})
        self.assertEqual((await self.refuses(409, self.guest.join(invite, "asha"))).more, {"reason": "name"})
        self.host.fault = JSONResponse({"available": "yes"})
        await self.refuses(502, self.guest.name(invite, "Ravi"))
        self.host.fault = None
        await self.guest.join(invite, "Ravi")  # A refused name did not use up the invite.

    async def test_restart_resumes_from_private_files_without_the_token_elsewhere(self):
        room, key = await self.member()
        token = next(iter(room.people))
        for n in range(3):
            self.host.say(room, "Asha", f"m{n}")
        await self.until(lambda: len(self.arrived(key)) == 3)
        await self.guest.close()
        self.host.say(room, "Asha", "while away")
        self.events.clear()
        again = await self.open()
        self.assertEqual(list(again.all), [key])
        await self.until(lambda: self.arrived(key) == ["m0", "m1", "m2", "while away"])
        self.assertNotIn(token, json.dumps([self.events, again.channels(), self.host.requests]))
        holding = [p for p in self.root.rglob("*") if p.is_file() and token in p.read_text()]
        self.assertEqual(len(holding), 1)
        self.assertEqual(stat.S_IMODE(holding[0].stat().st_mode), 0o600)
        saved = self.root / "data/shared_channels.json"
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)

    async def test_unreadable_saved_files_contact_nobody_and_lose_nothing(self):
        room, key = await self.member()
        await self.guest.close()
        self.host.requests.clear()
        with patch.object(module.CredentialStore, "read", side_effect=PermissionError):
            other = await self.open()
            self.assertEqual(other.channels(), [])
            await other.save_index()
        self.assertEqual(self.host.requests, [])
        self.assertEqual([c["key"] for c in (await self.open()).channels()], [key])
        module.CredentialStore(str(self.root / "data" / key)).save("http://evil.example:80", "t" * 43)
        self.assertEqual((await self.open()).channels(), [])
        for text in ("{", "[]", '{"channels":5}', '{"channels":[{"key":"shared-../../x"},7]}'):
            (self.root / "data/shared_channels.json").write_text(text)
            self.assertEqual((await self.open()).channels(), [])

    async def test_asking_to_use_the_hosts_agent(self):
        room, key = await self.member()
        self.assertIsNone(self.guest.channels()[0]["agent_access"])  # an older host
        await self.refuses(404, self.guest.ask_for_agent(key, "a1"))
        room.agents = [("a1", "claude", "Claude")]
        room.bump()
        state = lambda: (self.guest.channels()[0]["agent_access"] or [{}])[0].get("state")
        await self.until(lambda: state() == "none")
        for wrong in ("a2", "../leave", None, 5):
            await self.refuses(404, self.guest.ask_for_agent(key, wrong))
        self.assertEqual(await self.guest.ask_for_agent(key, "a1"), {"state": "waiting"})
        self.assertEqual(state(), "waiting")
        self.assertTrue(any(e["type"] == "shared_channels" and (e["channels"][0]["agent_access"] or [{}])[0].get("state") == "waiting"
                            for e in self.events))
        member = next(iter(room.people.values()))["member_id"]
        for answer in ("allowed", "declined"):
            room.asked[member, "a1"] = answer
            room.bump()
            await self.until(lambda: state() == answer)
        self.network.down = True
        await self.refuses(502, self.guest.ask_for_agent(key, "a1"))
        self.network.down = False
        room.people.clear()
        room.bump()
        await self.until(lambda: self.guest.all[key].status == "removed")
        self.assertIsNone(self.guest.channels()[0]["agent_access"])
        await self.refuses(403, self.guest.ask_for_agent(key, "a1"))

    async def test_strange_agent_rows_are_left_out(self):
        good = {"id": "a1", "name": "claude", "label": "Claude", "state": "allowed"}
        self.assertEqual(module._access([good, 5, {**good, "id": "a/b"}, {**good, "state": "owner"}, {**good, "name": "a\nb"},
                                         {**good, "id": "a2", "label": None, "extra": 1}]),
                         [good, {**good, "id": "a2", "label": "claude"}])
        for wrong in ({}, "x", [good] * 65):
            with self.assertRaises(module.Offline):
                module._access(wrong)

    async def test_offline_host_returns_without_lost_or_double_messages(self):
        room, key = await self.member()
        self.network.down = True
        await self.until(lambda: self.guest.all[key].status == "offline")
        self.host.say(room, "Asha", "one")
        await self.refuses(502, self.guest.post(key, "x", "c1"))
        self.assertTrue((await self.refuses(502, self.guest.leave(key))).more["unreachable"])
        self.assertIn(key, self.guest.all)
        self.network.down = False
        self.host.say(room, "Asha", "two")
        await self.until(lambda: len(self.arrived(key)) == 2)
        self.host.cut = True  # Stored by the host, but the answer is lost.
        await self.refuses(502, self.guest.post(key, "three", "c2"))
        await self.guest.post(key, "three", "c2")
        await self.until(lambda: len(self.arrived(key)) == 3)
        await asyncio.sleep(.1)
        self.assertEqual(self.arrived(key), ["one", "two", "three"])
        self.network.down = True
        self.assertEqual(await self.guest.leave(key, True), {"ok": True})

    async def test_removed_member_stops_asking_and_keeps_no_text(self):
        room, key = await self.member()
        self.host.say(room, "Asha", "private")
        await self.until(lambda: self.arrived(key))
        self.host.remove(room, self.guest.all[key].member_id)
        await self.until(lambda: self.guest.channels()[0]["status"] == "removed")
        await asyncio.sleep(.05)
        count = len(self.host.requests)
        await asyncio.sleep(.2)
        self.assertEqual(self.guest.all[key].messages, {})
        self.assertEqual(await self.guest.history(key, None, 100), {"messages": [], "more": False})
        await self.refuses(403, self.guest.post(key, "x", "c1"))
        await self.refuses(403, self.guest.download(key, "f"))
        self.assertEqual(len(self.host.requests), count)
        await self.guest.leave(key)
        room, key = await self.member(room)
        self.host.fault = JSONResponse({}, 403)
        await self.refuses(502, self.guest.post(key, "x", "c1"))  # not believed at once
        await self.until(lambda: self.guest.channels()[0]["status"] == "removed")
        await self.refuses(403, self.guest.post(key, "x", "c1"))

    async def test_one_wrong_refusal_does_not_end_a_membership(self):
        for status in (401, 403, 410):
            with self.subTest(status):
                room, key = await self.member()
                self.host.say(room, "Asha", "one")
                await self.until(lambda: self.arrived(key) == ["one"])
                self.host.fault = JSONResponse({}, status)
                room.bump()
                await self.until(lambda: self.guest.all[key].status == "offline")
                self.assertTrue(self.guest.channels()[0]["unsure"], "the page hides the text")
                await self.refuses(502, self.guest.post(key, "two", "c1"))
                await self.refuses(502, self.guest.history(key, None, 100))
                self.host.fault = None
                self.host.say(room, "Asha", "three")
                await self.until(lambda: self.guest.all[key].status == "live" and len(self.arrived(key)) == 2)
                await self.guest.post(key, "two", "c1")
                await self.until(lambda: len(self.arrived(key)) == 3)
                self.assertEqual(self.arrived(key), ["one", "three", "two"])
                # An old doubt is forgotten: the next single refusal is a first one again.
                await asyncio.sleep(.15)
                self.guest.all[key].refused(Mock(status=status))
                self.assertEqual(self.guest.all[key].status, "offline")
                await self.until(lambda: self.guest.all[key].status == "live")
                # Refused, then no connection: still shut, however long it takes.
                self.host.fault = JSONResponse({}, status)
                room.bump()
                await self.until(lambda: self.guest.all[key].doubt is not None)
                self.network.down = True
                await asyncio.sleep(.3)
                self.assertEqual(self.guest.all[key].status, "offline")
                await self.until(lambda: self.guest.channels()[0].get("problem") == "unreachable")  # and it is said
                self.assertTrue(self.guest.channels()[0]["unsure"])
                await self.refuses(502, self.guest.history(key, None, 100))
                # Removed in the meantime: blocked, the text is gone, and what was not sent is never sent.
                sends = sum("/messages" in str(r) for r in self.host.requests)
                await self.refuses(502, self.guest.post(key, "never", "c9"))
                self.host.fault = None
                self.host.remove(room, self.guest.all[key].member_id)
                self.network.down = False
                await self.until(lambda: self.guest.all[key].status == "removed")
                self.assertEqual(self.guest.all[key].messages, {})
                await self.refuses(403, self.guest.post(key, "four", "c2"))
                self.assertEqual(sum("/messages" in str(r) for r in self.host.requests), sends)
                # Also after this person's WingsDesk was started again.
                await self.guest.close()
                self.guest = await self.open()
                await self.until(lambda: self.guest.all[key].status == "removed")
                self.assertEqual(self.guest.all[key].messages, {})
                await self.refuses(403, self.guest.post(key, "five", "c3"))
                await self.guest.leave(key)

    async def test_bad_replies_are_refused_and_the_channel_recovers(self):
        room, key = await self.member()
        self.host.say(room, "Asha", "before")
        await self.until(lambda: self.arrived(key))
        good = {"channel": "design", "owner": "Asha", "members": [], "allow_agents": False, "messages": [],
                "removed": [], "revision": 999, "more": False}

        async def slow(request):
            await asyncio.sleep(30)
        faults = {
            "not json": Response("<html>"), "list": JSONResponse([]), "deep": Response("[" * 100000),
            "redirect": RedirectResponse("http://127.0.0.1:1/"), "error": JSONResponse({}, 500),
            "no members": JSONResponse({**good, "members": None}), "many": JSONResponse(
                {**good, "members": [{"member_id": str(i), "name": "n"} for i in range(501)]}),
            "channel": JSONResponse({**good, "channel": "a\nb"}), "owner": JSONResponse({**good, "owner": 5}),
            "other channel": JSONResponse({**good, "channel_id": "0" * 32}),
            "endless pages": JSONResponse({**good, "more": True}), "more": JSONResponse({**good, "more": "yes"}),
            "too many": JSONResponse({**good, "messages": [{"id": 10**6 + i} for i in range(1001)]}),
            "busy": JSONResponse({}, 429), "gone route": JSONResponse({}, 404),
            "oversized": JSONResponse({**good, "pad": "x" * 300_000}), "slow": slow}
        with patch.object(module, "REPLY_BYTES", 200_000), patch.object(module, "TIMEOUT", .2):
            for name, fault in faults.items():
                with self.subTest(name):
                    await self.until(lambda: self.guest.all[key].status == "live")
                    self.host.fault = fault
                    room.bump()
                    await self.until(lambda: self.guest.all[key].status == "offline")
                    self.host.fault = None
        await self.until(lambda: self.guest.all[key].status == "live")
        self.host.say(room, "Asha", "after")
        await self.until(lambda: self.arrived(key) == ["before", "after"])

    async def test_message_fields_are_checked_one_by_one(self):
        good = {"id": 1, "sender": "Asha", "text": "x", "time": "10:00:00"}
        for bad in ({"id": "7"}, {"id": 2 ** 60}, {"id": True}, {"id": -1}, {"sender": "a\nb"}, {"sender": ""},
                    {"sender": "x" * 65}, {"type": "job"}, {"text": "x" * 70000}, {"text": {}}, {"text": None}):
            self.assertIsNone(module._message({**good, **bad}, "c"), bad)
        for bad in (float("nan"), float("inf"), 1e300, True, "5", 5, -1, time.time() + 10 ** 6, None):
            self.assertNotIn("timestamp", module._message({**good, "timestamp": bad}, "c"))
        self.assertNotIn("timestamp", module._message(good, "c"))
        self.assertNotIn("reply_to", module._message({**good, "reply_to": "7"}, "c"))
        now = time.time()
        shown = module._message({**good, "timestamp": now, "time": "x" * 99, "kind": "boss", "client_id": ["x"],
                                 "url": "javascript:1", "token": "t", "metadata": {}, "channel": "other", "reply_to": 7,
                                 "attachments": [5, {"file_id": "../x", "name": "a", "size": 1},
                                                 {"file_id": "ok", "name": "a/b.svg", "size": 1, "mime": "image/svg+xml",
                                                  "kind": "image", "url": "http://evil"}]}, "c")
        self.assertEqual(shown, {"id": 1, "sender": "Asha", "text": "x", "time": None, "type": "chat", "channel": "c",
                                 "member_id": None, "client_id": None, "kind": "person", "owner_member_id": None,
                                 "timestamp": now, "reply_to": 7, "attachments": [{"file_id": "ok", "name": "a/b.svg", "size": 1,
                                                                    "mime": "image/svg+xml", "kind": "file"}]})
        room, key = await self.member()  # One unreadable message does not hold up the next.
        self.host.say(room, "Asha", {"a": 1})
        self.host.say(room, "Asha", "end")
        await self.until(lambda: self.arrived(key) == ["end"])

    async def test_long_history_is_paged_complete_and_memory_stays_bounded(self):
        room, other = self.host.room(), self.host.room("other")
        for n in range(1200):
            self.host.say(room, "Asha", f"m{n}")
            if n % 400 == 0:  # Numbers are not next to each other when a host shares several channels.
                for i in range(700):
                    self.host.say(other, "Asha", "x")
        with patch.object(module, "KEEP", 150):
            room, key = await self.member(room)
            got, before = [], None
            while True:
                page = await self.guest.history(key, before, 200)
                got = [m["text"] for m in page["messages"]] + got
                if not page["more"]:
                    break
                before = page["messages"][0]["id"]
            self.assertEqual(got, [f"m{n}" for n in range(1200)])
            for n in range(300):
                self.host.say(room, "Asha", f"late{n}")
            await self.until(lambda: "late299" in self.arrived(key))
            member = self.guest.all[key]
            self.assertEqual(len(member.messages), 150)
            self.assertEqual(member.chars, sum(len(m["text"]) for m in member.messages.values()))
            with patch.object(module, "KEEP_CHARS", 1000):
                self.host.say(room, "Asha", "y" * 900)
                await self.until(lambda: "y" * 900 in self.arrived(key))
                self.assertLessEqual(member.chars, 1000)
            late = [t for t in self.arrived(key) if t.startswith("late")]
            self.assertEqual(late, [f"late{n}" for n in range(300)])

    async def test_ten_channels_with_fifty_people(self):
        rooms = {}
        for n in range(10):
            room = self.host.room(f"channel-{n}")
            for i in range(48 if n == 0 else 3):
                self.host.enter(room, f"Person{i}")
            rooms[n] = await self.member(room)
        tokens = {t for r, _ in rooms.values() for t, m in r.people.items() if m["name"] == "Ravi"}
        self.assertEqual((len({k for _, k in rooms.values()}), len(tokens)), (10, 10))
        self.assertEqual(len(self.guest.all[rooms[0][1]].members), 50)
        for i in range(50):
            for n, (room, _) in rooms.items():
                self.host.say(room, "Asha", f"{n}:{i}")
            if i % 10 == 0:
                await asyncio.sleep(.01)
        await self.until(lambda: all(len(self.arrived(k)) == 50 for _, k in rooms.values()))
        for n, (_, k) in rooms.items():
            self.assertEqual(self.arrived(k), [f"{n}:{i}" for i in range(50)])
        self.host.remove(rooms[3][0], self.guest.all[rooms[3][1]].member_id)
        await self.until(lambda: self.guest.all[rooms[3][1]].status == "removed")
        self.assertEqual(sum(c["status"] == "live" for c in self.guest.channels()), 9)

    async def test_quiet_channels_wait_and_closing_leaves_no_task(self):
        room, key = await self.member()
        await asyncio.sleep(.2)
        count = len(self.host.requests)
        await asyncio.sleep(1)
        self.assertLessEqual(len(self.host.requests) - count, 3)
        task, client = self.guest.all[key].task, self.guest.all[key].link.client
        started = time.monotonic()
        await self.guest.close()
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(task.done() and client.is_closed)
        await self.refuses(503, self.guest.join(self.host.invite(self.host.room()), "Ravi"))

    async def test_a_host_that_never_waits_is_not_asked_in_a_tight_loop(self):
        room, key = await self.member()
        self.host.fault = JSONResponse({"channel": "design", "owner": "Asha", "members": [], "allow_agents": False,
                                        "messages": [], "removed": [], "revision": 7, "more": False})
        room.bump()
        await asyncio.sleep(.3)
        count = len(self.host.requests)
        await asyncio.sleep(1)
        self.assertLessEqual(len(self.host.requests) - count, 2)

    async def test_back_off_grows_to_its_limit(self):
        room, key = await self.member()
        waits, wait_for = [], asyncio.wait_for
        clock = Mock(wraps=time)
        clock.monotonic.return_value = 100

        async def record(work, seconds):
            if self.network.down:
                waits.append(seconds)
                if len(waits) == 5:
                    clock.monotonic.return_value += 60
                seconds = 0
            return await wait_for(work, seconds)
        with patch.object(module, "time", clock), patch.object(module, "RETRY_MAX", 60), \
                patch.object(module.asyncio, "wait_for", record):
            self.network.down = True
            await self.until(lambda: len(waits) > 9)
        self.assertTrue(all(3 <= delay <= 4 for delay in waits[2:5]), waits)
        for seconds, plain in zip(waits, (1, 2, 4, 4, 4, 8, 16, 32, 60, 60)):
            self.assertTrue(plain * .75 <= seconds <= plain * 1.25, waits)

    async def test_logs_hold_no_secret_and_no_text(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            room, key = await self.member()
            self.host.say(room, "Asha", "private words")
            await self.until(lambda: self.arrived(key))
            self.network.down = True
            await self.until(lambda: self.guest.all[key].status == "offline")
        for secret in (*room.people, *room.invites, "private words"):
            self.assertNotIn(secret, "\n".join(logs.output))

    async def test_own_picture_is_sent_on_joining_changing_and_removing(self):
        self.own_picture = PNG
        room, key = await self.member()
        me = self.guest.all[key].member_id
        await self.until(lambda: room.pictures.get(me) == PNG)
        await self.until(lambda: "avatar_rev" in self.guest.channels()[0]["members"][1])
        self.assertEqual(await self.guest.member_picture(key, me), PNG)
        self.own_picture = PNG + b"2"
        await self.until(lambda: room.pictures.get(me) == PNG + b"2")
        self.own_picture = None
        await self.until(lambda: not room.pictures)
        await asyncio.sleep(.1)
        count = len(self.host.requests)
        await asyncio.sleep(1.2)
        self.assertLessEqual(len(self.host.requests) - count, 3)
        for member_id in (me, "owner", "..", "a/b"):
            await self.refuses(404, self.guest.member_picture(key, member_id))
        for bad in (b"<svg>", PNG[:20], PNG + b"x" * 70000, PNG.replace((128).to_bytes(4), (5000).to_bytes(4))):
            room.pictures["owner"] = bad
            await self.refuses(404, self.guest.member_picture(key, "owner"))

    async def test_a_host_without_pictures_still_works(self):
        self.own_picture = PNG
        self.host.app.router.routes[:] = [r for r in self.host.app.router.routes if "avatar" not in r.path]
        room, key = await self.member()
        self.host.say(room, "Asha", "hi")
        await self.until(lambda: self.arrived(key) == ["hi"])
        await self.refuses(404, self.guest.member_picture(key, "owner"))
        self.assertEqual(sum("/avatar" in u for m, u in self.host.requests if m == "PUT"), 1)


class Server(Case):
    """The real server with its chat store, router and agents."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from wingsdesk.server import state
        from wingsdesk.server.app import app, configure
        from wingsdesk.server.routes import shared
        self.state, self.shared, self.app, self.page = state, shared, app, []
        before = {n: v for n, v in vars(state).items() if not n.startswith("__")}
        layers = app.middleware_stack, list(app.user_middleware)

        def restore():
            vars(state).update(before)
            app.middleware_stack, app.user_middleware[:] = layers
        self.addCleanup(restore)
        app.middleware_stack = None
        app.user_middleware.clear()
        configure({"server": {"data_dir": str(self.root / "room"), "port": 8300},
                   "images": {"upload_dir": str(self.root / "uploads")}}, session_token="page")

        class Page:
            async def send_text(page, text):
                self.page.append(json.loads(text))
        state.ws_clients = {Page()}
        self.addAsyncCleanup(shared.close_shared_channels)
        await self.start()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8300",
                                        headers={"x-session-token": "page"})
        self.addAsyncCleanup(self.client.aclose)

    async def start(self):
        await self.shared.close_shared_channels()
        self.shared.guest = Guest(self.shared._data(), self.shared._send, transport=self.network,
                                  picture=self.shared._own_picture)
        await self.shared.open_shared_channels()

    async def call(self, method, path, status=200, **more):
        answer = await self.client.request(method, "/api/shared" + path, **more)
        self.assertEqual(answer.status_code, status, answer.text[:300])
        self.assertEqual(answer.headers["cache-control"], "no-store")
        return answer

    async def join(self, room):
        body = {"invite": self.host.invite(room), "name": "Ravi"}
        self.assertEqual((await self.call("POST", "/preview", json=body)).json()["channel"], room.channel)
        self.assertEqual((await self.call("POST", "/name", json=body)).json(), {"available": True})
        return (await self.call("POST", "/join", json=body)).json()["channel"]["key"]

    def shown(self):
        return [m["text"] for e in self.page if e["type"] == "shared_messages" for m in e["messages"]]

    async def test_shared_text_stays_away_from_store_router_and_agents(self):
        state, room = self.state, self.host.room()
        with patch.object(state.store, "add", side_effect=AssertionError), \
                patch.object(state.router, "get_targets", side_effect=AssertionError), \
                patch.object(state.agents, "trigger", side_effect=AssertionError), \
                patch("wingsdesk.server.dispatch._handle_new_message", side_effect=AssertionError):
            key = await self.join(room)
            await self.shared.live.show(key, dict(typing=["Asha"], agents=[], presence={}, states={}))
            messages = ("@all @claude @codex do this", "/clear", "/continue", "/hatmaking")
            for text in messages:
                self.host.say(room, "Asha", text)
                await self.call("POST", f"/{key}/messages", json={"text": text, "client_id": text[1:4]})
            await self.until(lambda: len(self.shown()) == 8)
        self.assertEqual(state.store.get_recent(1000), [])
        self.assertEqual({e["type"] for e in self.page}, {"shared_channels", "shared_messages", "channel_live"})
        for event in self.page:
            if event["type"] == "channel_live":
                self.assertEqual(event["channel"], key)
                self.assertEqual(set(event), {"type", "channel", "typing", "agents", "presence", "states"})
                for text in messages:
                    self.assertNotIn(text, json.dumps(event))
        self.assertNotIn(key, state.room_settings["channels"])
        listed = await self.call("GET", "")
        self.assertEqual([c["key"] for c in listed.json()["channels"]], [key])
        history = (await self.call("GET", f"/{key}/messages?limit=3")).json()
        self.assertEqual((len(history["messages"]), history["more"]), (3, True))
        self.assertNotIn(next(iter(room.people)), listed.text + json.dumps([history, self.page]))
        self.assertEqual((await self.call("POST", f"/{key}/leave")).json(), {"ok": True})

    async def test_nothing_from_the_channel_reaches_this_disk(self):
        room, text, data = self.host.room(), "marker-" + secrets.token_hex(16), secrets.token_bytes(3_000_000)
        marks = text.encode(), data[:32], data[-32:]
        with patch("starlette.formparsers.SpooledTemporaryFile", side_effect=AssertionError), \
                self.assertLogs(level=logging.DEBUG) as logs:
            key = await self.join(room)
            file = (await self.call("POST", f"/{key}/upload", files={"file": (text + ".zip", data)})).json()["file"]
            self.assertEqual((file["name"], file["size"], file["kind"]), (text + ".zip", len(data), "file"))
            await self.call("POST", f"/{key}/messages", json={"text": text, "client_id": "1", "file_ids": [file["file_id"]]})
            await self.until(lambda: text in self.shown())
            await self.start()
            page = (await self.call("GET", f"/{key}/messages")).json()["messages"]
            self.assertEqual((page[0]["text"], page[0]["attachments"]), (text, [file]))
            self.assertEqual((await self.call("GET", f"/{key}/files/{file['file_id']}")).content, data)
            self.network.down = True
            await self.until(lambda: self.shared.guest.all[key].status == "offline")
            await self.shared.close_shared_channels()
        files = [p for p in self.root.rglob("*") if p.is_file()]
        self.assertIn("shared_channels.json", {p.name for p in files})
        for p in files:
            self.assertFalse(text in str(p) or any(mark in p.read_bytes() for mark in marks), p)
        self.assertNotIn(text, "\n".join(logs.output))

    async def test_files_are_shown_only_when_they_are_plain_images(self):
        room = self.host.room()
        key = await self.join(room)
        for name, mime, kind in (("a.png", "image/png", "image"), ("a.svg", "image/svg+xml", "file"),
                                 ("a.html", "text/html", "file"), ("a.pdf", "application/pdf", "file")):
            file = (await self.call("POST", f"/{key}/upload", files={"file": (name, b"<script>", mime)})).json()["file"]
            self.assertEqual(file["kind"], kind)
            self.host.say(room, "Asha", name, attachments=[file])
            await self.until(lambda: name in self.shown())
            got = await self.call("GET", f"/{key}/files/{file['file_id']}")
            self.assertEqual(got.headers["content-type"], mime if kind == "image" else "application/octet-stream")
            self.assertEqual(got.headers["content-disposition"],
                             f"{'inline' if kind == 'image' else 'attachment'}; filename*=UTF-8''{name}")
            self.assertEqual(got.headers["x-content-type-options"], "nosniff")
            self.assertIn("sandbox", got.headers["content-security-policy"])
        self.assertEqual(self.shared.guest.all[key].transfers._value, module.TRANSFERS)

    async def test_file_problems_are_plain_and_free_their_place(self):
        room = self.host.room()
        key = await self.join(room)
        small = {"file": ("a.txt", b"x")}
        for status, shown in ((413, 413), (507, 507), (429, 429), (400, 422), (500, 502), (302, 502), (200, 502)):
            self.host.fault = JSONResponse({"detail": "SECRET"}, status)
            answer = await self.call("POST", f"/{key}/upload", shown, files=small)
            self.assertNotIn("SECRET", answer.text)
            if status != 200:
                await self.call("GET", f"/{key}/files/abc", 404 if 400 <= status < 500 or status == 507 else 502)
        self.host.fault = None
        with patch.object(module, "FILE_BYTES", 1000):
            count = sum("upload" in u for _, u in self.host.requests)
            await self.call("POST", f"/{key}/upload", 413, files={"file": ("a", b"x" * 2000)})
            self.assertEqual(sum("upload" in u for _, u in self.host.requests), count)
            big = self.host.store(room, "a", b"x" * 2000, "image/png")
            await self.call("GET", f"/{key}/files/{big['file_id']}", 502)
        await self.call("GET", f"/{key}/files/{'0' * 40}", 404)
        await self.call("POST", f"/{key}/messages", 404, json={"text": "", "client_id": "1", "file_ids": ["0" * 40]})
        for body in ({"file_ids": "abc"}, {"file_ids": [5]}, {"file_ids": ["../x"]}, {"file_ids": ["a"] * 21}, {"text": "x", "reply_to": "5"}, {"text": "x", "reply_to": True}, {"file_ids": []}):
            await self.call("POST", f"/{key}/messages", 422, json={"text": "", "client_id": "1", **body})
        sent = await self.call("POST", f"/{key}/messages", json={"text": "x", "client_id": "2", "reply_to": 7})
        self.assertEqual(sent.json()["message"]["reply_to"], 7)
        await self.call("POST", f"/{key}/upload", 400, content=b"x", headers={"content-type": "text/plain"})
        self.assertEqual(self.shared.guest.all[key].transfers._value, module.TRANSFERS)

    async def test_own_picture_comes_from_the_data_folder(self):
        own = self.root / "room/profile/avatar.png"
        own.parent.mkdir()
        own.write_bytes(PNG)
        room = self.host.room()
        key = await self.join(room)
        me = self.shared.guest.all[key].member_id
        await self.until(lambda: room.pictures.get(me) == PNG)
        got = await self.call("GET", f"/{key}/avatars/{me}")
        self.assertEqual((got.content, got.headers["content-type"], got.headers["x-content-type-options"]),
                         (PNG, "image/png", "nosniff"))
        await self.call("GET", f"/{key}/avatars/owner", 404)
        own.write_bytes(b"<svg>")
        await self.until(lambda: not room.pictures)

    async def test_routes_refuse_strangers_and_bad_bodies(self):
        remote = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, client=("10.0.0.9", 1)),
                                   base_url="http://127.0.0.1:8300", headers={"x-session-token": "page"})
        self.addAsyncCleanup(remote.aclose)
        calls = [(m, r.path) for r in self.shared.routes.routes for m in r.methods]
        self.assertEqual(len(calls), 22)
        for method, path in calls:
            path = path.replace("{number}", "1")
            for client, headers in ((self.client, {"x-session-token": "no"}), (self.client, {"origin": "http://evil.example"}),
                                    (remote, {})):
                self.assertEqual((await client.request(method, path, headers=headers)).status_code, 403, path)
        for body in (b"{", b"[]", b"5", b"[" * 100000):
            await self.call("POST", "/join", 400, content=body)
        await self.call("POST", "/shared-0/messages", 404, json={})
        self.assertEqual((await self.client.get("/api/shared/shared-0/messages?limit=5000")).status_code, 422)
        self.assertEqual(self.host.requests, [])


class Names(unittest.TestCase):
    def test_no_local_channel_can_have_a_shared_name(self):
        from wingsdesk.channel_name import OWN
        for name in ("shared-", "shared-x", "shared-0123456789abcd"):
            self.assertIsNone(OWN.match(name))
        for name in ("shared", "share-x", "my-shared-x"):
            self.assertIsNotNone(OWN.match(name))

    def test_an_imported_archive_cannot_create_one(self):
        from wingsdesk.server import archive
        from wingsdesk.server.store import MessageStore
        with tempfile.TemporaryDirectory() as folder:
            source = MessageStore(f"{folder}/a.jsonl")
            # An archive from a version that still allowed such a name.
            with patch("wingsdesk.server.store.reserved_channel", return_value=False):
                for channel in ("shared-notes", "design"):
                    source.add("Asha", "hello", channel=channel)
            blob = archive.build_export(source, None, None, None)
            target, channels = MessageStore(f"{folder}/b.jsonl"), ["general"]
            archive.import_archive(blob, target, None, None, None, channels)
            self.assertEqual(channels, ["general", "design"])
            self.assertEqual({m["channel"] for m in target.get_recent(10)}, {"general", "design"})

    def test_the_guest_side_imports_nothing_from_the_local_server(self):
        tree = ast.parse((ROOT / "wingsdesk/sharing/guest.py").read_text("utf-8"))
        found = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        found |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual({n for n in found if n.startswith("wingsdesk")}, {"wingsdesk.team.credentials", "wingsdesk.sharing.network", "wingsdesk.sharing.reads", "wingsdesk.sharing.safe_db", "wingsdesk.sharing.tags", "wingsdesk.card_answer", "wingsdesk.channel_name", "wingsdesk.message_limits", "wingsdesk.reactions", "wingsdesk.usernames"})
        for part in ("sharing/tags", "sharing/safe_db", "card_answer", "channel_name"):
            text = (ROOT / f"wingsdesk/{part}.py").read_text("utf-8")
            self.assertNotIn("import wingsdesk", text)
            self.assertNotIn("from wingsdesk", text)


if __name__ == "__main__":
    unittest.main()
