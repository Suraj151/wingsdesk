"""Inviting people on the network without a code. Real TLS between two computers' worth of code, on loopback; no multicast."""
import asyncio
import hashlib
import base64
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

from wingsdesk.server.store import MessageStore
from wingsdesk.sharing import nearby, network
from wingsdesk.sharing.guest import Guest, SharedError
from wingsdesk.sharing.host import Host, InviteOptions
from wingsdesk.sharing.nearby import Finder, Identity, Nearby, Peer, commitment, line, transcript

ME = "127.0.0.1"


def keep_looking(finder):
    while finder.wanted():
        time.sleep(.02)

REAL_BROWSE = nearby.browse


class Computer:
    """One person's app: the channels they host, those they joined, and the part under test."""

    def __init__(self, home, name):
        self.name = name
        self.host = Host(home, MessageStore(str(home / "log")), dict(channels=["general", "design", "other"], username=name), set)
        self.guest = Guest(home / "guest", AsyncMock(), vault=Mock())
        self.near = Nearby(home / "nearby", lambda: self.name, self.make, self.uses, self.host.cancel, self.guest.join, self.guest.name, visible=False,
                           members=self.host.member_names, joined=self.host.joined)

    async def make(self, channel, agents):
        return await self.host.lan.invite(channel, InviteOptions(uses=1, agents=agents))

    def uses(self, code):
        row = self.host.one("SELECT uses FROM invites WHERE public_id=?", code)
        return row[0] if row else None

    async def close(self):
        await self.near.close()
        await self.guest.close()
        await self.host.close()


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(nearby, "GROUP", ""))  # the network is faked here: the real app's own setting
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(network, private=lambda ip: ip == ME, interfaces=lambda: [ME], hostname=lambda: "", discover=lambda name: []))
        self.enterContext(patch("wingsdesk.sharing.lan.advertise", return_value=None))
        self.ads = []
        self.enterContext(patch.object(nearby, "advertise", lambda *a: self.ads.append(a)))
        self.enterContext(patch.object(nearby, "browse", keep_looking))
        self.asha, self.ben = await self.computer("asha"), await self.computer("ben")

    async def computer(self, name, folder=None):
        home = self.home / (folder or name)
        home.mkdir(exist_ok=True)
        one = Computer(home, name)
        self.addAsyncCleanup(one.close)
        return one

    async def until(self, what, seconds=8):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, "waited too long")
            await asyncio.sleep(.02)

    async def visible(self, one, device=""):
        await one.near.settings(True, device)
        await self.until(lambda: one.near.shown)

    def shows(self, looker, *people):
        """What multicast would have told."""
        looker.near.finder.look()
        for one in people:
            service, ips, port, about = next(a for a in reversed(self.ads) if a[3]["k"] == one.near.me.pin)
            looker.near.finder.seen(service, {k.encode(): v.encode() for k, v in about.items()}, ips, port)

    async def meet(self):
        await self.visible(self.ben, "laptop")
        self.shows(self.asha, self.ben)
        return self.asha.near.people()["people"][0]["id"]

    async def first(self):
        """An invitation that has arrived."""
        sent = await self.asha.near.invite(await self.meet(), "design", [])
        return sent, self.ben.near.state()["incoming"][0]


class FromTheStart(Base):
    """The owner's decision: everyone can be found once they chose a username, and can turn it off."""

    def fresh(self, name="asha", folder="new"):
        one = Nearby(self.home / folder, lambda: self.name, None, None, Mock(), None, None)
        self.name = name
        self.addAsyncCleanup(one.close)
        return one

    async def test_found_without_touching_a_setting(self):
        one = self.fresh()
        await one.start()
        await self.until(lambda: one.shown)
        self.assertEqual((self.ads[-1][3]["n"], one.state()["visible"], one.state()["problem"]), ("asha", True, None))

    async def test_not_before_a_username_is_chosen(self):
        one = self.fresh("user")
        await one.start()
        await self.until(lambda: one.state()["problem"])
        self.assertIn("Choose your username", one.state()["problem"])
        self.assertFalse(self.ads or one.shown)
        self.name = "asha"
        await self.until(lambda: one.shown, 12)
        self.assertIsNone(one.state()["problem"])

    async def test_turned_off_stays_off(self):
        one = self.fresh()
        await one.start()
        await self.until(lambda: one.shown)
        await one.settings(False)
        await one.close()
        self.ads.clear()
        again = self.fresh()
        await again.start()
        await asyncio.sleep(.3)
        self.assertFalse(again.state()["visible"] or again.task or self.ads)

    async def test_a_damaged_file_hides(self):
        (self.home / "new").mkdir()
        (self.home / "new/nearby.json").write_text("{broken")
        one = self.fresh()
        await one.start()
        self.assertFalse(one.state()["visible"] or self.ads, "perhaps they had turned it off")


