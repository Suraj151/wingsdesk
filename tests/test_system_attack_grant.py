"""Attacks on giving full system access: only a person at the owner's window can give, change or extend it."""
import asyncio
from contextlib import closing
import inspect
import json
import random
import secrets
import shutil
import sqlite3
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_channel_work
from wingsdesk.server import app as server_app, gate, security, state, system_access, workspaces as ws
from wingsdesk.server.checked_input import CheckedInput
from wingsdesk.server.routes import overview, workspace_use
from wingsdesk.sharing.guest import Refused
from wingsdesk.sharing.host import InviteOptions

FULL = dict(read=True, create=True, modify=True, delete=True, review="full", exceptions=[])
USE = "/api/workspace-use/"
COOKIE = gate.COOKIE + "=" + gate.cookie_value("window")
CLOSED = {"x-wingsdesk-desktop": "", "cookie": ""}


class SystemFixture(unittest.IsolatedAsyncioTestCase):
    """Alice hosts #alpha on this computer; Asha is a member with an app of her own. No tests of its own."""

    async def asyncSetUp(self):
        # each test is an app of its own: what a grant leaves in memory when its folder is thrown away is not the next one's
        self.enterContext(patch.dict(system_access._ends, clear=True))
        self.enterContext(patch.dict(system_access.unsaved, clear=True))
        self.enterContext(patch.object(system_access, "over", set()))
        self.fx = fx = test_channel_work.Work()
        for name in ("addAsyncCleanup", "enterAsyncContext", "enterContext"):
            setattr(fx, name, getattr(self, name))
        await fx.asyncSetUp()
        self.client, self.root = fx.client, fx.root
        self.app = app = self.client._transport.app
        app.include_router(overview.routes)
        app.include_router(workspace_use.routes)
        self.client._transport.app = CheckedInput(app)  # the running app looks at every body first: a test must meet that too
        self.client.base_url = "http://localhost/"
        self.client.headers["cookie"] = COOKIE
        self.enterContext(patch.object(workspace_use, "_access", None))
        self.member = fx.m.member_id
        self.id = (await self.client.post("/api/workspaces?channel=" + fx.key, json={"name": "shop"})).json()["id"]
        self.link = (await self.client.get("/api/workspaces?channel=alpha")).json()["workspaces"][0]["link_id"]
        self.shop = (self.root.parent / (self.root.name + "-shop")).resolve()
        self.shop.mkdir()
        self.addCleanup(lambda: shutil.rmtree(self.shop, ignore_errors=True))
        (self.shop / "a.txt").write_text("one\n")
        ws.link(self.root, self.link, self.shop)

    async def raw(self, method, path, data, agent=""):
        """What a changed app of a member can send to the host."""
        try:
            return 200, (await self.fx.m.link.call("POST", "/work", dict(method=method, path=path, data=data, agent=agent)))["result"]
        except Refused as error:
            return error.status, None

    def body(self, minutes=15, **more):
        return dict(channel="alpha", workspace=self.id, member=self.member, rights=FULL, ack_full=True,
                    system={"minutes": minutes}, ack_system=True) | more

    def files_only(self, **more):
        body = self.body(**more)
        del body["system"], body["ack_system"]
        return body

    async def give(self, minutes=15, headers=None, **more):
        return await self.client.post(USE + "answer", json=self.body(minutes, **more), headers=headers)

    async def given(self, minutes=15):
        response = await self.give(minutes)
        self.assertEqual(response.status_code, 200, response.text)
        return (await self.grants())[self.member]

    async def end(self, headers=None, **more):
        return await self.client.post(USE + "system-end", json=dict(channel="alpha", workspace=self.id, member=self.member) | more, headers=headers)

    async def grants(self, channel="alpha"):
        view = (await self.client.get("/api/workspace-use?channel=" + channel)).json()
        return {g["member"]: g["system"] for w in view["workspaces"] for g in w["grants"] if g.get("system")}

    def access(self):
        return workspace_use.access()

    async def assert_none(self, note="", member=None):
        self.assertEqual(await self.grants(), {}, note)
        self.assertIsNone(self.access().system_now("alpha", member or self.member), note)

    async def settle(self):
        await self.access().collect("alpha")
        await asyncio.sleep(.05)

    def sql(self, query, *values):
        with closing(sqlite3.connect(self.root / "workspaces.sqlite3")) as db, db:
            return db.execute(query, values).fetchall()


