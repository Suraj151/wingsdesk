"""The owner deletes a team channel. Who hears it, whoever is away, wherever they are and whoever comes back first?

One owner and three members with real TLS on loopback. A "network" is a loopback address: computers in different ones don't
reach each other. A pick of the ways runs always, all of them with WD_ALL_WAYS=1 (WD_PART=2/8: the second of eight parts).
"""
import asyncio
import contextlib
import itertools
import os
from pathlib import Path
import random
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from wingsdesk.server.store import MessageStore
from wingsdesk.sharing import guest as guest_module, network
from wingsdesk.sharing.guest import Guest, SharedError
from wingsdesk.sharing.host import Host, InviteOptions, digest

NET = f"127.{os.getpid() % 250 + 1}.0"      # its own for each run, so several can run beside each other
IPS = {"office": NET + ".1", "home": NET + ".2", "office, new address": NET + ".3", "none": None}
WHERE = ("here", "closed", "elsewhere")
WAYS = dict(
    members=list(itertools.combinations_with_replacement(WHERE, 3)),
    owner=("stays", "closes", "leaves and returns", "gets a new address", "deletes without a network"),
    back=("owner first", "members first", "together", "one never", "one much later", "short visits"),
    what=("deleted", "one removed before", "one left alone before"),
    again=("never", "before", "after"),
    other=(False, True),
    days=(0, 400),
)


class Vault:
    kept = {}

    def __init__(self, key):
        self.key = key

    def save(self, url, token):
        self.kept[self.key] = dict(url=url, token=token)

    def read(self):
        return self.kept.get(self.key)

    def clear(self):
        self.kept.pop(self.key, None)


class Member:
    def __init__(self, world, name):
        self.world, self.name, self.net, self.guest = world, name, "office", None

    async def open(self):
        self.guest = Guest(self.world.home / self.name, AsyncMock(), vault=Vault)
        await self.guest.open()

    async def close(self):
        if self.guest:
            guest, self.guest = self.guest, None
            await guest.close()

    async def move(self, net):
        self.net = net
        for one in self.guest.all.values() if self.guest else ():
            await one.link.network.aclose()
            one.link.network.current = None
            one.wake.set()

    def row(self, key):
        return self.guest.all.get(key)


class World:
    """The owner's computer, the members' and what lies between them."""

    def __init__(self, home):
        self.home, self.net, self.host = home, "office", None
        self.members = [Member(self, name) for name in ("ben", "cy", "dee")]
        self.settings = dict(channels=["alpha", "beta"], username="Asha")

    def between(self, guest):
        member = next((m for m in self.members if m.guest is guest), None)
        return bool(member and self.host and IPS[self.net] and self.net.split(",")[0] == member.net)

    async def open(self):
        self.host = Host(self.home / "owner", MessageStore(str(self.home / "log")), self.settings, set)
        await self.host.lan.start()

    async def close(self):
        if self.host:
            host, self.host = self.host, None
            await host.close()

    async def look(self):
        """What the monitor does every five seconds."""
        lan = self.host and self.host.lan
        if lan and (lan.needed() or lan.task):
            async with lan.lock:
                if not lan.needed():
                    await lan.stop()
                else:
                    with contextlib.suppress(Exception):
                        await lan.ensure()

    async def join(self, member, channel):
        code = (await self.host.lan.invite(channel, InviteOptions(uses=1)))["invite"]
        return (await member.guest.join(code, member.name))["channel"]["key"]