class Flow(Base):
    async def test_hidden_until_turned_on(self):
        await self.ben.near.start()
        self.assertFalse(self.ben.near.state()["visible"] or self.ads or self.ben.near.task)
        await self.visible(self.ben)
        self.assertEqual(self.ads[-1][3]["n"], "ben")
        port = self.ads[-1][2]
        await self.ben.near.settings(False)
        await self.ben.near.settled()
        self.assertIsNone(self.ben.near.task)
        with self.assertRaises(OSError):
            await asyncio.open_connection(ME, port)

    async def test_a_name_is_needed(self):
        self.ben.name = "user"
        with self.assertRaises(SharedError) as told:
            await self.ben.near.settings(True)
        self.assertEqual(told.exception.more["reason"], "name")
        self.assertFalse(self.ben.near.state()["visible"])

    async def test_an_invitation_goes_out_at_once_and_they_join(self):
        sent, card = await self.first()
        self.assertEqual((sent["state"], card["state"], card["channel"], card["name"], card["known"]), ("sent", "ready", "design", "asha", False))
        self.assertNotIn("code", card)
        self.assertEqual([m["name"] for m in self.asha.host.info("design")["members"]], ["asha"], "nobody is in before they join")
        self.assertEqual(self.asha.near.state()["known"], [], "and nobody is known before they join")
        joined = await self.ben.near.join(card["id"], "ben")
        self.assertEqual(joined["channel"]["channel"], "design")
        await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "joined")
        self.assertEqual(self.ben.near.state()["incoming"], [])
        self.assertEqual([m["name"] for m in self.asha.host.info("design")["members"]], ["asha", "ben"])
        await self.until(lambda: self.asha.near.state()["known"] == [dict(id=self.ben.near.me.pin, name="ben", device="laptop")])

    async def test_also_when_one_side_forgot_the_other(self):
        sent, card = await self.first()
        await self.ben.near.join(card["id"], "ben")
        await self.until(lambda: self.asha.near.state()["known"])
        for one, other in ((None, None), (self.asha, self.ben), (self.ben, self.asha)):
            if one:
                one.near.drop("known", other.near.me.pin)
            self.assertEqual((await self.asha.near.invite(self.ben.near.me.pin, "other", []))["state"], "sent")
            card = self.ben.near.state()["incoming"][0]
            self.assertEqual(card["channel"], "other")
            self.ben.near.decline(card["id"])
            await self.until(lambda: all(o["state"] != "sent" for o in self.asha.near.state()["outgoing"]))

    async def test_similar_names_are_marked_and_still_invited(self):
        other = await self.computer("Ben2", "second")
        await self.visible(self.ben, "laptop")
        await self.visible(other, "desk")
        self.shows(self.asha, self.ben)
        self.assertEqual([p["unsure"] for p in self.asha.near.people()["people"]], [None])
        self.shows(self.asha, self.ben, other)
        self.assertEqual([p["unsure"] for p in self.asha.near.people()["people"]], ["similar", "similar"])
        self.assertEqual((await self.asha.near.invite(other.near.me.pin, "design", []))["state"], "sent")
        self.assertEqual((len(other.near.state()["incoming"]), self.ben.near.state()["incoming"]), (1, []), "only the chosen one")
        # Also somebody who joined before can be mixed up with a newcomer.
        self.asha.near.remember(self.ben.near.me.pin, "ben", "laptop")
        self.assertEqual({p["device"]: p["unsure"] for p in self.asha.near.people()["people"]}, {"laptop": "similar", "desk": "similar"})

    async def test_a_known_name_on_another_device_is_invited_with_a_note(self):
        self.asha.near.remember("a" * 64, "Ben", "")
        await self.visible(self.ben)
        self.shows(self.asha, self.ben)
        self.assertEqual(self.asha.near.people()["people"][0]["unsure"], "changed")
        self.assertEqual((await self.asha.near.invite(self.ben.near.me.pin, "design", []))["state"], "sent")

    def standing(self, channel):
        return {p["device"]: p["standing"] for p in self.asha.near.people(channel)["people"]}

    async def test_who_is_in_the_channel_gets_no_second_invitation(self):
        person = await self.meet()
        self.assertEqual((self.standing("design"), self.standing(None), self.standing("no such")), ({"laptop": None},) * 3)
        await self.asha.near.invite(person, "design", [])
        self.assertEqual(self.standing("design"), {"laptop": None}, "invited is not in yet")
        await self.ben.near.join(self.ben.near.state()["incoming"][0]["id"], "benny")      # another name in this channel
        await self.until(lambda: self.standing("design") == {"laptop": "member"})
        self.assertEqual(self.standing("other"), {"laptop": None}, "every channel needs its own invitation")
        with self.assertRaises(SharedError) as told:
            await self.asha.near.invite(person, "design", [])
        self.assertEqual((told.exception.status, told.exception.more["reason"]), (409, "member"))
        self.assertEqual(self.ben.near.state()["incoming"], [])
        # It is kept over a restart, and nothing of it reaches the page.
        again = Nearby(self.asha.near.folder, lambda: "asha", None, None, None, None, None, members=self.asha.host.member_names)
        self.assertEqual(again.standing(dict(id=person, name="ben"), "design"), "member")
        self.assertEqual(again.state()["known"], [dict(id=person, name="ben", device="laptop")])
        # A second channel does not make them leave the first one.
        await self.asha.near.invite(person, "other", [])
        await self.ben.near.join(self.ben.near.state()["incoming"][0]["id"], "ben")
        await self.until(lambda: self.standing("other") == {"laptop": "member"})
        self.assertEqual(self.standing("design"), {"laptop": "member"})
        # Removed: the old "joined" goes, and they can be invited again.
        member = next(i for i, n in self.asha.host.member_names("design").items() if n == "benny")
        self.asha.host.revoke("design", member)
        self.assertEqual((self.standing("design"), self.standing("other")), ({"laptop": None}, {"laptop": "member"}))
        self.assertEqual([o["channel"] for o in self.asha.near.state()["outgoing"]], ["other"])
        self.assertEqual((await self.asha.near.invite(person, "design", []))["state"], "sent")
        await self.ben.near.join(self.ben.near.state()["incoming"][0]["id"], "ben")
        await self.until(lambda: self.standing("design") == {"laptop": "member"})

    async def test_two_people_with_one_name_stay_two(self):
        other = await self.computer("ben", "second")
        await self.visible(self.ben, "laptop")
        await self.visible(other, "desk")
        self.shows(self.asha, self.ben, other)
        await self.asha.near.invite(self.ben.near.me.pin, "design", [])
        await self.ben.near.join(self.ben.near.state()["incoming"][0]["id"], "ben")
        await self.until(lambda: self.standing("design") == {"laptop": "member", "desk": "name"})
        self.assertEqual((await self.asha.near.invite(other.near.me.pin, "design", []))["state"], "sent", "the other one can still come in")
        await other.near.join(other.near.state()["incoming"][0]["id"], "ben2")
        await self.until(lambda: self.standing("design") == {"laptop": "member", "desk": "member"})

    async def test_joined_with_a_code_or_before_this_version(self):
        person = await self.meet()
        code = (await self.asha.make("design", []))["invite"]
        await self.ben.guest.join(code, "ben", [])
        self.assertEqual(self.standing("design"), {"laptop": "name"}, "it may be somebody else with this name")
        path = self.asha.near.folder / "nearby.json"
        self.asha.near.remember(person, "ben", "laptop")
        saved = json.loads(path.read_text())
        del saved["known"][person]["members"]       # as the version before wrote it
        path.write_text(json.dumps(saved))
        self.asha.near.read()
        self.assertEqual(self.standing("design"), {"laptop": "member"})
        for broken in (5, None, [1, {}], "x"):
            saved["known"][person]["members"] = broken
            path.write_text(json.dumps(saved))
            self.asha.near.read()
            self.assertIn(self.standing("design")["laptop"], ("name", "member"), broken)

    async def test_a_blocked_twin_does_not_count(self):
        other = await self.computer("ben", "second")
        await self.visible(self.ben)
        await self.visible(other)
        self.shows(self.asha, self.ben, other)
        self.asha.near.saved["blocked"][other.near.me.pin] = dict(name="ben", device="")
        self.assertEqual([p["unsure"] for p in self.asha.near.people()["people"]], [None])
        self.assertEqual((await self.asha.near.invite(self.ben.near.me.pin, "design", []))["state"], "sent")

    async def test_declined_ends_the_code(self):
        sent, card = await self.first()
        self.assertEqual(len(self.asha.host.invites("design")["invites"]), 1)
        self.ben.near.decline(card["id"])
        await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "declined")
        self.assertEqual(self.asha.host.invites("design")["invites"], [])

    async def test_cancelled_by_the_inviter(self):
        sent, card = await self.first()
        await self.asha.near.cancel(sent["id"])
        self.assertEqual((self.ben.near.state()["incoming"], self.asha.host.invites("design")["invites"]), ([], []))
        with self.assertRaises(SharedError):
            await self.ben.near.join(card["id"], "ben")

    async def test_cancelled_while_the_code_is_being_made(self):
        person = await self.meet()
        real, made = self.asha.near.make_invite, asyncio.Event()

        async def slow(*a):
            made.set()
            await asyncio.sleep(.2)
            return await real(*a)
        self.asha.near.make_invite = slow
        inviting = asyncio.create_task(self.asha.near.invite(person, "design", []))
        await made.wait()
        with self.assertRaises(SharedError) as told:
            await self.asha.near.invite(person, "design", [])
        self.assertEqual(told.exception.status, 409, "a second click sends no second one")
        await self.asha.near.cancel(next(iter(self.asha.near.outgoing)))
        with self.assertRaises(SharedError):
            await inviting
        self.assertEqual((self.asha.host.invites("design")["invites"], self.ben.near.state()["incoming"]), ([], []))
        self.assertEqual(self.asha.near.state()["known"], [])

    async def test_join_clicked_twice(self):
        sent, card = await self.first()
        first = asyncio.create_task(self.ben.near.join(card["id"], "ben"))
        await asyncio.sleep(0)
        self.assertEqual([c["state"] for c in self.ben.near.state()["incoming"]], ["ready"], "the card stays while joining")
        with self.assertRaises(SharedError):
            await self.ben.near.join(card["id"], "ben")
        await first
        self.assertEqual(len(self.asha.host.info("design")["members"]), 2)

    async def test_expiry(self):
        sent, card = await self.first()
        self.ben.near.incoming[card["id"]]["expires_at"] = 0
        self.assertEqual(self.ben.near.state()["incoming"], [])
        self.asha.near.outgoing[sent["id"]]["expires_at"] = 0
        await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "expired")

    async def test_a_name_that_is_taken_in_the_channel(self):
        other = await self.computer("ben", "second")
        sent, card = await self.first()
        await self.ben.near.join(card["id"], "ben")
        await self.until(lambda: self.asha.near.state()["known"])
        code = (await self.asha.make("design", None))["invite"]     # they were not sure, so the second ben gets a code
        self.assertEqual((await other.guest.name(code, "ben"))["suggestion"], "ben2")
        with self.assertRaises(SharedError) as told:
            await other.guest.join(code, "ben", [])
        self.assertEqual(told.exception.more["reason"], "name")
        await other.guest.join(code, "ben2", [])
        self.assertEqual([m["name"] for m in self.asha.host.info("design")["members"]], ["asha", "ben", "ben2"])

    async def test_kept_after_a_restart(self):
        sent, card = await self.first()
        await self.ben.near.join(card["id"], "ben")
        await self.until(lambda: self.asha.near.state()["known"])
        path = self.home / "asha/nearby/nearby.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600) if os.name != "nt" else None
        again = Nearby(path.parent, lambda: "asha", None, None, None, None, None)
        self.assertEqual(again.state()["known"], [dict(id=self.ben.near.me.pin, name="ben", device="laptop")])
        path.write_text("{broken")
        self.assertEqual(Nearby(path.parent, lambda: "asha", None, None, None, None, None).state()["known"], [])


