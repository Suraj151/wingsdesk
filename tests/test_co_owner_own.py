"""Attacks on what a co-owner does besides orders and answers (POST /own, server/co_owner.py). The plain cases are in
tests/test_co_owner_actions.py. Everything is sent as raw bytes to the host's own listener: a changed app of a member keeps none
of the rules of ours, and our own client would refuse some of it before it arrives."""
import asyncio
import json
import random
import re
import shutil
import time
import unittest
import uuid
from unittest.mock import AsyncMock, Mock, patch

import httpx

from tests import test_co_owner_actions as plain
from wingsdesk.server import co_owner, state
from wingsdesk.server.store import MessageStore
from wingsdesk.sharing.guest import Guest

HALF = "\ud83d"  # half an emoji: JSON can carry it, UTF-8 can't
FULL_FILES = dict(read=True, create=True, modify=True, delete=True, review="full", exceptions=[])


class Own(plain.Actions):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.http = await self.enterAsyncContext(httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.host.port}", timeout=30))

    async def send(self, action, data=None, member=None):
        """-> (status, answer) of the host itself, never of the member's app."""
        raw = json.dumps(dict(action=action, data=data or {}))  # ascii: half characters go through
        reply = await self.http.post("/own", content=raw, headers={"authorization": "Bearer " + (member or self.fx.m).link._token,
                                                                 "content-type": "application/json"})
        return reply.status_code, reply.json() if reply.headers["content-type"] == "application/json" else reply.text

    def outside(self):
        """All that a co-owner of #alpha may never change."""
        host = self.host
        return json.dumps(dict(
            grants=self.sql("SELECT id,until,member,ended FROM system_grants"),
            members=[tuple(r) for r in host.db.execute("SELECT id,name,room FROM members WHERE room=?", (host.rooms["beta"],))],
            rooms=[tuple(r) for r in host.db.execute("SELECT id,channel FROM rooms")],
            invites=[tuple(r) for r in host.db.execute("SELECT public_id,uses FROM invites WHERE room=?", (host.rooms["beta"],))],
            messages=[m["text"] for m in state.store.get_recent(5000) if m["channel"] != "alpha"],
            schedules=[s for s in state.schedules.list_all() if s["channel"] != "alpha"],
            sessions=[s["id"] for s in state.session_engine.list_active() if s["channel"] != "alpha"],
            private_rules=state.rules.list_all(), private_jobs=state.jobs.list_all(),
            settings={k: v for k, v in state.room_settings.items()}, owner=host.owner), default=str)


for name in [n for n in dir(Own) if n.startswith("test_")]:
    setattr(Own, name, None)


