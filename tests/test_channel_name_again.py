"""A deleted channel's name is used again while its things are still being removed: whatever is put into the new channel stays."""
import asyncio
import contextlib
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests import own_channels
from tests.page_socket import Page
from tests.sharing_room import Room
from wingsdesk.server import channel_agents, channels, mcp_bridge, reviews, session_setup, settings, state, workspaces
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.routes import channel_agents as agents_route
from wingsdesk.server.routes import sharing, ws
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.skills import SkillStore
from wingsdesk.server.summaries import SummaryStore
from wingsdesk.server.uploaded_files import UploadedFiles
from wingsdesk.sharing import safe_db


class NameAgain(Room):
    maxDiff = None

    async def asyncSetUp(self):
        await super().asyncSetUp()
        at, self.up = lambda name: str(self.home / name), self.home / "uploads"
        self.up.mkdir()
        self.uploads = self.store.files = UploadedFiles(self.up, self.home)
        self.addCleanup(self.uploads.wait)
        self.enterContext(patch.multiple(
            state, router=Mock(get_targets=lambda *a, **k: []), jobs=JobStore(at("jobs.json")), rules=RuleStore(at("rules.json")),
            skills=SkillStore(at("skills.json")), expectations=ExpectationStore(at("expectations.json")), summaries=SummaryStore(at("summaries.json")),
            schedules=ScheduleStore(at("schedules.json")), session_store=SessionStore(at("sessions.json")), session_engine=None, create=True))
        # Holds each deletion before its first file, as a busy disk or another deletion does.
        self.begun, self.go, real = threading.Event(), threading.Event(), channels.delete_files
        self.addCleanup(self.go.set)

        def slow(name):
            self.begun.set()
            self.go.wait(20)
            return real(name)
        self.enterContext(patch.object(channels, "delete_files", slow))

    async def event(self, kind, **fields):
        """As a page sends it. What only that page gets back."""
        page = AsyncMock()
        await ws._on_event(page, dict(type=kind, **fields))
        while late := set(getattr(ws, "_beside", ())):  # the window goes on, the test waits for the end of it
            await asyncio.wait(late)
        return [c.args[0] for c in page.send_json.await_args_list]

    def put(self, channel, words):
        """One of everything that a private channel can have."""
        name = words.replace(" ", "-")
        file = name + ".pdf"
        (self.up / file).write_text("x")
        message = self.store.add("Maya", f"please {words}", channel=channel, attachments=[dict(name=file, url=f"/uploads/{file}", kind="file")])
        state.jobs.create(words, "job", channel, "Maya")
        state.rules.propose(words, "Maya", active=True, channel=channel, status="active")
        state.skills.create(name, "what it does", "how it is done", "Maya", [channel])
        state.expectations.add(message, [dict(words=words, when="always", scope="channel")], "claude")
        state.summaries.write(channel, words, "claude")
        state.schedules.create(words, ["claude"], channel, interval_seconds=3600)
        session = state.session_store.create("t", channel, {"a": "claude"}, "Maya", words, plan=dict(id="t", name="T", roles=["a"], phases=[dict(name="p", participants=["a"], prompt="x")]))
        state.session_store.complete(session["id"])
        state.room_settings[channel_agents.KEY] = {**channel_agents.lists(), channel: ["claude"]}
        with closing(workspaces.database(workspaces.directory(state.config))) as db, db:
            workspaces.catalog(db, channel)
            db.execute("INSERT INTO workspace_names(id,scope,name) VALUES(?,?,?)", (words, channel, words))

    def has(self, channel):
        """{kind: what of it this channel has}"""
        mine = lambda rows, words: [r[words] for r in rows if r.get("channel") == channel or channel in (r.get("channels") or ())]
        self.uploads.wait()
        with closing(workspaces.database(workspaces.directory(state.config))) as db:
            names = [n for n, in db.execute("SELECT name FROM workspace_names WHERE scope=?", (channel,))]
        messages = [m for m in self.store.get_recent(99, channel=channel) if m["type"] == "chat"]
        return dict(messages=[m["text"] for m in messages], files=[a["name"] for m in messages for a in m["attachments"] if (self.up / a["name"]).exists()],
                    jobs=mine(state.jobs.list_all(), "title"), rules=mine([r for r in state.rules.list_all() if r["status"] == "active"], "text"),
                    skills=mine(state.skills.list_all(), "name"), decisions=[p["words"] for p in state.expectations.lasting(channel)],
                    summary=(state.summaries.get(channel) or {}).get("text"), scheduled=mine([s for s in state.schedules.list_all() if s["active"]], "prompt"),
                    sessions=[s["goal"] for s in state.session_store.list_all(channel) if not s.get("channel_deleted")],
                    agents=channel_agents.lists().get(channel), workspaces=names)

    @staticmethod
    def full(words):
        name = words.replace(" ", "-")
        return dict(messages=[f"please {words}"], files=[name + ".pdf"], skills=[name], agents=["claude"], summary=words,
                    **{k: [words] for k in ("jobs", "rules", "decisions", "scheduled", "sessions", "workspaces")})

    async def again(self, name, again, fill):
        """Deletes the channel, takes its name again by `again` while that goes on, and fills the new one as soon as it is there."""
        deleting = asyncio.create_task(self.event("channel_delete", name=name))
        await self.until(self.begun.is_set)
        self.assertNotIn(name, self.settings["channels"])
        taking = asyncio.create_task(again())
        await asyncio.wait([taking], timeout=.3)
        early = name in self.settings["channels"]
        if early:
            await fill()
        self.go.set()
        await asyncio.gather(deleting, taking)
        self.assertEqual(self.settings["channels"].count(name), 1, "the person's new channel is there")
        if not early:
            await fill()

    async def test_a_new_channel(self):
        self.put("two", "keep it old")

        async def fill():
            self.put("two", "keep it new")
        await self.again("two", lambda: self.event("channel_create", name="two"), fill)
        self.assertEqual(self.has("two"), self.full("keep it new"))

    async def test_another_channel_gets_the_name(self):
        self.settings["channels"].append("three")
        self.put("two", "keep it old")
        self.put("three", "keep it new")

        async def fill():
            pass
        await self.again("two", lambda: self.event("channel_rename", old_name="three", new_name="two"), fill)
        self.assertEqual(self.has("two"), self.full("keep it new"))
        self.assertNotIn("three", self.settings["channels"])

    async def test_a_shared_channel(self):
        """Its host deletes it and shares a new one of that name; a member writes there at once."""
        sam = await self.member(await self.invite(), "Sam")
        (await self.say(sam, "old")).raise_for_status()

        async def fill():
            self.sam = await self.member(await self.invite(), "Sam")
            (await self.say(self.sam, "from Sam")).raise_for_status()
            await self.event("message", text="from Maya", sender="Maya", channel="one")
        await self.again("one", lambda: self.event("channel_create", name="one"), fill)
        for who, texts in dict(host=[m["text"] for m in self.store.get_recent(99, channel="one") if m["type"] == "chat"],
                               member=[m["text"] for m in (await self.sam.get("sync", params={"since": 0})).json()["messages"] if m["text"].startswith("from")]).items():
            with self.subTest(who):
                self.assertEqual(texts, ["from Sam", "from Maya"])
        self.assertNotEqual((await sam.get("sync")).status_code, 200, "the old membership ended with the old channel")

    async def test_a_session_with_its_own_channel_takes_another_name(self):
        deleting = asyncio.create_task(self.event("channel_delete", name="two"))
        await self.until(self.begun.is_set)
        self.assertEqual(session_setup.own_name({}, "two", channels.taken()), "two-2")
        self.go.set()
        await deleting
        self.assertEqual(session_setup.own_name({}, "two", channels.taken()), "two")

    async def test_the_window_that_asked_closes(self):
        """The name is free when the deletion has ended, not when the window has."""
        deleting = asyncio.create_task(self.event("channel_delete", name="two"))
        await self.until(self.begun.is_set)
        deleting.cancel()
        making = asyncio.create_task(self.event("channel_create", name="two"))
        await asyncio.wait([making], timeout=.3)
        self.assertNotIn("two", self.settings["channels"])
        self.go.set()
        await making
        self.assertIn("two", self.settings["channels"])

    async def test_the_person_hears_of_a_long_wait(self):
        self.put("two", "keep it old")
        deleting = asyncio.create_task(self.event("channel_delete", name="two"))
        await self.until(self.begun.is_set)
        making = asyncio.create_task(self.event("channel_create", name="two"))
        await asyncio.wait([making], timeout=2.5)
        self.go.set()
        [said] = await making
        self.assertEqual((said["type"], said["channel"]), ("channel_waits", "two"))
        self.assertIn("still being cleared away", said["text"])
        self.assertIn("two", self.settings["channels"])
        self.assertEqual(await deleting, [])
        self.assertEqual(await self.event("channel_create", name="three"), [], "nothing is said when nothing takes long")

    async def test_what_could_not_be_removed_is_never_given_to_a_new_channel(self):
        """The workspace database is busy to the end. Private, and shared with a member."""
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        real, locked = workspaces.delete_channel, sqlite3.OperationalError("database is locked")
        await self.member(await self.invite(), "Sam")
        self.settings["channels"].append("three")
        for name in ("two", "one"):
            with self.subTest(name):
                words = "keep it " + name
                self.put(name, words)
                with patch.object(workspaces, "delete_channel", side_effect=locked), self.assertLogs("wingsdesk.server.channels", "ERROR"):
                    [said] = await self.event("channel_delete", name=name)
                    self.assertIn("is deleted, but", said["text"])
                    for kind, fields in (("channel_create", dict(name=name)), ("channel_rename", dict(old_name="three", new_name=name))):
                        [said] = await self.event(kind, **fields)
                        self.assertEqual((said["type"], said["channel"]), ("error", name))
                        self.assertIn("can\u2019t be used yet", said["text"])
                        self.assertEqual(self.settings["channels"].count(name), 0)
                    self.assertIn("three", self.settings["channels"], "nothing is half made")
                self.assertEqual(session_setup.own_name({}, name, channels.taken()), name + "-2")
                self.assertEqual(json.loads((self.home / "settings.json").read_text())["leaving"], [name], "a restart knows it")
                self.assertEqual(self.has(name)["workspaces"], [words], "it is still there")
                self.assertEqual(await self.event("channel_create", name=name), [])
                self.assertEqual({k: v for k, v in self.has(name).items() if v}, {}, "the new channel starts empty")
                self.assertEqual(channels.leaving(), [])
        self.assertIs(workspaces.delete_channel, real)

    async def test_a_shared_channel_that_cannot_be_removed(self):
        """Its members lose it at once, and a new channel of that name is never theirs."""
        self.go.set()
        sam = await self.member(await self.invite(), "Sam")
        room = state.sharing.rooms["one"]
        with patch.object(state.sharing.files, "purge", side_effect=PermissionError(13, "Permission denied")), self.assertLogs("wingsdesk.server.channels", "ERROR"):
            [said] = await self.event("channel_delete", name="one")
            self.assertIn("is deleted, but", said["text"])
            self.assertNotEqual((await self.say(sam, "still here")).status_code, 200)
            [said] = await self.event("channel_create", name="one")
            self.assertIn("can\u2019t be used yet", said["text"])
            await self.invite("two")
            hosted = await self.owner.get("http://localhost/api/sharing")
            self.assertEqual((hosted.status_code, [c["channel"] for c in hosted.json()["channels"]]), (200, ["two"]), "the other team channels go on")
        self.assertEqual(await self.event("channel_create", name="one"), [])
        await self.invite()
        self.assertNotEqual(state.sharing.rooms["one"], room)
        self.assertNotEqual((await sam.get("sync")).status_code, 200)

    async def test_a_restart_never_brings_the_old_members_into_a_new_channel(self):
        """The room itself could not be removed before the app was closed."""
        self.go.set()
        sam = await self.member(await self.invite(), "Sam")
        with patch.object(state.sharing.files, "purge", side_effect=PermissionError(13, "Permission denied")), self.assertLogs("wingsdesk.server.channels", "ERROR"):
            await self.event("channel_delete", name="one")
        await sharing.shutdown()
        self.restart()
        [said] = await self.event("channel_create", name="one")  # team channels are not on yet, or stay off
        self.assertIn("could not be removed with its members", said["text"])
        await self.invite("two")  # they are on again, which removes the rest
        self.assertEqual(await self.event("channel_create", name="one"), [])
        self.assertNotIn("one", state.sharing.rooms)
        again = await self.client(sam.token)
        self.assertNotEqual((await again.get("sync")).status_code, 200)
        self.assertEqual(channels.leaving(), [])

    async def test_a_data_folder_that_is_named_from_where_the_app_was_started(self):
        """"./data", as in a checkout that is started with run.py."""
        self.go.set()
        self.enterContext(contextlib.chdir(self.home))
        # Both databases resolve relative paths from the app, independently of cwd.
        self.enterContext(patch.multiple(workspaces, _APP=self.home, _folders={}))
        self.enterContext(patch.object(reviews, "__file__", str(self.home / "wingsdesk/server/reviews.py")))
        state.config["server"]["data_dir"] = "."
        await self.member(await self.invite(), "Sam")
        for name in ("two", "one"):
            self.assertEqual(await self.event("channel_delete", name=name), [])
            self.assertEqual(channels.leaving(), [])
            self.assertEqual(await self.event("channel_create", name=name), [])
            self.assertIn(name, self.settings["channels"])

    async def test_the_reason_stands_in_the_sentence(self):
        """The file of the team channels is damaged: the app says so, still starts, and gives the name when it is repaired."""
        self.put("two", "keep it old")
        self.go.set()
        file = self.home / "channel-sharing.sqlite3"
        file.write_bytes(b"not a database" * 1000)
        with self.assertLogs("wingsdesk.server.channels", "WARNING"):
            [said] = await self.event("channel_delete", name="two")
            self.assertIn("is deleted, but", said["text"])
            [said] = await self.event("channel_create", name="two")
            self.assertIn("file of the team channels can\u2019t be read", said["text"])
            self.assertIn("Restart WingsDesk", said["text"])
            self.restart()
        self.assertEqual(channels.leaving(), ["two"])
        file.unlink()  # as safe_db sets it aside
        self.assertEqual(await self.event("channel_create", name="two"), [])

    async def test_every_window_hears_that_it_is_gone(self):
        """The disk is full at the very end of a long deletion."""
        said = AsyncMock()
        with patch.object(ws, "broadcast_settings", said), patch.object(ws, "_save_settings", side_effect=OSError(28, "No space left on device")), self.assertLogs(ws.log, "ERROR"):
            deleting = asyncio.create_task(self.event("channel_delete", name="two"))
            await self.until(self.begun.is_set)
            await asyncio.sleep(.5)
            said.assert_not_awaited()
            self.go.set()
            await deleting
        said.assert_awaited_once()

    async def test_a_rename_that_broke_off_is_finished_before_anything_else(self):
        """The disk is full in the middle: jobs and all that follows are still under the old name."""
        self.go.set()
        self.settings["channels"].append("other")
        self.put("two", "keep it")
        self.put("other", "keep it too")
        window = AsyncMock()
        with patch.object(state.jobs, "rename_channel", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError), \
                patch.object(state, "ws_clients", {window}):
            await self.event("channel_rename", old_name="two", new_name="three")
        self.assertIn(dict(type="channel_renamed", old_name="two", new_name="three"), [json.loads(c.args[0]) for c in window.send_text.await_args_list])
        self.assertEqual(channel_agents.lists().get("three"), ["claude"], "no other agent gets in meanwhile")
        [job] = state.jobs.list_all("two")  # not moved yet
        for name, wrong in (("claude", None), ("codex", "Error: you are not in #two. Only the owner can add you, in Members.")):
            with patch.object(mcp_bridge, "_authenticated_instance", lambda ctx, name=name: dict(name=name)):
                self.assertEqual(mcp_bridge._left_out(job["channel"], None), wrong)
                self.assertEqual(channel_agents.allowed("three", name), wrong is None)
        self.assertEqual(channel_agents.members("two"), ["claude"])
        for kind, fields, name in (("channel_create", dict(name="two"), "two"), ("channel_create", dict(name="new"), "new"),
                                   ("channel_rename", dict(old_name="other", new_name="two"), "two"), ("channel_rename", dict(old_name="other", new_name="new"), "new")):
            with self.subTest(kind, **fields):
                [said] = await asyncio.wait_for(self.event(kind, **fields), 5)
                self.assertEqual((said["type"], said["channel"]), ("error", name))
                self.assertIn("the rename of #two is not finished", said["text"])
        [said] = await self.event("channel_delete", name="three")
        self.assertIn("can\u2019t be deleted yet", said["text"])
        self.assertEqual(session_setup.own_name({}, "two", channels.taken()), "two-2")
        self.assertEqual((self.settings["channels"], self.settings["renaming"]), (["general", "one", "three", "other"], ["two", "three"]))
        self.settings.clear()
        with patch.object(settings, "loaded", False):
            settings._load_settings()
            channels.finish_renaming()
            channels.tidy()
        self.assertEqual((self.has("three"), self.has("other")), (self.full("keep it"), self.full("keep it too")))
        self.assertEqual(await self.event("channel_create", name="two"), [])
        self.assertEqual({k: v for k, v in self.has("two").items() if v}, {})

    async def test_a_rename_that_an_earlier_version_broke_off_keeps_the_agents(self):
        """There the list still had the old name."""
        self.settings.update(channels=["general", "three"], renaming=["two", "three"], channel_agents={"two": ["claude"], "gone": ["claude"]})
        settings._save_settings()
        self.settings.clear()
        with patch.object(settings, "loaded", False):
            settings._load_settings()
            channels.finish_renaming()
        self.assertEqual(channel_agents.lists(), {"three": ["claude"]})

    async def test_an_agent_taken_out_after_a_rename_broke_off_stays_out(self):
        self.settings.update(channels=["general", "three"], renaming=["two", "three"], channel_agents={"two": ["claude", "codex"], "three": ["claude"]})
        channels.finish_renaming()
        self.assertEqual(channel_agents.lists(), {"three": ["claude"]})

    async def test_what_a_rename_could_not_move_has_the_same_agents(self):
        """#one's workspaces are not moved yet, then the rename of #two, its new name, breaks off as well."""
        self.settings.update(channels=["general", "three"], moving={"one": "two"}, renaming=["two", "three"], channel_agents={"three": ["claude"]})
        for name in ("one", "two", "three"):
            self.assertEqual([channel_agents.allowed(name, who) for who in ("claude", "codex")], [True, False], name)

    async def test_nobody_is_in_a_channel_that_is_being_deleted(self):
        self.put("two", "keep it old")
        deleting = asyncio.create_task(self.event("channel_delete", name="two"))
        await self.until(self.begun.is_set)
        self.assertEqual([channel_agents.allowed("two", who) for who in ("claude", "codex")], [False, False])
        self.go.set()
        await deleting

    async def test_the_lists_change_only_on_the_loop(self):
        """In a thread, one that is made at the same instant could get lost, and its channel would be open to every agent."""
        self.go.set()
        self.put("two", "keep it old")
        self.settings[channel_agents.KEY] = {"one": ["claude"], "two": ["claude"]}
        where = []
        for name in ("delete_channel", "rename_agent"):
            real = getattr(channel_agents, name)
            self.enterContext(patch.object(channel_agents, name, lambda *a, real=real: (where.append(threading.get_ident()), real(*a))[1]))
        self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
        await self.event("channel_delete", name="two")
        await asyncio.to_thread(mcp_bridge.migrate_identity, "claude", "claude-1")
        await self.until(lambda: channel_agents.lists() == {"one": ["claude-1"]})
        self.assertEqual(set(where), {threading.get_ident()})

    async def test_a_team_channel_whose_rename_broke_off_stays_closed(self):
        """Its room has the old name still. The new name is not a private channel open to every agent."""
        self.go.set()
        await self.invite()
        room = state.sharing.rooms["one"]
        state.sharing.selection.versions = {(room, "claude"): "1"}
        with patch.object(state.sharing, "rename", side_effect=sqlite3.OperationalError("database is locked")), self.assertRaises(sqlite3.Error):
            await self.event("channel_rename", old_name="one", new_name="three")
        for name in ("one", "three"):
            self.assertEqual([channel_agents.allowed(name, who) for who in ("claude", "codex")], [True, False], name)
        got = await agents_route.change(agents_route.Change(channel="three", agent="claude", added=False))
        self.assertEqual(got.status_code, 409)
        self.assertIn(b"is not finished", got.body)
        await sharing.shutdown()
        self.settings.clear()
        with patch.object(settings, "loaded", False):
            settings._load_settings()
            channels.finish_renaming()
        with contextlib.closing(sqlite3.connect(self.home / "channel-sharing.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT channel FROM rooms WHERE id=?", (room,)).fetchall(), [("three",)])

    async def test_a_team_channel_stays_closed_while_team_channels_are_off(self):
        """Their file can't be opened at the start. The agents it had last can work on; every other one stays out."""
        self.go.set()
        await self.invite(agents=["claude"])
        await self.invite("two", agents=[])
        await sharing.shutdown()
        self.enterContext(patch.object(safe_db, "damaged", []))
        who = lambda name: [channel_agents.allowed(name, a) for a in ("claude", "codex")]  # noqa: E731
        file = self.home / "channel-sharing.sqlite3"
        for fault in (sqlite3.OperationalError("database is locked"), PermissionError(13, "Permission denied")):
            with patch.object(sharing, "Host", side_effect=fault), self.assertLogs(sharing.__name__, "ERROR"):
                self.restart()
                await sharing.startup()
            self.assertIsNone(state.sharing)
            self.assertEqual((who("one"), who("two"), who("general")), ([True, False], [False, False], [True, True]))
            change = agents_route.Change(channel="one", agent="codex", added=True)
            self.assertEqual((await agents_route.change(change)).status_code, 409)
            channel_agents.rename_agent("claude", "claude-1")
            self.assertTrue(channel_agents.allowed("one", "claude-1"))
            channel_agents.rename_agent("claude-1", "claude")
        self.assertIn("team channels", safe_db.damaged)
        await sharing.startup()  # they are on again
        self.assertEqual((who("one"), who("two")), ([True, False], [False, False]))
        state.sharing.selection.change("one", "codex", True)
        await sharing.shutdown()
        self.assertEqual(who("one"), [True, True], "as it was last")
        file.write_bytes(b"not a database" * 1000)  # set aside: the channel is a private one now
        with patch.object(safe_db, "_checked", set()):  # a new start looks at the file again
            await sharing.startup()
        self.assertEqual((state.sharing.rooms, who("one"), who("two")), ({}, [True, True], [False, False]))

    async def test_a_list_left_behind_under_the_new_name_does_not_count(self):
        self.go.set()
        self.settings[channel_agents.KEY] = {"one": ["claude"], "three": ["codex"], "four": ["codex"]}
        await self.event("channel_rename", old_name="one", new_name="three")
        await self.event("channel_rename", old_name="two", new_name="four")  # every agent was in it
        self.assertEqual(channel_agents.lists(), {"three": ["claude"]})

    async def test_a_team_channel_without_a_known_list_has_nobody(self):
        """The first start after an update, and the file of the team channels can't be opened, or it is damaged."""
        self.go.set()
        await self.invite(agents=["claude"])
        self.store.add("Maya", "private words", channel="two")
        await sharing.shutdown()
        file = self.home / "channel-sharing.sqlite3"
        who = lambda name: [channel_agents.allowed(name, a) for a in ("claude", "codex")]  # noqa: E731
        change = lambda channel, added: agents_route.change(agents_route.Change(channel=channel, agent="codex", added=added))  # noqa: E731
        for locked in (True, False):
            with self.subTest(locked=locked), patch.object(safe_db, "damaged", []), patch.object(safe_db, "_checked", set()):
                self.settings.pop(channel_agents.KEY, None)
                settings._save_settings()
                self.restart()
                if locked:
                    file.chmod(0)
                    with self.assertLogs(sharing.__name__, "ERROR"):
                        await sharing.startup()
                    self.assertIsNone(state.sharing)
                else:
                    file.write_bytes(b"not a database" * 1000)
                    await sharing.startup()
                    self.assertEqual(state.sharing.rooms, {})
                self.assertEqual((who("one"), who("two"), who("general")), ([False, False], [True, True], [True, True]))
                if locked:
                    self.assertEqual((await change("one", True)).status_code, 409)
                    file.chmod(0o600)
                    await sharing.startup()  # on again: its own list counts
                    self.assertEqual(who("one"), [True, False])
                    await sharing.shutdown()
                else:
                    self.assertIn("one", (await change("one", True))[channel_agents.KEY])
                    self.assertEqual(who("one"), [False, True], "the owner added one")

    async def test_a_private_channel_can_be_changed_while_the_file_cannot_be_read(self):
        """The rights of the file of the team channels are wrong: no restart helps, so this must not wait for one."""
        self.go.set()
        await self.invite(agents=["claude"])
        self.store.add("Maya", "private words", channel="two")
        await sharing.shutdown()
        file = self.home / "channel-sharing.sqlite3"
        file.chmod(0)
        self.addCleanup(file.chmod, 0o600)
        self.enterContext(patch.object(agents_route, "broadcast_status", AsyncMock()))
        change = lambda channel: agents_route.change(agents_route.Change(channel=channel, agent="claude", added=False))  # noqa: E731
        with self.assertLogs("wingsdesk.server.channels", "WARNING"):
            self.assertEqual((await change("one")).status_code, 409)
            self.assertIsInstance(await change("two"), dict)
        self.assertEqual([channel_agents.allowed(c, "claude") for c in ("one", "two")], [True, False])

    async def test_a_new_name_that_cannot_be_saved_changes_nothing(self):
        self.put("two", "keep it")
        before = self.has("two")
        with patch.object(settings, "write_json", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            await self.event("channel_rename", old_name="two", new_name="three")
        self.assertEqual((self.has("two"), self.settings["channels"]), (before, ["general", "one", "two"]))
        self.assertEqual(channels.unfinished(), [])

    async def test_one_store_that_cannot_be_cleared_up_does_not_hold_the_others(self):
        """What an older version left behind in a deleted channel, which is noted nowhere."""
        self.put("gone", "left behind")
        self.store.clear("gone")
        self.settings.pop(channel_agents.KEY)
        settings._save_settings()
        with patch.object(state.jobs, "delete_channel", side_effect=OSError(28, "No space left on device")), self.assertLogs("wingsdesk.server.channels", "ERROR"):
            self.restart()
        self.assertFalse(channel_agents.allowed("gone", "claude"), "its jobs are still there: for nobody")
        self.assertEqual(channels.leaving(), ["gone"], "nobody gets the name meanwhile")
        has = self.has("gone")
        self.assertEqual((has["jobs"], has["scheduled"], has["sessions"], has["workspaces"]), (["left behind"], [], [], []))
        self.restart()
        self.assertEqual(self.has("gone")["jobs"], [])

    async def test_a_restart_removes_the_rest(self):
        self.put("two", "keep it old")
        with patch.object(channels, "delete_files", side_effect=OSError("disk")), self.assertLogs("wingsdesk.server.channels", "ERROR"):
            await self.event("channel_delete", name="two")
        self.assertEqual(self.has("two")["messages"], ["please keep it old"])
        self.go.set()
        with patch.object(settings, "loaded", True):
            channels.tidy()
        self.assertEqual({k: v for k, v in self.has("two").items() if v}, {})
        self.assertEqual(channels.leaving(), [])

    async def test_nothing_is_deleted_when_that_cannot_be_saved(self):
        self.put("two", "keep it")
        await self.member(await self.invite(), "Sam")
        for name in ("two", "one"):
            with patch.object(settings, "_save_settings", side_effect=OSError(28, "No space left on device")), self.assertLogs(ws.log, "ERROR"):
                [said] = await self.event("channel_delete", name=name)
            self.assertIn("could not be deleted", said["text"])
        self.assertEqual(self.settings["channels"], ["general", "one", "two"])
        self.assertEqual(self.has("two"), self.full("keep it"))
        self.assertIn("one", state.sharing.rooms)
        self.assertEqual(channels.leaving(), [])

    def restart(self):
        """The settings as they are on the disk, and what the start does with them."""
        self.settings.clear()
        with patch.object(settings, "loaded", False):
            settings._load_settings()
            channels.tidy()

    def reviews(self, channel, *more):
        with closing(reviews._database(state.config)) as db, db:
            for key in more:
                db.execute("INSERT INTO reviews VALUES(?,?,?)", (key, channel, json.dumps(dict(id=key, channel=channel))))
            return sorted((key, json.loads(body)["channel"]) for key, body in db.execute("SELECT id,body FROM reviews WHERE channel=?", (channel,)))

    async def half_renamed(self, old, new, words):
        """Renamed while the databases were busy through all tries: only the workspaces and reviews stay behind."""
        self.put(old, words)
        self.reviews(old, words)
        locked = sqlite3.OperationalError("database is locked")
        with (patch.object(workspaces, "rename_channel", side_effect=locked), patch.object(reviews, "rename_channel", side_effect=locked),
              self.assertLogs("wingsdesk.server.channels", "ERROR")):
            self.assertEqual(await self.event("channel_rename", old_name=old, new_name=new), [])
            self.assertEqual(json.loads((self.home / "settings.json").read_text())["moving"], {old: new}, "a restart knows it")
            self.assertEqual(self.has(new), {**self.full(words), "workspaces": []})
            [said] = await self.event("channel_create", name=old)
            self.assertIn("can\u2019t be used yet", said["text"], "the old name is not given to another channel")

    async def test_a_rename_is_finished_as_a_rename(self):
        """By the next start, or when somebody wants the old name. Then the old name is free, and starts empty."""
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        for way in ("restart", "wanted"):
            with self.subTest(way):
                old, new, words = way + "-old", way + "-new", "keep it " + way
                self.settings["channels"].append(old)
                await self.half_renamed(old, new, words)
                if way == "restart":
                    self.restart()
                    self.assertEqual(self.has(new), self.full(words))
                self.assertEqual(await self.event("channel_create", name=old), [])
                self.assertEqual(self.has(new), self.full(words), "with its workspaces")
                self.assertEqual(self.reviews(new), [(words, new)])
                self.assertEqual(channels.taken().count(old), 1)
                self.assertEqual({k: v for k, v in self.has(old).items() if v}, {})
                self.assertEqual((self.reviews(old), channels.moving()), ([], {}))

    async def test_a_channel_goes_on_with_what_a_rename_left_behind(self):
        """It gets a third name, or is deleted, before the rest has arrived."""
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        await self.half_renamed("two", "three", "keep it")
        self.assertEqual(await self.event("channel_rename", old_name="three", new_name="four"), [])
        self.assertEqual(channels.moving(), {"two": "four"})
        self.restart()
        self.assertEqual((self.has("four"), self.reviews("four")), (self.full("keep it"), [("keep it", "four")]))
        self.settings["channels"].append("five")
        await self.half_renamed("five", "six", "keep it too")
        self.assertEqual(await self.event("channel_delete", name="six"), [])
        self.assertEqual((channels.leaving(), channels.moving()), ([], {}))
        self.assertEqual((self.has("five")["workspaces"], self.reviews("five")), ([], []))

    async def test_a_workspace_made_again_meanwhile_stays_beside_the_earlier_one(self):
        """The renamed channel seemed to have none, so the person added it again. Neither is lost, nor its access."""
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        await self.half_renamed("two", "three", "keep it")
        with closing(workspaces.database(workspaces.directory(state.config))) as db, db:
            db.execute("INSERT INTO workspace_names VALUES('again','three','Keep It')")
            db.execute("INSERT INTO links VALUES('its-link','local:two','keep it',NULL)")
        self.restart()
        with closing(workspaces.database(workspaces.directory(state.config))) as db:
            self.assertEqual(sorted(db.execute("SELECT id,scope,name FROM workspace_names")), [("again", "three", "Keep It"), ("keep it", "three", "keep it-2")])
            self.assertEqual(db.execute("SELECT scope,workspace FROM links WHERE token='its-link'").fetchall(), [("local:three", "keep it")])

    async def test_a_new_channel_of_a_name_that_a_deletion_still_had_on_its_list(self):
        """#two became #three, not all of it moved yet. #three is deleted, which takes long; meanwhile there is a new #two."""
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        await self.half_renamed("two", "three", "keep it old")
        begun, go, real = threading.Event(), threading.Event(), channels.delete_files
        self.addCleanup(go.set)

        def slow(name):
            if name == "three":
                begun.set()
                go.wait(20)
            return real(name)
        with patch.object(channels, "delete_files", slow):
            deleting = asyncio.create_task(ws._on_event(AsyncMock(), dict(type="channel_delete", name="three")))
            await self.until(begun.is_set)
            await ws._on_event(AsyncMock(), dict(type="channel_create", name="two"))
            await self.until(lambda: "two" in self.settings["channels"])
            for kept in (state.skills, state.rules):  # the old one's words may stay there
                for row in kept.list_all():
                    kept.delete(row["id"])
            self.put("two", "keep it new")
            go.set()
            await deleting
            await self.until(lambda: not channels.leaving())
        self.assertEqual(self.has("two"), self.full("keep it new"))

    async def test_two_channels_never_get_one_name(self):
        """A rename waits for what is arriving at its channel. Somebody else takes the new name meanwhile."""
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        await self.half_renamed("two", "three", "keep it")
        begun, go, real = threading.Event(), threading.Event(), workspaces.rename_channel
        self.addCleanup(go.set)

        def slow(*args):
            begun.set()
            go.wait(20)
            return real(*args)
        with patch.object(workspaces, "rename_channel", slow):
            wanting = asyncio.create_task(self.event("channel_create", name="two"))
            await self.until(begun.is_set)
            renaming = asyncio.create_task(self.event("channel_rename", old_name="three", new_name="four"))
            await asyncio.wait([renaming], timeout=.1)
            await ws._on_event(AsyncMock(), dict(type="channel_create", name="four"))
            go.set()
            await wanting
            [said] = await renaming
        self.assertEqual((said["type"], said["channel"]), ("error", "four"))
        self.assertIn("already a channel", said["text"])
        self.assertEqual(sorted(self.settings["channels"]), ["four", "general", "one", "three", "two"])
        self.assertEqual(self.has("three"), self.full("keep it"))

    async def test_the_window_goes_on_while_it_waits(self):
        """Other things it asks for, a message above all, do not wait for a deletion or for a name."""
        self.put("two", "keep it old")
        for ask in (dict(type="channel_delete", name="two"), dict(type="channel_create", name="two")):
            page = AsyncMock()
            began = time.monotonic()
            await asyncio.wait_for(ws._on_event(page, ask), 5)
            await ws._on_event(page, dict(type="message", text="hello " + ask["type"], sender="Maya", channel="general"))
            self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual([m["text"] for m in self.store.get_recent(9, channel="general") if m["type"] == "chat"], ["hello channel_delete", "hello channel_create"])
        self.go.set()
        await self.until(lambda: "two" in self.settings["channels"])

    async def test_a_session_that_cannot_end_does_not_hold_the_deletion(self):
        self.go.set()
        self.put("two", "keep it old")
        engine = Mock(get_active=lambda name: dict(id=1), end_session=Mock(side_effect=OSError(28, "No space left on device")))
        with patch.object(state, "session_engine", engine), self.assertLogs("wingsdesk.server.channels", "ERROR"):
            self.assertEqual(await self.event("channel_delete", name="two"), [])
        engine.end_session.assert_called_once()
        self.assertNotIn("two", self.settings["channels"])
        self.assertEqual({k: v for k, v in self.has("two").items() if v}, {})

    async def test_every_refusal_has_an_answer(self):
        """Or the form in the page would wait for ever."""
        state.registry.is_registered = lambda name: name == "claude"
        for kind, fields, name in (("channel_create", dict(name="shared-x"), "shared-x"), ("channel_create", dict(name="new", agents=["gone"]), "new"),
                                   ("channel_create", dict(name="two"), "two"), ("channel_rename", dict(old_name="two", new_name="shared-y"), "shared-y"),
                                   ("channel_rename", dict(old_name="general", new_name="new"), "new"), ("channel_rename", dict(old_name="nobody", new_name="new"), "new")):
            with self.subTest(kind, **fields):
                [said] = await self.event(kind, **fields)
                self.assertEqual((said["type"], said["channel"]), ("error", name))
        self.assertEqual(self.settings["channels"], ["general", "one", "two"])

    async def test_a_rename_waits_for_what_is_just_arriving(self):
        self.go.set()
        self.enterContext(patch.object(channels, "RETRY", (0, 0)))
        await self.half_renamed("two", "three", "keep it")
        begun, go, real = threading.Event(), threading.Event(), workspaces.rename_channel
        self.addCleanup(go.set)

        def slow(*args):
            begun.set()
            go.wait(20)
            return real(*args)
        with patch.object(workspaces, "rename_channel", slow):
            making = asyncio.create_task(self.event("channel_create", name="two"))
            await self.until(begun.is_set)
            renaming = asyncio.create_task(self.event("channel_rename", old_name="three", new_name="four"))
            await asyncio.wait([renaming], timeout=.3)
            go.set()
            await asyncio.gather(making, renaming)
        self.assertEqual((self.has("four"), self.reviews("four")), (self.full("keep it"), [("keep it", "four")]))
        self.assertEqual({k: v for k, v in self.has("two").items() if v}, {})


class Start(unittest.TestCase):
    def test_the_app_starts_whatever_was_left_behind(self):
        """Names still noted, the file of the team channels damaged, old rows of deleted channels: a real start, and the names can be used."""
        with tempfile.TemporaryDirectory(dir=own_channels.TMP) as folder:
            app = own_channels.App(Path(folder) / "maya")
            self.addCleanup(app.stop)
            with Page(app) as page:
                page.send(dict(type="message", text="old", channel="one", sender="Maya"))
            app.stop()
            file = app.data / "settings.json"
            kept = json.loads(file.read_text())
            file.write_text(json.dumps(dict(kept, channels=["general", "two", "three"], leaving=["one", 7, None], moving={"was": "two", "x": 3})))
            (app.data / "channel-sharing.sqlite3").write_bytes(b"not a database" * 1000)
            app.start()
            with Page(app) as page:
                page.send(dict(type="channel_create", name="one"), dict(type="channel_create", name="was"))
                own_channels.wait(lambda: {"one", "was"} <= set(json.loads(file.read_text())["channels"]), "both names")
            self.assertEqual([m for m in app.ok("GET", "/api/messages?limit=99") if m["channel"] == "one"], [])

    def test_the_app_starts_with_a_broken_rename_and_a_damaged_file_of_the_team_channels(self):
        with tempfile.TemporaryDirectory(dir=own_channels.TMP) as folder:
            app = own_channels.App(Path(folder) / "maya")
            self.addCleanup(app.stop)
            with Page(app) as page:
                page.send(dict(type="message", text="old", channel="one", sender="Maya"))
            app.stop()
            file = app.data / "settings.json"
            kept = json.loads(file.read_text())
            file.write_text(json.dumps(dict(kept, channels=["general", "three", "two"], renaming=["one", "three"])))
            damaged = b"not a database" * 1000
            (app.data / "channel-sharing.sqlite3").write_bytes(damaged)
            app.start()
            self.assertIn("old", [m["text"] for m in app.ok("GET", "/api/messages?limit=99") if m["channel"] == "three"])
            self.assertNotIn("renaming", json.loads(file.read_text()))
            self.assertIn(damaged, [p.read_bytes() for p in app.data.glob("channel-sharing*")], "set aside, never deleted")

    def test_a_fault_in_clearing_up_does_not_stop_the_start(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1])\n"
                "from wingsdesk.server import app, channels\n"
                "def broken(): raise ValueError('anything')\n"
                "channels.tidy = app.mark_deleted = broken\n"
                "app.configure({'server': {'data_dir': sys.argv[2]}, 'images': {'upload_dir': sys.argv[2]}, 'agents': {}}, 'x'); print('started')")
        with tempfile.TemporaryDirectory() as folder:
            got = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parents[1]), folder], capture_output=True, text=True, timeout=60)
        self.assertIn("started", got.stdout, got.stderr[-2000:])
        self.assertIn("Not everything old could be cleared up", got.stderr)


if __name__ == "__main__":
    unittest.main()