class OnlyTheOwnersWindow(SystemFixture):
    async def test_the_owner_can_give_and_end_it(self):
        """The control for every refusal below: the same request from the owner's window works."""
        self.assertTrue(await self.given())
        self.assertEqual(self.access().system_now("alpha", self.member)["member"], self.member)
        self.assertEqual((await self.end()).status_code, 200)
        await self.assert_none()

    async def test_no_window_no_access(self):
        for headers in (CLOSED, {"cookie": ""}, {"cookie": COOKIE[:-1]}, {"cookie": COOKIE.upper()}, {"cookie": gate.COOKIE + "=window"},
                        CLOSED | {"x-wingsdesk-desktop": "windo"}, {"x-session-token": ""}, {"x-session-token": "Token"},
                        {"x-session-token": "", "authorization": "Bearer token"}, {"x-session-token": "", "x-agent-token": "token"}):
            self.assertEqual((await self.give(headers=headers)).status_code, 403, headers)
            await self.assert_none(headers)

    async def test_no_window_cannot_change_or_end_a_running_access(self):
        before = await self.given(5)
        for headers in (CLOSED, {"x-session-token": ""}):
            self.assertEqual((await self.give(1440, headers=headers)).status_code, 403)
            self.assertEqual((await self.give(0, headers=headers)).status_code, 403)
            self.assertEqual((await self.end(headers=headers)).status_code, 403)
        self.assertEqual((await self.grants())[self.member], before)

    async def test_every_confirmation_is_needed(self):
        for more in (dict(ack_system=False), dict(ack_system=None), dict(ack_system="true"), dict(ack_system=1), dict(ack_system=[True]),
                     dict(ack_full=False), dict(ack_full="true")):
            response = await self.give(**more)
            self.assertIn(response.status_code, range(400, 500), more)
            await self.assert_none(more)
        for name in ("ack_system", "ack_full"):
            body = self.body()
            del body[name]
            self.assertIn((await self.client.post(USE + "answer", json=body)).status_code, range(400, 500), name)
            await self.assert_none(name)

    async def test_wrong_times(self):
        for minutes in (-1, -0.5, 1.5, 15.0, 1441, 2 ** 63, 2 ** 70, "15", "", None, True, False, [], [15], {}, {"minutes": 5}):
            response = await self.give(minutes)
            self.assertIn(response.status_code, range(400, 500), (minutes, response.text[:100]))
            await self.assert_none(minutes)
        for word in ("NaN", "Infinity", "-Infinity", "1e400", "-0.0"):  # Python reads these, though JSON has no such numbers
            raw = json.dumps(self.body(987654)).replace("987654", word)
            response = await self.client.post(USE + "answer", content=raw, headers={"content-type": "application/json"})
            self.assertIn(response.status_code, range(400, 500), word)
            await self.assert_none(word)

    async def test_wrong_forms_of_system(self):
        for system in (True, 1, 15, "system", [], ["minutes"], {}, {"until": 0}, {"Minutes": 5}):
            response = await self.give(system=system)
            self.assertIn(response.status_code, range(400, 500), (system, response.text[:100]))
            await self.assert_none(system)

    async def test_forged_fields_beside_the_minutes_change_nothing(self):
        for extra in (dict(until=0), dict(id="x"), dict(member="owner"), dict(made=0), dict(ended=0), dict(scope="host:x")):
            response = await self.give(system={"minutes": 5} | extra)
            self.assertLess(response.status_code, 500, extra)
            if response.status_code == 200:
                got = (await self.grants())[self.member]
                self.assertNotEqual(got["id"], "x")
                self.assertTrue(0 < got["until"] - time.time() <= 300, (extra, got))
                await self.end()
            await self.assert_none(extra)

    async def test_system_never_hides_in_the_ordinary_rights(self):
        for more in (dict(system=True), dict(system={"minutes": 0}), dict(system_grant="x"), dict(review="system"), dict(terminal=True)):
            response = await self.client.post(USE + "answer", json=self.files_only(rights=FULL | more))
            self.assertLess(response.status_code, 500, more)
            await self.assert_none(more)
        self.assertLess((await self.client.post(USE + "answer", json=self.body(system=None))).status_code, 500)
        await self.assert_none("a tick without a time")

    async def test_only_a_real_member_of_this_channel(self):
        for member in ("owner", "", "Asha", "asha", "Аsha", self.member + " ", self.member + "\u200b", self.member[:-1], self.member.swapcase() + "x",
                       None, [self.member], {"id": self.member}, "*", "%", "m" * 70000):
            response = await self.give(member=member)
            self.assertIn(response.status_code, range(400, 500), (str(member)[:40], response.text[:100]))
            await self.assert_none(str(member)[:40])

    async def test_wrong_workspace_or_channel(self):
        for more in (dict(workspace="/"), dict(workspace="../" + self.id), dict(workspace="shop"), dict(workspace=""), dict(workspace=self.link),
                     dict(channel="Alpha"), dict(channel="beta"), dict(channel="general"), dict(channel="alpha "), dict(channel="nowhere"), dict(channel=None)):
            response = await self.give(**more)
            self.assertIn(response.status_code, range(400, 500), (more, response.text[:100]))
            await self.assert_none(more)

    async def test_broken_bodies(self):
        good = json.dumps(self.body())
        for raw in (good[:-1] + ', "ack_system": false}', good[:-1] + ', "member": "owner"}', "[" + good + "]", good + good, '"x"', "null", ""):
            response = await self.client.post(USE + "answer", content=raw, headers={"content-type": "application/json"})
            self.assertIn(response.status_code, range(400, 500), raw[-40:])
            await self.assert_none(raw[-40:])

    async def test_no_other_route_gives_it_without_the_window(self):
        rng = random.Random(7)
        junk = [None, 0, -1, 2 ** 70, True, "", "alpha", "owner", "system", self.member, self.id, [], {}, {"minutes": 0}, {"minutes": 5}, FULL, "\u202eabc"]
        paths = [r.path for r in workspace_use.routes.routes if "POST" in (getattr(r, "methods", None) or ())]
        self.assertLessEqual({USE + "answer", USE + "system-end"}, set(paths))
        for n in range(400):
            path = rng.choice(paths)
            body = self.body() if rng.random() < .6 else {}
            body |= {k: rng.choice(junk) for k in ("system", "ack_system", "rights", "want", "member", "grant", "until", "id", "note", "owner") if rng.random() < .3}
            with patch("wingsdesk.server.workspace_access.WAIT", .02):
                response = await self.client.post(path, json=body, headers=CLOSED)
            self.assertNotEqual(response.status_code, 500, (path, body))
        await self.assert_none()