class Attacks(Base):
    async def ask(self, one, me, name="asha", nonce="1" * 64, commit=None):
        peer = Peer([network.Direct(ME, next(iter(one.near.hosts)).split(":")[1] and int(next(iter(one.near.hosts)).split(":")[1]))], one.near.me.pin)
        await peer.open()
        self.addAsyncCleanup(peer.close)
        answer = await peer.call("/ask", cert=base64.b64encode(me.der).decode(), name=name, device="", commit=commit or commitment(nonce))
        return peer, answer, transcript(me.pin, one.near.me.pin, nonce, answer["nonce"], name, "")

    def refused(self, status):
        test = self

        class Check:
            def __enter__(self):
                return self

            def __exit__(self, kind, error, trace):
                test.assertIs(kind, httpx.HTTPStatusError, error)
                test.assertEqual(error.response.status_code, status)
                return True
        return Check()

    async def test_another_certificate_than_the_chosen_one(self):
        await self.visible(self.ben)
        await self.visible(self.asha)
        port = int(next(iter(self.asha.near.hosts)).split(":")[1])
        with self.assertRaises(SharedError):     # asha's port claims to be ben
            await Peer([network.Direct(ME, port)], self.ben.near.me.pin).open()

    async def test_signature_and_commitment_must_be_right(self):
        await self.visible(self.ben)
        real, other = Identity(self.home / "one"), Identity(self.home / "two")
        peer, answer, script = await self.ask(self.ben, real)
        with self.refused(403):  # somebody else's certificate, without its key
            await peer.call("/reveal", id=answer["id"], nonce="1" * 64, signature=base64.b64encode(other.sign(script)).decode(), known=False)
        with self.refused(404):
            await peer.call("/reveal", id=answer["id"], nonce="1" * 64, signature=base64.b64encode(real.sign(script)).decode(), known=False)
        peer, answer, _ = await self.ask(self.ben, real)   # another random value than the promised one
        script = transcript(real.pin, self.ben.near.me.pin, "2" * 64, answer["nonce"], "asha", "")
        with self.refused(403):
            await peer.call("/reveal", id=answer["id"], nonce="2" * 64, signature=base64.b64encode(real.sign(script)).decode(), known=False)
        self.assertEqual(self.ben.near.state()["incoming"], [])

    async def test_no_invitation_without_the_steps_before(self):
        await self.visible(self.ben)
        me = Identity(self.home / "one")
        peer, answer, _ = await self.ask(self.ben, me)
        with self.refused(404):
            await peer.call("/send", id=answer["id"], channel="design", code="WD1_" + "a" * 80)
        with self.refused(404):
            await peer.call("/send", id="0" * 32, channel="design", code="WD1_" + "a" * 80)

    async def test_too_many_cards(self):
        await self.visible(self.ben)
        me = Identity(self.home / "one")
        for _ in range(nearby.ASKS):
            await self.ask(self.ben, me)
        with self.refused(429):
            await self.ask(self.ben, me)

    async def test_blocked_sees_the_same_as_declined(self):
        sent, card = await self.first()
        self.ben.near.decline(card["id"], block=True)
        self.assertEqual(self.ben.near.state()["blocked"][0]["name"], "asha")
        await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "declined")
        again = await self.asha.near.invite(self.ben.near.me.pin, "design", [])
        self.assertEqual(self.ben.near.state()["incoming"], [])
        await self.until(lambda: self.asha.near.own(again["id"])["state"] == "declined")
        self.ben.near.drop("blocked", self.asha.near.me.pin)
        await self.asha.near.invite(self.ben.near.me.pin, "design", [])
        self.assertEqual(len(self.ben.near.state()["incoming"]), 1)

    async def test_a_known_name_on_another_device_is_marked(self):
        self.asha.near.remember("a" * 64, "Ben", "")
        self.asha.near.finder.look()
        self.asha.near.finder.seen("x", {b"v": b"1", b"n": b"ben", b"k": b"b" * 64}, [ME], 8341)
        self.asha.near.finder.seen("y", {b"v": b"1", b"n": b"chief", b"k": b"a" * 64}, [ME], 8342)
        rows = {p["id"][0]: p for p in self.asha.near.people()["people"]}
        self.assertEqual((rows["b"]["known"], rows["b"]["changed"]), (False, True))
        self.assertEqual((rows["a"]["name"], rows["a"]["known"]), ("Ben", True), "a known device keeps the name it joined with")

    async def test_requests_the_listener_refuses(self):
        await self.visible(self.ben)
        host = next(iter(self.ben.near.hosts))
        context = await asyncio.to_thread(network.pinned_context, network.Direct(ME, int(host.split(":")[1])), self.ben.near.me.pin)
        async with httpx.AsyncClient(base_url="https://" + host, verify=context, trust_env=False) as client:
            self.assertEqual((await client.post("/state", json=dict(id="0" * 32), headers={"Origin": "https://x"})).status_code, 403)
            self.assertEqual((await client.post("/state", json=dict(id="0" * 32), headers={"Host": "x"})).status_code, 403)
            self.assertEqual((await client.post("/ask", content=b"x" * 10_001)).status_code, 413)
            self.assertEqual((await client.post("/state", json=dict(id="0" * 32, more=1))).status_code, 422)
            self.assertEqual((await client.get("/state")).status_code, 413)
            for path in ("/api/nearby", "/join", "/sync"):
                self.assertEqual((await client.post(path, json={})).status_code, 404, path)

    async def test_no_private_network(self):
        with patch.object(network, "interfaces", lambda: []):
            await self.ben.near.settings(True)
            await self.until(lambda: self.ben.near.problem)
            self.assertIn("private network", self.ben.near.state()["problem"])
            self.assertTrue(self.asha.near.people()["problem"])


