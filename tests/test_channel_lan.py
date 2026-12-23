"""Real TLS sockets restricted to loopback. No multicast or external network traffic."""

import asyncio
import dataclasses
import errno
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock, Mock

from fastapi import HTTPException

from wingsdesk.server.store import MessageStore
from wingsdesk.sharing import network
from wingsdesk.sharing.guest import Guest, SharedError, Link, Offline, Refused, parse_invite
from wingsdesk.sharing.host import Host, InviteOptions
from wingsdesk.sharing.lan import identity

from tests.test_channel_delete_ways import Vault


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
        # A port of its own, chosen by the system, as if saved by an earlier start: the fixed range from 8311 is shared
        # with every other WingsDesk on this computer, which could take the port while the test closes and opens it again.
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.host.db.execute("INSERT INTO lan_listener VALUES(?,?)", (port, "0" * 32))
        self.host.db.commit()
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
            while not bob.heard:  # its receipt has arrived
                await asyncio.sleep(.02)
        self.assertEqual(bob.status, "removed")
        self.host.lan.until = 0
        self.assertFalse(self.host.lan.needed(), "after that it closes")

    async def joined(self, name="Bob", channel="alpha"):
        member = self.guest.get((await self.guest.join(await self.invite(channel), name))["channel"]["key"])
        await self.until(lambda: member.status == "live")
        return member

    async def until(self, found):
        async with asyncio.timeout(15):
            while not found():
                await asyncio.sleep(.02)

    async def look(self):
        """What the monitor does every five seconds."""
        async with self.host.lan.lock:
            if not self.host.lan.needed():
                await self.host.lan.stop()

    async def test_members_hear_that_the_only_channel_was_deleted(self):
        bob = await self.joined()
        self.host.delete("alpha")
        await self.look()
        await self.until(lambda: bob.status == "removed")
        self.assertEqual((bob.ended, bob.public()["deleted"], len(bob.messages)), ("deleted", True, 0))
        await self.until(lambda: bob.heard)
        self.host.lan.until = 0
        self.assertFalse(self.host.lan.needed(), "everyone knows it, so the port closes")

    async def test_a_member_who_was_away_hears_it_after_both_restarted(self):
        bob = await self.joined()
        await self.guest.close()
        self.host.delete("alpha")
        self.host.lan.until = 0
        self.assertTrue(self.host.lan.needed(), "Bob does not know it yet")
        await self.host.close()
        self.host = Host(self.home, MessageStore(str(self.home / "log")), dict(channels=["beta"], username="Alice"), set)
        self.addAsyncCleanup(self.host.close)
        await self.host.lan.start()
        for days, heard in ((400, True), (331, False)):
            with self.subTest(days=days):
                with self.host.db:
                    self.host.db.execute("UPDATE ended SET told=0, at=at-?", (days * 86400,))
                self.assertEqual(self.host.lan.needed(), heard)
        with self.host.db:
            self.host.db.execute("UPDATE ended SET at=at+731*86400")
        bob.guest.closed = False
        bob.link = Link(bob.link.url, bob.link._token)
        self.addAsyncCleanup(bob.link.client.aclose)
        bob.status, bob.last = "connecting", None
        bob.start()
        self.addAsyncCleanup(bob.stop)
        await self.until(lambda: bob.status == "removed")
        self.assertEqual(bob.ended, "deleted")

    async def test_a_removed_member_who_was_away_is_not_told_deleted(self):
        bob = await self.joined()
        await bob.stop()
        self.host.revoke("alpha", bob.member_id, cancel_invites=True)
        self.host.lan.until = 0
        await self.look()
        bob.start()
        await self.until(lambda: bob.status == "removed")
        self.assertEqual((bob.ended, bob.public()["deleted"]), ("removed", False))

    async def test_who_left_by_themselves_is_not_waited_for(self):
        bob = await self.joined()
        await self.guest.leave(bob.key)
        self.host.lan.until = 0
        self.assertFalse(self.host.lan.needed())
        cy = await self.joined("Cy")
        await cy.stop()
        self.host.delete("alpha")
        with self.assertRaises(Refused):
            await cy.link.call("POST", "/leave", {})
        self.host.lan.until = 0
        self.assertFalse(self.host.lan.needed(), "taken off the list, so there is nothing left to tell")

    async def test_a_new_channel_of_the_same_name_is_another_one(self):
        old = await self.joined()
        await old.stop()
        self.host.delete("alpha")
        new = await self.joined()
        old.start()
        await self.until(lambda: old.status == "removed")
        self.assertEqual((old.ended, new.status, new.ended), ("deleted", "live", None))
        self.assertNotEqual(old.channel_id, new.channel_id)
        self.assertEqual(old.channel, new.channel)
        await self.until(lambda: {row["key"]: row.get("ended") for row in self.guest.read_index()} == {old.key: "deleted", new.key: None})

    async def reopened(self):
        """The member closes WingsDesk and opens it again."""
        await self.guest.close()
        self.guest = Guest(self.home / "guest", AsyncMock(), vault=Vault)
        self.addAsyncCleanup(self.guest.close)
        await self.guest.open()
        return self.guest

    async def test_closing_while_the_list_is_saved_does_not_empty_it(self):
        bob = await self.joined()
        await self.guest.writing.acquire()     # a slow disk
        saving = asyncio.create_task(self.guest.save_index())
        await asyncio.sleep(.02)
        closing = asyncio.create_task(self.guest.close())
        await asyncio.sleep(.1)
        self.guest.writing.release()
        await asyncio.gather(saving, closing)
        self.assertEqual([row["key"] for row in self.guest.read_index()], [bob.key])

    async def test_a_full_disk_is_told(self):
        self.guest.vault = Vault
        full = patch.object(self.guest, "write_index", side_effect=OSError(errno.ENOSPC, "No space"))
        with full:
            answer = await self.guest.join(await self.invite(), "Bob")
        self.assertFalse(answer["saved"], "the person must know that it may be gone after closing")
        key = answer["channel"]["key"]
        self.assertTrue(await self.guest.save_index(), "there is space again")
        self.assertIn(key, (await self.reopened()).all)
        with patch.object(self.guest, "write_index", side_effect=OSError(errno.ENOSPC, "No space")), \
                patch.object(Vault, "clear", side_effect=OSError(errno.EROFS, "Read only")):
            with self.assertRaises(SharedError) as told:
                await self.guest.leave(key)
        self.assertIn("disk space", str(told.exception))
        self.assertEqual((self.guest.get(key).status, self.host.member_names("alpha")), ("removed", {}))
        await self.guest.leave(key)     # the second try, with space
        self.assertNotIn(key, (await self.reopened()).all)

    async def test_the_answer_to_the_receipt_is_lost(self):
        """The host has saved the receipt, but nobody hears that: both close at that moment, and the host gets a new address."""
        self.guest.vault = Vault
        bob = await self.joined()
        call, lost = Link.call, asyncio.Event()

        async def cut(link, method, route, *more, **options):
            answer = await call(link, method, route, *more, **options)
            if route == "/heard":
                lost.set()
                raise Offline
            return answer
        with patch.object(Link, "call", cut):
            self.host.delete("alpha")
            await asyncio.wait_for(lost.wait(), 15)
            await self.guest.close()
        self.assertEqual(self.host.one("SELECT told FROM ended")[0], 1)
        self.assertEqual([(r["ended"], r["heard"]) for r in self.guest.read_index()], [("deleted", False)])
        await self.host.close()
        self.ips[:] = ["127.0.0.2"]
        self.host = Host(self.home, MessageStore(str(self.home / "log")), dict(channels=["alpha", "beta"], username="Alice"), set)
        self.addAsyncCleanup(self.host.close)
        await self.host.lan.start()
        self.assertFalse(self.host.lan.needed(), "it waits for nobody, so its port stays closed")
        with patch("wingsdesk.sharing.guest.retry_wait", return_value=.05):
            again = (await self.reopened()).get(bob.key)
            await asyncio.sleep(.3)
            self.assertEqual((again.status, again.ended, again.heard), ("removed", "deleted", False))
            await self.joined("Cy", "beta")     # another channel opens the port, at the new address
            with patch.object(network, "discover", return_value=[self.host.lan.route]):
                await self.until(lambda: again.heard)
        await asyncio.wait_for(again.task, 5)   # it stops asking
        self.assertEqual(again.ended, "deleted")
        self.assertTrue(self.guest.read_index()[0]["heard"], "and never again, also after a restart")

    async def test_leaving_without_the_host_and_without_space_changes_nothing(self):
        self.guest.vault = Vault
        bob = await self.joined()
        offline = patch.object(bob.link, "call", side_effect=Offline)
        with offline, patch.object(self.guest, "write_index", side_effect=OSError(errno.ENOSPC, "No space")), \
                patch.object(Vault, "clear", side_effect=OSError(errno.EROFS, "Read only")):
            with self.assertRaises(SharedError) as told:
                await self.guest.leave(bob.key, forget=True)
            self.assertIn("nothing has changed", str(told.exception))
        await self.until(lambda: self.guest.get(bob.key).status == "live")
        self.assertEqual(self.host.member_names("alpha"), {bob.member_id: "Bob"})
        again = (await self.reopened()).get(bob.key)
        await self.until(lambda: again.status == "live")

    async def test_the_receipt_goes_out_after_saving_and_until_it_arrives(self):
        self.guest.vault = Vault
        bob = await self.joined()
        told = lambda: self.host.one("SELECT told FROM ended")[0]
        with patch.object(self.guest, "write_index", side_effect=OSError(errno.ENOSPC, "No space")) as tried:
            self.host.delete("alpha")
            await self.until(lambda: bob.ended and tried.call_count > 2)
            self.assertFalse(told() or bob.heard)
            await self.guest.close()
        # Nothing was saved, so after opening again it asks from the start.
        again = (await self.reopened()).get(bob.key)
        await self.until(lambda: again.heard and told())
        self.assertEqual(again.ended, "deleted")

    async def test_an_unknown_key_learns_nothing(self):
        await self.joined()
        other = Link(self.guest.all[next(iter(self.guest.all))].link.url, "x" * 43)
        self.addAsyncCleanup(other.client.aclose)
        self.host.delete("alpha")
        with self.assertRaises(Refused) as answer:
            await other.call("GET", "/sync")
        self.assertEqual(answer.exception.status, 403)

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


    # A connection whose TLS handshake never finishes (a port scan, a computer that went away) made every stop of the
    # listener wait uvicorn's graceful 2 s, and the lock with it. Found on 23 Dec 2026 with the nearby switch.
    async def silent(self):
        route = self.host.lan.route
        reader, writer = await asyncio.open_connection(route.ip, route.port)
        self.addCleanup(writer.close)
        await asyncio.sleep(.05)

    async def quickly(self, work, most=1):
        started = asyncio.get_running_loop().time()
        result = await work
        took = asyncio.get_running_loop().time() - started
        self.assertLess(took, most, f"took {took:.2f} s")
        return result

    def closed(self, route):
        with socket.socket() as s:
            return s.connect_ex((route.ip, route.port)) != 0

    async def test_a_silent_connection_does_not_hold_a_network_change(self):
        code = await self.invite()
        await self.silent()
        self.ips[:] = ["127.0.0.2"]
        async with self.host.lan.lock:
            await self.quickly(self.host.lan.ensure())
        self.assertEqual(self.host.lan.route.ip, "127.0.0.2")
        self.assertTrue(self.closed(network.Direct("127.0.0.1", self.host.lan.route.port)))
        with patch.object(network, "discover", return_value=[self.host.lan.route]):
            self.assertEqual((await self.guest.preview(code))["channel"], "alpha")

    async def test_a_silent_connection_does_not_hold_closing(self):
        await self.invite()
        route = self.host.lan.route
        await self.silent()
        await self.quickly(self.host.lan.close())
        self.assertTrue(self.closed(route))
        from wingsdesk.sharing import host
        self.assertEqual(host.LINGERING, set(), "nothing is left running")

    async def test_a_silent_connection_does_not_hold_sharing_off_and_on(self):
        code = await self.invite()
        route = self.host.lan.route
        await self.silent()
        self.host.cancel("alpha", self.host.invites("alpha")["invites"][0]["id"])   # nothing is shared any more
        await self.quickly(self.look())             # what the monitor does: nothing to share, so the port closes
        self.assertTrue(self.closed(route))
        again = await self.quickly(self.invite())   # and shares again on the same port
        self.assertEqual(self.host.lan.route.port, route.port)
        self.assertEqual((await self.guest.preview(again))["channel"], "alpha")
        with self.assertRaises(SharedError):
            await self.guest.preview(code)

    async def test_a_silent_connection_does_not_hold_a_member_who_joins_or_leaves(self):
        await self.invite("beta")
        await self.silent()
        bob = await self.quickly(self.joined(), 3)   # joins while the silent connection is open
        msg = await self.guest.post(bob.key, "hello", "one")
        self.assertEqual(msg["message"]["sender"], "Bob")
        route = self.host.lan.route
        self.host.revoke("alpha", bob.member_id, cancel_invites=True)
        for ticket in self.host.invites("beta")["invites"]:
            self.host.cancel("beta", ticket["id"])
        await self.until(lambda: bob.heard)
        self.host.lan.until = 0                       # the minute for the member's second question has passed
        await self.silent()
        await self.quickly(self.look())
        self.assertTrue(self.closed(route))
        self.assertIsNone(self.host.lan.task)

    async def test_stopped_while_the_listener_starts(self):
        """Closed while uvicorn was still starting: it skips its shutdown then. The port must be closed all the same,
        and the sockets only after the listener has stopped, or its shutdown fails on them."""
        from wingsdesk.sharing import host
        tasks, real_run, real_startup = [], host.Listener.run_on, host.Listener.startup

        def run_on(server, sockets):
            tasks.append(real_run(server, sockets))
            return tasks[-1]

        async def never_ready(server, sockets=None):
            await real_startup(server, sockets)
            server.started = False      # as if it were still starting
        with patch.object(host.Listener, "run_on", run_on), patch.object(host.Listener, "startup", never_ready):
            starting = asyncio.create_task(self.host.lan.ensure())
            await self.until(lambda: tasks)
            await asyncio.sleep(.1)
            starting.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await starting
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 5)
        self.assertIsNone(tasks[0].exception())
        self.assertIsNone(self.host.lan.task)
        self.assertTrue(self.closed(network.Direct("127.0.0.1", self.host.one("SELECT port FROM lan_listener")[0])))
        code = await self.invite()
        self.assertEqual((await self.guest.preview(code))["channel"], "alpha", "and it starts again")


    # Announcing on the network takes about 1.6 s and withdrawing 0.25 s (zeroconf). The monitor and the invitations held
    # the lock while the announcement was withdrawn; now a worker of its own follows the last wanted announcement.
    def slow_network(self, up=1.5, down=1.0):
        """`up` and `down`: how long announcing and withdrawing take. The lock may be held for at most half of `down`:
        code that withdraws under the lock holds it for all of `down`, or for what is left of `up` and then `down`."""
        import time as clock
        made = []
        self.up, self.down = up, down

        class Zc:
            def __init__(self, service, ips, port):
                if not isinstance(ips, list):   # as zeroconf: "choice must be a list or InterfaceChoice"
                    raise TypeError("interfaces must be a list")
                clock.sleep(up)
                self.ips, self.port, self.live = tuple(ips), port, True
                made.append(self)

            def close(self):
                clock.sleep(down)
                self.live = False

        self.enterContext(patch("wingsdesk.sharing.lan.advertise", Zc))
        return made

    async def announced(self):
        """Until the announcement on the network is the one that is wanted."""
        lan = self.host.lan
        await self.until(lambda: not lan.announcer or lan.ad and lan.ad[0] == lan.wanted_ad and not lan.ad_job
                         and not lan.ad_wake.is_set())

    def matches(self, made):
        """What is on the network is what the listener has: one announcement of its addresses, or none."""
        live, lan = [z for z in made if z.live], self.host.lan
        if lan.task:
            self.assertEqual([(z.ips, z.port) for z in live], [(tuple(r.ip for r in lan.routes), lan.route.port)])
        else:
            self.assertEqual(live, [])

    async def test_the_lock_is_not_held_while_announcing_or_withdrawing(self):
        made = self.slow_network()
        await self.quickly(self.invite(), self.up)
        async with self.host.lan.lock:
            await self.quickly(self.host.lan.stop(), self.down / 2)    # while it is still being announced
        await self.announced()
        self.matches(made)    # the monitor may have opened it again: the invitation is still there
        await self.quickly(self.invite(), self.up)
        await self.announced()
        async with self.host.lan.lock:
            await self.quickly(self.host.lan.stop(), self.down / 2)    # while it is withdrawn (1 s)
        await self.quickly(self.invite(), self.up)               # and on again
        await self.announced()
        self.matches(made)

    async def test_quick_network_changes_end_in_the_last_announcement(self):
        made = self.slow_network(.5, 1.0)
        await self.invite()
        await self.announced()
        for ips in (["127.0.0.2"], ["127.0.0.1", "127.0.0.2"], ["127.0.0.2"], ["127.0.0.1"], ["127.0.0.2"]):
            self.ips[:] = ips
            async with self.host.lan.lock:
                await self.quickly(self.host.lan.ensure(), self.down / 2)
            await asyncio.sleep(.05)
        await self.announced()
        self.matches(made)
        self.assertEqual(self.host.lan.route.ip, "127.0.0.2")
        self.assertLessEqual(len(made), 3, "changes made meanwhile are not announced one after another")

    async def test_sharing_off_while_it_is_announced(self):
        made = self.slow_network()
        code = await self.invite()
        self.host.cancel("alpha", self.host.invites("alpha")["invites"][0]["id"])
        await self.quickly(self.look(), self.down / 2)                 # what the monitor does
        await self.announced()
        self.assertEqual([z.live for z in made], [False])
        self.matches(made)
        with self.assertRaises(SharedError):
            await self.guest.preview(code)

    async def test_closing_while_it_is_announced(self):
        made = self.slow_network()
        await self.invite()
        await self.quickly(self.host.lan.close(), self.up + self.down + 1)
        self.assertEqual([z.live for z in made], [False], "nothing stays on the network")
        self.assertIsNone(self.host.lan.announcer)

    async def test_closing_does_not_wait_for_a_network_that_hangs(self):
        from wingsdesk.sharing import lan
        made = self.slow_network(2, .1)
        await self.invite()
        with patch.object(lan, "CLOSING", .3), self.assertLogs(lan.log, "WARNING"):
            await self.quickly(self.host.lan.close(), self.up / 2)
        # The announcement that was still being made is withdrawn as soon as it is there.
        await self.until(lambda: len(made) == 1 and not made[0].live)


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
            # The address has just changed and an old connection still asks: they are not removed either.
            host.lan.routes = (network.Direct("192.168.1.9", 8311),)
            self.assertEqual((await client.get("/sync")).status_code, 503)
