"""One own workspace in several team channels (workspace_teams.py): a real host with loopback guests, and a joined channel
whose host is a stand-in: away, older, or with a teammate's copy of the same name."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
import httpx

from wingsdesk.server import state, workspace_teams, workspaces
from wingsdesk.server.routes import sharing
from wingsdesk.server.store import MessageStore

READ = dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])


class Hosted(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def local(lan, channel, options):
            await lan.host.start()
            return lan.host.invite(channel, options)
        self.enterContext(patch("wingsdesk.sharing.lan.Lan.invite", local))
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(directory)
        self.store = MessageStore(str(self.home / "log"))
        self.enterContext(patch.multiple(state, sharing=None, store=self.store,
            room_settings=dict(username="Maya", channels=["general", "one", "two"]),
            registry=Mock(get_all_names=lambda: [], get_all=lambda: {}, get_instance=lambda name: None),
            desktop_key="owner-window", session_token="private", config={"server": {"data_dir": str(Path(directory) / "data")}, "agents": {}}))
        from wingsdesk.server.routes import workspace_use
        self.enterContext(patch.object(workspace_use, "_access", None))
        self.events = []

        async def heard(text):
            self.events.append(json.loads(text))
        self.enterContext(patch("wingsdesk.server.broadcast._broadcast", heard))
        self.enterContext(patch.object(workspace_use, "_broadcast", heard))
        self.addCleanup(lambda: workspace_use._access is not None and workspace_use._access.db.close())
        app = FastAPI()
        app.include_router(sharing.routes)
        self.owner = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost/api/sharing/",
            headers={"x-session-token": "private"}))
        self.addAsyncCleanup(sharing.shutdown)
        (self.home / "data").mkdir()

    async def guest(self, channel, name):
        res = await self.owner.post(channel + "/invites", json={"uses": 1, "agents": []},
                                    headers={"x-wingsdesk-desktop": state.desktop_key})
        res.raise_for_status()
        url, secret = res.json()["invite"].split("#")
        client = await self.enterAsyncContext(httpx.AsyncClient(base_url=url, trust_env=False))
        joined = (await client.post("join", json={"invite": secret, "name": name})).json()
        client.headers["Authorization"] = "Bearer " + joined["token"]
        return client, joined["member_id"]

    async def work(self, client, method, path, data=None):
        res = await client.post("work", json=dict(method=method, path=path, data=data or {}))
        res.raise_for_status()
        return res.json()["result"]

    async def letters(self, client):
        return await self.work(client, "GET", "letters", {"after": 0})

    async def test_tag_untag_and_tag_again_keep_rights_and_letters_per_channel(self):
        from wingsdesk.server.routes import workspace_use
        folder = self.home / "shop"
        folder.mkdir()
        (folder / "a.txt").write_text("hello")
        made = await workspaces.create("one", "shop", workspaces.pick(workspaces.directory(state.config), folder)["pick"])
        sam, sam_id = await self.guest("one", "Sam")
        lee, lee_id = await self.guest("two", "Lee")
        own = workspace_teams.own_of(made["link_id"])  # what workspaces.py's start-up grouping gives
        access = workspace_use.access()
        await access.answer("one", made["id"], sam_id, READ)

        row = await workspace_teams.tag_team(own, "two")
        self.assertEqual((row["name"], row["linked"], row["folder"]), ("shop", True, "shop"))
        self.assertNotEqual(row["link_id"], made["link_id"], "each channel has its own link")
        room_two = state.sharing.rooms["two"]
        self.assertEqual(state.sharing.one("SELECT name FROM workspace_names WHERE scope=?", room_two)[0], "shop")
        listed, = await self.work(lee, "GET", "workspaces")
        self.assertEqual((listed["id"], listed["copies"]), (row["id"], ["owner"]), "guests see the owner's copy")
        self.assertIn({"type": "workspaces", "channel": "two"}, self.events)
        self.assertFalse(access.gate.allowed(row["link_id"], lee_id)["read"], "a new channel starts with no rights")
        self.assertTrue(access.gate.allowed(made["link_id"], sam_id)["read"])
        await access.answer("two", row["id"], lee_id, READ)
        self.assertEqual(len([l for l in await self.letters(lee) if l["kind"] == "answer"]), 1)

        # Again: nothing new is made.
        self.assertEqual((await workspace_teams.tag_team(own, "two"))["link_id"], row["link_id"])
        self.assertEqual(len(await self.work(lee, "GET", "workspaces")), 1)

        # Lee has a file open; then the owner takes the workspace out of #two.
        closed = []
        with patch.object(workspaces, "on_access_removed", lambda c, t: closed.append((c, t)), create=True):
            self.assertEqual(await workspace_teams.untag_team(own, "two"), {})
        self.assertEqual(closed, [("two", row["link_id"])], "live views and terminals of that link close")
        self.assertEqual(await self.work(lee, "GET", "workspaces"), [], "hidden from #two")
        self.assertIn({"type": "workspace-access-removed", "channel": "two", "workspace": row["id"],
                       "message": "Access removed from #two"}, self.events)
        kinds = [l["kind"] for l in await self.letters(lee)]
        self.assertIn("removed", kinds, "the guest's app is told")
        self.assertIn("answer", kinds, "the letters of the room stay")
        self.assertEqual(state.sharing.one("SELECT name FROM workspace_names WHERE scope=?", room_two)[0], "shop",
                         "the host keeps the name and its history")
        self.assertFalse(access.gate.allowed(row["link_id"], lee_id)["read"], "the rights of #two ended")
        self.assertTrue(access.gate.allowed(made["link_id"], sam_id)["read"], "those of #one did not")
        with workspaces.closing(workspaces.database(workspaces.directory(state.config))) as db:
            closed = db.execute("SELECT member FROM gate_left WHERE link=? AND kind='grant'", (row["link_id"],)).fetchall()
        self.assertEqual(closed, [(lee_id,)], "closed, not deleted: as when the folder moves")
        self.assertEqual([w["name"] for w in await self.work(sam, "GET", "workspaces")], ["shop"], "#one is untouched")
        await workspaces.entries("two")  # the host still lists it for its owner: the link is not forgotten
        kept = {r["token"]: r["off"] for r in workspace_teams.group(own)}
        self.assertEqual(kept.get(row["link_id"]), 1, "the link stays, untagged")

        # A read that was on its way, through the untagged channel, is refused with the reason.
        await self.work(lee, "POST", "letters", {"to": "owner", "kind": "read", "body": {"workspace": row["id"], "ref": "r1", "path": "a.txt"}})
        await access.collect("two")
        replies = [l["body"] for l in await self.letters(lee) if l["kind"] == "reply"]
        self.assertFalse([r for r in replies if "data" in r], "nothing of the folder went out")
        # With MC4's check in workspace_access the asking app is answered at once that nothing is allowed.
        self.assertTrue(all(r.get("none") is True for r in replies))
        # The same through #one still works.
        await self.work(sam, "POST", "letters", {"to": "owner", "kind": "read", "body": {"workspace": made["id"], "ref": "r2", "path": "a.txt"}})
        await access.collect("one")
        reply = next(l for l in await self.letters(sam) if l["kind"] == "reply")
        self.assertEqual(reply["body"]["data"]["text"], "hello")

        # Tagged again: the same link and its history, and the guests see it again; the rights are not back.
        again = await workspace_teams.tag_team(own, "two")
        self.assertEqual(again["link_id"], row["link_id"])
        listed, = await self.work(lee, "GET", "workspaces")
        self.assertEqual(listed["copies"], ["owner"])
        self.assertFalse(access.gate.allowed(row["link_id"], lee_id)["read"], "Lee has to be allowed again")
        await access.answer("two", row["id"], lee_id, READ)
        self.assertTrue(access.gate.allowed(row["link_id"], lee_id)["read"])
        self.assertFalse(workspace_teams.removed(workspaces.directory(state.config), row["link_id"]))

    async def test_a_guest_app_hears_that_access_was_removed(self):
        """The page of a member with an open file gets the event; the copy leaves their list."""
        from wingsdesk.server.workspace_access import Access
        from wingsdesk.server.workspace_gate import Gate
        heard = []

        async def announce(event):
            heard.append(event)
        data = self.home / "guest-data"
        data.mkdir()
        app = Access(data, Gate(data), None, None, lambda channel: ("room", "me", {"me": "Lee", "m": "Maya"}), announce)
        self.addCleanup(app.db.close)
        app.db.execute("INSERT INTO mine VALUES('room',?,'m','allowed',?)", ("b" * 32, json.dumps(READ)))
        self.assertTrue(await app.handle("shared-two", "room", "m", "removed", {"workspace": "b" * 32}))
        self.assertEqual(heard, [{"type": "workspace-access-removed", "channel": "shared-two", "workspace": "b" * 32, "owner": "m",
                                  "message": "Access removed from #shared-two"}])
        self.assertEqual(tuple(app.db.execute("SELECT state,rights FROM mine").fetchone()), ("moved", "null"),
                         "the rights there ended: asked again after a new tag")

    async def test_a_member_of_two_channels_keeps_seeing_a_copy_others_still_have(self):
        """Member copies stay as they are: hiding only takes the owner's copy away."""
        folder = self.home / "shop"
        folder.mkdir()
        made = await workspaces.create("one", "shop", workspaces.pick(workspaces.directory(state.config), folder)["pick"])
        sam, sam_id = await self.guest("one", "Sam")
        own = workspace_teams.own_of(made["link_id"])
        await self.work(sam, "POST", "copies", {"ids": [made["id"]]})  # Sam has a copy of his own
        await self.work(sam, "GET", "workspaces")
        # One untag is refused by workspaces.py when it is the last channel; here the team side alone is asked.
        await workspace_teams.untag_team(own, "one")
        listed, = await self.work(sam, "GET", "workspaces")
        self.assertEqual(listed["copies"], [sam_id], "Sam's own copy stays, the owner's is gone")


    async def test_a_member_without_a_copy_cannot_hide_a_workspace_from_the_others(self):
        """MC9 finding 7: POST workspaces/{id}/off is for one's own copy only."""
        sam, _ = await self.guest("one", "Sam")
        lee, _ = await self.guest("one", "Lee")
        made = await workspaces.create("one", "plan")  # a name in the channel, nobody has a folder for it yet
        self.assertIn(made["id"], [w["id"] for w in await self.work(lee, "GET", "workspaces")])
        res = await sam.post("work", json=dict(method="POST", path=f"workspaces/{made['id']}/off", data={"off": True}))
        self.assertEqual(res.status_code, 409)
        self.assertIn("no copy", res.text)
        self.assertIn(made["id"], [w["id"] for w in await self.work(lee, "GET", "workspaces")], "Sam took it out of Lee's list")
        self.assertIn(made["id"], [w["id"] for w in await workspaces.entries("one")], "and the host's")

    async def test_a_team_untag_closes_the_link_for_every_check_and_a_retag_opens_it(self):
        """MC9 #12: untag and tag write the one off state (link_off) that every check reads, both ways, at once."""
        from wingsdesk.server import workspace_gate
        from wingsdesk.server.changes import ChangesError
        await self.guest("one", "Sam")
        folder = self.home / "shop"
        folder.mkdir()
        (folder / "a.txt").write_text("one\n")
        made = await workspaces.create("one", "shop", workspaces.pick(workspaces.directory(state.config), folder)["pick"])
        own = workspace_teams.own_of(made["link_id"])
        await workspace_teams.untag_team(own, "one")
        self.assertTrue(workspaces.is_off(made["link_id"]))
        if hasattr(workspace_gate, "off_link"):  # the gate's own check (MC4)
            with self.assertRaises(ChangesError, msg="the owner still reads through the untagged team link"):
                workspace_gate.Gate(workspaces.directory(state.config)).read(made["link_id"], None, "a.txt")
        await workspace_teams.tag_team(own, "one")
        self.assertFalse(workspaces.is_off(made["link_id"]), "a re-tag opens it again")
        self.assertEqual(workspace_gate.Gate(workspaces.directory(state.config)).read(made["link_id"], None, "a.txt")["text"], "one\n")

    async def test_a_refusal_of_the_host_is_a_problem_and_the_channel_stays_tagged(self):
        folder = self.home / "shop"
        folder.mkdir()
        made = await workspaces.create("one", "shop", workspaces.pick(workspaces.directory(state.config), folder)["pick"])
        await self.guest("one", "Sam")
        own = workspace_teams.own_of(made["link_id"])
        from wingsdesk.server.routes import channel_work
        real = channel_work.execute

        async def refusing(channel, method="GET", path="", data=None, **more):
            if path.endswith("/off"):
                raise HTTPException(403, "Membership unavailable")
            return await real(channel, method, path, data, **more)
        with patch.object(channel_work, "execute", refusing):
            self.assertEqual(await workspace_teams.untag_team(own, "one"), {"problem": "Membership unavailable"})
        self.assertFalse(workspace_teams.removed(workspaces.directory(state.config), made["link_id"]))