class Interrupted(Base):
    """Found by Codex's review: a full disk, a restart on either side, and a network that goes away."""

    def full(self, one):
        return patch.object(one.near, "write", side_effect=OSError(28, "No space left"))

    async def test_hiding_works_although_it_cannot_be_saved(self):
        await self.visible(self.ben)
        with self.full(self.ben), self.assertRaises(SharedError) as told:
            await self.ben.near.settings(False)
        self.assertIn("After a restart", str(told.exception))
        await self.ben.near.settled()
        self.assertFalse(self.ben.near.state()["visible"] or self.ben.near.task or self.ben.near.watch)

    async def test_not_visible_when_that_cannot_be_saved(self):
        with self.full(self.ben), self.assertRaises(OSError):
            await self.ben.near.settings(True, "desk")
        self.assertEqual((self.ben.near.state()["visible"], self.ben.near.state()["device"], self.ads), (False, "", []))

    async def test_block_and_forget_hold_although_they_cannot_be_saved(self):
        sent, card = await self.first()
        with self.full(self.ben), self.assertRaises(SharedError):
            self.ben.near.decline(card["id"], block=True)
        self.assertEqual((len(self.ben.near.state()["blocked"]), self.ben.near.state()["incoming"]), (1, []))
        self.asha.near.remember("a" * 64, "Zoe", "")
        with self.full(self.asha), self.assertRaises(SharedError):
            self.asha.near.drop("known", "a" * 64)
        self.assertEqual(self.asha.near.state()["known"], [])

    async def test_they_join_although_the_device_cannot_be_remembered(self):
        person = await self.meet()
        with self.full(self.asha):
            self.assertEqual((await self.asha.near.invite(person, "design", []))["state"], "sent")
            await self.ben.near.join(self.ben.near.state()["incoming"][0]["id"], "ben")
            await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "joined")

    async def test_the_invited_app_was_restarted(self):
        sent, card = await self.first()
        self.ben.near.incoming.clear()
        await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "failed")
        self.assertEqual(self.asha.host.invites("design")["invites"], [])

    async def test_joined_and_then_restarted_is_joined(self):
        sent, card = await self.first()
        await self.ben.near.join(card["id"], "ben")
        self.ben.near.incoming.clear()
        await self.until(lambda: self.asha.near.state()["outgoing"][0]["state"] == "joined")

    async def test_the_inviting_app_is_closed(self):
        sent, card = await self.first()
        await self.asha.near.close()
        self.assertEqual((self.asha.host.invites("design")["invites"], self.ben.near.state()["incoming"]), ([], []))
        self.assertEqual(self.asha.near.saved["open"], {})

    async def test_the_inviting_app_crashed(self):
        sent, card = await self.first()
        old = self.asha.near
        again = Nearby(old.folder, lambda: "asha", self.asha.make, self.asha.uses, self.asha.host.cancel, None, None)
        self.assertEqual(len(self.asha.host.invites("design")["invites"]), 1)
        await again.start()
        self.assertEqual(self.asha.host.invites("design")["invites"], [], "nobody would follow this invitation any more")
        self.assertEqual(Nearby(old.folder, lambda: "asha", None, None, None, None, None).saved["open"], {})

    async def test_closed_channels_leave_it_for_the_next_start(self):
        sent, card = await self.first()
        with patch.object(self.asha.near, "cancel_invite", side_effect=SharedError(503, "closing")):
            await self.asha.near.close()
        self.assertEqual(list(self.asha.near.saved["open"].values()), ["design"])

    async def test_codes_made_by_hand_stay(self):
        await self.asha.make("other", [])
        await self.asha.near.start()
        self.assertEqual(len(self.asha.host.invites("other")["invites"]), 1)

    async def test_the_network_goes_away(self):
        await self.meet()
        with patch.object(network, "interfaces", lambda: []):
            told = self.asha.near.people()
        self.assertEqual(told["people"], [])
        self.assertTrue(told["problem"])

    async def test_another_network_starts_the_search_again(self):
        runs = []

        def once(finder):
            runs.append(len(finder.rows))
            finder.seen(str(len(runs)), {b"v": b"1", b"n": b"ben", b"k": b"b" * 64}, [ME], 8341)
            if len(runs) > 1:
                keep_looking(finder)
        with patch.object(nearby, "browse", once):
            self.asha.near.finder.look()
            await self.until(lambda: len(runs) > 1)
        self.assertEqual(runs, [0, 0], "nobody of the old network is left")