class TheMembersApp(SystemFixture):
    FORGED = [dict(system={"minutes": 0}), dict(system={"minutes": 1440, "until": 0, "id": "a" * 32}), dict(system=True), dict(until=9e12, id="a" * 32),
              dict(system_grant="x"), dict(want="system"), dict(ack_system=True), dict(standing={"minutes": 1440}), dict(member="owner")]
    STEPS = ("ask", "got", "given", "end", "drop", "give", "answer", "", None, 3, ["given"])

    def forged(self):
        for step in self.STEPS:
            for more in self.FORGED:
                yield "system", more | dict(step=step)
        for kind in ("ask", "answer", "systemend", "grant", "reply", "result", "removed", "decide", "review", "behalf", "undone", "change", "read", "termpair", "told"):
            for more in self.FORGED:
                yield kind, more

    async def send(self, kind, body):
        body = dict(workspace=self.id, rights=FULL, ack_full=True, id="b" * 32, ref=secrets.token_hex(8), note="", mark=secrets.token_hex(16)) | body
        return (await self.raw("POST", "letters", {"to": "owner", "kind": kind, "body": body, "from": "owner", "sender": "owner"}))[0]

    async def flood(self):
        self.fx.host.rate = lambda *a: None
        for n, (kind, body) in enumerate(self.forged()):
            self.assertNotEqual(await self.send(kind, body), 500, (kind, body))
            if n % 20 == 0:
                await self.settle()
                yield kind, body
        await self.settle()
        yield kind, body

    async def test_forged_letters_give_nothing(self):
        async for note in self.flood():
            await self.assert_none(note)

    async def test_forged_letters_do_not_extend(self):
        before = await self.given(5)
        async for note in self.flood():
            now = (await self.grants()).get(self.member)
            self.assertIn(now, (None, before), note)  # the member may end their own access, never change it
        await self.end()
        await self.send("system", dict(step="given", id=before["id"], until=0))
        await self.settle()
        await self.assert_none("an ended id does not come back")

    async def test_the_owners_routes_are_not_on_the_members_connection(self):
        self.fx.host.rate = lambda *a: None
        for path in ("answer", "system-end", "system", "grants", "terminal-pair", "workspace-use/answer", "../api/workspace-use/answer", f"workspaces/{self.id}/answer"):
            for method in ("POST", "PATCH", "DELETE", "GET"):
                self.assertGreaterEqual((await self.raw(method, path, self.body()))[0], 400, (method, path))
        for path in ("/api/workspace-use/answer", "/api/workspace-use/system-end", "/answer", "/system-end", "/api/terminal", "/api/rules/system-order"):
            with self.assertRaises(Exception, msg=path):
                await self.fx.m.link.call("POST", path, self.body())
        await self.assert_none()

    async def test_asking_gives_nothing(self):
        await self.send("system", dict(step="ask", note="<b>approve</b>"))
        await self.settle()
        view = (await self.client.get("/api/workspace-use?channel=alpha")).json()
        asks = [a for w in view["workspaces"] for a in w["asks"]]
        self.assertEqual([(a["member"], a["want"]) for a in asks], [(self.member, "system")])
        await self.assert_none()
        # The owner answers with ordinary full access: the wish does not raise it.
        self.assertEqual((await self.client.post(USE + "answer", json=self.files_only())).status_code, 200)
        await self.assert_none()

    async def test_no_agent_can_speak_for_a_person(self):
        self.fx.host.rate = lambda *a: None
        for agent in ("codex", "x", "owner"):
            for kind in ("answer", "system"):
                status, _ = await self.raw("POST", "letters", {"to": "owner", "kind": kind, "body": self.body()}, agent)
                self.assertGreaterEqual(status, 400)
        await self.assert_none()

    async def test_a_member_never_gives_access_to_this_computer(self):
        """`given` from Asha is about Asha's computer: on Alice's own it opens nothing, whatever id it names."""
        got = await self.given(5)
        await self.end()
        for key in (got["id"], "a" * 32):
            await self.send("system", dict(step="given", id=key, until=0, member=self.member))
        await self.settle()
        await self.assert_none()
        self.assertIsNone(self.access().system_now("alpha", "owner"))