class Joined(unittest.IsolatedAsyncioTestCase):
    """The person is a guest of another host. The host is a stand-in for its /work answers."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data = self.base / "data"
        self.enterContext(patch.multiple(state, config={"server": {"data_dir": str(self.data)}},
                                         room_settings={"channels": ["general"]}, sharing=None, create=True))
        self.events = []

        async def heard(text):
            self.events.append(json.loads(text))
        self.enterContext(patch("wingsdesk.server.broadcast._broadcast", heard))
        self.scope = "guest:shared-x:room1:me"
        self.enterContext(patch.object(workspace_teams, "scope", lambda channel: (self.scope, True)))
        self.host = {"rows": [], "calls": [], "away": False, "older": False}

        async def entries(channel, new=None):
            if self.host["away"]:
                raise HTTPException(503, "The channel host is unavailable.")
            if new is not None:
                if any(r["name"].casefold() == new.casefold() for r in self.host["rows"]):
                    raise HTTPException(409, "This channel already has a workspace with this name.")
                self.host["rows"].append(dict(id=f"{len(self.host['rows']) + 1:032x}", name=new, copies=[]))
                return workspaces.decorate(self.data, self.scope, [self.host["rows"][-1]])
            return workspaces.decorate(self.data, self.scope, self.host["rows"])

        async def execute(channel, method="GET", path="", data=None, **_):
            self.host["calls"].append((method, path, data))
            if self.host["away"]:
                raise HTTPException(503, "The channel host is unavailable.")
            if path.endswith("/off") and self.host["older"]:
                raise HTTPException(404, "The host did not allow this action.")  # what channel_work makes of an older host
            return {"ok": True}
        from wingsdesk.server.routes import channel_work
        self.enterContext(patch.object(workspaces, "entries", entries))
        self.enterContext(patch.object(channel_work, "execute", execute))
        folder = self.base / "shop"
        folder.mkdir()
        made = workspaces.local(state.config, "general", "shop")[0]
        workspaces.link(self.data, made["link_id"], folder)
        self.own = workspace_teams.own_of(made["link_id"])

    def tokens(self):
        return {r["scope"]: r for r in workspace_teams.group(self.own)}

    async def test_host_away_is_one_plain_problem_and_nothing_half_done(self):
        self.host["away"] = True
        with self.assertRaises(HTTPException) as caught:
            await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (409, "host away"))
        self.assertNotIn(self.scope, self.tokens())

    async def test_a_new_name_is_posted_to_the_host(self):
        row = await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual([r["name"] for r in self.host["rows"]], ["shop"])
        self.assertEqual(self.tokens()[self.scope]["token"], row["link_id"])
        self.assertIn(("POST", "copies", {"ids": [row["id"]]}), self.host["calls"])

    async def test_a_teammates_copy_of_the_same_name_is_reused(self):
        self.host["rows"].append(dict(id="e" * 32, name="Shop", copies=["sam"]))
        row = await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual((row["id"], len(self.host["rows"])), ("e" * 32, 1), "no second name at the host")
        self.assertEqual(self.tokens()[self.scope]["folder"], str(self.base / "shop"))

    async def test_a_name_used_by_another_own_folder_is_refused(self):
        other = self.base / "other"
        other.mkdir()
        self.host["rows"].append(dict(id="e" * 32, name="shop", copies=["me"]))
        taken = workspaces.decorate(self.data, self.scope, self.host["rows"])[0]
        workspaces.link(self.data, taken["link_id"], other)
        with self.assertRaises(HTTPException) as caught:
            await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("another folder", caught.exception.detail)

    async def test_untag_with_the_host_away_still_closes_the_folder_here(self):
        row = await workspace_teams.tag_team(self.own, "shared-x")
        self.host["away"] = True
        result = await workspace_teams.untag_team(self.own, "shared-x")
        self.assertIn("away", result["warning"])
        self.assertTrue(workspace_teams.removed(self.data, row["link_id"]))
        with self.assertRaises(HTTPException) as caught:  # tagging again needs the host
            await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual(caught.exception.detail, "host away")
        self.assertTrue(workspace_teams.removed(self.data, row["link_id"]))

    async def test_a_hide_made_while_the_host_was_away_goes_when_it_is_back(self):
        row = await workspace_teams.tag_team(self.own, "shared-x")
        self.host["away"] = True
        await workspace_teams.untag_team(self.own, "shared-x")
        self.host["calls"].clear()
        self.assertIsNone(await (workspace_teams.connected("shared-x") or asyncio.sleep(0)), "still away: it waits")
        with workspace_teams.closing(workspace_teams.database()) as db:
            self.assertEqual(db.execute("SELECT token FROM team_pending").fetchall(), [(row["link_id"],)], "kept on disk")
        self.host["away"] = False
        self.host["calls"].clear()
        from wingsdesk.server.routes import shared
        await shared._send({"type": "connected", "channel": "shared-x"})  # what guest.py says when the host answers again
        await asyncio.sleep(0.05)
        self.assertIn(("POST", f"workspaces/{row['id']}/off", {"off": True}), self.host["calls"])
        with workspace_teams.closing(workspace_teams.database()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM team_pending").fetchone()[0], 0)
        self.assertIsNone(workspace_teams.connected("shared-x"), "nothing waits: no work at the next connect")

    async def test_tagged_again_before_the_host_came_back_nothing_is_hidden(self):
        row = await workspace_teams.tag_team(self.own, "shared-x")
        self.host["away"] = True
        await workspace_teams.untag_team(self.own, "shared-x")
        self.host["away"] = False
        await workspace_teams.tag_team(self.own, "shared-x")
        self.host["calls"].clear()
        self.assertIsNone(workspace_teams.connected("shared-x"))
        self.assertFalse(workspace_teams.removed(self.data, row["link_id"]))

    async def test_a_deleted_joined_channel_takes_its_links_and_the_groups_untagged_ones(self):
        """#j deleted while it was the group's only active channel: the 20:10 rule, as for a deleted private channel."""
        row = await workspace_teams.tag_team(self.own, "shared-x")
        general = next(r["token"] for r in workspace_teams.group(self.own) if r["scope"] == "local:general")
        workspaces.set_off(general, True)
        workspace_teams.channel_gone("shared-x")
        self.assertEqual(workspace_teams.group(self.own), [], "no links nobody could see stay behind")
        self.assertTrue((self.base / "shop").is_dir(), "folders and files stay")
        with workspace_teams.closing(workspace_teams.database()) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM links WHERE token=?", (row["link_id"],)).fetchone())

    async def test_a_deleted_joined_channel_keeps_a_group_that_is_active_elsewhere(self):
        await workspace_teams.tag_team(self.own, "shared-x")
        workspace_teams.channel_gone("shared-x")
        self.assertEqual([r["scope"] for r in workspace_teams.group(self.own)], ["local:general"])

    async def test_an_older_host_gets_a_clear_message_never_a_crash(self):
        row = await workspace_teams.tag_team(self.own, "shared-x")
        self.host["older"] = True
        self.host["calls"].clear()
        result = await workspace_teams.untag_team(self.own, "shared-x")
        self.assertIn("older WingsDesk", result["warning"])
        self.assertTrue(workspace_teams.removed(self.data, row["link_id"]))
        self.assertIn(("POST", "copies", {"ids": []}), self.host["calls"], "the copy leaves the list all the same")
        self.assertIn({"type": "workspace-access-removed", "channel": "shared-x", "workspace": row["id"],
                       "message": "Access removed from #shared-x"}, self.events)
        again = await workspace_teams.tag_team(self.own, "shared-x")  # an older host never hid it
        self.assertEqual(again["link_id"], row["link_id"])
        self.assertFalse(workspace_teams.removed(self.data, row["link_id"]))

    async def test_a_folder_that_moved_or_became_a_link_is_not_tagged(self):
        import os
        real = self.base / "shop"
        moved = self.base / "elsewhere"
        real.rename(moved)
        os.symlink(moved, real)  # the stored path now leads somewhere else
        with self.assertRaises(HTTPException) as caught:
            await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (409, "The folder of this workspace moved. Choose it again."))
        self.assertNotIn(self.scope, self.tokens())
        real.unlink()
        with self.assertRaises(HTTPException) as caught:
            await workspace_teams.tag_team(self.own, "shared-x")
        self.assertEqual(caught.exception.status_code, 409)

    async def test_only_own_workspaces_and_known_channels(self):
        with self.assertRaises(HTTPException) as caught:
            await workspace_teams.tag_team("f" * 32, "shared-x")
        self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(HTTPException) as caught:
            await workspace_teams.untag_team(self.own, "shared-x")
        self.assertEqual(caught.exception.status_code, 404)