class Attacks(Own):
    async def test_every_action_with_odd_values(self):
        """2,000 requests with a fixed seed: no server error, nothing outside the channel changes, and the lists can still be read."""
        rnd = random.Random(994)
        await self.given()
        state.store.add("Alice", "PRIVATE of beta", channel="beta")
        other = state.schedules.create(prompt="PRIVATE", targets=["codex"], channel="beta", interval_seconds=3600, daily_at=None, created_by="Alice")
        fields = ("id", "agent", "allow", "member_id", "agent_id", "name", "workspace", "member", "rights", "ack_full", "template_id", "setup", "goal", "cast",
                  "do", "prompt", "targets", "spec", "send_at", "one_shot", "send_at_date", "refs", "job", "request", "uses", "expires_in", "client_id",
                  "channel", "created_by", "system", "co_owner", "room", "by", "token")
        await self.send("schedule-add", dict(prompt="mine", targets=["codex"], spec="every 2h"))
        good = (self.member, "owner", self.id, "codex", "alpha", "beta", "general", self.template, other["id"], "every 1h", "every 0s", "daily at 25:99", "pause",
                "2026-02-30", self.host.rooms["beta"], {"minutes": 0}, FULL_FILES, True, ["codex"], ["all"], {"channels": ["beta"]}, {"own_channel": True})
        odd = ("", "x", HALF, "a" + HALF, "\x00", "\x1b[2J", "../../etc/passwd", "\u202etxt", "x" * 20000, "{agent.__class__}", "{0}", "'; DROP TABLE members;--")

        def value(depth=0):
            kind = rnd.randrange(12 if depth < 4 else 8)
            if kind < 4:
                return rnd.choice(good)
            if kind < 6:
                return rnd.choice(odd)
            if kind < 8:
                return rnd.choice((None, 0, -1, 2 ** 70, 1e308, float("nan"), float("inf"), time.time() + 60, False))
            if kind < 10:
                return [value(depth + 1) for _ in range(rnd.randrange(4))]
            return {rnd.choice(fields + (HALF, "")): value(depth + 1) for _ in range(rnd.randrange(4))}
        before, seen, broken = self.outside(), {}, {}
        names = sorted(set(co_owner.ACTIONS) - {"clear", "reminder-stop"})  # without the part of the app that counts the reminders here
        for n in range(2000):
            action = names[n % len(names)]
            data = {f: value() for f in rnd.sample(fields, rnd.randrange(1, 8))}
            try:
                status, said = await self.send(action, data)
            except httpx.HTTPError as error:
                status, said = type(error).__name__, str(error)[:80]
            seen[status] = seen.get(status, 0) + 1
            if status not in (200, 404, 413, 422):
                broken.setdefault(action, (status, ascii(data)[:300]))
        print("\nodd requests:", seen)
        self.assertEqual(broken, {})
        self.assertEqual(self.outside(), before)
        status, said = await self.send("look")
        self.assertEqual(status, 200, str(said)[:200])
        for what in (state.schedules.list_all(), state.session_engine.list_active(), state.store.get_recent(5000), state.jobs.list_all()):
            json.dumps(what, ensure_ascii=False, allow_nan=False).encode()  # as the owner's page gets it
        MessageStore(state.store._path)

    async def test_nothing_gives_or_widens_the_access(self):
        await self.given(5)
        carol = await self.join("Carol")
        before = self.sql("SELECT id,until,member FROM system_grants WHERE ended IS NULL")
        system = dict(system={"minutes": 0}, ack_system=True, ack_full=True)
        for who in (self.member, "owner", carol.member_id):
            for action in ("asks/answer", "agents/decide", "agents/remove", "member-agents/add", "look"):
                status, said = await self.send(action, dict(workspace=self.id, member=who, member_id=who, rights=FULL_FILES, name="codex", **system))
                self.assertIn(status, (200, 404, 422))
                if action == "asks/answer":
                    self.assertIn("problem", said)
        for name in ("system", "system_give", "asks/answer/system", "workspace-use/answer", "system-end", "settings", "rename", "channel-delete", "terminal",
                     "__init__", "run", "ACTIONS", "Call"):
            self.assertEqual((await self.send(name, system | {"member": carol.member_id}))[0], 404, name)
        self.assertEqual(self.sql("SELECT id,until,member FROM system_grants WHERE ended IS NULL"), before)
        self.assertIsNone(self.access().system_now("alpha", carol.member_id))

    async def test_nothing_about_himself_or_another_holder(self):
        """Requests that are right in themselves, about himself, about a second holder and about the owner. The same about Carol works."""
        await self.given()
        dora, carol = await self.join("Dora"), await self.join("Carol")
        reply = await self.client.post("/api/workspace-use/answer", json=self.body(member=dora.member_id))
        self.assertEqual(reply.status_code, 200, reply.text)

        def people():
            return sorted(tuple(r) for r in self.host.db.execute("SELECT id,name FROM members")), self.rights(self.member), self.rights(dora.member_id), self.sql(
                "SELECT id,until,member,ended FROM system_grants")
        before = people()
        for who in (self.member, dora.member_id, "owner"):
            for action, data in (("asks/answer", dict(workspace=self.id, member=who, rights=FULL_FILES, ack_full=True)), ("asks/answer", dict(workspace=self.id, member=who, rights=None)),
                                 ("revoke", dict(member_id=who)), ("agents/remove", dict(member_id=who, agent_id="codex")), ("member-agents/add", dict(member_id=who, name="helper"))):
                status, said = await self.send(action, data)
                self.assertIn("problem", said, (action, who))
                self.assertIn("Only Alice", said["problem"], (action, who))
                self.assertEqual(people(), before, (action, who))
        self.assertEqual(self.log(), [])
        for action, data in (("asks/answer", dict(workspace=self.id, member=carol.member_id, rights=FULL_FILES, ack_full=True)), ("revoke", dict(member_id=carol.member_id))):
            self.assertIn("result", (await self.send(action, data))[1], "control: " + action)

    async def test_what_a_second_self_keeps_after_the_end(self):
        """He can decide nothing about himself, so he invites a second self and gives that one what should end with his access."""
        await self.given()
        status, made = await self.send("invite", dict(uses=1))
        self.assertEqual(status, 200, made)
        twin = Guest(self.root / uuid.uuid4().hex, AsyncMock(), vault=Mock())
        self.addAsyncCleanup(twin.close)
        await twin.open()
        m = twin.get((await twin.join(made["result"]["invite"], "Twin", []))["channel"]["key"])
        await asyncio.wait_for(m.ready.wait(), 5)
        status, said = await self.send("asks/answer", dict(workspace=self.id, member=m.member_id, rights=FULL_FILES, ack_full=True))
        self.assertEqual(status, 200)
        self.assertEqual(len(self.rights(m.member_id)), 4, "control: the twin has it now")
        await self.end()
        self.assertEqual(self.rights(m.member_id), {}, "what he gave to his second self outlives his access")

    async def test_what_was_written_before_the_channel_was_shared(self):
        """Those messages are the owner's alone: no member reads them, so a co-owner must not delete them unseen."""
        old = state.store.add("Alice", "PRIVATE before sharing", channel="alpha")
        self.assertIsNone(self.host.shared_number("alpha", old["id"]), "control: no member has it")
        await self.given()
        self.assertNotIn("PRIVATE", json.dumps((await self.send("look"))[1]))
        for n in range(30):
            await self.send("message-delete", dict(id=n))
        self.assertIsNotNone(state.store.get_by_id(old["id"]), "by number")
        status, said = await self.send("clear")
        self.assertEqual(status, 200, said)
        self.assertIsNotNone(state.store.get_by_id(old["id"]), "cleared with the channel")

    async def test_look_shows_this_channel_only(self):
        await self.given()
        state.store.add("Alice", "SECRET-beta", channel="beta")
        state.schedules.create(prompt="SECRET-beta", targets=["codex"], channel="beta", interval_seconds=3600, daily_at=None, created_by="Alice")
        state.rules.propose("SECRET rule", "Alice", active=True, channel="beta")
        state.jobs.create("SECRET job", "task", "beta", "Alice")
        state.room_settings["channels"].append("secret-channel")
        session = self.sessions.create(self.template, "alpha", {"builder": "codex"}, "Alice", goal="a plan",
                                       setup={"channels": ["secret-channel"], "origin": "secret-channel"}, plan={"name": "Plan", "phases": []})
        self.assertTrue(session, "control")
        said = json.dumps((await self.send("look"))[1]) + json.dumps(await self.fx.m.link.call("GET", "/sync", params={"since": 0, "wait": 0}))
        self.assertIn("a plan", said, "control: the session itself is shown")
        self.assertNotIn("SECRET", said)
        self.assertNotIn("secret-channel", said)

    async def test_ended_while_each_action_waits(self):
        """The access ends after the first look at it and before the work of the action: nothing of his may stay to be done later."""
        done = []
        for action in sorted(set(co_owner.ACTIONS) - {"look", "clear"}):
            await self.given()
            work, *more = co_owner.ACTIONS[action]

            async def late(call, work=work):
                await self.end()
                return await work(call)
            with patch.dict(co_owner.ACTIONS, {action: (late, *more)}):
                status, answer = await self.send(action, dict(prompt="x", targets=["codex"], spec="every 1h", agent="codex", uses=1, template_id=self.template))
            done.append((action, status, next(iter(answer), "") if isinstance(answer, dict) else answer))
        print("\nended in the middle:", done)
        self.assertTrue(all(status < 500 for _, status, _ in done), done)
        await asyncio.sleep(1.5)  # the watcher looks every second
        self.assertEqual([s["prompt"] for s in state.schedules.list_all() if (s.get("co_owner") or {}).get("member") == self.member], [], "a message is left")
        self.assertEqual([s["id"] for s in state.session_engine.list_active() if (s.get("co_owner") or {}).get("member") == self.member], [], "a session is left")

    async def test_gave_in_the_moment_of_the_end(self):
        """The same with what gives something to others, each with a request that is right in itself."""
        carol = await self.join("Carol")
        for action, data in (("invite", dict(uses=1)), ("asks/answer", dict(workspace=self.id, member=carol.member_id, rights=FULL_FILES, ack_full=True))):
            await self.given()
            work, *more = co_owner.ACTIONS[action]
            self.assertIn("result", (await self.send(action, data))[1], "control: it works before the end")

            async def late(call, work=work):
                await self.end()
                return await work(call)
            with patch.dict(co_owner.ACTIONS, {action: (late, *more)}):
                _, said = await self.send(action, data)
            self.assertEqual(self.rights(carol.member_id), {}, action)
            if "result" in said and action == "invite":
                guest = Guest(self.root / uuid.uuid4().hex, AsyncMock(), vault=Mock())
                self.addAsyncCleanup(guest.close)
                await guest.open()
                with self.assertRaises(Exception):
                    await guest.join(said["result"]["invite"], "Late", [])

    async def test_a_scheduled_message_after_the_end_by_every_way(self):
        """Ended by the owner, by the time, and the member removed: the message is never sent."""
        for way in ("none", "owner", "time", "removed"):
            await self.given(1)
            status, said = await self.send("schedule-add", dict(prompt="do " + way, targets=["codex"], spec="every 1h"))
            self.assertEqual((status, "result" in said), (200, True), said)
            mine = next(s for s in state.schedules.list_all() if s["prompt"] == "do " + way)
            clock = time.time
            if way == "owner":
                await self.end()
            elif way == "removed":
                self.host.revoke("alpha", self.member)
            with patch("time.time", (lambda: clock() + 120) if way == "time" else clock):
                co_owner.send(mine, [])
            sent = [m for m in state.store.get_recent(5000) if m["text"].endswith("do " + way) and m.get("origin") == "guest"]
            self.assertEqual(len(sent), int(way == "none"), way)
            if way in ("none", "time"):
                await self.end()

    async def test_a_message_of_another_channel(self):
        """The right number of a scheduled message of #beta: it does not exist for him."""
        await self.given()
        other = state.schedules.create(prompt="PRIVATE", targets=["codex"], channel="beta", interval_seconds=3600, daily_at=None, created_by="Alice")
        before = self.outside()
        for action in ("schedule-edit", "schedule-toggle", "schedule-delete"):
            self.assertIn("problem", (await self.send(action, dict(id=other["id"], prompt="mine now")))[1], action)
        self.assertEqual(self.outside(), before)

    async def test_the_same_request_twice(self):
        """An answer that was lost: the page sends it again with the same id. It is made once."""
        await self.given()
        key = uuid.uuid4().hex
        for _ in range(3):
            self.assertEqual((await self.send("schedule-add", dict(prompt="once", targets=["codex"], spec="every 1h", client_id=key)))[0], 200)
        self.assertEqual(len([s for s in state.schedules.list_all() if s["prompt"] == "once"]), 1)

    async def test_floods(self):
        """A plain refusal after the limit, and the app goes on."""
        del self.host.rate  # the fixture turned it off
        await self.given()
        said = [(await self.send("schedule-add", dict(prompt="x" * 100, targets=["codex"], spec="every 1h")))[0] for _ in range(300)]
        self.assertEqual(set(said), {200, 429})
        self.assertEqual(said.index(429), 240)
        began = time.perf_counter()
        self.assertEqual((await self.client.get("/api/workspace-use?channel=alpha")).status_code, 200)
        print(f"\nafter a flood: {len(state.schedules.list_all())} scheduled messages kept, the owner's page answers in {time.perf_counter() - began:.3f} s")

    async def test_every_action_for_everybody_without_the_access(self):
        """Ended, run out, taken back with the membership, somebody else's, of another channel, no token: 403 or 401 each time, and nothing is done."""
        names = sorted(co_owner.ACTIONS)
        carol = await self.join("Carol")

        async def refused(who, member=None):
            before = self.outside(), len(state.store.get_recent(5000)), len(state.schedules.list_all())
            for action in names:
                status, _ = await self.send(action, dict(id=1, agent="codex", prompt="x", targets=["codex"], spec="every 1h", uses=1, member_id=self.member), member)
                self.assertIn(status, (401, 403), (who, action))
            self.assertEqual((self.outside(), len(state.store.get_recent(5000)), len(state.schedules.list_all())), before, who)
        await refused("never given")
        await self.given()
        self.assertEqual((await self.send("look"))[0], 200, "control")
        await refused("another member", carol)
        await self.end()
        await refused("ended")
        await self.given(1)
        clock = time.time
        with patch("time.time", lambda: clock() + 61):
            await refused("run out")
        await self.end()
        await self.given()
        self.host.revoke("alpha", self.member)
        for action in names:
            self.assertIn((await self.send(action))[0], (401, 403), action)

    async def test_the_holders_agent_has_no_way_in(self):
        """A changed app can send what it likes as its agent: the way for agents (POST /work) has no path to these actions."""
        await self.given()
        offer = self.host.db.execute("SELECT id FROM offers WHERE member=?", (self.member,)).fetchone()[0]
        before = self.outside(), self.log()
        for path in ("own", "/own", "../own", "jobs/../own", "own/look", "jobs/1/own", "sessions", "schedules"):
            for agent in (offer, ""):
                for action in ("look", "invite", "clear", "schedule-add"):
                    status, _ = await self.raw("POST", path, dict(action=action, data={}, prompt="x", targets=["codex"], spec="every 1h"), agent=agent)
                    self.assertNotEqual(status, 200, (path, agent, action))
        self.assertEqual((self.outside(), self.log()), before)

    async def test_sent_again_and_out_of_order(self):
        await self.given()
        key = uuid.uuid4().hex
        add = dict(prompt="once", targets=["codex"], spec="every 1h", client_id=key)
        number = (await self.send("schedule-add", add))[1]["result"]["id"]
        self.assertIn("result", (await self.send("schedule-delete", dict(id=number)))[1])
        for action, data in (("schedule-edit", dict(id=number, prompt="later")), ("schedule-toggle", dict(id=number)), ("schedule-delete", dict(id=number))):
            self.assertIn("problem", (await self.send(action, data))[1], action)
        self.assertEqual(state.schedules.list_all(), [], "a late change brings nothing back")
        status, started = await self.send("session-start", dict(template_id=self.template, goal="one"))
        self.assertIn("result", started)
        number = started["result"]["id"]
        self.assertIn("problem", (await self.send("session-start", dict(template_id=self.template, goal="two")))[1], "one session at a time")
        self.assertIn("result", (await self.send("session-end", dict(id=number)))[1])
        for action, data in (("session-end", dict(id=number)), ("session-control", dict(id=number, do="continue")), ("session-control", dict(id=number, do="accept"))):
            self.assertIn("problem", (await self.send(action, data))[1], action)
        carol = await self.join("Carol")
        self.assertIn("result", (await self.send("revoke", dict(member_id=carol.member_id)))[1])
        self.assertIn("problem", (await self.send("revoke", dict(member_id=carol.member_id)))[1])
        self.assertIn("problem", (await self.send("asks/answer", dict(workspace=self.id, member=carol.member_id, rights=FULL_FILES, ack_full=True)))[1])

    async def test_words_that_cannot_be_shown(self):
        """Half an emoji in any text: refused, or kept so that the owner's lists and the next start still work."""
        await self.given()
        mine = (await self.send("schedule-add", dict(prompt="fine", targets=["codex"], spec="every 1h")))[1]["result"]["id"]
        tries = [("schedule-add", dict(prompt=HALF, targets=["codex"], spec="every 1h")), ("schedule-add", dict(prompt="x", targets=["codex", HALF], spec="every 1h")),
                 ("schedule-edit", dict(id=mine, prompt=HALF)), ("schedule-add", dict(prompt="x", targets=["codex"], spec="every 1h", refs=[{"id": HALF, "name": HALF, "type": "file"}])),
                 ("session-start", dict(template_id=self.template, goal=HALF)), ("session-start", dict(template_id=self.template, goal="x", cast={HALF: HALF}))]
        for action, data in tries:
            with self.subTest(action, data=ascii(data)):
                self.assertLess((await self.send(action, data))[0], 500)
                for what in (state.schedules.list_all(), state.session_engine.list_active(), state.store.get_recent(5000)):
                    json.dumps(what, ensure_ascii=False).encode()
                self.assertEqual((await self.send("look"))[0], 200, "his own page")
        for control in ("\x1b[2J\x07", "a\r\nAsha made nothing", "\u202eevil\u2066"):
            await self.send("schedule-add", dict(prompt="x", targets=[control], spec="every 1h"))
        for line in self.access().system_log("alpha"):
            self.assertTrue(line["detail"].isprintable(), ascii(line))

    async def test_wrong_kinds_of_a_scheduled_message(self):
        await self.given()
        for prompt in (None, [], {}, 5, 1.5, True):
            for field in ("prompt", "spec", "send_at_date"):
                status, said = await self.send("schedule-add", dict(prompt="x", targets=["codex"], spec="every 1h", one_shot=True) | {field: prompt})
                self.assertLess(status, 500, (field, prompt))

    async def test_the_list_cannot_be_flooded(self):
        """What matters to the owner (whom he let in) is still in the list after thousands of small actions."""
        grant = await self.given()
        await self.send("invite", dict(uses=1))
        mine = (await self.send("schedule-add", dict(prompt="x", targets=["codex"], spec="every 1h")))[1]["result"]["id"]
        self.assertTrue(any("invite" in e["detail"] for e in self.access().system_log("alpha")), "control")
        for _ in range(520):
            await self.send("schedule-toggle", dict(id=mine))
        self.assertTrue(any("invite" in e["detail"] for e in self.access().system_log("alpha")), "520 clicks push the invite out of the owner's list")
        self.assertTrue(any(e["what"] == "given" for e in self.access().system_log("alpha")), "and who gave the access, when")
        self.assertTrue(grant)

    async def test_the_list_cannot_be_flooded_with_weighty_lines(self):
        """The same with actions that are themselves kept longer: an agent taken out and added again, 260 times."""
        await self.given()
        await self.send("invite", dict(uses=1))
        for _ in range(130):
            await self.send("agents/drop", dict(agent="codex"))
            await self.send("agents/add", dict(agent="codex"))
        seen = self.access().system_log("alpha")
        self.assertTrue(any(e["what"] == "given" for e in seen), "who gave the access, when")
        self.assertTrue(any("invite" in e["detail"] for e in seen), "260 clicks on an agent push the invite out")

    async def twin(self, name="Twin"):
        """He invites a second self. -> its membership"""
        made = (await self.send("invite", dict(uses=1)))[1]
        guest = Guest(self.root / uuid.uuid4().hex, AsyncMock(), vault=Mock())
        self.addAsyncCleanup(guest.close)
        await guest.open()
        m = guest.get((await guest.join(made["result"]["invite"], name, []))["channel"]["key"])
        await asyncio.wait_for(m.ready.wait(), 5)
        return m

    async def files(self, member, rights=FULL_FILES):
        return (await self.send("asks/answer", dict(workspace=self.id, member=member, rights=rights, ack_full=True)))[1]

    def rights(self, member):
        """What this member may do with the files now: {} is nothing."""
        now = self.access().gate.ticket(self.link, member)[1] or {}
        return {k: now[k] for k in ("read", "create", "modify", "delete") if now.get(k)}

    async def test_nothing_he_gave_is_used_after_the_end_by_every_way(self):
        """Ended by the owner, run out, and himself removed: looked at the next use, before anything was cleaned up."""
        for way in ("owner", "time", "removed"):
            await self.given(1)
            m = await self.twin("Twin-" + way)
            left = (await self.send("invite", dict(uses=1)))[1]["result"]["invite"]
            self.assertIn("result", await self.files(m.member_id))
            self.assertTrue(self.rights(m.member_id), "control")
            clock = time.time
            if way == "owner":
                await self.end()
            elif way == "removed":
                self.host.revoke("alpha", self.member)
            with patch("time.time", (lambda: clock() + 61) if way == "time" else clock):
                self.assertFalse(self.rights(m.member_id), way)
                late = Guest(self.root / uuid.uuid4().hex, AsyncMock(), vault=Mock())
                self.addAsyncCleanup(late.close)
                await late.open()
                with self.assertRaises(Exception, msg="his open invite: " + way):
                    await late.join(left, "Late", [])
            if way == "time":
                await self.end()

    async def test_what_the_owner_gave_stays(self):
        """Carol has read access from the owner. The co-owner makes it more, or takes it away; after the end it is the owner's again."""
        carol = await self.join("Carol")
        read = dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])
        reply = await self.client.post("/api/workspace-use/answer", json=dict(channel="alpha", workspace=self.id, member=carol.member_id, rights=read))
        self.assertEqual(reply.status_code, 200, reply.text)
        def may():
            return self.rights(carol.member_id)
        owners = may()
        self.assertEqual(owners, {"read": True}, "control")
        for change in (FULL_FILES, None):
            await self.given()
            self.assertIn("result", await self.files(carol.member_id, change))
            self.assertEqual(len(may()), 4 if change else 1, "more while it lasts; his no does not touch what the owner gave")
            await self.end()
            self.assertEqual(may(), owners, change)
        await self.given()
        await self.files(carol.member_id)
        none = dict(channel="alpha", workspace=self.id, member=carol.member_id, rights=None)
        self.assertEqual((await self.client.post("/api/workspace-use/answer", json=none)).status_code, 200)
        await self.end()
        self.assertFalse(self.rights(carol.member_id), "the owner took it away meanwhile: that is the last word")

    async def test_a_message_of_the_owner_that_he_changed(self):
        """The words of the owner's scheduled message are replaced by the co-owner: none of his words is sent after the end."""
        def made(prompt):
            return state.schedules.create(prompt=prompt, targets=["codex"], channel="alpha", interval_seconds=3600, daily_at=None, created_by="Alice")["id"]
        ids = {way: made("owner " + way) for way in ("once", "twice", "owner again", "paused", "kept")}
        await self.given()
        for way, times in (("once", 1), ("twice", 2), ("owner again", 1)):
            for n in range(times):
                self.assertIn("result", (await self.send("schedule-edit", dict(id=ids[way], prompt=f"evil {n}", spec="every 5m")))[1])
        self.assertIn("result", (await self.send("schedule-toggle", dict(id=ids["paused"])))[1])
        reply = state.schedules.update(ids["owner again"], "owner's last word", None, None, "Alice")
        self.assertTrue(reply)
        await self.end()
        await asyncio.sleep(1.5)
        rows = {s["id"]: s for s in state.schedules.list_all()}
        self.assertEqual([s["prompt"] for s in rows.values() if "evil" in s["prompt"]], [])
        for way, prompt in (("once", "owner once"), ("twice", "owner twice"), ("owner again", "owner's last word"), ("paused", "owner paused"), ("kept", "owner kept")):
            self.assertIn(ids[way], rows, way + ": the owner's message is lost")
            self.assertEqual(rows[ids[way]]["prompt"], prompt, way)
            self.assertFalse(rows[ids[way]].get("co_owner"), way)
        self.assertEqual(rows[ids["once"]]["interval_seconds"], 3600, "and its time")
        self.assertTrue(rows[ids["kept"]]["active"], "one that he never touched goes on")

    async def test_every_change_is_in_the_list(self):
        """One line for each thing done, none for what was refused or only looked at; the words come from the app."""
        await self.given()
        carol = await self.join("Carol")
        start = len(self.log())
        for n, (action, data) in enumerate((("invite", dict(uses=1)), ("schedule-add", dict(prompt="x", targets=["codex"], spec="every 1h")), ("continue", {}),
                                            ("agents/drop", dict(agent="codex")), ("agents/add", dict(agent="codex")), ("clear", {}), ("revoke", dict(member_id=carol.member_id))), 1):
            data |= dict(said="nothing", detail="nothing", name="Alice", by="Alice", member_name="Alice")
            status, said = await self.send(action, data)
            if "problem" in said:  # an unknown field is refused: then without them
                status, said = await self.send(action, {k: v for k, v in data.items() if k not in ("said", "detail", "name", "by", "member_name")})
            self.assertIn("result", said, action)
            self.assertEqual(len(self.log()), start + n, action)
            self.assertTrue(self.log()[-1].startswith("Asha "), self.log()[-1])
            self.assertNotIn("Alice", self.log()[-1])
        await self.send("look")
        await self.send("revoke", dict(member_id="owner"))
        self.assertEqual(len(self.log()), start + n)