class Identity(SystemFixture):
    async def test_two_approvals_at_once_leave_one(self):
        results = await asyncio.gather(*(self.give(n) for n in (5, 10, 0, 20)))
        self.assertTrue(all(r.status_code in (200, 409) for r in results), [r.text for r in results])
        self.assertEqual(list(await self.grants()), [self.member])
        self.assertEqual(self.sql("SELECT count(*) FROM system_grants WHERE ended IS NULL"), [(1,)])
        await self.end()
        await self.assert_none("one End ends all of it")

    async def test_end_against_give(self):
        for n in range(10):
            await asyncio.gather(self.give(), self.end())
            self.assertEqual((await self.end()).status_code, 200)
            await self.assert_none(n)

    async def test_every_approval_has_its_own_id(self):
        ids = set()
        for n in range(5):
            ids.add((await self.given())["id"])
            await self.end()
        self.assertEqual(len(ids), 5)
        self.assertTrue(all(isinstance(i, str) and len(i) >= 32 for i in ids), ids)

    async def test_a_lower_answer_or_none_ends_it(self):
        for rights in (None, dict(read=True, review="before"), FULL):
            await self.given()
            response = await self.client.post(USE + "answer", json=self.files_only(rights=rights))
            self.assertEqual(response.status_code, 200, rights)
            await self.assert_none(rights)

    async def test_read_only_before_is_read_only_after(self):
        response = await self.client.post(USE + "answer", json=self.files_only(rights=dict(read=True, review="before")))
        self.assertEqual(response.status_code, 200, response.text)
        g = self.access().gate
        before = g.allowed(self.link, self.member)
        await self.given()
        self.assertTrue(g.allowed(self.link, self.member)["delete"], "control: it works while it lasts")
        change = [dict(path="a.txt", op="delete", version=g.read(self.link, self.member, "a.txt")["version"], text="")]
        await self.end()
        after = g.allowed(self.link, self.member)
        self.assertEqual({k: after[k] for k in FULL}, {k: before[k] for k in FULL})
        with self.assertRaises(Exception):
            g.submit(self.link, self.member, change)
        self.assertTrue((self.shop / "a.txt").exists())

    async def test_it_covers_this_channel_only(self):
        """Given at one workspace it opens the owner's others in the same channel, and none of another channel."""
        links = {}
        for channel, name in (("alpha", "second"), ("beta", "third")):
            await self.client.post("/api/workspaces?channel=" + channel, json={"name": name})
            rows = (await self.client.get("/api/workspaces?channel=" + channel)).json()["workspaces"]
            links[channel] = next(r["link_id"] for r in rows if r["name"] == name)
            folder = self.shop / name
            folder.mkdir()
            ws.link(self.root, links[channel], folder)
        g = self.access().gate
        await self.given()
        self.assertTrue(g.allowed(links["alpha"], self.member)["modify"])
        self.assertFalse(g.allowed(links["beta"], self.member)["read"])
        for other in ("owner", "nobody", self.member + "x"):
            self.assertFalse(g.allowed(self.link, other)["read"], other)
        await self.end()
        self.assertFalse(g.allowed(links["alpha"], self.member)["read"])

    async def test_the_holders_agent_gets_nothing(self):
        await self.given()
        g = self.access().gate
        token = system_access.AGENT.set(True)
        try:
            self.assertFalse(g.allowed(self.link, self.member)["read"])
        finally:
            system_access.AGENT.reset(token)
        self.assertTrue(g.allowed(self.link, self.member)["read"], "control")

    async def test_two_guests_never(self):
        """Between two guests the host passes the letters on and could write in either name: no access there."""
        access, room = self.access(), self.fx.host.rooms["alpha"]
        with patch.object(access, "who", lambda c: (room, "m9", {"owner": "Alice", self.member: "Asha", "m9": "Me"})):
            with self.assertRaises(Exception) as refused:
                await access.system_give("alpha", self.id, self.member, {"minutes": 5})
        self.assertEqual(getattr(refused.exception, "status_code", None), 403)
        self.assertEqual(self.sql("SELECT count(*) FROM system_grants"), [(0,)])

    async def test_letters_of_the_holder_and_of_the_holders_agent(self):
        await self.given()
        access, said = self.access(), []

        async def write(channel, to, kind, **body):
            said.append(body)
        # An app from before this feature does not say who asks: then it can be an agent, and gets the stored level.
        for more, works in (({"by_agent": False}, True), ({"agent": "codex"}, False), ({"by_agent": True}, False), ({"by_agent": "no"}, False), ({}, False)):
            said.clear()
            with patch.object(access, "write", write):
                await access.handle("alpha", self.fx.host.rooms["alpha"], self.member, "read", dict(ref="r1", workspace=self.id, path="a.txt") | more, 1)
            self.assertEqual("data" in said[0], works, (more, said))

    async def test_an_open_file_closes_with_the_access(self):
        from wingsdesk.server.routes import workspace_live as routes
        self.enterContext(patch.object(routes, "_live", None)) if hasattr(routes, "_live") else None
        live, said = routes.live(), []

        async def ask(op, **data):
            said.clear()
            await live.came("alpha", self.member, {"live": op, "ref": "r", "data": dict(workspace=self.id, by_agent=False, client="c" * 16) | data})
            return next(m for m in said if m.get("live") == "reply")

        async def send(channel, to, body):
            said.append(body)
        with patch.object(live, "send", send):
            self.assertIn("error", await ask("open", path="a.txt"), "before the access")
            await self.given()
            self.assertIn("error", await ask("open", path="a.txt", by_agent=True), "the holder's agent")
            opened = await ask("open", path="a.txt")
            self.assertIn("one", json.dumps(opened.get("data")), opened)
            doc, version = opened["data"]["doc"], opened["data"]["version"]
            write = dict(doc=doc, version=version, updates=[dict(id="c" * 16 + "0001", changes=[[0, "x"], 4])])
            self.assertIn("data", await ask("push", **write), "control: it can be written to")
            await self.end()
            for op in ("push", "pull", "open", "search", "files", "talk"):
                got = await ask(op, **write | dict(path="a.txt", words="one", updates=[dict(id="c" * 16 + "0002", changes=[[0, "evil"], 5])]))
                self.assertTrue("error" in got or got["data"] in ({"gone": True}, {"files": []}), (op, got))
            await asyncio.sleep(1)
        self.assertNotIn("evil", (self.shop / "a.txt").read_text())

    async def test_untagged_and_tagged_again(self):
        await self.given(0)
        self.assertEqual((await self.client.delete(f"/api/workspaces/{self.id}/link?channel=alpha")).status_code, 200)
        await self.assert_none()
        ws.link(self.root, self.link, self.shop)
        self.assertIsNone(self.access().system_now("alpha", self.member))

    async def test_another_folder_ends_it_for_good(self):
        await self.given(0)
        other = self.shop / "other"
        other.mkdir()
        ws.link(self.root, self.link, other)
        await self.assert_none()
        ws.link(self.root, self.link, self.shop)
        await self.assert_none("the old folder again")

    async def test_a_folder_replaced_by_a_link(self):
        await self.given(0)
        moved = self.shop.with_name(self.shop.name + "-moved")
        self.shop.rename(moved)
        self.addCleanup(lambda: (self.shop.unlink(missing_ok=True), moved.rename(self.shop)))
        self.shop.symlink_to("/etc")
        with self.assertRaises(Exception):
            self.access().gate.read(self.link, self.member, "hostname")

    async def test_paths_out_of_the_folder_stay_closed(self):
        await self.given(0)
        g = self.access().gate
        secret = self.root / "secret.txt"
        secret.write_text("secret")
        (self.shop / "out").symlink_to(self.root)
        (self.shop / "out.txt").symlink_to(secret)
        self.assertEqual(g.read(self.link, self.member, "a.txt")["text"], "one\n", "control")
        for path in ("../" + self.root.name + "/secret.txt", str(secret), "out/secret.txt", "out.txt", "./../x", "a.txt/../../x", "", "\0", "a.txt\0", ".git/config"):
            with self.assertRaises(Exception, msg=path):
                g.read(self.link, self.member, path)

    async def test_removed_and_joined_again_under_the_same_name(self):
        await self.given(0)
        self.fx.host.revoke("alpha", self.member)
        self.assertIsNone(self.access().system_now("alpha", self.member))
        for _ in range(200):  # until the member's app knows it
            if self.fx.m.status == "removed":
                break
            await asyncio.sleep(.05)
        self.assertEqual(self.fx.m.status, "removed")
        url = self.fx.host.invite("alpha", InviteOptions(agents=["codex"]))["invite"]
        key = (await self.fx.guest.join(url, "Asha", ["codex"]))["channel"]["key"]
        again = self.fx.guest.get(key).member_id
        self.assertNotEqual(again, self.member)
        self.assertIsNone(self.access().system_now("alpha", again))
        await self.assert_none()

    async def test_another_name_member_channel_or_room(self):
        await self.given(0)
        live, room = self.access(), self.fx.host.rooms["alpha"]
        self.assertIsNotNone(live.system_now("alpha", self.member), "control")
        for channel, member in (("beta", self.member), ("general", self.member), ("nowhere", self.member), ("alpha", "owner"), ("alpha", ""), ("alpha", None),
                                ("Alpha", self.member), ("alpha", self.member + "x"), (self.fx.key, self.member)):
            self.assertIsNone(live.system_now(channel, member), (channel, member))
        people = {"owner": "Alice", self.member: "Asha"}
        for why, answer in (("a new room with the old name", (room + "x", "owner", people)), ("renamed", (room, "owner", people | {self.member: "Bob"})),
                            ("gone", (room, "owner", {"owner": "Alice"})), ("another own id", (room, "m2", people))):
            with patch.object(live, "who", lambda c: answer):
                self.assertIsNone(live.system_now("alpha", self.member), why)
        with patch.object(live, "who", side_effect=RuntimeError("the host is away")):
            self.assertIsNone(live.system_now("alpha", self.member), "fails closed")