class Ways(unittest.IsolatedAsyncioTestCase):
    async def until(self, world, found, what, seconds=25):
        end = time.monotonic() + seconds
        while not found():
            if time.monotonic() > end:
                self.fail(f"waited too long: {what}")
            await world.look()
            await asyncio.sleep(.03)

    @contextlib.asynccontextmanager
    async def world(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            world = World(Path(folder))
            (world.home / "owner").mkdir()
            Vault.kept.clear()
            connect, link = network.PinnedTransport.connect, guest_module.Link

            async def reach(transport):
                owner = next((m.guest for m in world.members if m.guest and any(
                    one.link.network is transport for one in m.guest.all.values())), None)
                if not (world.between(owner) if owner else transport in world.asking):
                    import httpx
                    raise httpx.ConnectError("Another network")
                return await connect(transport)

            def made(*a, **k):
                one = link(*a, **k)
                world.asking.add(one.network)   # joining and leaving use a connection of their own; only done where it is allowed
                return one
            world.asking = set()
            with (patch.multiple(network, private=lambda ip: ip == "127.0.0.1" or ip is not None and ip in IPS.values(), hostname=lambda: "",
                                 interfaces=lambda: [IPS[world.net]] if IPS[world.net] else [],
                                 discover=lambda name: [world.host.lan.route] if world.host and world.host.lan.route else []),
                  patch("wingsdesk.sharing.lan.advertise", return_value=None), patch.object(network.PinnedTransport, "connect", reach),
                  patch.object(guest_module, "Link", made), patch.object(guest_module, "SURE", .15),
                  patch.object(guest_module, "retry_wait", lambda delay, gone: .1)):
                try:
                    await world.open()
                    yield world
                finally:
                    for member in world.members:
                        await member.close()
                    await world.close()

    async def way(self, members, owner, back, what, again, other, days):
        async with self.world() as w:
            old, beta = {}, {}
            for m in w.members:
                await m.open()
                old[m] = await w.join(m, "alpha")
                if other:
                    beta[m] = await w.join(m, "beta")
            await self.until(w, lambda: all(one.status == "live" for m in w.members for one in m.guest.all.values()), "all are in")
            await w.members[0].guest.post(old[w.members[0]], "THE OLD PLAN", "one")
            await self.until(w, lambda: all(m.row(old[m]).messages for m in w.members), "all read it")
            told, gone = {m: "deleted" for m in w.members}, set()

            # Before: where everybody is.
            for m, where in zip(w.members, members):
                if where == "closed":
                    await m.close()
                elif where == "elsewhere":
                    await m.move("home")
            last = w.members[2]
            if what == "one removed before":
                w.host.revoke("alpha", self.ids(w)["dee"], cancel_invites=True)
                told[last] = "removed"
            elif what == "one left alone before":
                net, w.net = w.net, "none"
                if not last.guest:
                    await last.open()
                await last.move(last.net)
                with self.assertRaises(SharedError):
                    await last.guest.leave(old[last])
                await last.guest.leave(old[last], forget=True)
                gone.add(last)
                w.net = net

            # The owner deletes.
            if owner == "deletes without a network":
                w.net = "none"
                await w.look()
            w.host.delete("alpha")
            if owner == "closes":
                await w.close()
            elif owner == "leaves and returns":
                w.net = "home"      # who is there meets the owner now
                await w.look()
                await asyncio.sleep(.2)
            if days:
                was_closed = not w.host
                if was_closed:
                    await w.open()
                with w.host.db:
                    w.host.db.execute("UPDATE ended SET at=at-?", (days * 86400,))
                if was_closed:
                    await w.close()

            # And later: who comes back, and in which order.
            async def owner_back():
                w.net = "office, new address" if owner == "gets a new address" else "office"
                if not w.host:
                    await w.open()
                await w.look()

            async def member_back(m):
                await m.move("office")
                if not m.guest:
                    await m.open()
            fresh = None
            returning = list(w.members)
            never = None
            if back in ("one never", "one much later"):
                never = returning.pop(0)
                if never.guest and members[0] == "here":
                    returning.insert(0, never)      # it never went away
                    never = None
            if again == "before":
                await owner_back()
                fresh = await self.fresh(w)
            if back == "members first":
                await asyncio.gather(*(member_back(m) for m in returning))
                await asyncio.sleep(.15)
                await owner_back()
            elif back == "together":
                await asyncio.gather(owner_back(), *(member_back(m) for m in returning))
            elif back == "short visits":
                # WingsDesk is opened for a moment only, on either side, again and again: at any step of the exchange.
                chance = random.Random(repr((members, owner, what, again, other, days)))
                for _ in range(3):
                    await owner_back()
                    await asyncio.gather(*(member_back(m) for m in returning))
                    await asyncio.sleep(chance.random() * .5)
                    for m in returning:
                        if chance.random() < .6:
                            await m.close()
                    if chance.random() < .5:
                        await w.close()
                await owner_back()
                await asyncio.gather(*(member_back(m) for m in returning))
            else:
                await owner_back()
                for m in returning:
                    await member_back(m)

            await self.hear(w, returning, old, told, gone)
            if never and never not in gone:
                if never.guest:
                    one = never.row(old[never])
                    self.assertFalse(never.net == "office" and one.status == "live")
                if back == "one much later":
                    await w.close()     # both were off in between
                    await w.open()
                    await member_back(never)
                    await self.hear(w, [never], old, told, gone)
                else:
                    if not never.guest:
                        await never.open()
                    if never.net == "home" or never.row(old[never]).status != "removed":
                        with contextlib.suppress(SharedError):
                            await never.guest.leave(old[never])
                        if old[never] in never.guest.all:
                            await never.guest.leave(old[never], forget=True)
                    self.assertNotIn(old[never], never.guest.all, "off the list, although the owner never answered")
            if again == "after":
                fresh = await self.fresh(w)

            # What must be true whatever happened.
            if fresh:
                member, key = fresh
                await self.until(w, lambda: member.row(key) and member.row(key).status == "live", "the new channel works")
                self.assertEqual(self.names(w, "alpha"), {"eve"}, "nobody is taken into the new channel")
            else:
                self.assertNotIn("alpha", w.host.rooms)
            if other:
                for m in returning:
                    await self.until(w, lambda: m.row(beta[m]).status == "live", f"{m.name}'s other channel works")
                self.assertEqual(self.names(w, "beta"), {"ben", "cy", "dee"})
            waiting = {row[0] for row in w.host.db.execute("SELECT hash FROM ended WHERE NOT told")}
            if not never and not gone:
                await self.until(w, lambda: not w.host.one("SELECT 1 FROM ended WHERE NOT told"), f"every receipt arrived ({len(waiting)} open)")
                if not fresh and not other:
                    w.host.lan.until = 0
                    self.assertFalse(w.host.lan.needed(), "nobody is waited for, so the port closes")
            for m in returning:     # taken off the list, and it stays off
                if m not in gone:
                    await m.guest.leave(old[m], forget=True)
                await m.close()
                await m.open()
                self.assertNotIn(old[m], m.guest.all)

    def names(self, w, channel):
        return set(w.host.member_names(channel).values())

    def ids(self, w):
        return {name: key for key, name in w.host.member_names("alpha").items()}

    async def fresh(self, w):
        """Somebody new in a new channel of the same name."""
        eve = next((m for m in w.members if m.name == "eve"), None)
        if not eve:
            eve = Member(w, "eve")
            w.members.append(eve)
            await eve.open()
        key = await w.join(eve, "alpha")
        return eve, key

    async def hear(self, w, people, old, told, gone):
        for m in people:
            if m in gone:
                self.assertNotIn(old[m], m.guest.all, "who left does not get it back")
                continue
            await self.until(w, lambda: m.row(old[m]).status == "removed", f"{m.name} hears it")
            one = m.row(old[m])
            self.assertEqual((one.ended, len(one.messages)), (told[m], 0), m.name)
            # The receipt arrived. The answer to it can be lost when somebody closes WingsDesk: then the member doesn't know that.
            await self.until(w, lambda: one.heard or not w.host.one(
                "SELECT 1 FROM ended WHERE hash=? AND NOT told", digest(one.link._token)), f"{m.name}'s receipt")

    async def test_ways(self):
        every = [dict(zip(WAYS, values)) for values in itertools.product(*WAYS.values())]
        if os.environ.get("WD_ALL_WAYS"):
            part, parts = map(int, os.environ.get("WD_PART", "1/1").split("/"))
            random.Random(1).shuffle(every)
            chosen = every[part - 1::parts][:int(os.environ.get("WD_MOST", len(every)))]
        else:
            # Twenty that bring together as many different pairs of circumstances as possible.
            chosen, left = [], {p for one in every for p in itertools.combinations(one.items(), 2)}
            pool = random.Random(7).sample(every, 900)
            while len(chosen) < 20:
                best = max(pool, key=lambda one: len(left & set(itertools.combinations(one.items(), 2))))
                left -= set(itertools.combinations(best.items(), 2))
                chosen.append(best)
        failed, began = 0, time.monotonic()
        for number, one in enumerate(chosen, 1):
            with self.subTest(**one):
                try:
                    async with asyncio.timeout(90):
                        await self.way(**one)
                except BaseException as error:
                    failed += 1
                    if os.environ.get("WD_ALL_WAYS"):
                        print("FAILED", one, type(error).__name__, str(error)[:200], flush=True)
                    raise
            if os.environ.get("WD_ALL_WAYS") and number % 25 == 0:
                print(f"{number} of {len(chosen)}, failed {failed}, {time.monotonic() - began:.0f} s", flush=True)


if __name__ == "__main__":
    unittest.main()
