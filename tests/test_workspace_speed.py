"""Speed of the workspace lists with many channels (MC11): the shared causes, each with its own test.

1. database(): the tables are made once per file, not at every opening; a replaced file gets them again.
2. decorate(): reads only the links of its own channel (it read every name of every channel: N x N for "All workspaces").
3. local_all(): all private channels in one opening; the same rows as local() one by one.
4. own_rows(): all groups in one opening.
5. GET /api/workspaces/elsewhere: one opening for all private channels, off the event loop; same answer as before.
6. untag_many(): a PUT that takes a workspace out of many private channels does it in one transaction.
(7. _broadcast() is MC7's, with its own test.) Folded into MC1's patch: the batch functions are MC1's change_private.
"""
import asyncio
import sqlite3
import time
import unittest
from unittest.mock import patch

from wingsdesk.server import workspaces
from tests.test_workspace_own import Base


class Opened:
    """Counts the openings of workspaces.sqlite3 and the table scripts run on it."""
    def __init__(self, test):
        self.connects = self.scripts = 0
        real_connect, real_make = sqlite3.connect, workspaces.make_tables

        def connect(path, *a, **k):
            if str(path).endswith("workspaces.sqlite3"):
                self.connects += 1
            return real_connect(path, *a, **k)

        def make(db, script):
            self.scripts += 1
            return real_make(db, script)
        for target, key, value in ((workspaces.sqlite3, "connect", connect), (workspaces, "make_tables", make)):
            p = patch.object(target, key, value)
            p.start()
            test.addCleanup(p.stop)


class Setup(Base):
    def many(self, count, shared=False):
        self.settings["channels"][:] = ["general", "a", "b", *(f"c{i}" for i in range(count))]
        if shared:
            self.create("general", "shop", "shop")
        for i in range(count):
            if shared:
                own = self.row("general", "shop")["own_id"]
                asyncio.run(workspaces.tag(own, f"c{i}"))
            else:
                self.create(f"c{i}", f"w{i}", f"p{i}")