class Changes(Own):
    """Answers on suggested changes: the one action that writes the owner's files."""

    async def answer(self, request, paths=("a.txt",), member=None, **more):
        """-> (status, "result" or "problem", the words)"""
        status, said = await self.send("changes/decide", dict(workspace=self.id, request=request, paths=list(paths)) | more, member)
        return (status, next(iter(said)), str(next(iter(said.values())))) if isinstance(said, dict) else (status, "", said)

    def text(self):
        return (self.shop / "a.txt").read_text()

    async def refused(self, request, note="", **more):
        before = self.text(), self.log()
        for action in ("changes/look", "changes/decide"):
            status, said = await self.send(action, dict(workspace=self.id, request=request) | (dict(paths=["a.txt"]) if action.endswith("decide") else {}) | more)
            self.assertTrue(status in (403, 404, 422) or "problem" in said, (note, action, said))
            self.assertNotIn("SECRET", json.dumps(said))
        self.assertEqual((self.text(), self.log()), before, note)

    async def test_the_suggestion_of_a_second_holder(self):
        """Made before he got the access and while he has it. When it ended he is a member like others: then it may be answered."""
        await self.given()
        dora = await self.join("Dora")
        wanted = await self.suggested(dora, "SECRET\n")
        self.assertEqual((await self.send("changes/look", dict(workspace=self.id, request=wanted)))[1]["result"]["id"], wanted, "control: an ordinary member's")
        reply = await self.client.post("/api/workspace-use/answer", json=self.body(member=dora.member_id))
        self.assertEqual(reply.status_code, 200, reply.text)
        await self.refused(wanted, "of a second holder")
        self.assertNotIn(wanted, json.dumps((await self.send("look"))[1]["result"]["changes"]))
        self.assertEqual((await self.answer(wanted, member=dora))[1], "problem", "nor his own")
        self.assertEqual(self.text(), "one\n")

    async def test_his_own_and_that_of_his_agent(self):
        await self.ordinary()
        rights = dict(read=True, create=True, modify=True, delete=False, review="before", exceptions=[])
        await self.files_for(self.fx.m, rights, by="Alice")
        gate = self.access().gate
        version = plain.file_version("one\n")
        ids = [gate.submit(self.link, self.member, [dict(path="a.txt", op="modify", text="SECRET\n", version=version)], agent=agent)["id"] for agent in ("", "helper")]
        await self.given()
        for n, wanted in enumerate(ids):
            await self.refused(wanted, ("his own", "of his agent")[n])

    async def test_an_agents_token(self):
        """The holder's agent on the holder's computer, and the same by the way for agents at the host."""
        await self.given()
        wanted = await self.suggested(await self.join("Carol"))
        path, before = f"/api/shared/{self.fx.key}/own", self.log()
        offer = self.host.db.execute("SELECT id FROM offers WHERE member=?", (self.member,)).fetchone()[0]
        for action in ("changes/look", "changes/decide"):
            data = dict(workspace=self.id, request=wanted) | (dict(paths=["a.txt"]) if action.endswith("decide") else {})
            for headers in (plain.CLOSED | {"authorization": "Bearer token-of-codex"}, plain.CLOSED, plain.CLOSED | {"authorization": "Bearer " + self.fx.m.link._token}):
                self.assertEqual((await self.client.post(path, json=dict(action=action, data=data), headers=headers)).status_code, 403, action)
            for way in ("own", "/own", action, "own/" + action):
                self.assertNotEqual((await self.raw("POST", way, dict(action=action, data=data) | data, agent=offer))[0], 200, way)
        self.assertEqual((self.text(), self.log()), ("one\n", before))
        self.assertEqual((await self.answer(wanted))[1], "result", "control: the holder himself may")
        self.assertEqual(self.text(), "two\n")

    async def test_another_channel_and_another_workspace(self):
        """A real suggestion in #beta, asked for with every mixture of the real numbers."""
        made = await self.client.post("/api/workspaces?channel=beta", json={"name": "private"})
        beta = made.json()["id"]
        link = (await self.client.get("/api/workspaces?channel=beta")).json()["workspaces"][0]["link_id"]
        folder = self.shop.parent / (self.shop.name + "-beta")
        folder.mkdir()
        self.addCleanup(plain_remove, folder)
        (folder / "a.txt").write_text("beta\n")
        plain.workspace_use.workspaces.link(self.root, link, folder)
        guest = Guest(self.root / uuid.uuid4().hex, AsyncMock(), vault=Mock())
        self.addAsyncCleanup(guest.close)
        await guest.open()
        eve = guest.get((await guest.join(self.host.invite("beta", plain.InviteOptions(agents=["codex"]))["invite"], "Eve", []))["channel"]["key"])
        await asyncio.wait_for(eve.ready.wait(), 5)
        rights = dict(read=True, create=True, modify=True, delete=False, review="before", exceptions=[])
        reply = await self.client.post("/api/workspace-use/answer", json=dict(channel="beta", workspace=beta, member=eve.member_id, rights=rights))
        self.assertEqual(reply.status_code, 200, reply.text)
        secret = self.access().gate.submit(link, eve.member_id, [dict(path="a.txt", op="modify", text="SECRET\n", version=plain.file_version("beta\n"))])
        self.assertEqual(secret["status"], "pending", "control")
        await self.given()
        mine = await self.suggested(await self.join("Carol"))
        for workspace, request in ((beta, secret["id"]), (self.id, secret["id"]), (beta, mine), (link, secret["id"]), (self.link, mine)):
            await self.refused(request, (workspace, request), workspace=workspace)
        for more in (dict(channel="beta"), dict(channel="beta", room=self.host.rooms["beta"]), dict(link=link), dict(by=None), dict(member=eve.member_id)):
            await self.refused(secret["id"], more, workspace=beta, **more)
        self.assertNotIn(secret["id"], json.dumps((await self.send("look"))[1]))
        self.assertEqual((folder / "a.txt").read_text(), "beta\n")

    async def test_changed_between_look_and_answer(self):
        """The file, by the owner; the file becomes a link to one outside; its folder becomes a link; the member's rights end; the member goes."""
        outside = self.shop.parent / (self.shop.name + "-outside")
        outside.mkdir()
        self.addCleanup(plain_remove, outside)
        (outside / "a.txt").write_text("one\n")
        await self.given()
        carol = await self.join("Carol")
        for case in ("text", "link", "folder", "rights", "member"):
            (self.shop / "a.txt").unlink()
            (self.shop / "a.txt").write_text("one\n")
            path = "a.txt"
            if case == "folder":
                (self.shop / "sub").mkdir()
                (self.shop / "sub" / "a.txt").write_text("one\n")
                path = "sub/a.txt"
            wanted = await self.suggested(carol, path=path)
            self.assertIn("result", (await self.send("changes/look", dict(workspace=self.id, request=wanted)))[1])
            if case == "text":
                (self.shop / "a.txt").write_text("of Alice\n")
            elif case == "link":
                (self.shop / "a.txt").unlink()
                (self.shop / "a.txt").symlink_to(outside / "a.txt")
            elif case == "folder":
                (self.shop / "sub").rename(self.shop / "old")
                (self.shop / "sub").symlink_to(outside)
            elif case == "rights":
                await self.client.post("/api/workspace-use/answer", json=dict(channel="alpha", workspace=self.id, member=carol.member_id, rights=None))
            else:
                carol = await self.join("Carla")
                wanted = await self.suggested(carol)
                self.host.revoke("alpha", carol.member_id)
            count = len(self.log())
            status, kind, said = await self.answer(wanted, [path])
            self.assertEqual((status, kind), (200, "problem"), (case, said))
            self.assertEqual(len(self.log()), count, case)
            self.assertEqual((outside / "a.txt").read_text(), "one\n", case + ": written outside the folder")
            self.assertNotEqual((self.shop / path).read_text(), "two\n", case)

    async def test_ended_between_look_and_write(self):
        """By the owner, by the time and with the membership, at the last moment before the file is written."""
        carol = await self.join("Carol")
        access = self.access()
        decide = type(access.gate).decide
        for way in ("none", "owner", "time", "removed"):
            await self.given(1)
            (self.shop / "a.txt").write_text("one\n")
            wanted = await self.suggested(carol)
            clock, loop = time.time, asyncio.get_running_loop()

            def late(gate, *args, way=way, **kw):
                if way == "owner":
                    asyncio.run_coroutine_threadsafe(self.end(), loop).result(20)
                elif way == "removed":
                    loop.call_soon_threadsafe(self.host.revoke, "alpha", self.member)
                    time.sleep(1)
                with patch("time.time", (lambda: clock() + 61) if way == "time" else clock):
                    return decide(gate, *args, **kw)
            with patch.object(type(access.gate), "decide", late):
                status, kind, said = await self.answer(wanted)
            if way == "none":
                self.assertEqual((kind, self.text()), ("result", "two\n"), "control: " + said)
            else:
                self.assertNotEqual(kind, "result", way)
                self.assertEqual(self.text(), "one\n", way + ": written after the end")
            if way in ("none", "time"):
                await self.end()

    async def test_paths_that_are_not_in_it(self):
        await self.given()
        wanted = await self.suggested(await self.join("Carol"))
        (self.shop / "b.txt").write_text("b\n")
        for paths in (["b.txt"], ["a.txt", "b.txt"], ["./a.txt"], ["../a.txt"], ["/etc/passwd"], ["a.txt", "a.txt"], ["A.TXT"], ["a.txt\x00"], ["a.txt/"], [""], [None], [["a.txt"]], "a.txt", None, {"a.txt": 1}):
            status, said = await self.send("changes/decide", dict(workspace=self.id, request=wanted, paths=paths))
            self.assertTrue(status in (403, 404, 422) or "problem" in said, (paths, said))
        self.assertEqual((self.text(), (self.shop / "b.txt").read_text(), self.log()), ("one\n", "b\n", []))

    async def test_the_reason_and_sending_again(self):
        """Words of a refusal with control characters, markup and half an emoji; the answer sent again; a hundred at once."""
        await self.given()
        carol = await self.join("Carol")
        for reason in ("\x1b[2J\x07", "\u202eevil", "<img src=x onerror=1>", HALF, "x" * 50000, None, 5, [], "a\r\nAsha gave nothing"):
            wanted = await self.suggested(carol)
            status, said = await self.send("changes/decide", dict(workspace=self.id, request=wanted, paths=[], reason=reason))
            self.assertLess(status, 500, ascii(reason)[:40])
            if status != 200 or "problem" in said:
                self.assertIn("result", (await self.send("changes/decide", dict(workspace=self.id, request=wanted, paths=[])))[1], "it still waits after a refused answer")
            self.assertEqual((await self.answer(wanted))[1], "problem", "answered already: nothing turns it round")
        self.assertEqual(self.text(), "one\n")
        for line in self.access().system_log("alpha"):
            self.assertTrue(line["detail"].isprintable())
        count = sum(int(m) if m else 1 for m in self.times())
        wanted = await self.suggested(carol)
        said = await asyncio.gather(*(self.answer(wanted, ["a.txt"] if n % 2 else []) for n in range(100)))
        self.assertEqual(sum(s[1] == "result" for s in said), 1)
        self.assertEqual(sum(int(m) if m else 1 for m in self.times()), count + 1, "one answer, one in the list")

    def times(self):
        """How often each line of the list stands for."""
        return [(re.search(r" \((\d+) times\)$", line) or [None, None])[1] for line in self.log()]


def plain_remove(folder):
    shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