class VisibilityOrder(Base):
    async def test_hide_while_first_identity_is_pending(self):
        near = self.ben.near
        started, finish = asyncio.Event(), asyncio.Event()
        identity = near.identity

        async def delayed():
            started.set()
            await finish.wait()
            return await identity()

        with patch.object(near, "identity", delayed):
            enable = asyncio.create_task(near.settings(True, "Earlier"))
            await asyncio.wait_for(started.wait(), 3)
            try:
                await asyncio.wait_for(near.settings(False, "Latest"), 3)
            finally:
                finish.set()
                result = await enable
        self.assertFalse(result["visible"])
        self.assertEqual(near.saved["device"], "Latest")
        self.assertIsNone(near.watch)
        self.assertIsNone(near.ad)
        self.assertFalse(self.ads)

    async def test_hide_during_announcement_and_wake(self):
        near = self.ben.near
        pause, clock = asyncio.sleep, time.time
        for wake in (False, True):
            with self.subTest(wake=wake):
                ads = []
                entered, release = threading.Event(), threading.Event()
                offset = 0

                def hold():
                    entered.set()
                    release.wait(5)

                class Ad:
                    def __init__(self, *args):
                        self.closed = False
                        ads.append(self)
                        if wake and len(ads) == 2:
                            hold()

                    def again(self):
                        if not wake:
                            hold()

                    def close(self):
                        self.closed = True

                with (patch.object(nearby, "advertise", Ad), patch.object(nearby, "AGAIN", .06), patch.object(nearby, "CHECK", .03),
                      patch.object(nearby.asyncio, "sleep", lambda s: pause(min(s, .03))),
                      patch.object(nearby.time, "time", lambda: clock() + offset)):
                    await self.visible(self.ben)
                    if wake:
                        offset = 3600
                    await self.until(entered.is_set)
                    off = asyncio.create_task(near.settings(False))
                    await pause(0)
                    release.set()
                    await asyncio.wait_for(off, 5)
                    await asyncio.wait_for(near.settled(), 5)
                    offset += 3600
                    await pause(.15)
                    self.assertEqual(len(ads), 2 if wake else 1)
                    self.assertTrue(all(ad.closed for ad in ads))
                    self.assertFalse(near.saved["visible"])
                    self.assertIsNone(near.ad)
                    self.assertIsNone(near.watch)
                    self.assertIsNone(near.task)


