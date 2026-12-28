"""Deadlock and stall tests for one own workspace in many channels (suraj #4080: "deadlock tests, architecture level loop
holes tests"). Every path that takes the workspaces database (tag/untag, PUT channels, folder move, channel delete, list)
runs at the same time as the gate paths that run in threads (grant/revoke, folders, changes, search, find, read, live
save), across 2 to 50 channels. A run fails when
- any call takes longer than HANG seconds (a deadlock or a lock held far too long),
- the event loop does not answer for longer than STALL seconds (a blocking call or a lock wait on the loop),
- sqlite says "database is locked" anywhere.
On a hang every thread and task stack is printed (faulthandler, asyncio.all_tasks)."""
import asyncio
import faulthandler
import io
import json
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from wingsdesk.server import state, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import overview, shared
from wingsdesk.server.workspace_gate import Gate

HANG, STALL = 10.0, 0.5
SECONDS = float(os.environ.get("WD_DEADLOCK_SECONDS", "6"))


def locked(error):
    """True when sqlite's "database is locked" is the error or its cause."""
    while error is not None:
        if isinstance(error, sqlite3.OperationalError) and "locked" in str(error):
            return True
        error = error.__cause__ or error.__context__
    return False


def dump(loop):
    out = io.StringIO()
    out.write("=== threads ===\n")
    with tempfile.TemporaryFile("w+") as f:
        faulthandler.dump_traceback(f, all_threads=True)
        f.seek(0)
        out.write(f.read())
    out.write("=== tasks ===\n")
    for task in asyncio.all_tasks(loop):
        out.write(f"{task!r}\n")
        for frame in task.get_stack():
            out.write("".join(traceback.format_stack(frame, 1)))
    return out.getvalue()


