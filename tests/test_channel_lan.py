"""Real TLS sockets restricted to loopback. No multicast or external network traffic."""

import asyncio
import dataclasses
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock, Mock

from fastapi import HTTPException

from wingsdesk.server.store import MessageStore
from wingsdesk.sharing import network
from wingsdesk.sharing.guest import Guest, SharedError, Link, Refused, parse_invite
from wingsdesk.sharing.host import Host, InviteOptions
from wingsdesk.sharing.lan import identity


class Channels(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ips = ["127.0.0.1"]
        self.enterContext(
            patch.multiple(
                network,
                private=lambda ip: ip in ("127.0.0.1", "127.0.0.2"),
                interfaces=lambda: self.ips,
                hostname=lambda: "",
                discover=lambda name: [],
            )
        )
        self.enterContext(patch("wingsdesk.sharing.lan.advertise", return_value=None))
        self.host = Host(
            self.home,
            MessageStore(str(self.home / "log")),
            dict(channels=["alpha", "beta"], username="Alice"),
            set,
        )
        self.addAsyncCleanup(self.host.close)
        self.guest = Guest(self.home / "guest", AsyncMock(), vault=Mock())
        self.addAsyncCleanup(self.guest.close)

    async def invite(self, channel="alpha", uses=1):
        return (await self.host.lan.invite(channel, InviteOptions(uses=uses)))["invite"]

    async def test_no_network_and_missing_dependency(self):
        from fastapi import HTTPException

        with patch.object(network, "interfaces", side_effect=ModuleNotFoundError("ifaddr")):
            with self.assertRaises(HTTPException) as problem:
                await self.invite()
            self.assertEqual(problem.exception.status_code, 503)
            self.assertIn("update", problem.exception.detail)
        self.ips.clear()
        with self.assertRaises(HTTPException) as problem:
            await self.invite()
        self.assertEqual(problem.exception.status_code, 503)
        self.assertFalse(self.host.lan.needed())
        self.assertFalse(self.host.rooms)

    async def test_secondary_interface_does_not_restart_listener(self):
        code = await self.invite()
        current = self.host.lan.task
        self.ips.append("127.0.0.2")
        await self.host.lan.ensure()
        self.assertIs(self.host.lan.task, current)
        self.assertEqual((await self.guest.preview(code))["channel"], "alpha")

    async def test_code_and_restart(self):
        code = await self.invite()
        self.assertRegex(code, r"^WD1_[a-zA-Z0-9_-]+$")
        dest, secret = network.Destination.decode(code)
        self.assertNotIn(secret, code)
        self.assertNotIn(dest.pin, code)
        self.assertNotIn("127.0.0.1", code)
        self.assertNotIn(secret, parse_invite(code)[0])
        for bad in [
            code[:-2],
            code + "A",
            code.replace("WD1_", "WD2_"),
            code[:15] + "!" + code[16:],
            code * 20,
        ]:
            with self.assertRaises(SharedError):
                parse_invite(bad)
        async with self.host.lan.lock:
            await self.host.lan.stop()
            await self.host.lan.ensure()
        again, _ = network.Destination.decode(await self.invite())
        self.assertEqual(dest, again)
        self.assertEqual((await self.guest.preview(code))["channel"], "alpha")

    async def test_issue_and_cancel(self):
        code = await self.invite()
        ticket = self.host.invites("alpha")["invites"][0]
        self.host.cancel("alpha", ticket["id"])
        self.assertFalse(self.host.lan.needed())
        with self.assertRaises(SharedError) as error:
            await self.guest.preview(code)
        self.assertIn(error.exception.status, (410, 502))

    async def test_parallel_members(self):
        invite = await self.invite(uses=50)
        url, secret = parse_invite(invite)
        links = [Link(url) for _ in range(50)]

        async def exercise(i, link):
            data = await link.call("POST", "/join", dict(invite=secret, name=f"member{i}"))
            link._token = data["token"]
            msg = await link.call("POST", "/messages", dict(client_id="first", text=f"hello{i}"))
            duplicate = await link.call("POST", "/messages", dict(client_id="first", text=f"hello{i}"))
            self.assertEqual(msg, duplicate)
            return data["member_id"]

        try:
            ids = await asyncio.gather(*(exercise(i, l) for i, l in enumerate(links)))
            self.assertEqual(len(set(ids)), 50)
            results = await asyncio.gather(*(l.call("GET", "/sync") for l in links))
            for result in results:
                self.assertEqual(len(result["members"]), 51)
                self.assertEqual(
                    {m["text"] for m in result["messages"] if m["kind"] == "person"},
                    {f"hello{i}" for i in range(50)},
                )
        finally:
            await asyncio.gather(*(l.client.aclose() for l in links))

    async def test_the_only_member_hears_of_the_removal(self):
        """The network port stays open long enough for the guest's second question, also without any member left."""
        key = (await self.guest.join(await self.invite(), "Bob"))["channel"]["key"]
        bob = self.guest.get(key)
        async with asyncio.timeout(10):
            while bob.status != "live":
                await asyncio.sleep(.02)
            self.host.revoke("alpha", bob.member_id, cancel_invites=True)
            while bob.doubt is None:
                await asyncio.sleep(.01)
            async with self.host.lan.lock:  # what the monitor does every five seconds
                if not self.host.lan.needed():
                    await self.host.lan.stop()
            while bob.status != "removed":
                await asyncio.sleep(.02)
        self.host.lan.until = 0
        self.assertFalse(self.host.lan.needed(), "after that it closes")

    async def test_route_change(self):
        invite = await self.invite()
        url, secret = parse_invite(invite)
        link = Link(url)
        self.addAsyncCleanup(link.client.aclose)
        data = await link.call("POST", "/join", dict(invite=secret, name="GuestA"))
        link._token = data["token"]
        previous = self.host.lan.route
        self.ips[:] = ["127.0.0.2"]
        with self.assertNoLogs("uvicorn.error", level="ERROR"):
            async with self.host.lan.lock:
                await self.host.lan.ensure()
        self.assertEqual(previous.port, self.host.lan.route.port)
        with patch.object(network, "discover", return_value=[self.host.lan.route]):
            await link.network.aclose()
            result = await link.call("GET", "/sync")
        self.assertEqual(result["channel_id"], data["channel_id"])
        self.assertEqual(link.network.last.ip, "127.0.0.2")

    async def test_join(self):
        invite = await self.invite()
        self.assertEqual((await self.guest.preview(invite))["channel"], "alpha")
        key = (await self.guest.join(invite, "Asha"))["channel"]["key"]
        m = self.guest.get(key)
        await asyncio.wait_for(m.ready.wait(), 5)
        self.assertEqual(m.status, "live")
        with self.assertRaises(SharedError) as error:
            await self.guest.preview(invite)
        self.assertEqual(error.exception.status, 410)
        msg = await self.guest.post(key, "hello", "one")
        self.assertEqual(msg["message"]["sender"], "Asha")
        old = m.member_id
        with self.assertRaises(SharedError):
            await self.guest.reconnect(key, await self.invite("beta"))
        await self.guest.reconnect(key, await self.invite())
        self.assertEqual(old, m.member_id)
        self.host.revoke("alpha", old)
        with self.assertRaises(Refused):
            await m.link.call("GET", "/sync")

    async def test_wrong_pin(self):
        dest, secret = network.Destination.decode(await self.invite())
        wrong = dataclasses.replace(dest, pin="0" * 64)
        with patch.object(self.host, "preview", side_effect=AssertionError) as check:
            with self.assertRaises(SharedError) as issue:
                await self.guest.preview(wrong.encode(secret))
            self.assertEqual(issue.exception.more["reason"], "identity")
            check.assert_not_called()
        self.assertTrue(await self.guest.preview(dest.encode(secret)))


    async def reported(self, kind):
        for _ in range(200):
            if (self.host.lan.problem or {}).get("kind") == kind and (kind or self.host.lan.route):
                return
            await asyncio.sleep(.05)
        self.fail(f"{self.host.lan.problem} instead of {kind}")

    async def test_damaged_security_file_is_told_and_heals_with_a_copy(self):
        await self.guest.join(await self.invite(), "Asha")
        path = self.home / "network" / "channel.pem"
        good, pin = path.read_bytes(), self.host.lan.pin
        told = self.host.policy.changed = Mock()
        await self.host.lan.close()
        other = self.home / "other"
        identity(other)
        key = (other / "channel.pem").read_bytes().split(b"-----BEGIN CERTIFICATE")[0]
        for bad in (b"", b"x" * 900, good[:300], good[good.index(b"-----BEGIN CERTIFICATE"):], key + good[good.index(b"-----BEGIN CERTIFICATE"):]):
            path.write_bytes(bad)
            await self.host.lan.start()
            await self.reported("identity")
            self.assertEqual(self.host.lan.problem["file"], str(path))
            self.assertEqual(path.read_bytes(), bad, "never replaced without asking")
            with self.assertRaises(HTTPException) as refused:
                await self.invite()
            self.assertIn("damaged", refused.exception.detail)
            path.write_bytes(good)
            await self.reported(None)
            self.assertEqual(self.host.lan.pin, pin)
            await self.host.lan.close()
        told.assert_called_with("alpha")

    async def test_new_security_file(self):
        await self.guest.join(await self.invite(), "Asha")
        path, pin = self.home / "network" / "channel.pem", self.host.lan.pin
        await self.host.lan.renew()
        self.assertEqual(identity(path.parent)[1], pin, "a good file is not replaced")
        await self.host.lan.close()
        path.write_bytes(b"damaged")
        await self.host.lan.start()
        await self.reported("identity")
        await self.host.lan.renew()
        await self.reported(None)
        self.assertEqual([p.read_bytes() for p in path.parent.glob("channel.pem.damaged-*")], [b"damaged"])
        code = await self.invite()
        self.assertNotEqual(self.host.lan.pin, pin)
        self.assertEqual((await self.guest.preview(code))["channel"], "alpha")

    async def test_port_used_by_another_program(self):
        await self.guest.join(await self.invite(), "Asha")
        port = self.host.lan.route.port
        await self.host.lan.close()
        with socket.socket() as other:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            other.bind(("127.0.0.1", port))
            other.listen()
            await self.host.lan.start()
            await asyncio.sleep(2)
            self.assertIsNone(self.host.lan.problem, "not at once: a restart needs the port for a moment")
            for _ in range(15):
                await asyncio.sleep(1)
                if self.host.lan.problem:
                    break
            self.assertEqual(self.host.lan.problem, dict(kind="port", port=port))
        await self.reported(None)


class Addresses(unittest.TestCase):
    def test_private(self):
        for value in (
            "localhost",
            "127.0.0.1",
            "0.0.0.0",
            "169.254.1.2",
            "8.8.8.8",
            "172.32.0.1",
            "::1",
            None,
            1,
        ):
            self.assertFalse(network.private(value))
        for value in ("192.168.2.1", "10.0.0.1", "172.31.255.1"):
            self.assertTrue(network.private(value))


class Closing(unittest.IsolatedAsyncioTestCase):
    async def test_a_host_that_closes_does_not_say_removed(self):
        """Its list of addresses is empty by then. A 403 would end the membership on the other side."""
        from unittest.mock import Mock
        import httpx
        from wingsdesk.sharing.host import guest_app
        host = Mock()
        host.lan.routes = ()
        io = httpx.ASGITransport(app=guest_app(host, Mock()), client=("192.168.1.5", 5000))
        async with httpx.AsyncClient(transport=io, base_url="https://192.168.1.4:8311") as client:
            self.assertEqual((await client.get("/sync")).status_code, 503)