class SlowNetwork(Base):
    """Announcing and withdrawing take 2 s each here, as zeroconf on a busy network can. The switch answers at once;
    the network follows in the background, to the last choice. Found on 23 Dec 2026: "Saving settings…" stayed up to 15 s."""
    SLOW = 2

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.made, self.closed, self.announcing = [], [], threading.Event()
        test = self

        class Ad:
            def __init__(self, service, ips, port, about):
                test.announcing.set()
                time.sleep(test.SLOW)
                self.about, self.live = about, True
                test.made.append(self)

            def again(self):
                pass

            def close(self):
                time.sleep(test.SLOW)
                self.live = False
                test.closed.append(self)
        self.enterContext(patch.object(nearby, "advertise", Ad))
        for one in (self.asha, self.ben):
            await one.near.identity()   # made once, at the first start

    def live(self):
        return [ad for ad in self.made if ad.live]

    def moves(self):
        return len(self.made) + len(self.closed)

    async def quick(self, one, *args):
        started = time.monotonic()
        answer = await one.near.settings(*args)
        self.assertLess(time.monotonic() - started, .1, "the switch answers at once")
        if args and args[0] is not None:
            self.assertEqual(answer["visible"], args[0], "the answer shows what was chosen")
        return answer

    async def matches(self, one, visible):
        near = one.near
        await asyncio.wait_for(near.settled(), 4 * self.SLOW + 5)
        self.assertEqual((near.saved["visible"], near.state()["visible"]), (visible, visible))
        self.assertEqual((len(self.live()), bool(near.task), near.ad is not None), (int(visible), visible, visible))
        if visible:
            self.assertIs(near.ad, self.live()[0])
        else:
            self.assertIsNone(near.watch)
            self.assertEqual(near.hosts, set())

    async def test_the_switch_answers_at_once(self):
        await self.quick(self.ben, True)
        await self.matches(self.ben, True)
        port = self.made[-1].about and int(next(iter(self.ben.near.hosts)).split(":")[1])
        await self.quick(self.ben, False)
        await self.quick(self.ben, True)    # while the announcement is withdrawn
        await self.matches(self.ben, True)
        await self.quick(self.ben, None, "laptop")
        await self.matches(self.ben, True)
        self.assertEqual(self.live()[0].about["d"], "laptop", "a new nickname is announced")
        await self.quick(self.ben, False)
        await self.matches(self.ben, False)
        with self.assertRaises(OSError):
            await asyncio.open_connection(ME, port)

    async def test_ten_quick_changes_end_in_the_last(self):
        for first in (True, False):     # from hidden to hidden, then from visible to visible
            with self.subTest(first=first):
                await self.matches(self.ben, not first)
                before, wanted = self.moves(), first
                for _ in range(10):
                    await self.quick(self.ben, wanted)
                    wanted = not wanted
                    await asyncio.sleep(.05)
                await self.matches(self.ben, not first)
                self.assertLessEqual(self.moves() - before, 2, "quick changes of mind wait for one another, not for each")
                await self.quick(self.ben, first)

    async def test_two_windows_at_once(self):
        import random
        chosen, rng = [], random.Random(7)

        async def window(device):
            for _ in range(10):
                visible = rng.random() < .5
                chosen.append(visible)
                await self.quick(self.ben, visible, device)
                await asyncio.sleep(rng.random() * .15)
        await asyncio.gather(window("one"), window("two"))
        await self.matches(self.ben, chosen[-1])
        if chosen[-1]:
            self.assertEqual(self.live()[0].about["d"], self.ben.near.saved["device"])
        await self.quick(self.ben, not chosen[-1])
        await self.matches(self.ben, not chosen[-1])

    async def test_hidden_while_it_is_announced(self):
        await self.quick(self.ben, True)
        await self.until(self.announcing.is_set)
        port = int(next(iter(self.ben.near.hosts)).split(":")[1])
        await self.quick(self.ben, False)
        await self.matches(self.ben, False)
        self.assertEqual((len(self.made), len(self.closed)), (1, 1), "the announcement that was under way is withdrawn")
        with self.assertRaises(OSError):
            await asyncio.open_connection(ME, port)
        await asyncio.sleep(.3)
        self.assertEqual(len(self.made), 1, "hidden is hidden")

    async def test_a_silent_connection_does_not_hold_the_port(self):
        """A connection without a TLS handshake (a port scan, a computer that went away) made uvicorn wait its graceful 2 s."""
        self.SLOW = 0
        await self.quick(self.ben, True)
        await self.matches(self.ben, True)
        port = int(next(iter(self.ben.near.hosts)).split(":")[1])
        reader, writer = await asyncio.open_connection(ME, port)
        started = time.monotonic()
        await self.quick(self.ben, False)
        await self.matches(self.ben, False)
        self.assertLess(time.monotonic() - started, 1)
        with self.assertRaises(OSError):
            await asyncio.open_connection(ME, port)
        writer.close()
        await self.ben.near.close()
        from wingsdesk.sharing import host
        self.assertEqual(host.LINGERING, set(), "the old listener has ended by the time WingsDesk is closed")

    async def test_closing_while_it_is_announced(self):
        await self.quick(self.ben, True)
        await self.until(self.announcing.is_set)
        started = time.monotonic()
        await self.ben.near.close()
        self.assertLess(time.monotonic() - started, 2 * self.SLOW + 1)
        self.assertEqual((self.live(), self.ben.near.watch, self.ben.near.task), ([], None, None))

    async def test_closing_while_it_is_withdrawn(self):
        await self.quick(self.ben, True)
        await self.matches(self.ben, True)
        await self.quick(self.ben, False)
        await asyncio.sleep(.1)
        await self.ben.near.close()
        self.assertEqual((self.live(), self.ben.near.watch, self.ben.near.task), ([], None, None))

    async def test_closing_does_not_wait_for_a_network_that_hangs(self):
        await self.quick(self.ben, True)
        await self.until(self.announcing.is_set)
        started = time.monotonic()
        with patch.object(nearby, "CLOSING", .3), self.assertLogs(nearby.log, "WARNING"):
            await self.ben.near.close()
        self.assertLess(time.monotonic() - started, 1)
        self.assertIsNone(self.ben.near.watch)
        # The announcement that was still being made is withdrawn as soon as it is there.
        await self.until(lambda: len(self.made) == 1 and not self.live(), 3 * self.SLOW + 2)

    async def test_every_way_in(self):
        """Startup, the network switched, the name changed, no network, sleep: all through the same worker."""
        self.SLOW = .2
        near = self.ben.near
        near.saved["visible"] = True
        with patch.object(nearby, "CHECK", .05):
            started = time.monotonic()
            await near.start()                      # WingsDesk starts with it on
            self.assertLess(time.monotonic() - started, .1)
            await self.matches(self.ben, True)
            ips = [ME]
            with patch.object(network, "interfaces", lambda: list(ips)):
                ips.append("127.0.0.2")             # another network
                await self.until(lambda: self.live() and self.live()[0].about and near.hosts and len(near.hosts) == 2, 5)
                self.ben.name = "benny"              # renamed in the profile
                await self.until(lambda: self.live() and self.live()[0].about["n"] == "benny", 5)
                ips.clear()                          # no network
                await self.until(lambda: near.problem and not self.live(), 5)
                self.assertIn("private network", near.state()["problem"])
                ips.append(ME)                       # back
                await self.until(lambda: not near.problem and self.live(), 5)
            await self.quick(self.ben, False)
            await self.matches(self.ben, False)
            self.assertIsNone(near.problem)