from tests.test_shared_guest import Case as GuestCase  # noqa: E402  (no tests of its own)


class Reconnect(GuestCase):
    async def test_the_guest_says_connected_when_the_host_answers_again(self):
        room, key = await self.member()
        self.assertIn({"type": "connected", "channel": key}, self.events)
        self.events.clear()
        self.network.down = True
        await self.until(lambda: self.guest.all[key].status == "offline")
        self.network.down = False
        await self.until(lambda: {"type": "connected", "channel": key} in self.events)
        self.events.clear()
        self.host.say(room, "Asha", "more")
        await self.until(lambda: self.arrived(key))
        self.assertNotIn({"type": "connected", "channel": key}, self.events, "once per return, not at every sync")


class DeletedJoined(GuestCase):
    async def test_a_deleted_channel_is_a_clear_410_for_lists_tags_and_untags(self):
        from wingsdesk.server.routes import shared
        room, key = await self.member()
        self.host.fault = JSONResponse({}, 410)  # the host deleted the channel, and says so every time
        room.bump()
        await self.until(lambda: self.guest.all[key].status == "removed")
        await self.until(lambda: {"type": "channel_deleted", "channel": key} in self.events)
        gone = []
        with patch.object(shared, "guest", self.guest), patch.object(workspace_teams, "channel_gone", gone.append):
            for work in (lambda: workspace_teams.tag_team("a" * 32, key), lambda: workspace_teams.untag_team("a" * 32, key)):
                with self.assertRaises(HTTPException) as caught:
                    await work()
                self.assertEqual((caught.exception.status_code, caught.exception.detail), (410, "This channel was deleted."))
            with patch.object(state, "sharing", None):
                with self.assertRaises(HTTPException) as caught:  # the list (workspaces.entries) answers the same
                    await workspaces.entries(key)
            self.assertEqual(caught.exception.status_code, 410)
        self.assertEqual(gone, [key, key], "its links go on the first look as well")