class Many(Setup):
    def test_tables_are_made_once_per_file(self):
        workspaces.database(self.data).close()
        opened = Opened(self)
        for _ in range(20):
            workspaces.database(self.data).close()
        self.assertEqual(opened.scripts, 0)
        # another part of the app adds a table: the version changes and the script runs once more, then not again
        with workspaces.closing(workspaces.database(self.data)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS extra(x)")
        workspaces.database(self.data).close()
        workspaces.database(self.data).close()
        self.assertEqual(opened.scripts, 1)

    def test_a_replaced_file_gets_its_tables_again(self):
        self.create("a", "shop", "p")
        (self.data / "workspaces.sqlite3").unlink()
        sqlite3.connect(self.data / "workspaces.sqlite3").close()  # empty, perhaps on the same inode
        with workspaces.closing(workspaces.database(self.data)) as db:
            tables = {n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({"links", "link_names", "picks", "own_links"}, tables)
        self.assertEqual(workspaces.local(self.config, "a"), [])

    def test_decorate_reads_only_its_own_channel(self):
        self.create("a", "shop", "p")
        self.create("b", "lib", "q")
        with workspaces.closing(workspaces.database(self.data)) as db, db:
            seen = []
            db.set_trace_callback(seen.append)
            rows = workspaces._decorate(db, "local:a", workspaces.catalog(db, "a"))
        self.assertEqual([r["name"] for r in rows], ["shop"])
        unscoped = [q for q in seen if ("link_names" in q or "own_links" in q) and q.lstrip().upper().startswith("SELECT")
                    and "scope=" not in q and "own=" not in q and "NOT IN" not in q and "json_each" not in q and "sqlite_master" not in q]
        self.assertEqual(unscoped, [], "a whole-table read per channel makes many channels N x N")

    def test_local_all_is_local_one_by_one_in_one_opening(self):
        self.many(30)
        self.create("a", "solo", "s")
        names = list(self.settings["channels"]) + ["a", "nothing"]
        single = {c: workspaces.local(self.config, c) for c in names}
        opened = Opened(self)
        batch = workspaces.local_all(self.config, names)
        self.assertEqual(batch, single)
        self.assertLessEqual(opened.connects, 1)  # one opening at most: an idle one of this thread is used again (workspaces.POOL)

    def test_local_all_with_one_workspace_in_many_channels(self):
        self.many(40, shared=True)
        names = list(self.settings["channels"])
        single = {c: workspaces.local(self.config, c) for c in names}
        self.assertEqual(workspaces.local_all(self.config, names), single)
        own = single["general"][0]["own_id"]
        self.assertTrue(all(rows[0]["own_id"] == own and rows[0]["channel_count"] == 41 and len(rows[0]["channels"]) == workspaces.SHOWN for c, rows in single.items() if c not in ("a", "b")))

    def test_untagged_stay_hidden_in_the_batch(self):
        self.many(3, shared=True)
        own = self.row("general", "shop")["own_id"]
        workspaces.untag(own, "c1")
        batch = workspaces.local_all(self.config, ["general", "c0", "c1", "c2"])
        self.assertEqual(batch["c1"], [])
        self.assertEqual(len(batch["c0"]), 1)

    def test_own_rows_in_one_opening(self):
        for i in range(15):
            self.create(f"c{i}" if f"c{i}" in self.settings["channels"] else "a", f"w{i}", f"p{i}")
        before = workspaces.own_rows(self.data)
        opened = Opened(self)
        self.assertEqual(workspaces.own_rows(self.data), before)
        self.assertLessEqual(opened.connects, 1)  # one opening at most: an idle one of this thread is used again (workspaces.POOL)
        self.assertEqual(len(before), 15)

    def test_many_channels_stay_fast(self):
        self.many(300)
        names = list(self.settings["channels"])
        workspaces.local_all(self.config, names)
        t = time.perf_counter()
        batch = workspaces.local_all(self.config, names)
        took = time.perf_counter() - t
        self.assertEqual(sum(len(r) for r in batch.values()), 300)
        self.assertLess(took, 1.0, f"300 channels took {took:.2f} s")  # about 0.03 s here; one by one before: about 0.6 s


class Elsewhere(Setup):
    def test_same_answer_one_opening_and_off_the_loop(self):
        from wingsdesk.server.routes import overview
        self.many(20)
        self.create("general", "home", "h")
        expected = []
        for c in self.settings["channels"]:
            if c != "c3":
                expected += [dict(r, channel=c) for r in workspaces.local(self.config, c)]
        loop_threads = []
        real = workspaces.local_all

        def spy(*a):
            import threading
            loop_threads.append(threading.current_thread() is threading.main_thread())
            return real(*a)
        opened = Opened(self)
        with patch.object(workspaces, "local_all", spy):
            got = asyncio.run(overview.workspace_elsewhere("c3"))["workspaces"]
        self.assertEqual(sorted(got, key=lambda r: r["id"]), sorted(expected, key=lambda r: r["id"]))
        self.assertEqual(loop_threads, [False])
        self.assertLessEqual(opened.connects, 2)  # used() and the one look; it was two for every channel

    def test_one_workspace_in_many_channels_is_listed_once(self):
        from wingsdesk.server.routes import overview
        self.many(10, shared=True)
        got = asyncio.run(overview.workspace_elsewhere("general"))["workspaces"]
        self.assertEqual(got, [])  # this channel has it already
        self.create("a", "solo", "s")
        got = asyncio.run(overview.workspace_elsewhere("a"))["workspaces"]
        self.assertEqual([r["name"] for r in got], ["shop"])


class Untagging(Setup):
    def test_untag_many_is_untag_one_by_one(self):
        self.many(6, shared=True)
        own = self.row("general", "shop")["own_id"]
        got = workspaces.untag_many(own, ["c0", "c1", "nowhere"])
        self.assertEqual([(c, bool(t), e) for c, t, e in got], [("c0", True, None), ("c1", True, None), ("nowhere", False, None)])
        self.assertEqual(workspaces.local(self.config, "c0"), [])
        self.assertEqual(len(workspaces.local(self.config, "c2")), 1)
        chips = {c["channel"]: c["off"] for c in self.row("general", "shop")["channels"]}
        self.assertTrue(chips["c0"] and chips["c1"] and not chips["c2"])

    def test_the_last_channel_stays(self):
        self.many(2, shared=True)
        own = self.row("general", "shop")["own_id"]
        got = workspaces.untag_many(own, ["general", "c0", "c1"])
        self.assertEqual([e for _, _, e in got][:2], [None, None])
        self.assertIn("last channel", got[2][2])
        self.assertEqual(len(workspaces.local(self.config, "c1")), 1)

    def test_grants_of_untagged_channels_end_in_one_opening(self):
        from wingsdesk.server.workspace_gate import Gate
        self.many(30, shared=True)
        gate = Gate(self.data)
        own = self.row("general", "shop")["own_id"]
        links = {c: workspaces.local(self.config, c)[0]["link_id"] for c in [f"c{i}" for i in range(30)]}
        for link in links.values():
            gate.grant(link, "m1", {"read": True, "review": "before"})
        opened = Opened(self)
        t = time.perf_counter()
        workspaces.untag_many(own, list(links))
        self.assertLessEqual(opened.connects, 1)  # one opening at most: an idle one of this thread is used again (workspaces.POOL)
        self.assertLess(time.perf_counter() - t, 1.0)
        self.assertTrue(all(not gate.may(link, "m1")["read"] for link in links.values()))


class Places(Setup):
    """From MC11: place() with a set and a dict, built once per list."""
    def test_place_is_the_same_with_and_without_the_lookup(self):
        from wingsdesk.server import state
        with patch.object(state, "sharing", type("H", (), {"rooms": {"team": "r1", "b": "r2"}})()):
            at = workspaces.places()
            for scope in ("local:a", "local:b", "local:gone", "host:r1", "host:r2", "host:r9", "odd:x"):
                self.assertEqual(workspaces.place(scope, at), workspaces.place(scope), scope)
            self.assertEqual(workspaces.place("local:b"), None)  # hosted now: not a private channel any more
            self.assertEqual(workspaces.place("host:r1"), ("team", "hosted"))

    def test_chips_of_a_group_in_many_channels_are_linear(self):
        self.many(400, shared=True)
        group_rows = workspaces.local(self.config, "c7")
        self.assertEqual(group_rows[0]["channel_count"], 401)
        calls = []
        real = workspaces.places
        with patch.object(workspaces, "places", lambda: calls.append(1) or real()):
            t = time.perf_counter()
            workspaces.local(self.config, "c7")
            took = time.perf_counter() - t
        self.assertLessEqual(len(calls), 2)  # once per list, not once per channel of the group
        self.assertLess(took, .5)


if __name__ == "__main__":
    unittest.main()