class LostOnTheWay(Base):
    """A teammate who is there is found, also when Wi-Fi loses what is sent only once."""

    async def test_who_does_not_answer_at_first_is_asked_again(self):
        import zeroconf
        asked = []

        class Net:
            def __init__(self, **_):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def get_service_info(self, kind, name, timeout):
                asked.append(name)
                if name.startswith("ben") and asked.count(name) < 3 or name.startswith("gone"):
                    return None
                return Mock(properties={b"v": b"1", b"n": name.split(".")[0].encode(), b"k": hashlib.sha256(name.encode()).hexdigest().encode()},
                            parsed_addresses=lambda: [ME], port=8341)

        def browser(net, kind, handlers):
            for name in ("ben", "gone", "cy"):
                handlers[0](net, kind, f"{name}.{kind}", zeroconf.ServiceStateChange.Added)
        finder, names = Finder(), lambda: sorted(p["name"] for p in finder.people().values())
        with patch.object(nearby, "browse", REAL_BROWSE), patch.object(zeroconf, "Zeroconf", Net), patch.object(zeroconf, "ServiceBrowser", browser):
            finder.look()
            await self.until(lambda: names() == ["cy"], 2)
            await self.until(lambda: names() == ["ben", "cy"])
            finder.until = 0
            await self.until(lambda: not finder.thread.is_alive())
        self.assertLess(len([n for n in asked if n.startswith("gone")]), 6, "asked again, but not all the time")

    async def test_the_announcement_is_repeated_and_starts_anew_after_sleep(self):
        ads = []

        class Ad:
            def __init__(self, *about):
                self.told, self.closed = 0, False
                ads.append(self)

            def again(self):
                self.told += 1

            def close(self):
                self.closed = True
        real, ahead = time.time, [0]
        pause = asyncio.sleep
        with (patch.object(nearby, "advertise", Ad), patch.object(nearby, "AGAIN", .1), patch.object(nearby, "CHECK", .05),
              patch.object(nearby.asyncio, "sleep", lambda s: pause(min(s, .05))),
              patch.object(nearby.time, "time", lambda: real() + ahead[0])):
            await self.ben.near.settings(True, "")
            await self.until(lambda: len(ads) == 1 and ads[0].told >= 2)
            ahead[0] = 3600
            await self.until(lambda: len(ads) == 2 and ads[1].told >= 1)
            self.assertTrue(ads[0].closed)
            await self.ben.near.settings(False, "")
            await self.ben.near.settled()
            self.assertTrue(ads[1].closed)
            told = ads[1].told
            await pause(.3)
        self.assertEqual((len(ads), ads[1].told), (2, told), "hidden is hidden")