class QuickAfterRestart(GuestCase):
    async def test_the_first_quick_message_after_a_host_restart_arrives_at_once(self):
        """MC10: after the host app restarted, the first "Open files" waited for the guest's back-off (up to 10 s)."""
        import time as clock
        from wingsdesk.sharing import guest as module
        self.host.start_quick()
        room, key = await self.member()
        member = next(iter(room.people.values()))["member_id"]

        async def delivered(text, seconds):
            began = clock.monotonic()
            while True:  # the owner's app answers as it does: refused while the member hasn't asked the new host yet
                try:
                    self.host.quick.send(room.id, "owner", {"to": member, "body": {"text": text}})
                    break
                except HTTPException:
                    self.assertLess(clock.monotonic() - began, seconds, "the guest never asked the new host")
                    await asyncio.sleep(.05)
            await self.until(lambda: any(e.get("type") == "quick" and e["body"] == {"text": text} for e in self.events), seconds)
            return clock.monotonic() - began
        await delivered("before", 5)
        with patch.object(module, "RETRY_MAX", 10):  # the real back-off, which is what made the first click wait
            self.network.down = True
            await self.until(lambda: self.guest.all[key].status == "offline")
            await asyncio.sleep(7)  # long enough for the quick loop to back off to its longest waits (8 to 10 s)
            self.host.start_quick()  # the host app started anew: nothing of the old one is left
            self.network.down = False
            await self.until(lambda: self.guest.all[key].status == "live", 15)
            self.assertLess(await delivered("after", 2), 2)