class Storm(unittest.TestCase):
    """The owner's app with one own workspace tagged in N channels, members granted per channel."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data = self.base / "data"
        self.config = {"server": {"data_dir": str(self.data)}}
        self.settings = {"channels": ["general"]}
        for target, key, value in ((state, "config", self.config), (state, "room_settings", self.settings),
                                   (state, "sharing", None), (shared, "guest", None)):
            change = patch.object(target, key, value, create=True)
            change.start()
            self.addCleanup(change.stop)
        self.sent = []

        async def broadcast(raw):
            self.sent.append(raw)
        change = patch.object(overview, "_broadcast", broadcast)
        change.start()
        self.addCleanup(change.stop)
        # the module-wide lock of the own routes is replaced per test loop below; this puts the app's own one back after
        change = patch.object(overview, "_tagging", overview._tagging)
        change.start()
        self.addCleanup(change.stop)
        getattr(workspaces, "_own_made", set()).clear()
        for name in ("access_removed_hooks", "folder_moved_hooks", "before_folder_move_hooks"):
            # Afterwards the lists are as before: what this test adds goes, the app's own subscribers (live windows,
            # terminals: registered once, on import) stay for the tests after it.
            hooks = getattr(workspaces, name, None)
            if hooks is not None:
                self.addCleanup(hooks.__setitem__, slice(None), list(hooks))
        for name in ("p", "q"):
            self.project(self.base / name)

    @staticmethod
    def project(root):
        (root / "src").mkdir(parents=True)
        for i in range(40):
            (root / "src" / f"f{i}.py").write_text(f"def f{i}():\n    return 'needle {i}'\n" * 20)
        (root / "README.md").write_text("hello needle\n")
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "one"]):
            subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)

    def build(self, count):
        self.channels = [f"c{i}" for i in range(count)]
        self.settings["channels"] += self.channels
        made = asyncio.run(workspaces.create("c0", "shop", workspaces.pick(self.data, self.base / "p")["pick"]))
        self.own = next(r for r in workspaces.local(self.config, "c0") if r["name"] == "shop")["own_id"]
        for channel in self.channels[1:]:
            asyncio.run(workspaces.tag(self.own, channel))
        self.gate = Gate(self.data)
        self.tokens = {c: workspaces.token_in(self.own, c) for c in self.channels}
        self.assertTrue(made["link_id"] and all(self.tokens.values()))
        for i, channel in enumerate(self.channels):
            for m in range(3):
                level = ("read", "create", "modify")[: (i + m) % 4]
                if level:
                    self.gate.grant(self.tokens[channel], f"m{m}", dict.fromkeys(level, True))

    # --- the storm ---------------------------------------------------------------------------------------------------

    def storm(self, count, seconds=SECONDS, actors=None):
        self.build(count)
        report = dict(calls=0, slow=[], stalls=[], locked=[], errors=[], hung=None, worst=0.0)
        rng = random.Random(count)

        async def run():
            loop = asyncio.get_running_loop()
            overview._tagging = asyncio.Lock()  # module-wide in the app (one loop); each test has its own loop
            end = time.monotonic() + seconds
            stop = asyncio.Event()

            async def watchdog():
                while not stop.is_set():
                    at = time.monotonic()
                    await asyncio.sleep(.02)
                    late = time.monotonic() - at - .02
                    report["worst"] = max(report["worst"], late)
                    if late > STALL:
                        report["stalls"].append(round(late, 3))

            async def call(what, work):
                at = time.monotonic()
                try:
                    await asyncio.wait_for(asyncio.shield(work()), HANG)
                except asyncio.TimeoutError:
                    report["hung"] = report["hung"] or f"{what} hung >{HANG}s\n{dump(loop)}"
                    stop.set()
                except (HTTPException, ChangesError, OSError) as error:
                    if locked(error):
                        report["locked"].append(f"{what}: {error!r} <- {error.__cause__!r}")
                    elif isinstance(error, ChangesError) and error.status == 409 and "unavailable" in str(error) and error.__cause__:
                        report["errors"].append(f"{what}: {error!r} <- {error.__cause__!r}")
                except sqlite3.Error as error:
                    (report["locked"] if locked(error) else report["errors"]).append(f"{what}: {error!r}")
                except Exception as error:  # an unexpected error is a finding too
                    report["errors"].append(f"{what}: {error!r}\n{traceback.format_exc()}")
                took = time.monotonic() - at
                report["calls"] += 1
                if took > HANG / 2:
                    report["slow"].append((what, round(took, 2)))

            def thread(fn, *args):
                return lambda: asyncio.to_thread(fn, *args)

            def pick_token():
                return self.tokens[rng.choice(self.channels)]

            async def put_channels():
                keep = ["c0"] + [c for c in self.channels[1:] if rng.random() < .6]
                await overview.own_channels(self.own, overview.OwnChannels(channels=keep))

            async def move():
                folder = rng.choice(["p", "q"])
                token = (await asyncio.to_thread(workspaces.pick, self.data, self.base / folder))["pick"]  # the desktop window's pick, not on the loop
                await overview.own_link(self.own, overview.OwnFolder(folder=token))

            async def delete_channel():
                channel = rng.choice(self.channels[1:]) if len(self.channels) > 1 else None
                if channel:  # as ws.py channel_delete: the databases in a thread (channels.remove)
                    await asyncio.to_thread(workspaces.delete_channel, self.config, channel)
                    await workspaces.tag(self.own, channel)  # back again, as a new link
                    self.tokens[channel] = await asyncio.to_thread(workspaces.token_in, self.own, channel)

            async def listing():
                await overview.workspace_list(rng.choice(self.channels))

            async def live_save():
                token = pick_token()
                text, _ = await asyncio.to_thread(self.gate.live_text, token, "README.md")
                if text is not None:
                    await asyncio.to_thread(self.gate.live_save, token, "README.md", text, text + "x\n", ["owner"])

            async def grant():
                await asyncio.to_thread(self.gate.grant, pick_token(), f"m{rng.randrange(5)}", {"read": True})

            async def revoke():
                await asyncio.to_thread(self.gate.revoke, pick_token(), f"m{rng.randrange(5)}")

            everyone = dict(
                put_channels=put_channels, move=move, delete_channel=delete_channel, listing=listing, live_save=live_save,
                grant=grant, revoke=revoke,
                folders=lambda: asyncio.to_thread(self.gate.folders, pick_token(), rng.choice([None, "m0", "m1"]), [dict(folder="")]),
                changed=lambda: asyncio.to_thread(self.gate.changed, pick_token(), None),
                search=lambda: self.gate.offload(self.gate.search, pick_token(), rng.choice([None, "m0"]), "needle"),
                find=lambda: self.gate.offload(self.gate.find, pick_token(), rng.choice([None, "m1"]), "f1"),
                read=lambda: asyncio.to_thread(self.gate.read, pick_token(), rng.choice([None, "m2"]), "README.md"),
                own_list=overview.own_list,
            )
            chosen = {k: everyone[k] for k in (actors or everyone)}

            async def actor(what, work):
                while time.monotonic() < end and not stop.is_set():
                    await call(what, work)
                    await asyncio.sleep(0)

            dog = asyncio.create_task(watchdog())
            # two of each: the same path against itself as well
            await asyncio.gather(*(actor(k, w) for k, w in chosen.items() for _ in range(2)))
            stop.set()
            await dog

        asyncio.run(run())
        return report

    def check(self, report):
        for key in ("locked", "errors"):
            report[key] = sorted(set(e.split("\n")[0][:400] for e in report[key]))[:15]
        if os.environ.get("WD_DEADLOCK_VERBOSE"):
            print(json.dumps({k: v for k, v in report.items() if k != "hung"}, indent=1, default=str), file=sys.stderr)
        self.assertIsNone(report["hung"], report["hung"])
        self.assertEqual(report["locked"], [], "sqlite: database is locked")
        self.assertEqual(report["errors"], [], "unexpected errors")
        self.assertEqual(report["slow"], [], f"calls slower than {HANG / 2}s")
        self.assertEqual(report["stalls"], [], f"event loop stalled longer than {STALL}s (worst {report['worst']:.3f}s)")
        self.assertGreater(report["calls"], 20)
        print(f"\n  {report['calls']} calls, worst loop lag {report['worst'] * 1000:.0f} ms", file=sys.stderr)


class Pairs(Storm):
    """The risky pairs one by one, so a failure names its pair."""

    def test_tag_untag_against_grant_revoke(self):
        self.check(self.storm(10, actors=["put_channels", "grant", "revoke"]))

    def test_tag_untag_against_live_save(self):
        self.check(self.storm(10, actors=["put_channels", "live_save"]))

    def test_tag_untag_against_search_find(self):
        self.check(self.storm(10, actors=["put_channels", "search", "find"]))

    def test_folder_move_against_live_save_and_folders(self):
        self.check(self.storm(10, actors=["move", "live_save", "folders", "changed"]))

    def test_channel_delete_against_listing_and_grants(self):
        self.check(self.storm(10, actors=["delete_channel", "listing", "grant", "read"]))


class SlowGit(Storm):
    """A large repository: Git takes a while to answer (as on the owner's real projects). Frame by frame with a slow
    disk, nothing else may wait for it: not the loop, not a grant in another channel, not a save."""
    DELAY = 1.2

    def setUp(self):
        super().setUp()
        from wingsdesk.server import workspace_gate
        real = workspace_gate.git_state

        def slow(*args, **kwargs):
            time.sleep(self.DELAY)
            return real(*args, **kwargs)
        change = patch.object(workspace_gate, "git_state", slow)
        change.start()
        self.addCleanup(change.stop)

    def test_folders_against_tag_untag_move_delete(self):
        self.check(self.storm(10, actors=["folders", "put_channels", "move", "delete_channel", "listing"]))

    def test_folders_against_grant_and_live_save(self):
        self.check(self.storm(10, actors=["folders", "grant", "revoke", "live_save", "read"]))


class RevokeDuringRead(Storm):
    """A read is paused in the middle (Git or the disk is slow), its access changes, then it goes on. It must refuse, never
    answer: revoke; revoke and the same grant again (ABA); untag; untag and tag again (ABA); for a delegated read the
    requester's grant or the agent owner's grant alone. A change elsewhere (another channel, another member) must not
    refuse it, and a fresh request after the change gets what the new access gives."""

    # read -> (the slow step it is paused in, how to call it)
    READS = {
        "folders": ("git_state", lambda g, t, m, l: g.folders(t, m, [dict(folder="")], l)),
        "changed": ("git_state", lambda g, t, m, l: g.changed(t, m, limit=l)),
        "changed_files": ("git_state", lambda g, t, m, l: g.changed_files(t, m, "", l)),
        "find": ("everything", lambda g, t, m, l: g.find(t, m, "f1", l)),
        "names": ("everything", lambda g, t, m, l: g.names(t, m, l)),
        "search": ("everything", lambda g, t, m, l: g.search(t, m, "needle", limit=l)),
        "read": ("snapshot", lambda g, t, m, l: g.read(t, m, "README.md", l)),
        "compare": ("snapshot", lambda g, t, m, l: g.compare(t, m, "README.md", "all", l)),
        "live_open": ("snapshot", lambda g, t, m, _: g.live_open(t, m, "README.md")),
        "kept": ("allowed", lambda g, t, m, l: g.kept(t, m, "README.md", "", l)),
        "shared": ("allowed", lambda g, t, m, l: g.shared(t, m, ["README.md"], l) or (_ for _ in ()).throw(ChangesError(403, "empty"))),
    }

    def setUp(self):
        super().setUp()
        self.build(3)
        (self.base / "p" / "README.md").write_text("hello needle changed\n")  # something for compare and changes
        from wingsdesk.server import workspace_files, workspace_gate
        self.armed, self.at, self.go = None, threading.Event(), threading.Event()
        test = self

        def pausing(owner, name, real):
            def wrapper(*args, **kwargs):
                if test.armed == name and threading.current_thread().name == "reader":
                    test.armed = None
                    test.at.set()
                    test.assertTrue(test.go.wait(HANG), "never released")
                return real(*args, **kwargs)
            change = patch.object(owner, name, wrapper)
            change.start()
            self.addCleanup(change.stop)
        pausing(workspace_gate, "git_state", workspace_gate.git_state)
        for name in ("everything", "snapshot", "allowed"):
            pausing(workspace_files.Tree, name, getattr(workspace_files.Tree, name))

    def paused(self, read, token, member, limit, change):
        """Runs `read` in its own thread, pauses it in its slow step, does `change`, lets it go on. -> its result or error."""
        step, call = self.READS[read]
        self.armed, out = step, {}
        self.at.clear(), self.go.clear()

        def reader():
            try:
                out["result"] = call(self.gate, token, member, limit)
            except ChangesError as error:
                out["error"] = error
        thread = threading.Thread(target=reader, name="reader")
        thread.start()
        self.assertTrue(self.at.wait(HANG), f"{read} never reached {step}")
        try:
            change()
        finally:
            self.go.set()
            thread.join(HANG)
        self.assertFalse(thread.is_alive(), f"{read} hung")
        return out

    def refused(self, out, read, why):
        self.assertNotIn("result", out, f"{read}: answered after {why}")
        self.assertEqual(out["error"].status, 403, f"{read}: {out['error']}")

    def answered(self, out, read, why):
        self.assertIn("result", out, f"{read}: refused after {why}: {out.get('error')}")

    def full(self, token, member):
        self.gate.grant(token, member, dict.fromkeys(("read", "create", "modify"), True))

    def test_revoke_and_revoke_regrant(self):
        token = self.tokens["c1"]
        for read in self.READS:
            with self.subTest(read=read):
                self.full(token, "m9")
                self.answered(self.paused(read, token, "m9", ((), ()), lambda: None), read, "nothing")
                self.refused(self.paused(read, token, "m9", ((), ()), lambda: self.gate.revoke(token, "m9")), read, "revoke")
                self.full(token, "m9")
                self.refused(self.paused(read, token, "m9", ((), ()), lambda: (self.gate.revoke(token, "m9"), self.full(token, "m9"))),
                             read, "revoke + the same grant again")
                self.answered(self.paused(read, token, "m9", ((), ()), lambda: None), read, "a fresh request")

    def test_untag_and_untag_retag(self):
        for read in self.READS:
            for member in ("m9", None):  # a member, and the owner (whose rights hold only where it is tagged)
                with self.subTest(read=read, member=member):
                    token = self.tokens["c1"]
                    if member:
                        self.full(token, member)
                    untag = lambda: workspaces.untag(self.own, "c1")
                    self.refused(self.paused(read, token, member, ((), ()), untag), read, "untag")
                    asyncio.run(workspaces.tag(self.own, "c1"))
                    if member:
                        self.full(token, member)
                    again = lambda: (workspaces.untag(self.own, "c1"), asyncio.run(workspaces.tag(self.own, "c1")),
                                     member and self.full(token, member))
                    self.refused(self.paused(read, token, member, ((), ()), again), read, "untag + tag again")
                    self.answered(self.paused(read, token, member, ((), ()), lambda: None), read, "a fresh request")

    def test_live_ticket_holds_only_while_this_members_access_does(self):
        """A live window's ticket (MC19): still() and live_save(ticket=) refuse after a revoke, a revoke plus the same
        grant, an untag plus a quick re-tag, another folder; another member's change leaves it equal."""
        from wingsdesk.server.workspace_gate import ChangesError
        token = self.tokens["c1"]
        root = str(self.base / "p")

        def fresh():
            self.full(token, "m9")
            text, rights, ticket = self.gate.live_open(token, "m9", "README.md", ticket=True)
            self.assertTrue(rights["modify"] and self.gate.still(ticket))
            return text, ticket

        def save(text, ticket):
            return self.gate.live_save(token, "README.md", text, text + "x\n", ["m9"], root=root, ticket=ticket)

        changes = {
            "revoke": lambda: self.gate.revoke(token, "m9"),
            "revoke + the same grant": lambda: (self.gate.revoke(token, "m9"), self.full(token, "m9")),
            "untag + quick re-tag": lambda: (workspaces.untag(self.own, "c1"), asyncio.run(workspaces.tag(self.own, "c1")),
                                             self.full(token, "m9")),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                text, ticket = fresh()
                change()
                self.assertFalse(self.gate.still(ticket), name)
                with self.assertRaises(ChangesError) as caught:
                    save(text, ticket)
                self.assertEqual(caught.exception.status, 403)
                self.assertEqual((self.base / "p" / "README.md").read_text(), text, "nothing written")
        with self.subTest(change="another member"):
            text, ticket = fresh()
            self.full(token, "m8")
            self.gate.grant(token, "m7", {"read": True})
            self.gate.revoke(token, "m8")
            self.assertTrue(self.gate.still(ticket), "another member's rights are not this window's")
            self.assertTrue(save(text, ticket))
        with self.subTest(change="ticket() later, and of another link"):
            ticket, rights = self.gate.ticket(token, "m9")
            self.assertTrue(rights["modify"] and self.gate.still(ticket))
            other = self.tokens["c2"]
            text = self.gate.live_text(other, "README.md")[0]
            with self.assertRaises(ChangesError):
                self.gate.live_save(other, "README.md", text, text + "y\n", ["m9"], ticket=ticket)
            self.assertFalse(self.gate.still(("nope", ticket[1])))
            self.assertFalse(self.gate.still(None))
        with self.subTest(change="another folder"):
            text, ticket = fresh()
            pick = workspaces.pick(self.data, self.base / "q")["pick"]
            asyncio.run(overview.own_link(self.own, overview.OwnFolder(folder=pick)))
            self.assertFalse(self.gate.still(ticket))

    def test_tag_aba_through_every_setter(self):
        """Untag + tag again through workspaces.set_off (the one writer, MC1) alone, inside a caller's transaction, and
        through the team path (workspace_teams.set_off): the owner's paused read is refused each time (workspaces.epoch),
        a fresh one is answered."""
        from wingsdesk.server import workspace_teams
        token = self.tokens["c1"]

        def in_transaction(off):
            with workspaces.closing(workspaces.database(self.data)) as db, db:
                workspaces.set_off(token, off, db=db)
        ways = {"set_off": lambda: (workspaces.set_off(token, True), workspaces.set_off(token, False)),
                "set_off with db": lambda: (in_transaction(True), in_transaction(False)),
                "team set_off": lambda: (workspace_teams.set_off(token, True), workspace_teams.set_off(token, False))}
        for way, change in ways.items():
            for read in ("folders", "read", "find", "search", "changed"):
                with self.subTest(way=way, read=read):
                    self.refused(self.paused(read, token, None, ((), ()), change), read, f"untag + tag via {way}")
                    self.answered(self.paused(read, token, None, ((), ()), lambda: None), read, "a fresh request")

    def test_live_save_never_writes_into_a_new_folder(self):
        """MC2's window: the folder changes between reading the shared text and saving it. The save names the folder the
        text belongs to and is refused; neither folder is written. A folder change asked DURING the save waits for it."""
        token = self.tokens["c0"]
        old_root = str(workspaces.root(self.config, token))
        text, _ = self.gate.live_text(token, "README.md")
        new_text = (self.base / "q" / "README.md").read_text()
        overview._tagging = asyncio.Lock()
        asyncio.run(overview.own_link(self.own, overview.OwnFolder(folder=workspaces.pick(self.data, self.base / "q")["pick"])))
        with self.assertRaises(ChangesError) as caught:
            self.gate.live_save(token, "README.md", text, text + "lost?\n", ["owner"], old_root)
        self.assertEqual((caught.exception.status, str(caught.exception)), (409, self.gate.MOVED))
        self.assertEqual((self.base / "q" / "README.md").read_text(), new_text, "nothing written into the new folder")
        self.assertEqual((self.base / "p" / "README.md").read_text(), text, "nor into the old one")
        # the same text read from the new folder saves there
        text, _ = self.gate.live_text(token, "README.md")
        self.assertTrue(self.gate.live_save(token, "README.md", text, text + "ok\n", ["owner"], str(self.base / "q")))
        # a folder change that comes while a save is writing waits for it: the save lands in the folder it checked
        self.armed = "snapshot"
        moved = {}

        def save():
            t, _ = self.gate.live_text(token, "README.md")
            threading.current_thread().name = "reader"
            moved["saved"] = self.gate.live_save(token, "README.md", t, t + "during\n", ["owner"], str(self.base / "q"))
        self.at.clear(), self.go.clear()
        thread = threading.Thread(target=save)
        thread.start()
        self.assertTrue(self.at.wait(HANG))
        mover = threading.Thread(target=lambda: moved.setdefault("moved", asyncio.run(overview.own_link(
            self.own, overview.OwnFolder(folder=workspaces.pick(self.data, self.base / "p")["pick"])))))
        mover.start()
        time.sleep(.3)
        self.assertNotIn("moved", moved, "the folder changed while the save held the write lock")
        self.go.set()
        thread.join(HANG), mover.join(HANG)
        self.assertTrue(moved.get("saved"))
        self.assertTrue((self.base / "q" / "README.md").read_text().endswith("during\n"))
        self.assertEqual(str(workspaces.root(self.config, token)), str(self.base / "p"))

    def test_shared_run_each_caller_rechecks_its_own_ticket(self):
        """Single flight (MC4): two members ask the same search/find/names at once and share one run. The grant of one
        of them is revoked during the run: that one is refused, the other gets the answer."""
        token = self.tokens["c1"]
        calls = {"find": lambda m: self.gate.find(token, m, "f1"), "names": lambda m: self.gate.names(token, m),
                 "search": lambda m: self.gate.search(token, m, "needle")}
        for read, call in calls.items():
            with self.subTest(read=read):
                for m in ("m9", "m8"):
                    self.full(token, m)
                self.armed, out = "everything", {}
                self.at.clear(), self.go.clear()

                def run(m):
                    try:
                        out[m] = call(m)
                    except ChangesError as error:
                        out[m] = error
                first = threading.Thread(target=run, args=("m9",), name="reader")
                first.start()
                self.assertTrue(self.at.wait(HANG))
                second = threading.Thread(target=run, args=("m8",), name="second")
                second.start()
                time.sleep(.2)  # it joins the run that waits
                self.gate.revoke(token, "m9")
                self.go.set()
                first.join(HANG), second.join(HANG)
                self.assertIsInstance(out["m9"], ChangesError, f"{read}: m9 got the shared answer after revoke")
                self.assertEqual(out["m9"].status, 403)
                self.assertIsInstance(out["m8"], dict, f"{read}: m8 refused: {out['m8']}")

    def test_kept_rechecks_after_its_second_session(self):
        """kept() checks the member's rights, then reads the version (versions/version_text) in a second session as the
        owner. A revoke between the two: refused, also for the list of versions."""
        from wingsdesk.server import workspace_gate
        token = self.tokens["c1"]
        text, _ = self.gate.live_text(token, "README.md")
        self.gate.live_save(token, "README.md", text, text + "v2\n", ["owner"])
        key = self.gate.versions(token, "README.md")[0]["id"]
        for name, args in (("version_text", (key,)), ("versions", ())):
            with self.subTest(step=name):
                self.full(token, "m9")
                real = getattr(workspace_gate.Gate, name)

                def between(gate, *a, **k):
                    self.gate.revoke(token, "m9")  # right between the two sessions
                    return real(gate, *a, **k)
                with patch.object(workspace_gate.Gate, name, between):
                    with self.assertRaises(ChangesError) as caught:
                        self.gate.kept(token, "m9", "README.md", *args)
                self.assertEqual(caught.exception.status, 403)
                self.full(token, "m9")
                self.assertTrue(self.gate.kept(token, "m9", "README.md", *args)["kept"], "a fresh request")

    def test_a_crowd_of_identical_searches_delays_nobody(self):
        """300 members ask the same search at once (one shared run, slow Git). An unrelated gate call through the loop's
        threads (rights, a read) never waits for a search: searches have their own threads (offload). Waiting behind the
        crowd costs at least one search (SLOW); the same calls without the crowd, measured first in this run, are the
        baseline, so a busy computer is not taken for a wait."""
        from wingsdesk.server import workspace_files
        token = self.tokens["c1"]
        for m in range(300):
            self.gate.grant(token, f"u{m}", {"read": True})
        real = workspace_files.Tree.everything
        SLOW = 1.0

        def slow(tree, *a, **k):
            time.sleep(SLOW)
            return real(tree, *a, **k)

        async def run():
            stop, worst = asyncio.Event(), []

            async def unrelated(times):
                while not stop.is_set():
                    at = time.monotonic()
                    await asyncio.to_thread(self.gate.may, self.tokens["c2"], "m1")
                    await asyncio.to_thread(self.gate.read, self.tokens["c0"], None, "README.md")
                    times.append(time.monotonic() - at)
                    await asyncio.sleep(.02)
            alone = []
            probe = asyncio.create_task(unrelated(alone))
            await asyncio.sleep(SLOW)
            stop.set()
            await probe
            stop.clear()
            probe = asyncio.create_task(unrelated(worst))
            got = await asyncio.wait_for(asyncio.gather(*(self.gate.offload(self.gate.search, token, f"u{m}", "needle")
                                                          for m in range(300)), return_exceptions=True), HANG * 12)
            self.assertTrue(all(isinstance(g, dict) for g in got), [g for g in got if not isinstance(g, dict)][:3])
            stop.set()
            await probe
            return alone, worst
        with patch.object(workspace_files.Tree, "everything", slow):
            alone, worst = asyncio.run(run())
        self.assertGreater(len(alone), 5)
        self.assertGreater(len(worst), 5)
        self.assertLess(max(worst), max(alone) + SLOW / 2,
                        f"an unrelated call waited {max(worst):.3f}s behind the crowd (alone: {max(alone):.3f}s)")

    def test_untag_is_not_told_as_a_folder_move_and_stays_history(self):
        """MC10: untag + tag again ended ben's grant through gate_left, and Gate.moved() told it as "the owner changed the
        folder"; leave() then deleted the record. Now: why="removed" for untag, a plain move for a real folder change, and
        the untag record stays (marked told)."""
        token = self.tokens["c1"]
        self.full(token, "ben")
        workspaces.untag(self.own, "c1")
        asyncio.run(workspaces.tag(self.own, "c1"))
        told = self.gate.moved(token)
        self.assertEqual([(m["member"], m.get("why"), m["still"]) for m in told if m["member"] == "ben"], [("ben", "removed", False)])
        self.gate.leave(token, "ben")
        with workspaces.closing(workspaces.database(self.data)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM gate_left WHERE link=? AND member='ben'", (token,)).fetchone()[0], 1,
                             "the untag record is history: kept")
            self.assertEqual(db.execute("SELECT told FROM gate_untagged WHERE link=? AND member='ben'", (token,)).fetchone()[0], 1)
        self.assertNotIn("ben", [m["member"] for m in self.gate.moved(token)], "told once")
        # a real folder move is still told as one, and its record goes once told
        self.full(token, "carl")
        overview._tagging = asyncio.Lock()
        asyncio.run(overview.own_link(self.own, overview.OwnFolder(folder=workspaces.pick(self.data, self.base / "q")["pick"])))
        moved = [m for m in self.gate.moved(token) if m["member"] == "carl"]
        self.assertEqual([(m["member"], m.get("why")) for m in moved], [("carl", None)])
        self.gate.leave(token, "carl")
        self.assertNotIn("carl", [m["member"] for m in self.gate.moved(token)])

    def test_a_cancelled_waiter_never_ends_the_shared_run(self):
        """A caller that gives up (timeout, closed page) while it waits for a shared run: only its own await ends. The
        run goes on for the leader and the other waiters, and the gate stays usable."""
        from wingsdesk.server import workspace_files
        token = self.tokens["c1"]
        for m in ("m7", "m8", "m9"):
            self.full(token, m)
        real = workspace_files.Tree.everything

        def slow(tree, *a, **k):
            time.sleep(.6)
            return real(tree, *a, **k)

        async def run():
            calls = [asyncio.ensure_future(self.gate.offload(self.gate.search, token, m, "needle")) for m in ("m7", "m8", "m9")]
            await asyncio.sleep(.2)  # all three in: m7 leads, m8 and m9 wait for its run
            calls[1].cancel()
            with self.assertRaises(asyncio.CancelledError):
                await calls[1]
            done = await asyncio.wait_for(asyncio.gather(calls[0], calls[2]), HANG)
            self.assertTrue(all(d["files"] for d in done), "the others got the shared answer")
            again = await asyncio.wait_for(self.gate.offload(self.gate.search, token, "m8", "needle"), HANG)
            self.assertTrue(again["files"], "the one that gave up can ask again")
        with patch.object(workspace_files.Tree, "everything", slow):
            asyncio.run(run())

    def test_folder_move_refuses(self):
        token = self.tokens["c1"]
        self.full(token, "m9")
        move = lambda: asyncio.run(overview.own_link(self.own, overview.OwnFolder(folder=workspaces.pick(self.data, self.base / "q")["pick"])))
        overview._tagging = asyncio.Lock()
        for read in ("folders", "read", "find"):
            with self.subTest(read=read):
                self.refused(self.paused(read, token, None, ((), ()), move), read, "the folder moved")
                move = lambda: asyncio.run(overview.own_link(self.own, overview.OwnFolder(
                    folder=workspaces.pick(self.data, self.base / ("p" if workspaces.root(self.config, token).name == "q" else "q"))["pick"])))

    def test_delegated_read_counts_everyone_and_nothing_else(self):
        token, other = self.tokens["c1"], self.tokens["c2"]
        limit = (("m8",), ("m7",))  # m9's agent works for m8, and m7 reads along
        for read in ("folders", "find", "read", "search"):
            with self.subTest(read=read):
                for m in ("m9", "m8", "m7"):
                    self.full(token, m)
                    self.full(other, m)
                self.answered(self.paused(read, token, "m9", limit, lambda: self.full(other, "m9")), read, "a grant in another channel")
                self.answered(self.paused(read, token, "m9", limit, lambda: self.full(token, "m5")), read, "another member's grant")
                self.refused(self.paused(read, token, "m9", limit, lambda: self.full(token, "m9")), read, "the requester's grant alone")
                self.refused(self.paused(read, token, "m9", limit, lambda: self.full(token, "m8")), read, "the agent owner's grant alone")
                self.refused(self.paused(read, token, "m9", limit, lambda: self.full(token, "m7")), read, "the reader-along's grant alone")
                self.answered(self.paused(read, token, "m9", limit, lambda: None), read, "a fresh request")

    def test_a_paused_read_holds_up_nobody(self):
        """While a read waits in Git, grants, saves, tags and lists go on at once (no lock held by a read)."""
        token = self.tokens["c1"]
        self.full(token, "m9")
        overview._tagging = asyncio.Lock()

        def others():
            at = time.monotonic()
            self.gate.grant(self.tokens["c2"], "m3", {"read": True})
            text, _ = self.gate.live_text(self.tokens["c0"], "README.md")
            self.gate.live_save(self.tokens["c0"], "README.md", text, text + "y\n", ["owner"])
            workspaces.untag(self.own, "c2")
            asyncio.run(workspaces.tag(self.own, "c2"))
            workspaces.local(self.config, "c0")
            self.assertLess(time.monotonic() - at, 1.0, "something waited for the paused read")
        for read in self.READS:
            with self.subTest(read=read):
                self.paused(read, token, "m9", ((), ()), others)


class LiveWindows(Storm):
    """MC19: every open window asks live_still every few seconds. 300 windows on one file: one `git check-ignore` per
    interval, while each window's own rights are still checked each time (a revoke shows at once)."""

    def test_three_hundred_windows_one_check(self):
        from wingsdesk.server import workspace_files
        self.build(2)
        token = self.tokens["c1"]
        for m in range(300):
            self.gate.grant(token, f"w{m}", {"read": True})
        real, asked = workspace_files.ignored, []

        def counting(root, paths, **kw):
            asked.append(tuple(paths))
            return real(root, paths, **kw)
        with patch.object(workspace_files, "ignored", counting):
            def window(m):
                rights, shared = self.gate.live_still(token, f"w{m}", "src/f1.py")
                return rights["read"], shared
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(16) as pool:
                got = list(pool.map(window, range(300)))
            self.assertTrue(all(r and s == {"src/f1.py"} for r, s in got))
            self.assertLessEqual(len(asked), 1, f"{len(asked)} git check-ignore for 300 windows")
            # the rights are still per window and at once
            self.gate.revoke(token, "w7")
            self.assertFalse(self.gate.live_still(token, "w7", "src/f1.py")[0]["read"])
            self.assertTrue(self.gate.live_still(token, "w8", "src/f1.py")[0]["read"])
            # a new .gitignore is seen at once
            time.sleep(.01)
            (self.base / "p" / "src" / ".gitignore").write_text("f1.py\n")
            self.assertEqual(self.gate.live_still(token, "w8", "src/f1.py")[1], set(), "now ignored by Git")
            self.assertEqual(len(asked), 2)


class WriterTurns(Storm):
    """workspaces.Links: the writers of this process take turns (no polling). A thread that has the turn and opens a
    second connection is not held up by itself; a connection closed, or dropped, without a commit gives the turn back;
    one held too long is logged."""

    def write(self, db):
        db.execute("INSERT INTO picks(token,folder) VALUES(?,?)", (os.urandom(8).hex(), "/x"))

    def other_writer(self):
        took = []

        def run():
            at = time.monotonic()
            with workspaces.closing(workspaces.database(self.data)) as db, db:
                self.write(db)
            took.append(time.monotonic() - at)
        thread = threading.Thread(target=run)
        thread.start()
        return thread, took

    def test_waits_its_turn_without_polling(self):
        self.build(1)
        db = workspaces.database(self.data)
        db.execute("BEGIN IMMEDIATE")
        thread, took = self.other_writer()
        time.sleep(.5)
        self.assertFalse(took, "waits while another connection writes")
        db.commit()
        thread.join(HANG)
        self.assertTrue(took and .4 < took[0] < 1.5, took)
        db.close()

    def test_same_thread_second_connection_is_not_held_by_itself(self):
        self.build(1)
        with workspaces.closing(workspaces.database(self.data)) as outer:
            outer.execute("BEGIN IMMEDIATE")
            at = time.monotonic()
            self.assertTrue(workspaces._turns.acquire(), "the thread that has the turn gets it again at once")
            workspaces._turns.release()
            self.assertLess(time.monotonic() - at, .1)
            with workspaces.closing(workspaces.database(self.data)) as inner:  # a read of a second connection: fine
                self.assertIsNotNone(inner.execute("SELECT count(*) FROM links").fetchone())
            outer.rollback()
        self.assertIsNone(workspaces._turns.owner)

    def test_a_connection_closed_or_dropped_without_commit_gives_the_turn_back(self):
        import gc
        self.build(1)
        for way in ("close",):
            with self.subTest(way=way):
                db = workspaces.database(self.data)
                db.execute("BEGIN IMMEDIATE")
                self.write(db)
                if way == "close":
                    db.close()
                else:
                    import weakref
                    gone = weakref.ref(db)
                    del db
                    gc.collect()
                    self.assertIsNone(gone(), "a dropped connection is freed (and its transaction ends)")
                thread, took = self.other_writer()
                thread.join(HANG)
                self.assertTrue(took and took[0] < 1, took)
                self.assertIsNone(workspaces._turns.owner)

    def test_the_queue_always_advances(self):
        """Codex/MC7: every way a writer ends gives the next one its turn at once: commit, rollback, a BEGIN that fails,
        close() in the middle of a transaction, an exception inside `with db:`."""
        self.build(1)

        def rollback(db):
            db.rollback()

        def close(db):
            db.close()

        def exception(db):
            with self.assertRaises(ZeroDivisionError):
                with db:
                    self.write(db)
                    1 / 0

        def begin_fails(db):
            db.rollback()
            with self.assertRaises(sqlite3.OperationalError):  # takes the turn, fails in SQLite, gives it back
                db.execute("BEGIN IMMEDIATE TRANSACTION a b c")

        for name, end in (("commit", lambda db: db.commit()), ("rollback", rollback), ("close", close),
                          ("exception in with", exception), ("BEGIN that fails", begin_fails)):
            with self.subTest(end=name):
                db = workspaces.database(self.data)
                db.execute("BEGIN IMMEDIATE")
                self.write(db)
                waiting = [self.other_writer() for _ in range(3)]
                time.sleep(.2)
                self.assertFalse(any(took for _t, took in waiting), "the others wait")
                at = time.monotonic()
                end(db)
                for thread, took in waiting:
                    thread.join(HANG)
                    self.assertTrue(took, name)
                self.assertLess(time.monotonic() - at, .5, f"{name}: the next writers went on at once")
                self.assertIsNone(workspaces._turns.owner)
                db.close()

    def test_a_long_turn_is_logged(self):
        turns = workspaces.Turns(wait=.2, long=.05)
        self.assertTrue(turns.acquire())
        time.sleep(.1)
        late = []
        threading.Thread(target=lambda: late.append(turns.acquire())).start()
        time.sleep(.4)
        self.assertEqual(late, [False], "after `wait` a writer goes on to SQLite's own wait")
        with self.assertLogs("wingsdesk.server.workspaces", "WARNING") as logged:
            turns.release()
        self.assertIn("held", logged.output[0])


class ChannelDelete(Storm):
    """Deleting a channel writes the workspace database (and every store's file). With another writer holding the
    database, the delete waits for it in a thread: the loop keeps answering (lag under 50 ms)."""

    def test_a_busy_database_never_leaves_the_deleted_channels_access_behind(self):
        """MC1: a "database is locked" in delete_files is tried again; busy to the end it is logged as an error and
        tidy() at the next start removes the links (and with them the grants) of the gone channel."""
        from wingsdesk.server import channels, reviews
        self.build(3)
        self.gate.grant(self.tokens["c1"], "m5", {"read": True})
        self.gate.grant(self.tokens["c2"], "m5", {"read": True})
        real, calls = workspaces.delete_channel, []

        def busy(times):
            def delete(config, name):
                calls.append(name)
                if len(calls) <= times:
                    raise sqlite3.OperationalError("database is locked")
                return real(config, name)
            return delete
        with patch.object(reviews, "delete_channel", lambda *a: None):
            with patch.object(workspaces, "delete_channel", busy(2)):  # busy twice, then free: done
                channels._files("delete_channel", "c1", sleep=lambda s: None)
            self.assertEqual(calls, ["c1"] * 3)
            self.assertIsNone(workspaces.token_in(self.own, "c1"))
            with self.assertRaises(ChangesError):  # the link is gone, and nobody gets in through it
                self.gate.allowed(self.tokens["c1"], "m5")
            calls.clear()
            with patch.object(workspaces, "delete_channel", busy(99)):  # busy to the end: logged, not silent
                with self.assertLogs("wingsdesk.server.channels", "ERROR") as logged:
                    channels._files("delete_channel", "c2", sleep=lambda s: None)
            self.assertIn("finished at the next start", logged.output[0])
            self.assertIsNotNone(workspaces.token_in(self.own, "c2"), "left behind for now")
            self.settings["channels"].remove("c2")
            empty = SimpleNamespace(list_all=lambda: [], delete_channel=lambda n: None)
            from wingsdesk.server import settings
            with patch.object(state, "jobs", empty, create=True), patch.object(state, "schedules", empty, create=True), \
                    patch.object(state, "session_store", empty, create=True), \
                    patch.object(state, "store", SimpleNamespace(get_recent=lambda n, channel=None: []), create=True):
                with patch.object(settings, "loaded", False):  # settings.json missing or damaged at this start
                    keep = list(self.settings["channels"])
                    self.settings["channels"][:] = ["general"]  # the list guessed from messages: c0, c1 look gone
                    channels.tidy()
                    self.settings["channels"][:] = keep
                self.assertIn("c2", workspaces.local_channels(self.config), "nothing deleted on a guessed channel list")
                self.assertIsNotNone(workspaces.token_in(self.own, "c0"))
                with patch.object(settings, "loaded", True):
                    channels.tidy()
            with self.assertRaises(ChangesError):
                self.gate.allowed(self.tokens["c2"], "m5")
            self.assertNotIn("c2", workspaces.local_channels(self.config))
            self.assertIn("c0", workspaces.local_channels(self.config), "a channel that exists stays")
            self.assertIsNotNone(workspaces.token_in(self.own, "c0"))

    def test_a_busy_database_never_takes_the_renamed_channels_access_away(self):
        """Busy through all tries of a rename: the next start takes the links, and with them the grants, to the new name."""
        from wingsdesk.server import channels, reviews, settings
        self.build(3)
        self.gate.grant(self.tokens["c1"], "m5", {"read": True})
        names = self.settings["channels"]
        names[names.index("c1")] = "new"
        stores = ("store", "jobs", "rules", "skills", "expectations", "session_store", "schedules", "summaries", "router", "session_engine", "sharing")
        with patch.multiple(state, create=True, **dict.fromkeys(stores)), patch.object(channels, "RETRY", (0, 0)):
            with patch.object(workspaces, "rename_channel", side_effect=sqlite3.OperationalError("database is locked")), \
                    patch.object(reviews, "rename_channel", lambda *a: None), self.assertLogs("wingsdesk.server.channels", "ERROR"):
                channels.rename("c1", "new")
            self.assertIsNone(workspaces.token_in(self.own, "new"), "left behind for now")
            empty = SimpleNamespace(list_all=lambda: [], delete_channel=lambda n: None, get_recent=lambda n, channel=None: [])
            with patch.multiple(state, create=True, **dict.fromkeys(("store", "jobs", "schedules", "session_store"), empty)), \
                    patch.object(settings, "loaded", True), patch.object(settings, "_save_settings", lambda: None):
                channels.tidy()
        self.assertEqual(workspaces.token_in(self.own, "new"), self.tokens["c1"], "the same link")
        self.gate.allowed(self.tokens["c1"], "m5")
        self.assertIsNone(workspaces.token_in(self.own, "c1"))
        self.assertEqual(state.room_settings.get("moving", {}), {})

    def test_the_loop_keeps_answering_while_a_delete_waits_for_a_writer(self):
        from pathlib import Path as P
        from wingsdesk.server import channels, channel_agents, mcp_bridge
        from wingsdesk.server.routes import ws
        self.build(3)
        self.assertIn("await channels.remove(name)", P(ws.__file__).read_text(), "ws.py channel_delete deletes it with")
        stores = ("store", "jobs", "rules", "skills", "expectations", "session_store", "schedules", "summaries", "router")
        for key in stores:
            change = patch.object(state, key, None, create=True)
            change.start()
            self.addCleanup(change.stop)
        for target, name in ((channel_agents, "delete_channel"), (mcp_bridge, "migrate_cursors_delete")):
            change = patch.object(target, name, lambda *a: None)
            change.start()
            self.addCleanup(change.stop)
        held, release = threading.Event(), threading.Event()

        def writer():  # another part of the app holds the write lock for a while
            with workspaces.closing(workspaces.database(self.data)) as db:
                db.execute("BEGIN IMMEDIATE")
                held.set()
                release.wait(HANG)
                db.rollback()
        threading.Thread(target=writer, daemon=True).start()
        self.assertTrue(held.wait(HANG))

        async def run():
            lag, stop = [], asyncio.Event()

            async def watchdog():
                while not stop.is_set():
                    at = time.monotonic()
                    await asyncio.sleep(.01)
                    lag.append(time.monotonic() - at - .01)
            dog = asyncio.create_task(watchdog())
            asyncio.get_running_loop().call_later(1.0, release.set)  # the writer finishes after a second
            at = time.monotonic()
            with patch.object(state, "room_settings", {"channels": ["general", "c2"]}), patch.object(state, "session_engine", None, create=True):
                await channels.remove("c2")  # as ws.py channel_delete does
            took = time.monotonic() - at
            stop.set()
            await dog
            return took, max(lag)
        took, worst = asyncio.run(run())
        self.assertGreater(took, .8, "the delete did wait for the writer")
        self.assertLess(worst, .05, f"the loop stood still for {worst:.3f}s")
        self.assertIsNone(workspaces.token_in(self.own, "c2"), "the channel's link is gone")


class Everything(Storm):
    """All paths at once, 2, 10 and 50 channels."""

    def test_two_channels(self):
        self.check(self.storm(2))

    def test_ten_channels(self):
        self.check(self.storm(10))

    def test_fifty_channels(self):
        self.check(self.storm(50))


if __name__ == "__main__":
    unittest.main()