class Groups(unittest.TestCase):
    """A closed group (WINGSDESK_NEARBY_GROUP, set for every test run): only computers of the same group are listed, so a
    test never finds, or invites, a real WingsDesk on the same network, and a real one never lists a test."""
    GOOD = {b"v": b"1", b"n": b"ben", b"k": b"a" * 64}

    def listed(self, group, about):
        with patch.object(nearby, "GROUP", group), patch.object(network, "private", lambda ip: ip.startswith("10.")):
            finder = Finder()
            finder.seen("x", about, ["10.0.0.1"], 9000)
            return [p["name"] for p in finder.people().values()]

    def test_a_test_lists_only_its_own_group(self):
        self.assertEqual(self.listed("test-a", self.GOOD | {b"g": b"test-a"}), ["ben"])
        self.assertEqual(self.listed("test-a", self.GOOD | {b"g": b"test-b"}), [], "another test run")
        self.assertEqual(self.listed("test-a", self.GOOD), [], "a real WingsDesk, without a group")
        self.assertEqual(self.listed("test-a", self.GOOD | {b"g": b""}), [], "an empty group")

    def test_the_real_app_never_lists_a_test(self):
        self.assertEqual(self.listed("", self.GOOD), ["ben"])
        self.assertEqual(self.listed("", self.GOOD | {b"g": b"test-a"}), [])

    def test_every_test_process_has_a_group(self):
        self.assertTrue(os.environ.get("WINGSDESK_NEARBY_GROUP", "").startswith("test-"), "tests/__init__.py sets it")


class Words(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(nearby, "GROUP", ""))

    def test_names_from_the_network(self):
        for bad in ("", " ", "a" * 33, "a\u202eb", "a\x00", None, 5, "a\u200bb"):
            self.assertIsNone(line(bad), repr(bad))
        self.assertEqual(line("  Asha \n K "), "Asha K")

    def test_similar_names(self):
        for same in (("asha", "Asha", "ASHA 2", "asha_k".replace("_k", "_"), "\uff41sha"), ("\u0906\u0936\u093e", "\u0906\u0936\u093e 2"), ("42", "42")):
            self.assertEqual(len({nearby.alike(n) for n in same}), 1, same)
        for a, b in (("asha", "ashok"), ("asha", "asha k"), ("42", "43"), ("\u0930\u093e\u092e", "\u0930\u092e\u093e")):
            self.assertNotEqual(nearby.alike(a), nearby.alike(b))

    def test_announcements_that_are_not_people(self):
        finder, good = Finder(), {b"v": b"1", b"n": b"ben", b"k": b"a" * 64}
        with patch.object(network, "private", lambda ip: ip.startswith("10.")):
            for about, ips, port in (({}, ["10.0.0.1"], 9000), (good | {b"k": b"A" * 64}, ["10.0.0.1"], 9000), (good | {b"n": b"\xff"}, ["10.0.0.1"], 9000),
                                     (good | {b"n": None}, ["10.0.0.1"], 9000), (good, ["8.8.8.8"], 9000), (good, ["10.0.0.1"], 80), (good | {b"v": b"2"}, ["10.0.0.1"], 9000)):
                finder.seen("x", about, ips, port)
                self.assertEqual(finder.people(), {}, about)
            for i in range(nearby.PEOPLE + 20):
                finder.seen(str(i), good | {b"k": f"{i:064x}".encode()}, ["10.0.0.1"], 9000)
            self.assertEqual(len(finder.people()), nearby.PEOPLE)
            finder.gone("0")
            self.assertEqual(len(finder.people()), nearby.PEOPLE - 1)

    def test_the_signature_covers_everything(self):
        base = ["a", "b", "c", "d", "e", "f"]
        seen = {transcript(*base)} | {transcript(*(base[:i] + ["x"] + base[i + 1:])) for i in range(6)} | {transcript("ab", "", "c", "d", "e", "f")}
        self.assertEqual(len(seen), 8)


if __name__ == "__main__":
    unittest.main()