class QuickWhileAway(GuestCase):
    async def test_a_wake_from_before_the_host_went_away_again_does_not_spin(self):
        """The wake only skips the wait while the host answers: a stale one while offline would turn the loop into a busy one."""
        import time as clock
        self.host.start_quick()
        room, key = await self.member()
        member = self.guest.all[key]
        self.network.down = True
        await self.until(lambda: member.status == "offline")
        member.quick_wake.set()
        cpu = clock.process_time()
        await asyncio.sleep(3)  # a long poll begun before may still end normally first (up to WAIT plus 1 s)
        self.assertFalse(member.quick_wake.is_set(), "the stale wake was let go")
        self.assertLess(clock.process_time() - cpu, 1, "the quick loop waits while the host is away")


class OlderGuest(unittest.IsolatedAsyncioTestCase):
    async def test_a_letter_kind_an_app_does_not_know_is_skipped(self):
        """What an older member app does with the new "removed" letter: the path of any kind it doesn't know (here one
        this version doesn't know either). It goes on with the next letter and nothing it had changes."""
        from wingsdesk.server.workspace_access import Access
        from wingsdesk.server.workspace_gate import Gate
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            letters = [{"id": 1, "from": "m", "kind": "removedlater", "body": {"workspace": "b" * 32}},
                       {"id": 2, "from": "m", "kind": "answer", "body": {"workspace": "b" * 32, "rights": READ}}]

            async def entries(channel):
                return [dict(id="b" * 32, name="shop", linked=False, link_id="t", copies=["m"])]

            async def execute(channel, method, path, data=None):
                return letters if data.get("after", 0) < 2 else []

            async def announce(event):
                pass
            app = Access(data, Gate(data), entries, execute, lambda c: ("room", "me", {"me": "Lee", "m": "Maya"}), announce)
            try:
                await app.collect("shared-two")
                self.assertEqual(app.db.execute("SELECT number FROM seen").fetchone()[0], 2)
                self.assertEqual(app.db.execute("SELECT state FROM mine").fetchone()[0], "allowed")
            finally:
                app.db.close()


if __name__ == "__main__":
    unittest.main()
