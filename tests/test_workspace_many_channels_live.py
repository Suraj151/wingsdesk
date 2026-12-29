"""One own folder in two channels (#a and #b): one text for both, and an access that ends in one channel only.

Live editing: the owner's app with the folder, and a member's app, over a stand-in connection that can lose and delay
messages. Terminal: the real WebSocket and a real PTY, as in test_workspace_terminal.py.
"""
import asyncio
import json
import os
from pathlib import Path
import random
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from wingsdesk.server import gate, state, workspaces
from wingsdesk.server import workspace_live
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.live_text import WIDE, units
from wingsdesk.server.routes import workspace_terminal as terminal, workspace_use
from wingsdesk.server.workspace_gate import Gate
from wingsdesk.server.workspace_live import Live, mark

from tests.test_workspace_live import EDIT, Editor

PEOPLE = {"owner": "maya", "b": "ben"}


class In(Editor):
    """An editor window opened in one channel."""

    def __init__(self, app, client, channel):
        super().__init__(app, client)
        self.channel = channel

    async def open(self, path="a.txt", owner="owner"):
        got = await self.app.page(self.channel, "open", dict(workspace="w", owner=owner, path=path, client=self.client))
        self.doc, self.version, self.base, self.write = got["doc"], got["version"], got["text"].encode(WIDE), got["write"]
        self.app.editors.append(self)
        return got

    async def ask(self, op, **data):
        return await self.app.page(self.channel, op, dict(data, doc=self.doc, client=self.client))


