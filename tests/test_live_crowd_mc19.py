"""Many windows on one file (mc19): who is there goes out as changes, coalesced; readers cost little; access ends edits."""
import asyncio
import random
import gc
import os
import resource
import threading
import time
import tracemalloc
from unittest.mock import patch

from wingsdesk.server import workspace_live, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.live_text import WIDE

from tests import test_workspace_many_channels_live as base

In = base.In


class TwoChannels(base.TwoChannels):
    """Its setup only: the tests of the other file run there."""


for _name in [n for n in dir(base.TwoChannels) if n.startswith("test_")]:
    setattr(TwoChannels, _name, None)

READ = dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])


class Delta(In):
    """A window of a new app: it takes "crowd" changes."""

    retry = True  # as the page does on 503 (many opens at once): again a little later, with jitter

    async def open(self, path="a.txt", owner="owner"):
        for tries in range(40):
            try:
                got = await self.app.page(self.channel, "open", dict(workspace="w", owner=owner, path=path, client=self.client, deltas=True))
                break
            except ChangesError as error:
                if error.status != 503 or not self.retry:
                    raise
                await asyncio.sleep(.02 + .05 * random.random())
        self.doc, self.version, self.base, self.write = got["doc"], got["version"], got["text"].encode(WIDE), got["write"]
        self.app.editors.append(self)
        return got


def kinds(app, doc=None):
    return [e for ev in app.told if ev["type"] == "live_file" and (doc is None or ev["doc"] == doc) for e in ev["events"]]


async def crowd_after(app, doc, before, limit=10):
    """The crowd messages after `before`: waits for the first (a busy computer sends the 100 ms batch late), then one more
    batch time, so that a second message would be seen too."""
    end = time.monotonic() + limit
    while not [e for e in kinds(app, doc)[before:] if e["t"] == "crowd"] and time.monotonic() < end:
        await asyncio.sleep(.02)
    await asyncio.sleep(2 * workspace_live.CROWD)
    return [e for e in kinds(app, doc)[before:] if e["t"] == "crowd"]


def rss_kb():
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 1024


class Crowd(TwoChannels):
    async def test_changes_only_and_coalesced(self):
        """50 windows come and move their cursors: only what changed, in a few messages."""
        first = Delta(self.maya, "watch0000", "a")
        await first.open()
        began = time.monotonic()
        windows = [Delta(self.maya, f"watch{k:04d}", "a") for k in range(1, 50)]
        await asyncio.gather(*(w.open() for w in windows))
        for k, w in enumerate(windows):
            await w.ask("cursor", anchor=k % 7, head=k % 7, version=w.version)
        took = time.monotonic() - began
        await asyncio.sleep(.4)
        told = kinds(self.maya, first.doc)
        crowd = [e for e in told if e["t"] == "crowd"]
        self.assertTrue(crowd, "changes went out")
        self.assertEqual([e for e in told if e["t"] == "people"], [], "no whole list for windows that take changes")
        # 49 opens and 49 cursor moves: at most one message per 100 ms, not one per change
        self.assertLessEqual(len(crowd), took / workspace_live.CROWD + 3, (len(crowd), took))
        self.assertLess(len(crowd), 30)
        self.assertEqual({p["client"] for e in crowd for p in e["set"]}, {w.client for w in windows} | {first.client})

        before = len(kinds(self.maya, first.doc))
        await windows[3].ask("cursor", anchor=2, head=4, version=windows[3].version)
        new = await crowd_after(self.maya, first.doc, before)
        self.assertEqual([([p["client"] for p in e["set"]], e["gone"]) for e in new], [([windows[3].client], [])])

        before = len(kinds(self.maya, first.doc))
        await windows[5].ask("leave")
        new = await crowd_after(self.maya, first.doc, before)
        self.assertEqual([(e["set"], e["gone"]) for e in new], [([], [windows[5].client])])

    async def test_older_app_gets_the_whole_list(self):
        await In(self.ben, "benoldapp", "b").open()
        await In(self.ben, "benoldap2", "b").open()
        await asyncio.sleep(.3)
        told = kinds(self.ben)
        self.assertEqual([e for e in told if e["t"] == "crowd"], [])
        people = [e for e in told if e["t"] == "people"]
        self.assertEqual({p["client"] for p in people[-1]["people"]}, {"benoldapp", "benoldap2"})

    async def test_slow_connection_gets_one_whole_list_instead_of_old_changes(self):
        ben = Delta(self.ben, "beninbbb", "b")
        await ben.open()
        self.held["b"] = asyncio.Event()
        windows = [Delta(self.ben, f"benwin{k:04d}", "b") for k in range(8)]
        with patch.object(workspace_live, "QUEUE", 600), patch.object(workspace_live, "CROWD", .1):
            for w in windows:
                await w.open()
                await asyncio.sleep(.12)
            self.held["b"].set()
            await asyncio.sleep(.6)
        last = [e for e in kinds(self.ben) if e["t"] == "people"]
        self.assertTrue(last, "the whole list once the connection is free")
        self.assertEqual({p["client"] for p in last[-1]["people"]}, {ben.client} | {w.client for w in windows})


