"""Editing a file together: the owner's app, and two members' apps. The connection is a stand-in that can lose messages."""
import asyncio
import json
from pathlib import Path
import random
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from wingsdesk.server import workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.live_text import WIDE, LiveText, apply, between, over, shaped, units
from wingsdesk.server.workspace_gate import Gate
from wingsdesk.server import workspace_live
from wingsdesk.server.workspace_live import Live, mark

PEOPLE = {"owner": "maya", "b": "ben", "c": "carol"}
EDIT = dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])


class Editor:
    """What the editor does (@codemirror/collab): own changes that are not confirmed yet are moved over those of the others."""

    def __init__(self, app, client):
        self.app, self.client, self.sent, self.number = app, client, [], 0

    async def open(self, path="a.txt", owner="owner"):
        got = await self.app.page("room", "open", dict(workspace="w", owner=owner, path=path, client=self.client))
        self.doc, self.version, self.base, self.write = got["doc"], got["version"], got["text"].encode(WIDE), got["write"]
        self.app.editors.append(self)
        return got

    @property
    def text(self):
        raw = self.base
        for u in self.sent:
            raw = apply(raw, u["changes"], 10**6)
        return raw.decode(WIDE)

    def type(self, at, gone, text):
        size = units(self.text)
        at = min(at, size)
        gone = min(gone, size - at)
        self.number += 1
        self.sent.append(dict(id=f"{self.client}{self.number:04}", changes=shaped([at, [gone, *text.split("\n")], size - at - gone])))

    def take(self, updates):
        for u in updates:
            if u["version"] <= self.version:
                continue
            if u["version"] != self.version + 1:
                return False
            if u["client"] == self.client:
                assert self.sent[0]["id"] == u["id"], "own changes come back in their order"
                self.sent.pop(0)
            else:
                theirs, moved = u["changes"], []
                for own in self.sent:
                    moved.append(dict(own, changes=over(own["changes"], theirs)))
                    theirs = over_after(theirs, own["changes"])
                self.sent = moved
            self.base = apply(self.base, u["changes"], 10**6)
            self.version = u["version"]
        return True

    async def ask(self, op, **data):
        return await self.app.page("room", op, dict(data, doc=self.doc, client=self.client))

    async def push(self):
        # As the page does (code-editor.js): "stale" (its own last updates had not come back yet, or another editor wrote at
        # the same place) means pull, then send what is still unconfirmed again, 100 ms later.
        for _ in range(50):
            if not self.sent:
                return
            got = await self.ask("push", version=self.version, updates=self.sent[:100])
            if not got.get("stale"):
                return
            await self.pull()
            await asyncio.sleep(.1)
        raise AssertionError("an edit was refused as stale 50 times")

    async def pull(self):
        self.take((await self.ask("pull", since=self.version))["updates"])


def over_after(theirs, own):
    """`theirs` moved over `own`, with `theirs` first where both wrote at one place: the editor's
    theirs.map(own, true), which live_text.over now ports exactly (mc19)."""
    return over(theirs, own, True)


class TextTest(unittest.TestCase):
    def test_refuses_what_does_not_fit(self):
        doc = LiveText("a😀b\n", 100)
        for bad in (None, [], [4], [9], [-1, 6], [True, 4], ["x"], [[1, 2], 4], [[0, "a\nb"], 5], [2, [0, "x"], 3], [1, [1], 3],
                    [[0, "\ud800"], 5], [[0, "x" * 101], 5], [[0, "a\0"], 5]):
            with self.assertRaises(ChangesError, msg=bad):
                doc.push("clientaa", 0, [dict(id="aaaaaaaa", changes=bad)])
        self.assertEqual((doc.text, doc.version), ("a😀b\n", 0))

    def test_all_or_nothing_and_never_twice(self):
        doc = LiveText("ab", 100)
        good, bad = dict(id="aaaaaaaa", changes=[2, [0, "c"]]), dict(id="bbbbbbbb", changes=[99])
        with self.assertRaises(ChangesError):
            doc.push("clientaa", 0, [good, bad])
        self.assertEqual(doc.text, "ab")
        self.assertEqual(len(doc.push("clientaa", 0, [good])), 1)
        self.assertIsNone(doc.push("clientaa", 0, [good]))
        self.assertIsNone(doc.push("clientaa", 1, [good]), "a lost answer is no second change")
        self.assertEqual(doc.text, "abc")
        with self.assertRaises(ChangesError):
            doc.push("clientaa", 5, [bad])

    def test_another_program_changes_the_file_while_somebody_types(self):
        rnd = random.Random(7)
        bits = ["x\n", "\n", "😀", "if a:\n", "\tb\n", "न"]
        for _ in range(400):
            base = "".join(rnd.choices(bits, k=rnd.randint(0, 12)))
            doc = LiveText(base, 10**6)
            size, at = units(base), 0
            doc.push("clientaa", 0, [dict(id="aaaaaaaa", changes=[[0, "TYPED", ""], size])])
            rows = base.splitlines(True)
            at = rnd.randint(0, len(rows))
            new = "".join(rows[:at] + ["DISK\n"] + rows[at + rnd.randint(0, 2):])
            doc.merge(base, new, "disk0000", "bbbbbbbb")
            self.assertIn("TYPED\n", doc.text)
            self.assertIn("DISK\n", doc.text)
        self.assertIsNone(LiveText("a", 9).merge("a", "a", "disk0000", "cccccccc"))


    def test_another_program_changes_one_line_of_a_long_file(self):
        old = "x\n" * 4900
        for new in (old[:4000] + "y\n" + old[4000:], old[2:], old + "x", "", "z\n" + old + "z"):
            start = time.monotonic()
            changes = between(old, new)
            self.assertEqual(apply(old.encode(WIDE), changes, 10**6).decode(WIDE), new)
            self.assertLess(time.monotonic() - start, .5, "everybody waits meanwhile")


class LiveTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / "shop").mkdir()
        self.file = root / "shop/a.txt"
        self.file.write_text("one\ntwo\n")
        data = root / "data"
        data.mkdir()
        self.link = workspaces.local({"server": {"data_dir": str(data)}}, "room", "shop")[0]["link_id"]
        workspaces.link(data, self.link, root / "shop")
        self.gate, self.lost, self.people, self.random = Gate(data), 0, dict(PEOPLE), random.Random(3)
        self.apps, self.seen = {}, []
        self.deliveries, self.delivery_errors = set(), []
        for me in PEOPLE:
            self.apps[me] = self.app(me)
        self.maya, self.ben, self.carol = self.apps.values()
        self.maya.edited = lambda file, writers: self.seen.append((file.path, sorted(w.name for w in writers)))
        self.gate.grant(self.link, "b", EDIT)
        self.addAsyncCleanup(self.stop)

    def app(self, me):
        async def linked(channel, workspace):
            return self.link

        async def send(channel, member, body):
            if member not in self.people:
                raise HTTPException(404, "Unknown member")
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
                    self.delivery_errors.append(exc)

            task = asyncio.create_task(deliver())
            self.deliveries.add(task)
            task.add_done_callback(self.deliveries.discard)

        async def announce(event):
            app.told += event["events"]
            for e in app.editors:
                if e.doc == event["doc"] and not e.take([u for u in event["events"] if u["t"] == "update"]):
                    # Retry transient transport failures like the browser editor, which never gives up: a quarter of
                    # all messages is lost here, so four lost answers in a row do happen.
                    for attempt in range(12):
                        try:
                            await e.pull()
                            break
                        except HTTPException as exc:
                            if exc.status_code not in (429, 504) or attempt == 11:
                                raise
                            await asyncio.sleep(.35 * 2**min(attempt, 3))
        app = Live(self.gate if me == "owner" else None, lambda channel: ("r", me, self.people), linked, send, announce)
        app.editors, app.told = [], []
        return app

    async def stop(self):
        tasks = self.deliveries.union(app.task for app in self.apps.values() if app.task)
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, Exception):
                self.delivery_errors.append(result)
        if self.delivery_errors:
            raise self.delivery_errors[0]

    async def until(self, ok, what, seconds=8):
        for _ in range(seconds * 50):
            if ok():
                return
            await asyncio.sleep(.02)
        self.fail(what)

    async def test_peer_index_operations_follow_current_grant(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.file.parent).decode()

        git("init", "-q")
        (self.file.parent / ".git/info/exclude").write_text("ignored/\n")
        (self.file.parent / "ignored").mkdir()
        (self.file.parent / "ignored/private").touch()
        base = dict(owner="owner", workspace="shop", paths=["a.txt"])
        for grant in (EDIT, {"review": "full"}):
            self.gate.grant(self.link, "b", grant, ack_full=True)
            for action in ("stage", "unstage", "stage_all", "unstage_all"):
                view = await self.ben.page("room", "files", dict(base, folders=[{"folder": ""}], force=True))
                changes = view["changed"]
                self.assertTrue(changes["index"])
                self.assertNotIn("git", changes)
                self.assertEqual([r["path"] for r in changes["files"]], ["a.txt"])
                request = dict(base, action=action, state=changes["tag"])
                await self.ben.page("room", "index", request)
                self.assertEqual(git("ls-files"), "a.txt\n" if action.startswith("stage") else "")
                with self.assertRaises(ChangesError):
                    await self.ben.page("room", "index", request)
            for action in ("commit", "push"):
                with self.assertRaises(ChangesError) as err:
                    await self.ben.page("room", "index", dict(request, action=action))
                self.assertEqual(err.exception.status, 403)
        for grant in (dict(read=True), dict(EDIT, review="before")):
            self.gate.grant(self.link, "b", grant)
            self.assertNotIn("index", self.gate.changed(self.link, "b", verify=True))
            for action in ("stage", "unstage", "stage_all", "unstage_all"):
                with self.assertRaises(ChangesError) as err:
                    await self.ben.page("room", "index", dict(request, action=action, member="owner"))
                self.assertEqual(err.exception.status, 403)
            self.assertEqual(git("ls-files"), "")

    async def test_member_index_rejects_replaced_paths_and_stale_grants(self):
        root = self.file.parent
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        outside = root.parent / "outside"
        outside.write_text("private")
        def request():
            tag = self.gate.changed(self.link, "b", verify=True)["tag"]
            return dict(owner="owner", workspace="shop", state=tag, action="stage", paths=["a.txt"])

        old = request()
        self.gate.grant(self.link, "b", dict(read=True))
        with self.assertRaises(ChangesError) as denied:
            await self.ben.page("room", "index", old)
        self.assertEqual(denied.exception.status, 403)
        self.gate.grant(self.link, "b", EDIT)
        with self.assertRaises(ChangesError) as stale:
            await self.ben.page("room", "index", old)
        self.assertEqual(stale.exception.status, 409)
        fresh = request()
        with self.assertRaises(ChangesError) as denied:
            await self.maya.do("room", "outsider", "index", fresh)
        self.assertEqual(denied.exception.status, 403)
        for path in ("../outside", str(outside)):
            with self.assertRaises(ChangesError):
                await self.ben.page("room", "index", dict(fresh, paths=[path]))
        self.file.unlink()
        self.file.symlink_to(outside)
        with self.assertRaises(ChangesError):
            await self.ben.page("room", "index", fresh)
        with self.assertRaises(ChangesError):
            await self.ben.page("room", "index", dict(request(), action="stage_all"))
        self.assertEqual(subprocess.check_output(["git", "ls-files"], cwd=root), b"")

    async def test_a_member_whose_permission_ended_is_told_so_and_a_stranger_file_is_not(self):
        ended = []

        async def lost(channel, link, member):
            return "" if self.gate.may(link, member)["read"] else "maya has to allow this workspace again."

        async def heard(*what):
            ended.append(what)
        self.maya.lost, self.ben.ended = lost, heard
        self.assertTrue(await self.ben.page("room", "files", dict(workspace="w", owner="owner")))
        with self.assertRaises(ChangesError):
            await self.ben.page("room", "open", dict(workspace="w", owner="owner", path=".env", client="benbenben"))
        self.assertEqual(ended, [])  # one file that is not shared: the permission itself still counts
        self.gate.revoke(self.link, "b")
        for op, more in (("files", {}), ("search", dict(words="one")), ("open", dict(path="a.txt", client="benbenben"))):
            ended.clear()
            with self.assertRaises(ChangesError) as no:
                await self.ben.page("room", op, dict(workspace="w", owner="owner", **more))
            self.assertEqual((no.exception.status, str(no.exception), ended),
                             (403, "maya has to allow this workspace again.", [("room", "w", "owner")]), op)

    async def test_two_write_in_one_file_and_it_is_saved_by_itself(self):
        one, two = Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben")
        got = await one.open()
        self.assertEqual((got["text"], got["write"], got["me"]), ("one\ntwo\n", True, "owner"))
        await two.open()
        one.type(0, 0, "Maya ")
        two.type(8, 0, "Ben 😀\n")
        await asyncio.gather(one.push(), two.push())
        await asyncio.gather(one.push(), two.push())
        await self.until(lambda: one.text == two.text == "Maya one\ntwo\nBen 😀\n" and not one.sent + two.sent, "both see both")
        await self.until(lambda: self.file.read_text() == "Maya one\ntwo\nBen 😀\n", "saved")
        await self.until(lambda: self.seen == [("a.txt", ["ben", "maya"])], "told who wrote")
        await self.until(lambda: any(e["t"] == "saved" for e in self.ben.told), "ben is told that it is saved")
        people = next(e["people"] for e in reversed(self.ben.told) if e["t"] == "people")
        self.assertEqual(sorted(p["name"] for p in people), ["ben", "maya"])
        old = (await two.ask("versions"))["versions"]
        self.assertEqual([v["who"] for v in old], [["ben", "maya"], []])
        self.assertEqual((await two.ask("version", id=old[1]["id"]))["text"], "one\ntwo\n")

    async def test_many_changes_over_a_bad_connection_end_in_one_text(self):
        self.lost = .25
        (self.gate.grant(self.link, "c", EDIT))
        normal_wait = workspace_live.WAIT
        workspace_live.WAIT = .3
        self.addCleanup(setattr, workspace_live, "WAIT", normal_wait)
        editors = [Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben"), Editor(self.ben, "bensecond"), Editor(self.carol, "carolcarol")]
        for e in editors:
            while True:
                try:
                    await e.open()
                    break
                except HTTPException as exc:
                    if exc.status_code not in (429, 504):
                        raise
        words = {e.client: 0 for e in editors}

        async def write(e):
            for n in range(40):
                e.type(self.random.randrange(units(e.text.encode(WIDE).decode(WIDE)) + 1) if "😀" not in e.text else 0, 0, f"<{e.client}{n}>")
                words[e.client] += 1
                try:
                    await e.push()
                except HTTPException as exc:
                    if exc.status_code not in (429, 504):
                        raise
                if n == 20 and e is editors[0]:
                    self.file.write_text("§\n" + self.file.read_text())
                await asyncio.sleep(self.random.random() * .02)
        await asyncio.gather(*map(write, editors))
        self.lost = 0
        workspace_live.WAIT = normal_wait  # Recovery uses the real timeout once injected packet loss ends.
        for _ in range(30):
            for e in editors:
                await e.pull()
                await e.push()
        await self.until(lambda: len({e.text for e in editors}) == 1 and not any(e.sent for e in editors), "one text")
        await self.until(lambda: self.file.read_text() == editors[0].text, "which is in the file")
        text = editors[0].text
        self.assertEqual(text.count("§"), 1, "what the other program wrote")
        self.assertEqual(text.count("<") , 160, "every change once")

    async def test_opened_by_many_at_once_is_one_file(self):
        editors = [Editor(self.maya, f"mayamaya{n}") for n in range(8)] + [Editor(self.ben, f"benbenben{n}") for n in range(8)]
        await asyncio.gather(*(e.open() for e in editors))
        self.assertEqual((len(self.maya.files), len(self.maya.by_path), len({e.doc for e in editors})), (1, 1, 1))

    async def test_an_unchanged_list_is_not_sent_again(self):
        ask = lambda **data: self.ben.page("room", "files", dict(workspace="w", owner="owner", **data))
        tag = (await ask())["tag"]
        got = await ask(known=tag)
        self.assertEqual((got["same"], "files" in got, got["rights"]["read"], "maya" in got["members"]), (True, False, True, True))
        place, = (await ask(known=tag, path="a.txt"))["files"]
        self.assertEqual((await ask(known=tag, mark=place["mark"]))["files"][0]["path"], "a.txt")
        (self.file.parent / "new.txt").write_text("x")
        self.assertEqual([f["path"] for f in (await ask(known=tag))["files"]], ["a.txt", "new.txt"])

    async def test_a_member_asks_for_folders_one_by_one(self):
        shop = self.file.parent
        for n in range(40):
            (shop / f"src/part{n}").mkdir(parents=True)
            (shop / f"src/part{n}/f{n}.py").write_text("x\n")
        (shop / "src/.env").write_text("A=1")
        ask = lambda **data: self.ben.page("room", "files", dict(workspace="w", owner="owner", **data))
        got = await ask(folders=[{"folder": ""}])
        top = got["folders"][0]
        self.assertEqual([r["path"] for r in top["rows"]], ["src", "a.txt"])
        self.assertEqual((got["rights"]["read"], "files" in got["changed"]), (True, True))
        again = await ask(folders=[{"folder": "", "known": top["tag"]}, {"folder": "src"}, {"folder": "src/part39"}, {"folder": "src/.env"},
                                   {"folder": "../x"}], changes=got["changed"]["tag"])
        same, src, deep, secret, bad = again["folders"]
        self.assertTrue(same["same"] and again["changed"]["same"])
        self.assertEqual(len(src["rows"]), 40)
        self.assertEqual(deep["rows"], [dict(path="src/part39/f39.py", size=2)])
        self.assertEqual((secret["status"], bad["status"]), (403, 403))
        self.assertEqual((await ask(find="f39"))["files"][0]["path"], "src/part39/f39.py")
        self.assertEqual((await ask(find="env"))["files"], [])
        (shop / "src/part39/new.py").write_text("y\n")
        self.assertEqual([r["path"] for r in (await ask(folders=[{"folder": "src/part39", "known": deep["tag"]}]))["folders"][0]["rows"]],
                         ["src/part39/f39.py", "src/part39/new.py"])
        self.gate.revoke(self.link, "b")
        with self.assertRaises(ChangesError):
            await ask(folders=[{"folder": "src"}])
        with self.assertRaises(ChangesError):
            await ask(find="f39")

    async def test_permission_taken_back_without_a_word_counts_within_two_seconds(self):
        for n in range(3):
            (self.file.parent / f"{n}.txt").write_text("x")
            await Editor(self.ben, f"benbenben{n}").open(f"{n}.txt")
            await asyncio.sleep(.4)
        self.gate.revoke(self.link, "b")
        await self.until(lambda: not any(f.open for f in self.maya.files.values()), "closed", 3)

    async def test_permission_taken_back_stops_everything_at_once(self):
        one, two = Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben")
        await one.open()
        await two.open()
        with self.assertRaises(ChangesError):
            await Editor(self.carol, "carolcarol").open()
        # Only suggestions any more: reading goes on, writing does not.
        self.gate.grant(self.link, "b", EDIT | dict(review="before"))
        await self.maya.recheck()
        await self.until(lambda: {"t": "write", "write": False} in self.ben.told, "told")
        two.type(0, 0, "no")
        with self.assertRaises(ChangesError):
            await two.push()
        self.gate.revoke(self.link, "b")
        await self.maya.recheck()
        await self.until(lambda: any(e["t"] == "closed" for e in self.ben.told), "closed")
        for op in (dict(op="pull", since=0), dict(op="push", version=0, updates=two.sent), dict(op="versions"), dict(op="cursor", anchor=0, head=0, version=0)):
            self.assertEqual(await two.ask(**op), {"gone": True})
        self.ben.told.clear()
        one.type(0, 0, "secret")
        await one.push()
        await asyncio.sleep(.2)
        self.assertEqual(self.ben.told, [], "nothing more arrives")
        self.assertNotIn("no", self.file.read_text().split("\n")[0].replace("one", ""))

    async def test_who_left_the_channel_is_out(self):
        one, two = Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben")
        await one.open()
        await two.open()
        del self.people["b"]
        with self.assertRaises(ChangesError):
            await self.maya.do("room", "b", "pull", dict(doc=two.doc, client=two.client, since=0))
        workspace_live.AGAIN, old = .1, workspace_live.AGAIN
        self.addCleanup(setattr, workspace_live, "AGAIN", old)
        await self.until(lambda: len(self.maya.files[one.doc].open) == 1, "no longer among those who have it open")

    async def test_the_file_goes_away_or_gets_a_key(self):
        one = Editor(self.maya, "mayamaya")
        await one.open()
        one.type(0, 0, "-----BEGIN RSA PRIVATE KEY-----\n")
        await one.push()
        await self.until(lambda: any(e["t"] == "problem" and "key" in e["why"] for e in self.maya.told), "said")
        self.assertEqual(self.file.read_text(), "one\ntwo\n")
        one.type(0, units("-----BEGIN RSA PRIVATE KEY-----\n"), "fine\n")
        await one.push()
        await self.until(lambda: self.file.read_text() == "fine\none\ntwo\n", "saved again")
        self.file.unlink()
        await self.until(lambda: any(e["t"] == "closed" and "gone" in e["why"] for e in self.maya.told), "said")
        await self.until(lambda: not self.maya.files, "forgotten")
        self.assertEqual(await one.ask("pull", since=0), {"gone": True})

    async def test_line_ends_of_windows_stay_and_mixed_ones_are_only_read(self):
        self.file.write_bytes(b"one\r\ntwo\r\n")
        one = Editor(self.ben, "benbenben")
        self.assertEqual((await one.open())["text"], "one\ntwo\n")
        one.type(3, 0, "\nmore")
        await one.push()
        await self.until(lambda: self.file.read_bytes() == b"one\r\nmore\r\ntwo\r\n", "saved with its own line ends")
        (self.file.parent / "mixed.txt").write_bytes(b"one\r\ntwo\n")
        two = Editor(self.ben, "bensecond")
        self.assertFalse((await two.open("mixed.txt"))["write"])
        await asyncio.sleep(1.5)
        self.assertEqual((self.file.parent / "mixed.txt").read_bytes(), b"one\r\ntwo\n")

    async def test_feedback_reactions(self):
        one, two = Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben")
        await one.open()
        await two.open()
        key = (await one.ask("feedback", do="add", text="Why?", version=0))["id"]
        await two.ask("feedback", do="reply", id=key, text="Because.")
        react = dict(do="react", id=key, emoji="👍")
        await two.ask("feedback", **react, who="maya")
        await one.ask("feedback", **react)
        await one.ask("feedback", **react, answer=0)
        await one.ask("feedback", **react, answer=0)
        await two.ask("feedback", **react, answer=0)
        await two.ask("feedback", **dict(react, emoji="😂"), answer=0)
        for bad in (dict(answer=-1), dict(answer=1), dict(answer=False), dict(emoji="no")):
            with self.assertRaises(ChangesError):
                await two.ask("feedback", **dict(react, **bad))
        await two.ask("leave")
        item, = (await two.open())["feedback"]
        self.assertEqual(item["reactions"], {"maya":"👍", "ben":"👍"})
        self.assertEqual(item["answers"][0]["reactions"], {"ben":"😂"})

    async def test_feedback_on_a_line_is_kept_and_answered(self):
        one, two = Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben")
        await one.open()
        await two.open()
        await one.ask("feedback", do="add", text="Why two?", version=0, **{"from": 4, "to": 7})
        await self.until(lambda: any(e["t"] == "feedback" for e in self.ben.told), "ben is told")
        item, = next(e["items"] for e in self.ben.told if e["t"] == "feedback")
        self.assertEqual((item["quote"], item["who"], item["done"]), ("two", "maya", False))
        await two.ask("feedback", do="reply", id=item["id"], text="Because.")
        with self.assertRaises(ChangesError) as no:  # ben didn't start it, and it's maya's workspace
            await two.ask("feedback", do="done", id=item["id"])
        self.assertEqual(no.exception.status, 403)
        await one.ask("feedback", do="done", id=item["id"])
        for bad in (dict(do="add", text=" ", version=0), dict(do="add", text="x", version=0, **{"from": 5, "to": 99}), dict(do="reply", id="nope", text="x"),
                    dict(do="reply", id=item["id"], text="x" * 3000), dict(do="other")):
            with self.assertRaises(ChangesError, msg=bad):
                await two.ask("feedback", **bad)
        await two.ask("leave")
        item, = (await two.open())["feedback"]
        self.assertEqual((item["done"], item["answers"][0]["who"], item["answers"][0]["text"]), (True, "ben", "Because."))

    async def test_only_who_started_a_discussion_and_the_owner_close_it(self):
        one, two = Editor(self.maya, "mayamaya"), Editor(self.ben, "benbenben")
        self.assertTrue((await one.open())["own"])
        self.assertFalse((await two.open())["own"])
        items = self.maya.files[one.doc].items
        await two.ask("feedback", do="add", text="From ben", version=0, **{"from": None, "to": None})
        await one.ask("feedback", do="add", text="From maya", version=0, **{"from": None, "to": None})
        bens, mayas = (next(i for i in items.values() if i["text"] == t) for t in ("From ben", "From maya"))
        for who, name in ((two, "ben"), (one, "maya")):  # ben started it, maya owns the workspace
            await who.ask("feedback", do="done", id=bens["id"])
            self.assertEqual((bens["done"], bens["by"]), (True, name))
            await who.ask("feedback", do="open", id=bens["id"])
            self.assertEqual((bens["done"], bens["by"]), (False, ""))
        await two.ask("feedback", do="done", id=bens["id"])
        await one.ask("feedback", do="done", id=bens["id"])
        self.assertEqual(bens["by"], "ben", "the first one stays")
        await two.ask("feedback", do="reply", id=mayas["id"], text="An answer gives no right to close it", member="owner", own=True)
        for do in ("done", "open"):
            with self.assertRaises(ChangesError, msg=do) as no:
                await two.ask("feedback", do=do, id=mayas["id"], member="owner", own=True)
            self.assertEqual(no.exception.status, 403)
        self.assertFalse(mayas["done"])
        # The same ID in another channel can be somebody else.
        mayas.update(member="b", who="another")
        with self.assertRaises(ChangesError):
            await two.ask("feedback", do="done", id=mayas["id"])
        # An agent answers in a discussion, and closes none, not even for who started it.
        for who in (self.ben, self.maya):
            with self.assertRaises(ChangesError):
                await who.page("room", "say", dict(workspace="w", owner="owner", path=self.file.name, do="done", id=bens["id"], agent="bot"))
        self.gate.revoke(self.link, "b")
        for window in self.maya.files[one.doc].open.values():
            window.checked = 0
        self.maya.known.clear()
        with self.assertRaises(ChangesError, msg="without access not even one's own"):
            await two.ask("feedback", do="open", id=bens["id"])

    def slow_feedback(self, then=None):
        """The discussion of a file is read slowly (a busy disk): an open waits there with the file already in by_path."""
        read, loop, done = self.gate.feedback, asyncio.get_running_loop(), []

        def slow(*args, **kwargs):
            if then and not done:
                done.append(loop.call_soon_threadsafe(then))  # once: the open that tries again finds it as it is
            time.sleep(.6)  # three looks of the watch
            return read(*args, **kwargs)
        return patch.object(self.gate, "feedback", slow)

    async def typed_reaches_the_disk(self, then=None):
        (self.file.parent / "b.txt").write_text("b\n")
        other = Editor(self.maya, "mayaother")
        await other.open("b.txt")  # another open file: the watch runs while a.txt opens
        one = Editor(self.maya, "mayamaya")
        with self.slow_feedback(then):
            await one.open()
        one.type(0, 0, "typed ")
        self.assertEqual(await one.ask("push", version=one.version, updates=one.sent), {"ok": True})
        await self.until(lambda: self.file.read_text() == "typed one\ntwo\n", "what was typed is saved")
        await one.ask("leave")
        await other.ask("leave")
        await self.until(lambda: not self.maya.files, "forgotten after the last window")

    async def test_typing_is_saved_when_the_watch_looks_while_the_file_opens(self):
        await self.typed_reaches_the_disk()

    async def test_typing_is_saved_when_the_file_is_forgotten_while_it_opens(self):
        def forget():  # any way a file is forgotten meanwhile (a moved folder: stays), not only the watch
            file = self.maya.by_path.get((str(self.file.parent), "a.txt"))
            if file:
                self.maya.forget(file)
        await self.typed_reaches_the_disk(forget)

    async def test_closing_saves_and_forgets(self):
        one = Editor(self.maya, "mayamaya")
        await one.open()
        one.type(0, 0, "last ")
        await one.push()
        await self.maya.end()
        self.assertEqual(self.file.read_text(), "last one\ntwo\n")
        two = Editor(self.ben, "benbenben")
        await two.open()
        two.type(0, 0, "x")
        await two.push()
        await one.ask("leave")
        await two.ask("leave")
        await self.until(lambda: not self.maya.files and self.file.read_text() == "xlast one\ntwo\n", "saved, then forgotten")

    async def test_feedback_moves_along_with_its_words(self):
        one = Editor(self.maya, "mayamaya")
        await one.open()
        file = self.maya.files[one.doc]
        self.assertEqual(await one.ask("feedback", do="add", text="?", version=7, **{"from": 4, "to": 7}), {"stale": True})
        await one.ask("feedback", do="add", text="?", version=0, **{"from": 4, "to": 7})
        item, = file.items.values()
        word = lambda: file.text.text.encode(WIDE)[2 * item["from"]:2 * item["to"]].decode(WIDE)
        one.type(0, 0, "😀 new\n")          # before it
        one.type(units("😀 new\none\n"), 0, "x")  # right in front of it
        one.type(units("😀 new\none\nxtwo"), 0, "y")  # right behind it
        await one.push()
        await self.until(lambda: not one.sent, "sent")
        self.assertEqual(word(), "two")
        self.file.write_text("DISK\n" + file.text.text)
        await self.until(lambda: "DISK" in one.text, "from another program")
        self.assertEqual(word(), "two")
        await one.ask("leave")
        await self.until(lambda: not self.maya.files, "closed")
        # Changed while nobody had it open.
        self.file.write_text("two two\nmuch later\n" + self.file.read_text().replace("xtwoy", "x two y"))
        got, = (await one.open())["feedback"]
        text = one.text.encode(WIDE)
        self.assertEqual(text[2 * got["from"]:2 * got["to"]].decode(WIDE), "two")
        self.file.write_text("nothing of it\n")
        await self.until(lambda: one.text == "nothing of it\n", "taken over")
        got, = self.maya.files[one.doc].items.values()
        self.assertLessEqual(got["to"], units(one.text))

    async def test_file_list_with_people_and_search_respect_the_permission(self):
        folder = self.file.parent
        (folder / "src").mkdir()
        (folder / "src/cart.py").write_text("def add(item):\n    return Item😀(item)\n")
        (folder / ".env").write_text("item=secret\n")
        one = Editor(self.maya, "mayamaya")
        await one.open()
        ask = lambda app, op, **data: app.page("room", op, dict(workspace="w", owner="owner", **data))
        got = await ask(self.ben, "files")
        self.assertEqual([f["path"] for f in got["files"]], ["a.txt", "src/cart.py"])
        self.assertEqual([p["name"] for p in got["people"]["a.txt"]], ["maya"])
        self.assertTrue(got["rights"]["modify"])
        hit, = (await ask(self.ben, "search", words="ITEM"))["files"]
        self.assertEqual((hit["path"], [r["line"] for r in hit["lines"]]), ("src/cart.py", [1, 2]))
        self.assertEqual(hit["lines"][0]["text"][hit["lines"][0]["at"]:][:4], "item")
        self.assertEqual((await ask(self.maya, "search", words="ITEM", case=True))["files"], [])
        for bad in ("", "a", "x" * 300, "a\nb", None, 5):
            with self.assertRaises(ChangesError, msg=bad):
                await ask(self.ben, "search", words=bad)
        for op in ("files", "search"):
            with self.assertRaises(ChangesError):
                await ask(self.carol, op, words="item")
        self.gate.revoke(self.link, "b")
        for op in ("files", "search"):
            with self.assertRaises(ChangesError):
                await ask(self.ben, op, words="item")

    async def test_feedback_without_a_selection_is_about_the_whole_line(self):
        self.file.write_text("😀\n  two words  \n")
        one = Editor(self.maya, "mayamaya")
        await one.open()
        await one.ask("feedback", do="add", text="?", version=0, **{"from": 7, "to": 7})
        item, = self.maya.files[one.doc].items.values()
        self.assertEqual((item["quote"], item["from"], item["to"]), ("two words", 5, 14))

    async def test_a_message_about_the_whole_file_has_no_place(self):
        one = Editor(self.maya, "mayamaya")
        await one.open()
        await one.ask("feedback", do="add", text="Is this used?", version=0, **{"from": None, "to": None})
        with self.assertRaises(ChangesError):
            await one.ask("feedback", do="add", text="?", version=0, **{"from": None, "to": 2})
        one.type(0, 0, "new ")
        await one.push()
        await self.until(lambda: not one.sent, "typing goes on")
        await one.ask("leave")
        await self.until(lambda: not self.maya.files, "closed")
        item, = (await Editor(self.maya, "mayamay2").open())["feedback"]
        self.assertEqual((item["text"], item["quote"], item["from"], item["to"]), ("Is this used?", "", None, None))

    async def test_an_agent_reads_and_answers_a_discussion_without_a_window(self):
        tag = dict(type="workspace", id="w", name="shop", label="shop", file="a" * 24, owner="maya")
        ask = lambda who, op, **data: who.page("room", op, dict(workspace="w", owner="owner", **data))
        one = Editor(self.maya, "mayamaya")
        await one.open()
        await one.ask("feedback", do="add", text="@bot sort this, see #shop", version=0, refs=[tag, dict(tag, label="other"), "x"], **{"from": 4, "to": 7})
        found, = (await ask(self.ben, "talk"))["files"]
        item, = found["items"]
        self.assertEqual((found["path"], item["line"], item["quote"], item["refs"]), (self.file.name, 2, "two", [tag]))
        self.assertEqual((await ask(self.ben, "talk", mark="0" * 24))["files"], [])
        self.assertEqual(len((await ask(self.ben, "talk", mark=mark(self.link, self.file.name)))["files"]), 1)
        await ask(self.ben, "say", path=self.file.name, do="reply", id=item["id"], text="Sorted.", agent="bot")
        await self.until(lambda: any(e["t"] == "feedback" and e["items"][0]["answers"] for e in self.maya.told), "seen at once in the open file")
        await one.ask("leave")
        await self.until(lambda: not self.maya.files, "closed")
        await ask(self.ben, "say", path=self.file.name, do="reply", id=item["id"], text="Anything else?", agent="bot")
        kept, = (await ask(self.ben, "talk"))["files"]
        self.assertEqual([(a["who"], a["agent"], a["text"]) for a in kept["items"][0]["answers"]], [("ben", "bot", "Sorted."), ("ben", "bot", "Anything else?")])
        for bad in (dict(path="nope.txt", do="reply", id=item["id"], text="x"), dict(path=self.file.name, do="add", text="x"),
                    dict(path=self.file.name, do="reply", id="nope", text="x"), dict(path=self.file.name, do="reply", id=item["id"], text="  ")):
            with self.assertRaises(ChangesError, msg=bad):
                await ask(self.ben, "say", **bad)
        self.assertEqual((await ask(self.ben, "files", path=self.file.name))["files"], [{"path": self.file.name, "mark": mark(self.link, self.file.name)}])
        with self.assertRaises(ChangesError):
            await ask(self.carol, "talk")
        self.gate.revoke(self.link, "b")
        for op in ("talk", "say"):
            with self.assertRaises(ChangesError):
                await ask(self.ben, op, path=self.file.name, do="reply", id=item["id"], text="x")

    async def test_talk_becomes_one_note(self):
        from wingsdesk.server.routes import workspace_live as routes
        told = []
        async def tell(*what, **talk):
            told.append((what, talk))
        with patch.multiple(routes, tell=tell, PAUSE=.2, APART=.6, _talks={}):
            for do in ("add", "reply", "done"):
                routes.talked("ch", "r", "w", "m", "a", do)
            routes.talked("ch", "r", "w", "m", "b", "reply")
            routes.talked("ch", "local:ch", "w", "m", "b", "reply")  # nobody else is in a private channel
            await asyncio.sleep(.4)
            self.assertEqual(told, [(("ch", "w", "m", ["a", "b"]), dict(said=3, done=1))])
            routes.talked("ch", "r", "w", "m", "a", "add")
            await asyncio.sleep(.25)
            self.assertEqual(len(told), 1)
            await asyncio.sleep(.4)
            self.assertEqual(told[1:], [(("ch", "w", "m", ["a"]), dict(said=1, done=0))])
            routes.talked("ch", "r", "w", "m", "a", "done")
            routes.talked("ch", "r", "w", "m", "a", "open")
            await asyncio.sleep(.9)
            self.assertEqual(len(told), 2)  # taken back: nothing to say


KEY = "-----BEGIN PRIVATE KEY-----\nabc\n"


class TroubleTest(LiveTest):
    """What an independent review found: nothing leaves that is no longer shared, and nothing typed is lost."""

    def closed(self, app):
        return [e["why"] for e in app.told if e["t"] == "closed"]

    async def test_a_file_that_is_shared_no_longer_closes_before_its_new_text(self):
        secret = self.file.parent / ".env"
        secret.write_text("PW=1\n")
        self.gate.grant(self.link, "b", dict(EDIT, exceptions=[".env"]))
        two, own = Editor(self.ben, "benbenben"), Editor(self.maya, "mayamaya")
        await two.open(".env")
        self.gate.grant(self.link, "b", dict(EDIT))
        await self.maya.recheck()
        await self.until(lambda: self.closed(self.ben) == ["This file is no longer shared."], "closed")
        secret.write_text("PW=NEW\n")
        await asyncio.sleep(1.5)
        self.assertEqual(two.text, "PW=1\n")
        for words in ("private now\n", "one\n" + KEY):
            self.ben.told.clear()
            two = Editor(self.ben, "benbenben")
            await two.open()
            await own.open()
            before = two.text
            ignore = self.file.parent / ".gitignore"
            if "PRIVATE" not in words:
                ignore.write_text("a.txt\n")
            self.file.write_text(words)
            await self.until(lambda: self.closed(self.ben), "closed for the member")
            self.assertEqual(two.text, before)
            await self.until(lambda: own.text == words, "the owner goes on")
            ignore.unlink(missing_ok=True)
            self.file.write_text("one\ntwo\n")
            await own.ask("leave")
            await self.until(lambda: not self.maya.files, "forgotten")

    async def test_an_earlier_version_with_a_key_stays_with_those_who_may_see_it(self):
        self.gate.grant(self.link, "c", dict(EDIT, exceptions=["a.txt"]))
        self.file.write_text(KEY)
        three = Editor(self.carol, "carolcarol")
        await three.open()
        three.type(0, 0, "note\n")
        await three.push()
        await self.until(lambda: self.file.read_text().startswith("note"), "saved")
        await three.ask("leave")
        await self.until(lambda: not self.maya.files, "forgotten")
        self.file.write_text("clean\n")
        await two_open(two := Editor(self.ben, "benbenben"), three)
        rows = (await two.ask("versions"))["versions"]
        self.assertTrue(rows)
        for row in rows:
            with self.assertRaises(ChangesError):
                await two.ask("version", id=row["id"])
            self.assertIn("PRIVATE", (await three.ask("version", id=row["id"]))["text"])

    async def test_closing_in_the_middle_of_a_save_writes_once(self):
        one, began, real = Editor(self.maya, "mayamaya"), threading.Event(), self.gate.live_save
        await one.open()
        one.type(0, 0, "Hello ")
        await one.push()
        def slow(*what):
            done = real(*what)
            began.set()
            time.sleep(.3)
            return done
        with patch.object(self.gate, "live_save", slow):
            await self.until(began.is_set, "saving")
            await self.maya.end()
        self.assertEqual(self.file.read_text(), "Hello one\ntwo\n")

    async def test_a_file_that_is_away_for_a_moment_closes_nothing(self):
        one, aside = Editor(self.maya, "mayamaya"), self.file.with_suffix(".bak")
        await one.open()
        one.type(0, 0, "typed ")
        await one.push()
        self.file.rename(aside)
        await asyncio.sleep(1.3)
        aside.rename(self.file)
        await self.until(lambda: self.file.read_text() == "typed one\ntwo\n", "written when it is back")
        self.assertEqual(self.closed(self.maya), [])

    async def test_text_that_can_not_be_saved_is_said_to_every_window(self):
        two, late = Editor(self.ben, "benbenben"), Editor(self.ben, "bensecond")
        await two.open()
        two.type(0, 0, "work\n" + KEY)
        await two.push()
        await self.until(lambda: any(e["t"] == "problem" for e in self.ben.told), "said")
        self.assertIn("password or key", (await late.open())["problem"])

    async def test_what_is_kept_has_an_end(self):
        one = Editor(self.maya, "mayamaya")
        await one.open()
        file = self.maya.files[one.doc]
        for i in range(30):
            file.text.push("mayamaya", file.text.version, [dict(id=f"u{i:08d}", changes=[[units(file.text.text), chr(97 + i % 26) * 400_000]])])
        self.assertLess(file.text.size, 8_500_000)
        self.assertIn("reset", await one.ask("pull", since=file.text.version - 5))
        self.assertIn("updates", await one.ask("pull", since=file.text.version - 1))
        self.gate.revoke(self.link, "b")
        for i in range(5):
            with self.assertRaises(ChangesError):
                await self.ben.page("room", "open", dict(workspace="w", owner="owner", client="benbenben", path=f"{i}" + "x" * 9000))
        self.assertFalse(self.maya.opening)


async def two_open(*editors):
    for editor in editors:
        await editor.open()


for name in [n for n in vars(LiveTest) if n.startswith("test_")]:  # each runs once, in LiveTest
    setattr(TroubleTest, name, None)