class TwoChannels(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / "shop").mkdir()
        self.file = root / "shop/a.txt"
        self.file.write_text("one\ntwo\n")
        data = root / "data"
        data.mkdir()
        config = self.config = {"server": {"data_dir": str(data)}}
        self.links = {}
        for channel in ("a", "b"):
            self.links[channel] = workspaces.local(config, channel, "shop")[0]["link_id"]
            # the second channel reaches the folder through a symlink: the real place counts
            folder = root / "shop" if channel == "a" else root / "via"
            if channel == "b":
                folder.symlink_to(root / "shop")
            workspaces.link(data, self.links[channel], folder)
        self.gate, self.lost, self.random = Gate(data), 0, random.Random(5)
        self.deliveries, self.errors, self.seen = set(), [], []
        self.held, self.log, self.deleted = {}, [], set()  # member -> Event: a slow connection holds its messages until set; what was sent
        self.apps = {me: self.app(me) for me in PEOPLE}
        self.maya, self.ben = self.apps["owner"], self.apps["b"]
        self.maya.edited = lambda file, writers: self.seen.append((file.link, sorted(w.name for w in writers)))
        self.gate.grant(self.links["b"], "b", EDIT)  # ben is only in #b
        self.addAsyncCleanup(self.stop)

    def app(self, me):
        async def linked(channel, workspace):
            return self.links[channel]

        async def send(channel, member, body):
            if body["live"] == "events":
                self.log.append((member, body["doc"], [e["t"] for e in body["events"]]))
                if member in self.held:
                    await self.held[member].wait()
            if self.random.random() < self.lost and body["live"] != "reply":
                return
            body = json.loads(json.dumps(body))
            delay = self.random.random() * .01 if self.lost else 0

            async def deliver():
                if delay:
                    await asyncio.sleep(delay)
                try:
                    await self.apps[member].came(channel, me, body)
                except Exception as exc:
                    self.errors.append(exc)
            task = asyncio.create_task(deliver())
            self.deliveries.add(task)
            task.add_done_callback(self.deliveries.discard)

        async def announce(event):
            app.told.append(event)
            if event["type"] != "live_file":
                return
            for e in app.editors:
                if e.doc == event["doc"] and not e.take([u for u in event["events"] if u["t"] == "update"]):
                    for attempt in range(12):
                        try:
                            await e.pull()
                            break
                        except HTTPException as exc:
                            if exc.status_code not in (429, 504) or attempt == 11:
                                raise
                            await asyncio.sleep(.2 * 2 ** min(attempt, 3))
        def who(channel):
            if channel in self.deleted:
                raise HTTPException(404, "Unknown channel")  # as workspace_use.whose does for a deleted channel
            return f"r-{channel}", me, PEOPLE
        app = Live(self.gate if me == "owner" else None, who, linked, send, announce)
        app.editors, app.told = [], []
        return app

    async def stop(self):
        tasks = self.deliveries.union(app.task for app in self.apps.values() if app.task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.errors:
            raise self.errors[0]

    async def until(self, ok, what, seconds=8):
        for _ in range(seconds * 50):
            if ok():
                return
            await asyncio.sleep(.02)
        self.fail(what)

    def untag(self, channel):
        from contextlib import closing
        with closing(workspaces.database(self.gate.data)) as db, db:  # the caller calls on_access_removed after this
            workspaces.set_off(self.links[channel], True, db=db)

    def events(self, app, doc, kind):
        return [e for event in app.told if event.get("doc") == doc for e in event["events"] if e["t"] == kind]

    async def test_two_channels_type_into_one_text_at_the_same_time(self):
        a, b, ben = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b"), In(self.ben, "beninbbb", "b")
        for e in (a, b, ben):
            await e.open()
        self.assertEqual((len(self.maya.by_path), len({self.maya.files[e.doc].id for e in (a, b)})), (1, 1), "one buffer")
        self.assertNotEqual(a.doc, b.doc, "a document per link")
        self.assertEqual(b.doc, ben.doc)
        with self.assertRaises(ChangesError):  # ben has no access through #a
            await In(self.ben, "beninaaa", "a").open()
        # Everyone types at once, over a connection that loses a quarter of the messages and delays the rest.
        self.lost = .25
        workspace_live.WAIT = .3
        self.addCleanup(setattr, workspace_live, "WAIT", 10)

        async def write(e):
            for n in range(25):
                e.type(self.random.randrange(units(e.text) + 1), 0, f"<{e.client}{n}>")
                try:
                    await e.push()
                except HTTPException as exc:
                    if exc.status_code not in (429, 504):
                        raise
                await asyncio.sleep(self.random.random() * .02)
        await asyncio.gather(*map(write, (a, b, ben)))
        self.lost = 0
        for _ in range(20):
            for e in (a, b, ben):
                await e.pull()
                await e.push()
        await self.until(lambda: len({e.text for e in (a, b, ben)}) == 1 and not any(e.sent for e in (a, b, ben)), "one text")
        await self.until(lambda: self.file.read_text() == a.text, "saved")
        self.assertEqual((a.text.count("<"), a.text.count(">")), (75, 75), "every change of every window once")
        await self.until(lambda: {link for link, _ in self.seen} == set(self.links.values()), "each channel told with its own mark")

    async def test_discussion_people_and_mark_stay_per_channel(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        got_a, got_b = await a.open(), await ben.open()
        self.assertEqual((got_a["mark"], got_b["mark"]), (mark(self.links["a"], "a.txt"), mark(self.links["b"], "a.txt")))
        await a.ask("feedback", do="add", text="only for #a")
        self.assertEqual([i["text"] for i in (await a.ask("pull", since=a.version))["feedback"]], ["only for #a"])
        pulled = await ben.ask("pull", since=ben.version)
        self.assertEqual(pulled["feedback"], [])
        self.assertEqual([p["client"] for p in pulled["people"]], ["beninbbb"], "people of #a are not shown in #b")
        await asyncio.sleep(.2)
        for event in self.ben.told:
            for e in event.get("events", []):
                self.assertNotEqual(e["t"], "feedback", "#a's discussion does not reach #b")
                self.assertNotIn("for", e)

    async def test_access_removed_saves_typing_first_and_closes_only_that_channel(self):
        a, b, ben = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b"), In(self.ben, "beninbbb", "b")
        for e in (a, b, ben):
            await e.open()
        ben.type(0, 0, "unsaved ")
        await ben.push()
        await self.until(lambda: a.text.startswith("unsaved "), "#a sees it")
        self.assertEqual(self.file.read_text(), "one\ntwo\n", "not saved yet: the pause has not passed")
        # Exactly as PUT /api/workspaces/own/{id}/channels does: the link is off, then the list is called, synchronously.
        self.untag("b")
        self.assertIn(workspace_live.access_removed, workspaces.access_removed_hooks)
        workspaces.on_access_removed("b", self.links["b"])
        await self.until(lambda: self.events(self.ben, ben.doc, "closed"), "ben is told")
        self.assertEqual(self.file.read_text(), "unsaved one\ntwo\n", "saved before the view closed")
        self.assertEqual([e["why"] for e in self.events(self.ben, ben.doc, "closed")], ["Access removed from #b"])
        self.assertEqual([e["why"] for e in self.events(self.maya, b.doc, "closed")], ["Access removed from #b"])
        self.assertEqual(self.events(self.maya, a.doc, "closed"), [], "#a stays open")
        self.assertEqual(await ben.ask("pull", since=0), {"gone": True})
        a.type(0, 0, "go on ")
        await a.push()
        await self.until(lambda: self.file.read_text() == "go on unsaved one\ntwo\n", "#a goes on and saves")
        file = self.maya.files[a.doc]
        self.assertEqual((file.link, set(file.notes)), (self.links["a"], {self.links["a"]}))

    async def test_access_removed_with_a_slow_disk_keeps_typing_that_comes_meanwhile(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        ben.type(0, 0, "first ")
        await ben.push()
        real, began = self.gate.live_save, asyncio.Event()
        loop = asyncio.get_running_loop()

        def slow(*what):
            loop.call_soon_threadsafe(began.set)
            time.sleep(.3)  # frame by frame: the save takes a while, and ben goes on typing meanwhile
            return real(*what)
        with patch.object(self.gate, "live_save", slow):
            closing = asyncio.create_task(self.maya.close_access("b", self.links["b"]))
            await began.wait()
            ben.type(0, 0, "late ")
            got = await ben.ask("push", version=ben.version, updates=ben.sent)
            await closing
        self.assertEqual(got, {"gone": True}, "the window closed before the save: nothing more is taken through #b")
        await self.until(lambda: self.events(self.ben, ben.doc, "closed"), "ben is told")
        self.assertEqual(self.file.read_text(), "first one\ntwo\n", "what came first is saved")
        self.assertTrue(ben.sent, "what came late stays with ben's page (kept as unsaved text there)")

    async def test_typing_that_can_not_be_saved_goes_back_as_a_draft(self):
        ben = In(self.ben, "beninbbb", "b")
        await ben.open()
        ben.type(0, 0, "keep me ")
        await ben.push()
        with patch.object(self.gate, "live_save", side_effect=ChangesError(409, "Workspace unavailable")):
            await self.maya.close_access("b", self.links["b"])
        await self.until(lambda: self.events(self.ben, ben.doc, "closed"), "ben is told")
        closed, = self.events(self.ben, ben.doc, "closed")
        self.assertEqual((closed["why"], closed["draft"]), ("Access removed from #b", "keep me one\ntwo\n"))
        self.assertEqual(self.file.read_text(), "one\ntwo\n")

    async def test_access_removed_for_a_channel_with_nothing_open_changes_nothing(self):
        a = In(self.maya, "mayainaa", "a")
        await a.open()
        await workspace_live.access_removed("b", self.links["b"])
        await asyncio.sleep(.1)
        self.assertEqual(self.events(self.maya, a.doc, "closed"), [])
        self.assertTrue(self.maya.files[a.doc].open)

    async def test_revoked_channel_gets_nothing_more_and_the_other_goes_on(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        a.type(0, 0, "before ")
        await a.push()
        await self.until(lambda: ben.text.startswith("before "), "#b gets updates while allowed")
        self.gate.revoke(self.links["b"], "b")  # no recheck(): the next send itself asks #b's link again
        self.maya.known.clear()
        mark_b = len(self.ben.told)
        a.type(0, 0, "after ")
        await a.push()
        await a.ask("cursor", anchor=1, head=1, version=a.version)
        await a.ask("feedback", do="add", text="note")
        await self.until(lambda: a.text.startswith("after before "), "#a goes on")
        await asyncio.sleep(.3)
        for event in [t for t in self.ben.told[mark_b:] if t["type"] == "live_file"]:
            self.assertEqual([e["t"] for e in event["events"]], ["closed"], "nothing but the closing reaches #b")
        self.assertFalse(ben.text.startswith("after"), "#b did not get the new text")
        await self.until(lambda: self.events(self.ben, ben.doc, "closed"), "#b is closed with a reason", 5)
        with self.assertRaises(ChangesError) as no:  # #b reconnects: refused
            await In(self.ben, "benagain", "b").open()
        self.assertEqual(no.exception.status, 403)
        self.assertEqual(await ben.ask("pull", since=0), {"gone": True})
        a.type(0, 0, "more ")
        await a.push()
        await self.until(lambda: self.file.read_text().startswith("more after before "), "#a saves")

    async def test_untagged_channel_gets_nothing_more_and_can_not_reopen(self):
        from contextlib import closing
        a, b, ben = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b"), In(self.ben, "beninbbb", "b")
        for e in (a, b, ben):
            await e.open()
        self.untag("b")  # the link stays, untagged
        await workspace_live.access_removed("b", self.links["b"])
        mark_b, mark_own = len(self.ben.told), len([t for t in self.maya.told if t.get("doc") == b.doc])
        a.type(0, 0, "after ")
        await a.push()
        await self.until(lambda: self.file.read_text().startswith("after "), "#a goes on and saves")
        await asyncio.sleep(.2)
        self.assertEqual(self.ben.told[mark_b:], [], "nothing more reaches ben in #b")
        self.assertEqual(len([t for t in self.maya.told if t.get("doc") == b.doc]), mark_own, "nor maya's own window in #b")
        for e in (In(self.ben, "benagain", "b"), In(self.maya, "mayaagain", "b")):  # reconnect in #b: refused
            with self.assertRaises(ChangesError) as no:
                await e.open()
            self.assertEqual(no.exception.status, 403)
        with closing(workspaces.database(self.gate.data)) as db, db:  # tagged again: it opens as before
            workspaces.set_off(self.links["b"], False, db=db)
        again = In(self.maya, "mayaagain2", "b")
        self.assertTrue((await again.open())["text"].startswith("after "))


@unittest.skipUnless(os.name == "posix", "POSIX pseudo-terminal")
class TerminalInTwoChannels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.folder = base / "project"
        self.folder.mkdir()
        data = base / "data"
        config = {"server": {"data_dir": str(data), "port": 8300}}
        self.enterContext(patch.multiple(state, config=config, session_token="test-token", desktop_key="test-key",
                                         room_settings={"channels": ["general", "other"]}, sharing=None))
        self.enterContext(patch.object(workspace_use, "_access", None))
        self.enterContext(patch("pwd.getpwuid", return_value=SimpleNamespace(pw_shell="/bin/sh")))
        self.enterContext(patch.dict(os.environ, {"HOME": str(base), "ENV": "", "HISTFILE": "/dev/null"}))
        self.rows = {}
        for channel in ("general", "other"):
            self.rows[channel] = workspaces.local(config, channel, "Project")[0]
            workspaces.link(data, self.rows[channel]["link_id"], self.folder)
        self.url = "http://127.0.0.1:8300"
        self.headers = {"origin": self.url, "cookie": gate.COOKIE + "=" + gate.cookie_value("test-key")}
        app = FastAPI()
        app.include_router(terminal.routes)
        self.client = self.enterContext(TestClient(app, base_url=self.url, client=("127.0.0.1", 1234)))

    def connect(self, channel):
        query = dict(channel=channel, workspace=self.rows[channel]["id"], owner="me")
        return self.client.websocket_connect(self.url.replace("http:", "ws:") + "/api/terminal?" + urlencode(query), headers=self.headers,
                                             subprotocols=["wingsdesk", "session.test-token"])

    def pid(self, ws, name):
        ws.send_json(dict(type="input", data=f"echo $$ > {name}\r"))
        for _ in range(250):
            if (self.folder / name).exists() and (self.folder / name).read_text().strip():
                return int((self.folder / name).read_text())
            time.sleep(.02)
        self.fail("the shell did not start")

    def last(self, ws):
        while (msg := ws.receive_json())["type"] == "output":
            ws.send_json(dict(type="ack", size=len(msg["data"].encode("utf-16-le")) // 2))
        return msg

    def test_a_terminal_of_the_channel_that_lost_access_ends_and_the_other_stays(self):
        with self.connect("general") as kept, self.connect("other") as removed:
            kept_pid, removed_pid = self.pid(kept, "kept"), self.pid(removed, "removed")
            self.assertEqual(sorted(o.channel for o in terminal._active.values()), ["general", "other"])
            self.assertIn(terminal.access_removed, workspaces.access_removed_hooks)
            for hook in workspaces.access_removed_hooks:  # as workspaces.py calls them, here from another thread
                if hook is terminal.access_removed:
                    hook("other", self.rows["other"]["link_id"])
            self.assertEqual(self.last(removed), {"type": "error", "text": "Access removed from #other"})
            for _ in range(100):
                try:
                    os.kill(removed_pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(.02)
            else:
                self.fail("the shell of #other still runs")
            os.kill(kept_pid, 0)  # still there
            kept.send_json(dict(type="input", data="exit 9\r"))
            self.assertEqual(self.last(kept), {"type": "exit", "code": 9})
        for _ in range(100):
            if not terminal._active:
                break
            time.sleep(.02)
        self.assertFalse(terminal._active)

    def test_a_terminal_can_not_be_opened_again_in_the_untagged_channel(self):
        from contextlib import closing
        with closing(workspaces.database(workspaces.directory(state.config))) as db, db:
            workspaces.set_off(self.rows["other"]["link_id"], True, db=db)
        workspaces.on_access_removed("other", self.rows["other"]["link_id"])
        with patch.object(terminal, "spawn", side_effect=OSError("must not start")) as spawn:
            with self.connect("other") as ws:
                msg = ws.receive_json()
            spawn.assert_not_called()
        self.assertEqual(msg["type"], "error", "refused: by the access check, or by the terminal's own look at the link")
        with self.connect("general") as ws:  # #general opens as before
            self.pid(ws, "pid")
            ws.send_json(dict(type="input", data="exit 3\r"))
            self.assertEqual(self.last(ws), {"type": "exit", "code": 3})

    def moved_away(self, ws, pid):
        self.assertEqual(self.last(ws), {"type": "error", "text": terminal.MOVED})
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(.02)
        self.fail("the shell in the old folder still runs")

    def test_choose_folder_in_one_channel_ends_only_its_terminal(self):
        new = self.folder.parent / "new-place"
        new.mkdir()
        with self.connect("general") as kept, self.connect("other") as moved:
            kept_pid, moved_pid = self.pid(kept, "kept"), self.pid(moved, "moved")
            workspaces.link(workspaces.directory(state.config), self.rows["other"]["link_id"], new)  # PUT /api/workspaces/{id}/link
            self.moved_away(moved, moved_pid)
            os.kill(kept_pid, 0)
            kept.send_json(dict(type="input", data="exit 6\r"))
            self.assertEqual(self.last(kept), {"type": "exit", "code": 6})

    def test_moving_the_whole_group_ends_every_terminal_in_the_old_folder(self):
        new = self.folder.parent / "new-place"
        new.mkdir()
        with self.connect("general") as one, self.connect("other") as two:
            pids = self.pid(one, "one"), self.pid(two, "two")
            # PUT own/{id}/link: relink_own moves the group from a thread
            workspaces.link(workspaces.directory(state.config), self.rows["general"]["link_id"], new, group=True)
            self.moved_away(one, pids[0])
            self.moved_away(two, pids[1])
        with self.connect("general") as again:  # a new terminal starts in the new folder
            again.send_json(dict(type="input", data="pwd -P; exit 2\r"))
            chunks = []
            while (msg := again.receive_json())["type"] == "output":
                chunks.append(msg["data"])
                again.send_json(dict(type="ack", size=len(msg["data"].encode("utf-16-le")) // 2))
            self.assertEqual(msg, {"type": "exit", "code": 2})
            self.assertIn(str(new), "".join(chunks))

    def test_two_folder_changes_in_a_row_on_both_routes(self):
        places = [self.folder.parent / f"place{n}" for n in range(4)]
        for place in places:
            place.mkdir()
        data = workspaces.directory(state.config)
        for n, (token, group) in enumerate([(self.rows["other"]["link_id"], False), (self.rows["other"]["link_id"], False),
                                            (self.rows["general"]["link_id"], True), (self.rows["general"]["link_id"], True)]):
            channel = "other" if token == self.rows["other"]["link_id"] else "general"
            with self.connect(channel) as ws:  # a terminal is open at every change, also after the one before
                mark = self.folder / f"pid{n}"  # an absolute path: the shell may start in an earlier new folder
                ws.send_json(dict(type="input", data=f"echo $$ > '{mark}'\r"))
                for _ in range(250):
                    if mark.exists() and mark.read_text().strip():
                        break
                    time.sleep(.02)
                pid = int(mark.read_text())
                workspaces.link(data, token, places[n], group=group)
                self.moved_away(ws, pid)
            with self.connect(channel) as again:
                again.send_json(dict(type="input", data="pwd -P; exit 1\r"))
                chunks = []
                while (msg := again.receive_json())["type"] == "output":
                    chunks.append(msg["data"])
                    again.send_json(dict(type="ack", size=len(msg["data"].encode("utf-16-le")) // 2))
                self.assertIn(str(places[n]), "".join(chunks), f"change {n + 1} took effect")

    def test_a_terminal_of_another_link_is_not_touched(self):
        with self.connect("general") as ws:
            self.pid(ws, "pid")
            terminal.access_removed("general", "some-other-token")
            ws.send_json(dict(type="input", data="exit 4\r"))
            self.assertEqual(self.last(ws), {"type": "exit", "code": 4})


class AcceptedTyping(TwoChannels):
    """MC5 10b: typing that was accepted while the access counted is saved, also when the untagged link was the only one
    with the file open, and the Gate refuses an untagged link (as MC4's does)."""

    def refuse_off_links(self):
        from contextlib import closing
        real = {n: getattr(self.gate, n) for n in ("live_text", "live_save", "may", "live_open")}

        def guarded(name):
            def call(link, *rest, **more):
                with closing(workspaces.database(self.gate.data)) as db:
                    if workspaces.is_off(link, db=db):
                        raise ChangesError(403, "This workspace was removed from this channel.")
                if name == "live_save" and getattr(self, "slow_disk", 0):
                    time.sleep(self.slow_disk)
                return real[name](link, *rest, **more)
            return call
        for name in real:
            self.enterContext(patch.object(self.gate, name, guarded(name)))

    async def accepted_then_untagged(self, editor, slow=0):
        self.refuse_off_links()
        self.slow_disk = slow
        await editor.open()
        editor.type(0, 0, "accepted ")
        self.assertEqual(await editor.ask("push", version=editor.version, updates=editor.sent), {"ok": True})
        self.untag("b")
        workspaces.on_access_removed("b", self.links["b"])
        await self.until(lambda: self.file.read_text() == "accepted one\ntwo\n", "saved through #a, which has no window open")
        await asyncio.sleep(4)  # as MC5 looked: still there 4 s later
        self.assertEqual(self.file.read_text(), "accepted one\ntwo\n")
        closed = self.events(editor.app, editor.doc, "closed")
        self.assertEqual([e["why"] for e in closed], ["Access removed from #b"])
        self.assertNotIn("draft", closed[0], "saved, so no draft is needed")

    async def test_a_member_in_a_team_channel(self):
        await self.accepted_then_untagged(In(self.ben, "beninbbb", "b"))

    async def test_the_owner_in_a_private_channel(self):
        await self.accepted_then_untagged(In(self.maya, "mayainbb", "b"))

    async def test_with_a_slow_disk(self):
        await self.accepted_then_untagged(In(self.ben, "beninbbb", "b"), slow=.5)


class Labels(unittest.IsolatedAsyncioTestCase):
    async def test_a_member_reads_the_name_of_the_channel_as_his_own_list_has_it(self):
        from wingsdesk.server.routes import shared
        guest = SimpleNamespace(get=lambda key: SimpleNamespace(channel="two") if key == "shared-a8712ac7b98df8db" else None)
        self.enterContext(patch.object(shared, "guest", guest))
        self.assertEqual(workspace_live.removed_text("shared-a8712ac7b98df8db"), "Access removed from #two")
        self.assertEqual(workspace_live.removed_text("shared-unknown0000"), "Access removed from #shared-unknown0000")
        self.assertEqual(workspace_live.removed_text("general"), "Access removed from #general")
        told = []

        async def announce(event):
            told.append(event)
        app = Live(None, lambda channel: ("r", "b", PEOPLE), None, None, announce)
        app.away["d" * 24] = ("shared-a8712ac7b98df8db", "owner")
        await app.came("shared-a8712ac7b98df8db", "owner", {"live": "removed", "workspace": "w"})
        await app.came("shared-a8712ac7b98df8db", "stranger", {"live": "removed", "workspace": "w"})  # only from that owner
        self.assertEqual(told, [{"type": "workspace-access-removed", "channel": "shared-a8712ac7b98df8db", "workspace": "w",
                                 "own_id": None, "message": "Access removed from #two"}])


class DeletedChannel(TwoChannels):
    """MC10: a channel deleted while files are open in it. No background task may die; its windows close with the
    access-removed message; typing is saved; the other channel goes on."""

    async def test_deleting_a_channel_with_open_files_closes_them_and_nothing_dies(self):
        died = []
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: died.append(context))
        self.addCleanup(loop.set_exception_handler, None)
        a, b, ben = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b"), In(self.ben, "beninbbb", "b")
        for e in (a, b, ben):
            await e.open()
        ben.type(0, 0, "typed in #b ")
        self.assertEqual(await ben.ask("push", version=ben.version, updates=ben.sent), {"ok": True})
        await self.until(lambda: a.text.startswith("typed in #b "), "#a sees it")
        self.deleted.add("b")  # on the owner's app: #b is gone
        a.type(0, 0, "after ")
        await a.push()  # what is sent now meets #b's windows in the outbox and in the look of every second
        await self.until(lambda: not a.sent, "confirmed")
        await self.until(lambda: self.events(self.maya, b.doc, "closed"), "maya's own window in #b closes")
        self.assertEqual([e["why"] for e in self.events(self.maya, b.doc, "closed")], ["Access removed from #b"])
        await self.until(lambda: self.events(self.ben, ben.doc, "closed"), "ben's window in #b closes")
        await self.until(lambda: self.file.read_text() == "after typed in #b one\ntwo\n", "everything saved, #b's typing too")
        a.type(0, 0, "more ")
        await a.push()
        await self.until(lambda: not a.sent, "confirmed")
        await self.until(lambda: self.file.read_text().startswith("more after "), "#a goes on")
        for task in list(self.maya.tasks) + [b.task for b in self.maya.outboxes.values() if b.task]:
            await asyncio.wait({task}, timeout=2)
        self.assertEqual(died, [], "no background task died")
        for box_task in [t for t in asyncio.all_tasks() if t.done() and not t.cancelled()]:
            self.assertIsNone(box_task.exception())


class TeamChannelWording(unittest.IsolatedAsyncioTestCase):
    """MC5: a member of a team channel reads its name (#two), never the key another app knows it by (#shared-…)."""

    async def asyncSetUp(self):
        from wingsdesk.server.routes import shared
        names = {"shared-a8712ac7b98df8db": "two", "shared-ffff0000aaaa1111": "two"}  # ben's key, and maya's key for it
        self.enterContext(patch.object(shared, "guest", SimpleNamespace(get=lambda key: SimpleNamespace(channel=names[key]))))
        self.told = []

        async def announce(event):
            self.told.append(event)
        self.announce = announce

    async def test_a_closing_from_the_owner_reaches_the_member_with_the_name(self):
        ben = Live(None, lambda channel: ("r", "b", PEOPLE), None, None, self.announce)
        ben.away["d" * 24] = ("shared-a8712ac7b98df8db", "owner")
        await ben.came("shared-a8712ac7b98df8db", "owner", {"live": "events", "doc": "d" * 24, "events": [
            {"t": "closed", "why": "Access removed from #shared-ffff0000aaaa1111", "client": "beninbbb"},
            {"t": "problem", "why": "Access removed from #shared-ffff0000aaaa1111"},
            {"t": "closed", "why": workspace_live.MOVED, "client": "beninbbb"}]})
        self.assertEqual([e["why"] for e in self.told[0]["events"]],
                         ["Access removed from #two", "Access removed from #two", workspace_live.MOVED])

    async def test_a_refused_request_reads_with_the_name(self):
        async def send(channel, member, body):  # the owner's app answers with the Gate's sentence
            asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(ben.came(channel, member, {
                "live": "reply", "ref": body["ref"], "error": "Access removed from #shared-ffff0000aaaa1111", "status": 403})))
        ben = Live(None, lambda channel: ("r", "b", PEOPLE), None, send, self.announce)
        with self.assertRaises(ChangesError) as no:
            await ben.page("shared-a8712ac7b98df8db", "files", dict(workspace="w", owner="owner"))
        self.assertEqual((no.exception.status, str(no.exception)), (403, "Access removed from #two"))

    async def test_the_owners_own_window_in_a_joined_channel_reads_the_name(self):
        maya = Live(None, lambda channel: ("r", "owner", PEOPLE), None, None, self.announce)
        await maya.deliver("shared-ffff0000aaaa1111", "owner", "d" * 24, [{"t": "closed", "why": "Access removed from #shared-ffff0000aaaa1111"}], True)
        self.assertEqual(self.told[0]["events"][0]["why"], "Access removed from #two")
        self.assertEqual(terminal.worded("shared-ffff0000aaaa1111", "Access removed from #shared-ffff0000aaaa1111"), "Access removed from #two")
        self.assertEqual(workspace_live.removed_text("general"), "Access removed from #general", "a private channel: its own name")


class RemovalEvent(TwoChannels):
    async def test_the_removal_event_goes_out_first_with_its_exact_shape(self):
        a, b, ben = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b"), In(self.ben, "beninbbb", "b")
        for e in (a, b, ben):
            await e.open()
        self.held["b"] = asyncio.Event()  # ben's edits wait in his outbox: the removal must not
        for n in range(3):
            a.type(0, 0, f"<{n}>")
            await a.push()
            await asyncio.sleep(.06)
        row, = [r for r in workspaces.local(self.config, "b") if r["link_id"] == self.links["b"]]  # as GET /api/workspaces?channel=b
        self.untag("b")
        workspaces.on_access_removed("b", self.links["b"])
        removed = lambda app: [t for t in app.told if t["type"] == "workspace-access-removed"]
        await self.until(lambda: removed(self.maya) and removed(self.ben), "both apps hear it")
        self.assertNotEqual(row["id"], row["link_id"])
        self.assertEqual(removed(self.maya), [{"type": "workspace-access-removed", "channel": "b", "workspace": row["id"],
                                               "own_id": row["own_id"], "message": "Access removed from #b", "link_id": self.links["b"]}])
        self.assertEqual(removed(self.ben), [{"type": "workspace-access-removed", "channel": "b", "workspace": "w",
                                              "own_id": None, "message": "Access removed from #b"}], "the member's own page key")
        at = self.maya.told.index(removed(self.maya)[0])
        self.assertFalse([e for t in self.maya.told[:at] if t.get("doc") == b.doc for e in t["events"] if e["t"] == "closed"], "before the file closes")
        await self.until(lambda: self.events(self.maya, b.doc, "closed"), "then the window closes")
        self.held["b"].set()
        await self.until(lambda: self.events(self.ben, ben.doc, "closed"), "ben's window closes")
        self.assertEqual([t for t in self.maya.told if t["type"] == "workspace-access-removed" and t["channel"] == "a"], [], "not #a")


class FolderMoved(TwoChannels):
    """Choose folder… while a file is open and typed in: the text belongs to the old folder."""

    def move(self, channel):
        """Choose folder… on the card of `channel`: a new folder with a file of the same name and the same text."""
        new = self.file.parent.parent / f"new-{channel}"
        new.mkdir()
        (new / "a.txt").write_text("one\ntwo\n")
        workspaces.link(self.gate.data, self.links[channel], new)
        return new / "a.txt"

    async def test_folder_moved_while_typing_saves_into_the_old_folder_never_the_new(self):
        a, b = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b")
        await a.open()
        await b.open()
        a.type(0, 0, "typed in #a ")
        await a.push()
        new = self.move("a")  # before the pause has passed: nothing saved yet
        await self.until(lambda: self.events(self.maya, a.doc, "closed"), "#a's window is told")
        self.assertEqual([e["why"] for e in self.events(self.maya, a.doc, "closed")], [workspace_live.MOVED])
        await self.until(lambda: self.file.read_text() == "typed in #a one\ntwo\n", "saved into the OLD folder, through #b")
        await asyncio.sleep(1.2)
        self.assertEqual(new.read_text(), "one\ntwo\n", "the new folder's file is untouched")
        self.assertEqual(self.events(self.maya, b.doc, "closed"), [], "#b, still on the old folder, goes on")

    async def test_folder_moved_when_the_old_folder_can_not_be_written_keeps_the_typing_as_a_draft(self):
        workspaces.link(self.gate.data, self.links["b"], None)  # #b has no folder: no other link of the old folder
        a = In(self.maya, "mayainaa", "a")
        await a.open()
        a.type(0, 0, "only here ")
        await a.push()
        with patch.object(self.gate, "live_save", side_effect=ChangesError(409, "Workspace or file unavailable.")):
            new = self.move("a")
            await self.until(lambda: self.events(self.maya, a.doc, "closed"), "the window is told")
        await self.until(lambda: self.events(self.maya, a.doc, "closed"), "the window is told")
        closed, = self.events(self.maya, a.doc, "closed")
        self.assertEqual((closed["why"], closed["draft"]), (workspace_live.MOVED, "only here one\ntwo\n"))
        await asyncio.sleep(1.2)
        self.assertEqual((self.file.read_text(), new.read_text()), ("one\ntwo\n", "one\ntwo\n"), "nothing written anywhere")
        self.assertFalse(self.maya.by_path)
        again = In(self.maya, "mayaagain", "a")  # opened again: the new folder's own text
        self.assertEqual((await again.open())["text"], "one\ntwo\n")


    async def typed_then_moved(self, editor, move, slow=0):
        """MC6's invariant: the old folder has the typing, the new folder is untouched."""
        if slow:
            real = self.gate.live_save

            def slowly(*what):
                time.sleep(slow)
                return real(*what)
            self.enterContext(patch.object(self.gate, "live_save", slowly))
        await editor.open()
        editor.type(0, 0, "TYPED ")
        self.assertEqual(await editor.ask("push", version=editor.version, updates=editor.sent), {"ok": True})
        new = self.file.parent.parent / "new-place"
        new.mkdir()
        (new / "a.txt").write_text("new folder\n")
        await move(new)
        self.assertEqual(self.file.read_text(), "TYPED one\ntwo\n", "saved into the old folder before the move")
        await self.until(lambda: self.events(editor.app, editor.doc, "closed"), "the window closes")
        closed, = self.events(editor.app, editor.doc, "closed")
        self.assertEqual(closed["why"], workspace_live.MOVED)
        self.assertNotIn("draft", closed, "nothing left over: it was saved")
        await asyncio.sleep(1.5)
        self.assertEqual(((new / "a.txt").read_text(), self.file.read_text()), ("new folder\n", "TYPED one\ntwo\n"))

    def one_channel(self):
        workspaces.link(self.gate.data, self.links["b"], None)  # no other link of the old folder anywhere

    async def on_loop(self, token, new, **more):
        workspaces.link(self.gate.data, token, new, **more)  # as relink: on the loop

    async def test_one_channel_moved_on_the_loop_as_choose_folder_does(self):
        self.one_channel()
        await self.typed_then_moved(In(self.maya, "mayainaa", "a"), lambda new: self.on_loop(self.links["a"], new))

    async def test_one_channel_moved_from_a_thread(self):
        self.one_channel()
        await self.typed_then_moved(In(self.maya, "mayainaa", "a"), lambda new: asyncio.to_thread(workspaces.link, self.gate.data, self.links["a"], new))

    async def test_a_member_in_a_group_moved_as_a_whole_as_the_own_page_does(self):
        await self.typed_then_moved(In(self.ben, "beninbbb", "b"),
                                    lambda new: asyncio.to_thread(workspaces.link, self.gate.data, self.links["a"], new, group=True))

    async def test_one_channel_with_a_slow_disk(self):
        self.one_channel()
        await self.typed_then_moved(In(self.maya, "mayainaa", "a"), lambda new: self.on_loop(self.links["a"], new), slow=.5)

    async def test_a_group_with_a_slow_disk(self):
        await self.typed_then_moved(In(self.ben, "beninbbb", "b"),
                                    lambda new: asyncio.to_thread(workspaces.link, self.gate.data, self.links["a"], new, group=True), slow=.5)

    async def test_the_gate_refuses_a_write_into_another_folder(self):
        self.one_channel()
        a = In(self.maya, "mayainaa", "a")
        await a.open()
        a.type(0, 0, "late ")
        await a.push()
        file = self.maya.files[a.doc]
        with patch.object(workspaces, "before_folder_move_hooks", []):  # as if the move came between the look and the write
            new = self.move("a")
        with patch.object(self.maya, "stays", lambda f: asyncio.sleep(0, True)):  # the look says nothing changed
            await self.maya.save(file)
        self.assertEqual((new.read_text(), self.file.read_text()), ("one\ntwo\n", "one\ntwo\n"), "nothing written into the new folder")

    async def test_folder_moved_with_nothing_typed_closes_at_once_without_a_timer(self):
        a, b = In(self.maya, "mayainaa", "a"), In(self.maya, "mayainbb", "b")
        await a.open()
        await b.open()
        self.assertIn(workspace_live.folder_moved, workspaces.folder_moved_hooks)
        with patch.multiple(workspace_live, LOOK=1000, AGAIN=1000):  # nothing looks again by itself
            for file in self.maya.by_path.values():
                file.looked = time.monotonic() + 1000
            new = self.file.parent.parent / "new-a"
            new.mkdir()
            (new / "a.txt").write_text("other\n")
            await asyncio.to_thread(workspaces.link, self.gate.data, self.links["a"], new)  # from a thread, as relink_own does
            await self.until(lambda: self.events(self.maya, a.doc, "closed"), "#a's window closes at once", 1)
        self.assertEqual([e["why"] for e in self.events(self.maya, a.doc, "closed")], [workspace_live.MOVED])
        self.assertEqual(self.events(self.maya, b.doc, "closed"), [], "#b stays on the old folder")
        self.assertEqual(((new / "a.txt").read_text(), self.file.read_text()), ("other\n", "one\ntwo\n"))


class Outboxes(TwoChannels):
    """What waits for each connection: bounded by bytes, refresh notices combined, edits kept, revocations first."""

    async def test_a_slow_connection_gets_one_snapshot_and_the_file_keeps_every_edit(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        self.held["b"] = asyncio.Event()  # ben's connection stalls
        biggest = 0
        with patch.object(workspace_live, "QUEUE", 20_000):
            for n in range(40):
                a.type(0, 0, f"<{n}>" + "x" * 2000)
                await a.push()
                await asyncio.sleep(.05)
                for box in self.maya.outboxes.values():
                    biggest = max(biggest, box.size)
            self.assertLessEqual(biggest, 20_000 + 3000, "bounded by bytes")
            self.held["b"].set()
            # Once free: the newest update alone (mc19). The editor sees the gap and pulls what it missed, so its own
            # unsent edits are rebased instead of a whole-text snapshot that could double them.
            await self.until(lambda: any(e["t"] == "update" and e["version"] == a.version
                                         for ev in self.ben.told for e in ev["events"]), "the newest update once it is free")
        told = [e for ev in self.ben.told for e in ev["events"]]
        self.assertEqual([e for e in told if e["t"] == "reset"], [])
        self.assertLess(sum(e["t"] == "update" for e in told), 40, "the edits that waited were dropped, not sent late")
        await ben.pull()
        self.assertEqual(ben.text, a.text, "what it pulled is the whole text")
        self.assertEqual(a.text.count("<"), 40)
        await self.until(lambda: self.file.read_text() == a.text, "every edit saved")
        await self.until(lambda: not self.maya.outboxes, "outboxes end when empty")

    async def test_only_refresh_notices_are_combined_and_edits_all_arrive(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        self.held["b"] = asyncio.Event()
        a.type(0, 0, "x")
        await a.push()
        await self.until(lambda: any(m == "b" for m, d, t in self.log), "the first message is in the air")
        for n in range(10):
            a.type(0, 0, f"<{n}>")
            await a.push()
            await a.ask("cursor", anchor=n, head=n, version=a.version)
            await asyncio.sleep(.06)
        box, = [b for k, b in self.maya.outboxes.items() if k[2] == "b"]
        kinds = [e["t"] for e, _ in box.events]
        self.assertEqual(kinds.count("update"), 10, "no edit is combined")
        self.assertLessEqual(kinds.count("people"), 1, "refresh notices are")
        self.held["b"].set()
        await self.until(lambda: ben.text == a.text, "ben has every edit")

    async def test_a_revocation_goes_past_the_waiting_edits_and_first(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        self.held["b"] = asyncio.Event()
        for n in range(5):
            a.type(0, 0, f"<{n}>")
            await a.push()
            await asyncio.sleep(.06)
        self.untag("b")
        workspaces.on_access_removed("b", self.links["b"])
        await self.until(lambda: any(t == ["closed"] for m, d, t in self.log if m == "b"), "closed is sent while edits wait")
        self.assertFalse([k for k in self.maya.outboxes if k[3] == self.links["b"]], "#b's waiting edits are dropped")
        count = len(self.log)
        self.held["b"].set()
        a.type(0, 0, "after")
        await a.push()
        await asyncio.sleep(.3)
        self.assertEqual([t for m, d, t in self.log[count:] if m == "b"], [], "nothing after the closing")

    async def test_after_a_reconnect_the_whole_text_comes_first_then_the_changes(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        await ben.ask("leave")  # the page of ben went away (reconnect)
        self.ben.editors.remove(ben)
        a.type(0, 0, "while away ")
        await a.push()
        await self.until(lambda: not a.sent, "confirmed")
        again = In(self.ben, "beninbbb", "b")
        got = await again.open()
        self.assertEqual((got["text"], got["version"]), (a.text, self.maya.files[a.doc].text.version), "a fresh snapshot")
        a.type(0, 0, "then ")
        await a.push()
        await self.until(lambda: not a.sent, "confirmed")
        await self.until(lambda: again.text == a.text, "then the changes")


for name in [n for n in vars(TwoChannels) if n.startswith("test_")]:  # each runs once, in TwoChannels
    setattr(Outboxes, name, None)
    setattr(FolderMoved, name, None)
    setattr(RemovalEvent, name, None)
    setattr(DeletedChannel, name, None)
    setattr(AcceptedTyping, name, None)