class Readers(TwoChannels):
    async def measure(self, count):
        self.gate.grant(self.links["b"], "b", READ)
        first = Delta(self.ben, "reader0000", "b")
        await first.open()
        await asyncio.sleep(.3)
        gc.collect()
        tracemalloc.start()
        start, rss0, cpu0 = tracemalloc.take_snapshot(), rss_kb(), time.process_time()
        readers = [Delta(self.ben, f"reader{k:05d}", "b") for k in range(1, count)]
        began = time.monotonic()
        for k in range(0, len(readers), 50):  # in parallel batches: all open well within QUIET, none is gone yet
            await asyncio.gather(*(r.open() for r in readers[k:k + 50]))
        opened = time.monotonic() - began
        self.assertLess(opened, workspace_live.QUIET / 2, "opened within QUIET")
        await asyncio.sleep(.5)
        file = next(iter(self.maya.files.values()))
        self.assertEqual(len(file.open), count, "every window still open when measured")
        gc.collect()
        grown = sum(s.size_diff for s in tracemalloc.take_snapshot().compare_to(start, "filename"))
        tracemalloc.stop()
        rss1 = rss_kb()
        c0 = time.process_time()
        if os.environ.get("WD_PROFILE"):
            import cProfile, pstats
            prof = cProfile.Profile()
            prof.enable()
        await asyncio.sleep(2)  # idle
        idle = (time.process_time() - c0) / 2 * 100
        if os.environ.get("WD_PROFILE"):
            prof.disable()
            pstats.Stats(prof).sort_stats("tottime").print_stats(12)
        a = In(self.maya, "mayainaa", "a")
        await a.open()
        c0 = time.process_time()
        for n in range(50):  # one editor typing 25 keys a second while all of them watch
            a.type(0, 0, "x")
            await a.push()
            await asyncio.sleep(.04)
        await asyncio.sleep(.3)
        typing = (time.process_time() - c0) / 2.3 * 100
        self.assertEqual(len(file.open), count + 1, "every window (and the typist) still open after the measurement")
        print(f"\n{len(file.open) - 1} reader windows open (opened in {opened:.1f} s wall): python heap {grown / len(readers) / 1024:.1f} KB per window, process RSS "
              f"+{(rss1 - rss0) / len(readers):.1f} KB per window, CPU idle {idle:.1f} %, with one typist {typing:.1f} % "
              f"(both apps and the test stand-ins in one process)", flush=True)
        return grown / len(readers), idle

    async def test_300_readers(self):
        per, idle = await self.measure(300)
        self.assertLess(per, 64 * 1024)
        self.assertLess(idle, 60)  # mostly the per-window FULL recheck (git check-ignore), see the mc19 report
        file = next(iter(self.maya.files.values()))
        with patch.object(workspace_live, "WINDOWS", len(file.open)):
            with self.assertRaises(ChangesError) as no:
                await Delta(self.ben, "reader9999", "b").open()
        self.assertEqual(no.exception.status, 429)

    async def test_2000_readers(self):
        if os.environ.get("WD_SCALE") != "1":
            self.skipTest("WD_SCALE=1")
        with patch.object(workspace_live, "WINDOWS", 2010):  # the measurement behind the cap of 500
            per, idle = await self.measure(2000)
        self.assertLess(per, 64 * 1024)

    async def test_a_reader_can_not_push(self):
        self.gate.grant(self.links["b"], "b", READ)
        ben = In(self.ben, "beninbbb", "b")
        got = await ben.open()
        self.assertFalse(got["write"])
        ben.type(0, 0, "nope ")
        with self.assertRaises(ChangesError) as no:
            await ben.push()
        self.assertEqual(no.exception.status, 403)
        await asyncio.sleep(.2)
        self.assertEqual(self.file.read_text(), "one\ntwo\n")