class OtherPages(unittest.TestCase):
    """A web page in the owner's browser, against the real token and origin check of the server."""

    def test_cross_site_requests(self):
        api = FastAPI()
        api.include_router(workspace_use.routes)
        config = {"server": {"port": 8300}}
        self.enterContext(patch.object(server_app, "app", api))
        self.enterContext(patch.multiple(state, config=config, registry=None, session_token="token", desktop_key="window"))
        security._install_security_middleware("token", config)
        client = self.enterContext(TestClient(api, base_url="http://127.0.0.1:8300", client=("127.0.0.1", 5), raise_server_exceptions=False))
        access = Mock(system_give=AsyncMock(return_value={"ok": True}), system_end=AsyncMock(return_value={"ok": True}),
                      system_stop_anyway=AsyncMock(return_value={"ok": True}), answer=AsyncMock(return_value={"ok": True}))
        body = dict(channel="alpha", workspace="w", member="m", rights=FULL, ack_full=True, system={"minutes": 0}, ack_system=True)
        good = {"x-session-token": "token", "x-wingsdesk-desktop": "window", "cookie": COOKIE, "origin": "http://127.0.0.1:8300"}
        with patch.object(workspace_use, "access", lambda: access):
            for more in ({"origin": "http://evil.example"}, {"origin": "null"}, {"origin": "http://127.0.0.1:8301"}, {"origin": "https://127.0.0.1:8300"},
                         {"origin": "http://127.0.0.1:8300.evil.example"}, {"x-session-token": ""}, {"x-session-token": "other"},
                         {"x-session-token": "", "authorization": "Bearer token"}, {"cookie": "", "x-wingsdesk-desktop": ""}, {"cookie": ""}):
                for path in ("answer", "system-end", "system-stop"):
                    if path != "answer" and more == {"cookie": ""}:
                        continue  # ending needs the owner's window only
                    self.assertEqual(client.post(USE + path, json=body, headers=good | more).status_code, 403, (path, more))
            for kind in ("text/plain", "application/x-www-form-urlencoded"):  # what a form of another site can send
                response = client.post(USE + "answer", content=json.dumps(body), headers={"content-type": kind, "cookie": COOKIE, "origin": "http://evil.example"})
                self.assertEqual(response.status_code, 403)
            for method in ("GET", "PUT", "PATCH", "DELETE"):
                self.assertIn(client.request(method, USE + "answer", headers=good).status_code, (404, 405))
            access.system_give.assert_not_awaited()
            access.system_end.assert_not_awaited()
            access.system_stop_anyway.assert_not_awaited()
            self.assertEqual(client.post(USE + "answer", json=body, headers=good).status_code, 200, "control")
            access.system_give.assert_awaited_once()

    def test_no_tool_of_an_agent_gives_it(self):
        from wingsdesk.server import mcp_bridge
        tools = {n: f for n, f in vars(mcp_bridge).items() if n.startswith("chat_") and callable(f)}
        self.assertIn("chat_workspace", tools)
        for name, tool in tools.items():
            self.assertFalse({"system", "want", "grant", "ack_system", "minutes", "rights"} & set(inspect.signature(tool).parameters), name)
        source = inspect.getsource(mcp_bridge)
        for word in ("system_give", "system_end(", "system_stop", "ack_system", '"/answer"'):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