class Revoke(TwoChannels):
    async def test_an_edit_waiting_for_the_file_is_never_applied_after_access_ended(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        file = next(iter(self.maya.files.values()))
        await file.lock.acquire()  # another writer holds the text
        ben.type(0, 0, "late ")
        pushing = asyncio.create_task(ben.push())
        await asyncio.sleep(.1)
        self.untag("b")
        workspaces.on_access_removed("b", self.links["b"])
        await asyncio.sleep(.1)
        file.lock.release()
        with self.assertRaises(ChangesError) as no:
            await pushing
        self.assertEqual(no.exception.status, 403)
        a.type(0, 0, "ok ")
        await a.push()
        await self.until(lambda: self.file.read_text() == "ok one\ntwo\n", "saved without the late edit")
        self.assertNotIn("late", file.text.text)

    async def test_revoke_while_both_type_ends_only_that_channel(self):
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        stop = asyncio.Event()

        async def typing(editor, word):
            n = 0
            while not stop.is_set():
                editor.type(0, 0, f"{word}{n} ")
                n += 1
                try:
                    await editor.push()
                except ChangesError:
                    return n
                await asyncio.sleep(.01)
            return n

        tasks = [asyncio.create_task(typing(a, "a")), asyncio.create_task(typing(ben, "b"))]
        await asyncio.sleep(.3)
        file = next(iter(self.maya.files.values()))
        self.untag("b")
        workspaces.on_access_removed("b", self.links["b"])
        cut = file.text.version
        await asyncio.sleep(.3)
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        late = [u for u in file.text.updates if u["version"] > cut and u["client"] == ben.client]
        self.assertEqual(late, [], "nothing of #b after its access ended")
        for _ in range(20):  # #a sends what it typed last and takes what is new
            await a.push()
            await a.pull()
            if not a.sent:
                break
        self.assertEqual(a.text, file.text.text)


class Queued(TwoChannels):
    """An edit that waits for the file lock while the access changes (Codex's reproducers on c10): checked at the moment it
    would change the text, against the ticket of the check that allowed it."""

    async def queued(self, change, removal_paused=True):
        from contextlib import closing
        a, ben = In(self.maya, "mayainaa", "a"), In(self.ben, "beninbbb", "b")
        await a.open()
        await ben.open()
        file = next(iter(self.maya.files.values()))
        ben.type(0, 0, "warm ")  # one push first, so its rights and ticket are cached as in a typing session
        await ben.push()
        await self.until(lambda: "warm" in file.text.text, "first edit in")
        await file.lock.acquire()
        entered = asyncio.Event()
        original = self.maya.push

        async def push(*args):
            entered.set()
            return await original(*args)
        self.maya.push = push
        pause = asyncio.Event()
        removal = self.maya.removal

        async def paused(*args):
            await pause.wait()
            await removal(*args)
        if removal_paused:
            self.maya.removal = paused
        ben.type(0, 0, "late ")
        pushing = asyncio.create_task(ben.push())
        await asyncio.wait_for(entered.wait(), 3)
        await change(closing)
        file.lock.release()
        try:
            return await asyncio.gather(pushing, return_exceptions=True), file
        finally:
            pause.set()
            await asyncio.sleep(.2)

    async def test_untag_with_the_removal_still_on_its_way(self):
        async def change(closing):
            self.untag("b")
            workspaces.on_access_removed("b", self.links["b"])
        (got,), file = await self.queued(change)
        self.assertIsInstance(got, ChangesError)
        self.assertEqual(got.status, 403)
        self.assertNotIn("late", file.text.text)

    async def test_revoke_only(self):
        async def change(closing):
            await asyncio.to_thread(self.gate.revoke, self.links["b"], "b")
        (got,), file = await self.queued(change)
        self.assertIsInstance(got, ChangesError)
        self.assertNotIn("late", file.text.text)

    async def test_revoke_and_the_same_grant_again(self):
        from tests.test_workspace_live import EDIT

        async def change(closing):
            await asyncio.to_thread(self.gate.revoke, self.links["b"], "b")
            await asyncio.to_thread(self.gate.grant, self.links["b"], "b", EDIT)
        (got,), file = await self.queued(change)
        self.assertIsInstance(got, ChangesError)
        self.assertNotIn("late", file.text.text)

    async def test_quick_retag(self):
        async def change(closing):
            self.untag("b")
            with closing(workspaces.database(self.gate.data)) as db, db:
                workspaces.set_off(self.links["b"], False, db=db)  # tagged again at once: grants ended, epoch moved
        (got,), file = await self.queued(change, removal_paused=False)
        self.assertIsInstance(got, ChangesError)
        self.assertNotIn("late", file.text.text)

    async def test_another_members_rights_change_nothing_for_this_writer(self):
        from tests.test_workspace_live import EDIT

        async def change(closing):
            await asyncio.to_thread(self.gate.grant, self.links["b"], "carl", EDIT)
            await asyncio.to_thread(self.gate.revoke, self.links["b"], "carl")
            await asyncio.to_thread(self.gate.grant, self.links["a"], "carl", READ)
        (got,), file = await self.queued(change, removal_paused=False)
        self.assertNotIsInstance(got, BaseException)
        ben = next(e for e in self.ben.editors if e.client == "beninbbb")
        for _ in range(20):  # a repeat is answered "stale" until the editor took its first edit back: then it goes in
            if not ben.sent:
                break
            await ben.push()
            await ben.pull()
        self.assertIn("late warm ", file.text.text)


class Admission(TwoChannels):
    """Many opens of one file at once: a few at a time, the rest a quick 503 to try again, never a hang (mc19 delta2)."""

    async def test_too_many_opens_at_once_get_a_quick_busy(self):
        first = Delta(self.ben, "beninbbb", "b")
        await first.open()  # the file and #b's discussion exist: the next opens run side by side
        slow = self.gate.live_open

        def live_open(*args, **kwargs):
            time.sleep(.3)
            return slow(*args, **kwargs)
        with patch.object(workspace_live, "OPENING", 3), patch.object(self.gate, "live_open", live_open):
            began = time.monotonic()
            windows = [Delta(self.ben, f"benwin{k:04d}", "b") for k in range(10)]
            for w in windows:
                w.retry = False
            got = await asyncio.gather(*(w.open() for w in windows), return_exceptions=True)
            took = time.monotonic() - began
        busy = [g for g in got if isinstance(g, ChangesError)]
        self.assertEqual(len(busy), 7)
        self.assertTrue(all(b.status == 503 and str(b) == workspace_live.BUSY for b in busy))
        self.assertLess(took, 1.5, "the three admitted ran side by side; the others were answered at once")
        file = next(iter(self.maya.files.values()))
        self.assertEqual(len(file.open), 4)
        self.assertFalse(self.maya.admitted, "the count goes back to zero")

    async def test_a_full_file_is_refused_at_once(self):
        await Delta(self.ben, "beninbbb", "b").open()
        with patch.object(workspace_live, "WINDOWS", 1):
            began = time.monotonic()
            with self.assertRaises(ChangesError) as no:
                await Delta(self.ben, "benwin0001", "b").open()
        self.assertEqual((no.exception.status, str(no.exception)), (429, workspace_live.FULL_FILE))
        self.assertLess(time.monotonic() - began, .5)

    async def test_every_slot_is_given_back_after_success_error_and_cancel(self):
        await Delta(self.ben, "beninbbb", "b").open()
        slow, calls = self.gate.live_open, []

        def live_open(*args, **kwargs):
            calls.append(1)
            time.sleep(.2)
            if len(calls) % 3 == 0:
                raise OSError("disk")
            return slow(*args, **kwargs)
        with patch.object(workspace_live, "OPENING", 4), patch.object(self.gate, "live_open", live_open):
            windows = [Delta(self.ben, f"benwin{k:04d}", "b") for k in range(12)]
            for w in windows:
                w.retry = False
            tasks = [asyncio.create_task(w.open()) for w in windows]
            await asyncio.sleep(.05)
            self.assertLessEqual(max(self.maya.admitted.values(), default=0), 4, "never more than OPENING in flight")
            tasks[0].cancel()
            tasks[1].cancel()
            got = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertTrue(any(isinstance(g, asyncio.CancelledError) for g in got))
        self.assertTrue(any(isinstance(g, ChangesError) and g.status == 503 for g in got))
        self.assertTrue(any(isinstance(g, dict) for g in got))
        # A cancelled window only stops waiting on ben's side; maya's app still finishes those opens (0.2 s each, slower
        # on a busy computer) and gives their slots back then, as a real other computer does.
        end = time.monotonic() + 10
        while self.maya.admitted and time.monotonic() < end:
            await asyncio.sleep(.02)
        self.assertFalse(self.maya.admitted, "every slot given back: after success, error and cancel")

    async def test_a_burst_opens_every_window_with_the_retry_of_the_page(self):
        await Delta(self.ben, "beninbbb", "b").open()
        slow = self.gate.live_open

        def live_open(*args, **kwargs):
            time.sleep(.01)
            return slow(*args, **kwargs)
        with patch.object(workspace_live, "OPENING", 4), patch.object(self.gate, "live_open", live_open):
            windows = [Delta(self.ben, f"benwin{k:04d}", "b") for k in range(60)]
            got = await asyncio.gather(*(w.open() for w in windows))
        self.assertTrue(all(g["doc"] for g in got))
        file = next(iter(self.maya.files.values()))
        self.assertEqual(len(file.open), 61, "every authorised window opened in the end")
        self.assertFalse(self.maya.admitted)
        windows[-1].type(0, 0, "hi ")
        await windows[-1].push()
        await self.until(lambda: self.file.read_text().startswith("hi "), "the last one can still type")

    async def test_a_window_opened_again_at_the_cap_takes_its_own_place(self):
        first = Delta(self.ben, "beninbbb", "b")
        await first.open()
        await Delta(self.ben, "benwin0001", "b").open()
        file = next(iter(self.maya.files.values()))
        with patch.object(workspace_live, "WINDOWS", 2):
            await first.open()  # reconnect: the same client, not counted twice
            self.assertEqual(len(file.open), 2)
            with self.assertRaises(ChangesError) as no:
                await Delta(self.ben, "benwin0002", "b").open()
        self.assertEqual(no.exception.status, 429)
        first.type(0, 0, "back ")
        await first.push()
        await self.until(lambda: self.file.read_text().startswith("back "), "the reconnected window types")

    async def test_access_ending_while_an_open_waits_leaves_no_window(self):
        await Delta(self.maya, "mayainaa", "a").open()
        await Delta(self.ben, "beninbbb", "b").open()
        slow = self.gate.live_open

        def live_open(*args, **kwargs):
            got = slow(*args, **kwargs)
            self.untag("b")  # after its check and before the window is in place
            return got
        late = Delta(self.ben, "benlate1", "b")
        with patch.object(self.gate, "live_open", live_open), self.assertRaises(ChangesError) as no:
            await late.open()
        self.assertEqual(no.exception.status, 403)
        file = next(iter(self.maya.files.values()))
        self.assertFalse([w for w in file.open.values() if w.client == "benlate1"], "no window kept for it")
        self.assertFalse(self.maya.admitted)

    async def test_leave_with_one_client_releases_only_that_window(self):
        a, b = Delta(self.ben, "benoldaa", "b"), Delta(self.ben, "benother", "b")
        await a.open()
        await b.open()
        new = Delta(self.ben, "bennewaa", "b")
        await new.open()  # the tab opened again at the same path, with a new client
        await a.ask("leave")  # the late cleanup of the old tab
        file = next(iter(self.maya.files.values()))
        self.assertEqual(sorted(w.client for w in file.open.values()), sorted(["benother", "bennewaa"]))
        for editor, word in ((new, "new "), (b, "other ")):
            editor.type(0, 0, word)
            for _ in range(5):  # a stale answer: it takes the other's change and sends again
                await editor.push()
                await editor.pull()
        await self.until(lambda: "new " in self.file.read_text() and "other " in self.file.read_text(), "both still type")


class Cancelled(TwoChannels):
    """An open that ends half way (mc19 delta2b): no window is kept for it, and a newer open of the client keeps its place."""

    def holding_still(self, fail=False):
        started, release, still, calls = threading.Event(), threading.Event(), self.gate.still, []

        def waiting(ticket):
            calls.append(1)
            if len(calls) == 1:
                started.set()
                release.wait(5)
                if fail:
                    raise OSError("database")
            return still(ticket)
        return started, release, waiting

    async def test_the_owners_open_cancelled_in_its_last_check_keeps_no_window(self):
        started, release, waiting = self.holding_still()
        with patch.object(self.gate, "still", waiting):
            task = asyncio.create_task(self.maya.start("b", "room", "b", "ben", "b", dict(workspace="w", path="a.txt", client="benwin0001")))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            finally:
                release.set()
        self.assertFalse(any(f.open for f in self.maya.by_path.values()), "the first open, cancelled: no window kept")
        self.assertFalse(self.maya.admitted)
        await self.until(lambda: not self.maya.by_path, "the file nobody has open is closed")

    async def test_a_failed_last_check_keeps_the_newer_open_of_the_same_client(self):
        await Delta(self.maya, "mayainaa", "a").open()
        started, release, waiting = self.holding_still(fail=True)
        old, new = Delta(self.ben, "benagain", "b"), Delta(self.ben, "benagain", "b")
        with patch.object(self.gate, "still", waiting):
            task = asyncio.create_task(old.open())
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            await new.open()  # the same client opened again meanwhile: it takes the place
            release.set()
            with self.assertRaises(ChangesError):  # the member's app is told "could not do this"
                await task
        file = next(iter(self.maya.files.values()))
        self.assertEqual(sum(w.client == "benagain" for w in file.open.values()), 1, "the newer window stays")
        new.type(0, 0, "again ")
        for _ in range(5):
            await new.push()
            await new.pull()
        await self.until(lambda: self.file.read_text().startswith("again "), "the newer window types")

    async def test_the_members_request_cancelled_its_window_goes_after_silence(self):
        # Only the member's side gave up: the owner's open goes on by itself and puts a window in place. It holds one
        # place until it has said nothing for QUIET (the page also leaves an open that comes back after its tab closed).
        started, release, waiting = self.holding_still()
        with patch.object(self.gate, "still", waiting):
            task = asyncio.create_task(Delta(self.ben, "benwin0001", "b").open())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            finally:
                release.set()
        await self.until(lambda: not self.deliveries, "the owner's open finished by itself")
        self.assertFalse(self.ben.waiting)
        self.assertTrue(self.maya.task and not self.maya.task.done(), "the watch runs, so the silence is noticed")
        file = next(iter(self.maya.by_path.values()))
        self.assertEqual(len(file.open), 1)
        for window in file.open.values():
            window.seen -= workspace_live.QUIET + 1
        await self.maya.look(file)
        self.assertFalse(file.open)
        self.assertFalse(self.maya.by_path)

    async def test_the_members_request_cancelled_then_a_newer_open_of_the_client(self):
        # (The member's app never got that answer, so its page cannot leave it: the silence above ends it, and
        # meanwhile the same client opening again takes that place instead of a second one.)
        started, release, waiting = self.holding_still()
        gone = Delta(self.ben, "bennewer", "b")
        with patch.object(self.gate, "still", waiting):
            task = asyncio.create_task(gone.open())
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            release.set()
            windows = lambda: [w for f in self.maya.by_path.values() for w in f.open.values() if w.client == gone.client]
            await self.until(lambda: windows(), "the owner's open went on by itself")
        again = Delta(self.ben, gone.client, "b")
        await again.open()
        self.assertEqual(len(windows()), 1, "the newer open took the place, nothing extra")
        again.type(0, 0, "x ")
        for _ in range(5):
            await again.push()
            await again.pull()
        await self.until(lambda: self.file.read_text().startswith("x "), "the newer window types")
        self.assertFalse(self.maya.admitted)

    async def test_a_denied_first_open_cancelled_while_it_is_told_leaves_nothing(self):
        entered = asyncio.Event()

        async def slow(*args):
            entered.set()
            await asyncio.Event().wait()
        with patch.object(self.gate, "still", return_value=False), patch.object(self.maya, "deliver", slow):
            task = asyncio.create_task(self.maya.start("b", "room", "b", "ben", "b", dict(workspace="w", path="a.txt", client="benwin0001")))
            try:
                await asyncio.wait_for(entered.wait(), 3)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(any(f.open for f in self.maya.by_path.values()))
        self.assertFalse(self.maya.admitted)
        await self.until(lambda: not self.maya.by_path, "the denied file is closed by the watch")
