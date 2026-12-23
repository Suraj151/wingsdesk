"""One summary for what waits in many channels, and access news merged into few events (suraj #4056: 100+ channels,
300+ members on one folder must not load the owner's app). Revocations are never merged or delayed."""
import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from unittest import mock
from pathlib import Path

from wingsdesk.server import workspaces
from wingsdesk.server.broadcast import Coalesce
from wingsdesk.server.workspace_access import Access
from wingsdesk.server.workspace_files import version
from wingsdesk.server.workspace_gate import Gate

SUGGEST = dict(read=True, create=True, modify=True, review="before")


def project(r):
    """The part of view() that the summary carries: what waits, without diff texts."""
    out = {}
    for w in r["workspaces"]:
        asks = [dict(a) for a in w["asks"]]
        requests = [dict(id=q["id"], member=q["member"], name=q["name"], note=q["note"], agent=q["agent"], at=q["at"],
                         files=[dict(path=f["path"], status=f["status"]) for f in q["files"]]) for q in w["requests"]]
        if asks or requests:
            out[w["id"]] = dict(id=w["id"], name=w["name"], asks=asks, requests=requests)
    return out


class Owner:
    """The owner's app: one folder, tagged in `count` hosted channels, plus an unlinked workspace in each channel."""

    def __init__(self, root, count, pending=True):
        self.data = root / "owner"
        self.data.mkdir(parents=True)
        self.folder = (root / "shop").resolve()
        self.folder.mkdir(exist_ok=True)
        (self.folder / "a.txt").write_text("one\n")
        self.channels = [f"c{i}" for i in range(count)]
        self.people = {c: {"owner": "maya", "b": "ben", **({"c": "carol"} if i % 2 == 0 else {})} for i, c in enumerate(self.channels)}
        self.rows, self.events, self.off = {}, [], set()
        with closing(workspaces.database(self.data)) as db, db:
            for c in self.channels:
                linked, loose = (uuid.uuid4().hex, uuid.uuid4().hex), (uuid.uuid4().hex, uuid.uuid4().hex)
                db.execute("INSERT INTO links VALUES(?,?,?,?)", (linked[0], self.scope(c), linked[1], str(self.folder)))
                db.execute("INSERT INTO links VALUES(?,?,?,NULL)", (loose[0], self.scope(c), loose[1]))
                db.executemany("INSERT INTO link_names VALUES(?,?)", [(linked[0], "shop"), (loose[0], "notes")])
                self.rows[c] = [dict(id=linked[1], name="shop", linked=True, link_id=linked[0], copies=[]),
                                dict(id=loose[1], name="notes", linked=False, link_id=loose[0], copies=[])]
        self.gate = Gate(self.data)
        self.app = Access(self.data, self.gate, self.entries, self.execute, self.who, self.announce)
        for i, c in enumerate(self.channels):
            shop, notes = self.rows[c]
            with self.app.db:  # asks: ben everywhere, carol only where she is a member, a stranger never
                self.app.db.execute("INSERT INTO asks VALUES(?,?,?,?,?)", (self.room(c), notes["id"], "b", f"hi {i}", 1000 + i))
                self.app.db.execute("INSERT INTO asks VALUES(?,?,?,?,?)", (self.room(c), shop["id"], "c", "me too", 2000 + i))
                self.app.db.execute("INSERT INTO asks VALUES(?,?,?,?,?)", (self.room(c), shop["id"], "zed", "stranger", 3000 + i))
            if pending:
                self.gate.grant(shop["link_id"], "b", SUGGEST)
                got = self.gate.submit(shop["link_id"], "b", [dict(path="a.txt", op="modify", text=f"two {i}\n", version=version("one\n"))])
                with self.app.db:
                    self.app.db.execute("INSERT INTO received VALUES(?,?,?,?,?)", (shop["link_id"], got["id"], "ref", "b", f"note {i}"))

    def scope(self, c):
        return "host:" + self.room(c)

    def room(self, c):
        return "r-" + c

    async def entries(self, c):
        return [r for r in self.rows[c] if r["link_id"] not in self.off]

    async def execute(self, c, method, path, data=None, **_):
        return [] if method == "GET" else {}

    def who(self, c):
        if c not in self.people:
            from fastapi import HTTPException
            raise HTTPException(404, "Unknown team channel")
        return self.room(c), "owner", self.people[c]

    async def announce(self, event):
        self.events.append(event)

    def summary(self, channels=None, known=None):
        return asyncio.run(self.app.summary({c: self.scope(c) for c in (channels or self.channels)}, known))

    def views(self, channels=None):
        async def go():
            return {c: project(await self.app.view(c)) for c in (channels or self.channels)}
        return asyncio.run(go())


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def check_union(self, count):
        owner = Owner(self.root / str(count), count)
        got = owner.summary()
        self.assertEqual(got["missing"], [])
        views = owner.views()
        for c in owner.channels:
            self.assertEqual({w["id"]: w for w in got["channels"][c]["workspaces"]}, views[c], c)
        return owner

    def test_summary_equals_the_union_of_per_channel_views(self):
        for count in (1, 50, 120):
            with self.subTest(count=count):
                self.check_union(count)

    def test_filtered_per_channel_like_the_view(self):
        owner = self.check_union(4)
        got = owner.summary()["channels"]
        for i, c in enumerate(owner.channels):
            asks = [a["member"] for w in got[c]["workspaces"] for a in w["asks"]]
            self.assertNotIn("zed", asks)  # not a member of any channel
            self.assertEqual("c" in asks, i % 2 == 0)  # carol only where she is a member
            self.assertEqual([q["note"] for w in got[c]["workspaces"] for q in w["requests"]], [f"note {i}"])  # each channel its own link
            self.assertNotIn("diff", json.dumps(got[c]))  # no file texts travel
        # a member leaves one channel: gone there, still shown elsewhere
        del owner.people["c0"]["c"]
        got = owner.summary()["channels"]
        self.assertNotIn("c", [a["member"] for w in got["c0"]["workspaces"] for a in w["asks"]])
        self.assertIn("c", [a["member"] for w in got["c2"]["workspaces"] for a in w["asks"]])

    def test_untagged_link_shows_nothing_in_that_channel_only(self):
        owner = Owner(self.root, 3)
        shop = owner.rows["c1"][0]
        owner.off.add(shop["link_id"])
        calls = []

        def is_off(token, *, db=None):  # MC1's one check (link_off); read only through it
            calls.append(db is not None)
            return token in owner.off
        with mock.patch.object(workspaces, "is_off", is_off, create=True):
            got = owner.summary()["channels"]
        self.assertTrue(calls and all(calls))  # given the open database: no second connection per link
        self.assertNotIn(shop["id"], [w["id"] for w in got["c1"]["workspaces"]])
        self.assertEqual({w["id"]: w for w in got["c1"]["workspaces"]}, owner.views(["c1"])["c1"])
        self.assertIn(owner.rows["c0"][0]["id"], [w["id"] for w in got["c0"]["workspaces"]])

    def test_older_base_without_is_off_shows_every_link(self):
        owner = Owner(self.root, 2)
        saved = workspaces.__dict__.pop("is_off", None)
        try:
            got = owner.summary()["channels"]
        finally:
            if saved is not None:
                workspaces.is_off = saved
        self.assertEqual(len(got["c1"]["workspaces"]), 2)

    def test_folder_moved_hides_old_requests_like_the_gate(self):
        owner = Owner(self.root, 2)
        other = (self.root / "other").resolve()
        other.mkdir()
        workspaces.link(owner.data, owner.rows["c0"][0]["link_id"], other)
        got = owner.summary()["channels"]
        self.assertEqual([q for w in got["c0"]["workspaces"] for q in w["requests"]], [])
        self.assertEqual(len([q for w in got["c1"]["workspaces"] for q in w["requests"]]), 1)

    def test_unknown_and_left_channels_are_missing(self):
        owner = Owner(self.root, 2)
        got = asyncio.run(owner.app.summary({"c0": owner.scope("c0"), "gone": "host:r-gone"}))
        self.assertEqual(got["missing"], ["gone"])
        self.assertEqual(list(got["channels"]), ["c0"])

    def test_etag_skips_unchanged_channels(self):
        owner = Owner(self.root, 120)
        first = owner.summary()["channels"]
        known = {c: v["etag"] for c, v in first.items()}
        again = owner.summary(known=known)["channels"]
        self.assertTrue(all(v == {"etag": known[c], "same": True} for c, v in again.items()))
        with owner.app.db:
            owner.app.db.execute("INSERT INTO asks VALUES(?,?,?,?,?)", (owner.room("c7"), owner.rows["c7"][0]["id"], "b", "new", 9e9))
        changed = owner.summary(known=known)["channels"]
        self.assertEqual([c for c, v in changed.items() if not v.get("same")], ["c7"])
        self.assertNotEqual(changed["c7"]["etag"], known["c7"])
        self.assertIn("new", [a["note"] for w in changed["c7"]["workspaces"] for a in w["asks"]])
        # a decided request leaves: the etag changes too
        shop = owner.rows["c9"][0]
        request = owner.gate.view(shop["link_id"])["requests"][0]["id"]
        owner.gate.decide(shop["link_id"], request, [])
        self.assertFalse(owner.summary(["c9"], known)["channels"]["c9"].get("same"))

    def test_older_window_route_still_answers_per_channel(self):
        owner = Owner(self.root, 2)
        got = asyncio.run(owner.app.view("c1"))
        self.assertEqual({w["id"] for w in got["workspaces"]}, {r["id"] for r in owner.rows["c1"]})
        self.assertTrue(got["workspaces"][0]["requests"][0]["files"][0]["diff"])  # full view as before

    def test_one_request_instead_of_one_per_channel(self):
        """Before: the page asked GET ?channel= for each channel. After: one summary. Printed for the report."""
        owner = Owner(self.root, 120)
        start = time.perf_counter()
        views = owner.views()
        before = time.perf_counter() - start
        start = time.perf_counter()
        got = owner.summary()
        after = time.perf_counter() - start
        self.assertEqual(len(views), len(got["channels"]))
        size = len(json.dumps(got))
        print(f"\n120 channels: before 120 requests {before * 1000:.1f} ms server time; after 1 request {after * 1000:.1f} ms, {size} bytes")
        self.assertLess(after, before)

    def test_scope_lookup_and_summary_time_per_channel_stays_flat(self):
        """1, 512 and 4096 channels: the time per channel must not grow with the number of channels (no scan per channel)."""
        per = {}
        for count in (1, 512, 4096):
            owner = Owner(self.root / f"flat{count}", count, pending=False)
            owner.summary()  # warm
            best = min(self._timed(owner) for _ in range(3))
            per[count] = best / count
        print("\nsummary time per channel (us): " + ", ".join(f"{n}: {t * 1e6:.1f}" for n, t in per.items()))
        self.assertLess(per[4096], per[512] * 3 + 50e-6)  # linear in channels, not quadratic

    @staticmethod
    def _timed(owner):
        start = time.perf_counter()
        owner.summary()
        return time.perf_counter() - start


class ScopeLookupTest(unittest.TestCase):
    def test_route_scope_is_a_dict_lookup(self):
        from unittest import mock
        from wingsdesk.server.routes import workspace_use
        per = {}
        for count in (1, 512, 4096):
            rooms = {f"c{i}": f"r{i}" for i in range(count)}
            with mock.patch.object(workspace_use.state, "sharing", mock.Mock(rooms=rooms)):
                names = list(rooms)
                start = time.perf_counter()
                for _ in range(5):
                    scopes = [workspace_use.scope(c) for c in names]
                per[count] = (time.perf_counter() - start) / (5 * count)
                self.assertEqual(scopes[-1], f"host:r{count - 1}")
        print("\nscope lookup per channel (us): " + ", ".join(f"{n}: {t * 1e6:.2f}" for n, t in per.items()))
        self.assertLess(per[4096], per[512] * 3 + 5e-6)


class RouteTest(unittest.TestCase):
    def call(self, body, rooms):
        from unittest import mock
        from wingsdesk.server.routes import workspace_use
        seen = {}

        class Fake:
            async def summary(self, scopes, known):
                seen.update(scopes=scopes, known=known)
                return {"v": 1, "channels": {c: {"etag": "e"} for c in scopes}, "missing": []}
        with mock.patch.object(workspace_use.state, "sharing", mock.Mock(rooms=rooms)), \
                mock.patch.object(workspace_use.shared, "guest", None), mock.patch.object(workspace_use, "access", lambda: Fake()):
            return asyncio.run(workspace_use._summary(body)), seen

    def test_limits_and_unknown_channels(self):
        from fastapi import HTTPException
        rooms = {f"c{i}": f"r{i}" for i in range(4096)}
        got, seen = self.call({"channels": list(rooms)}, rooms)
        self.assertEqual(len(seen["scopes"]), 4096)
        for bad in ({"channels": [*rooms, "x"]}, {"channels": "c0"}, {"channels": [1]}, {"known": []}, {"known": {"c0": 1}},
                    {"known": {f"k{i}": "e" for i in range(4097)}}):
            with self.assertRaises(HTTPException) as ctx:
                self.call(bad, rooms)
            self.assertEqual(ctx.exception.status_code, 422)
        got, seen = self.call({"channels": ["c1", "gone", "c1"], "known": {"c1": "e"}}, rooms)
        self.assertEqual((list(seen["scopes"]), got["missing"]), (["c1"], ["gone"]))
        got, seen = self.call({}, {"a": "ra", "b": "rb"})  # no list: every shared channel
        self.assertEqual(seen["scopes"], {"a": "host:ra", "b": "host:rb"})


class CoalesceTest(unittest.TestCase):
    def run_(self, work):
        sent = []

        async def send(event):
            sent.append((time.perf_counter(), event))

        async def go():
            c = Coalesce(send, window=0.05)
            await work(c, sent)
            await asyncio.sleep(0.12)
            await c.drain()
        asyncio.run(go())
        return sent

    def test_burst_of_120_channels_times_3_is_two_events(self):
        async def work(c, sent):
            for _ in range(3):
                for i in range(120):
                    await c({"type": "workspace_access", "channel": f"c{i}"})
        sent = self.run_(work)
        self.assertEqual(len(sent), 2)
        first, batch = sent[0][1], sent[1][1]
        self.assertEqual(first, {"type": "workspace_access", "channel": "c0", "channels": ["c0"]})  # leading edge, at once
        # every channel once (c0 changed again after the first event, so it is in the batch too)
        self.assertEqual(sorted(batch["channels"]), sorted(f"c{i}" for i in range(120)))
        self.assertEqual(len(batch["channels"]), 120)
        self.assertEqual(batch["channel"], batch["channels"][0])

    def test_single_event_is_sent_at_once(self):
        async def work(c, sent):
            await c({"type": "workspace_access", "channel": "a"})
            self.assertEqual(len(sent), 1)  # not after the window
        self.assertEqual(len(self.run_(work)), 1)

    def test_revocation_is_immediate_and_never_merged(self):
        async def work(c, sent):
            await c({"type": "workspace_access", "channel": "x"})
            for i in range(50):
                await c({"type": "workspace_access", "channel": f"c{i}"})
            await c({"type": "workspace_access", "channel": "c3", "removed": True})
            self.assertEqual(sent[-1][1], {"type": "workspace_access", "channel": "c3", "removed": True, "channels": ["c3"]})
            await c({"type": "workspace_access", "channel": "c4", "rights": True})
            self.assertEqual(sent[-1][1]["channels"], ["c4"])
            await c({"type": "workspace_access", "channel": "c5", "removed": True})
            await c({"type": "workspace_access", "channel": "c5", "removed": True})  # twice: twice, never dropped
            self.assertEqual(sum(1 for _, e in sent if e.get("removed") and e["channel"] == "c5"), 2)
        sent = self.run_(work)
        batch = sent[-1][1]
        self.assertNotIn("removed", batch)
        self.assertNotIn("c3", batch["channels"])  # already told
        self.assertEqual(len(batch["channels"]), 47)

    def test_steady_stream_is_one_event_per_window(self):
        async def work(c, sent):
            end = time.perf_counter() + 0.3
            n = 0
            while time.perf_counter() < end:
                await c({"type": "workspace_access", "channel": f"c{n % 7}"})
                n += 1
                await asyncio.sleep(0.001)
        sent = self.run_(work)
        self.assertLessEqual(len(sent), 9)  # ~0.3 s / 0.05 s + leading + trailing

    def test_types_are_kept_apart_and_events_without_channel_pass(self):
        async def work(c, sent):
            await c({"type": "a", "channel": "x"})
            await c({"type": "a", "channel": "y"})
            await c({"type": "b", "channel": "y"})
            await c({"type": "other"})
        sent = self.run_(work)
        kinds = sorted((e["type"], tuple(e.get("channels", ()))) for _, e in sent)
        self.assertEqual(kinds, [("a", ("x",)), ("a", ("y",)), ("b", ("y",)), ("other", ())])


class RevocationEventTest(unittest.TestCase):
    """Access marks every end of a permission so that it is never merged."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.owner = Owner(Path(self.tmp.name), 2)

    def test_taken_back_and_changed_are_urgent(self):
        o, shop = self.owner, self.owner.rows["c0"][0]
        writes = []

        async def execute(c, method, path, data=None, **_):
            writes.append(path)
            return [] if method == "GET" else {}
        o.app.execute = execute
        asyncio.run(o.app.answer("c0", shop["id"], "b", None))
        self.assertTrue(o.events[-1].get("removed"))
        asyncio.run(o.app.answer("c0", shop["id"], "b", SUGGEST))
        self.assertTrue(o.events[-1].get("rights"))

    def test_member_side_answer_letter_is_told_at_once(self):
        o, shop = self.owner, self.owner.rows["c0"][0]
        letters = [[{"id": 1, "from": "b", "kind": "answer", "body": {"workspace": shop["id"], "rights": None}},
                    {"id": 2, "from": "b", "kind": "result", "body": {"workspace": shop["id"], "ref": "x"}}], []]
        seen = []

        async def execute(c, method, path, data=None, **_):
            if method == "GET" and path == "letters":
                seen.append(len(o.events))
                return letters.pop(0) if letters else []
            return {}
        o.app.execute = execute
        asyncio.run(o.app.collect("c0"))
        removed = [e for e in o.events if e.get("removed")]
        self.assertEqual(len(removed), 1)
        self.assertEqual(o.events.index(removed[0]), 0)  # before the letters behind it were told


if __name__ == "__main__":
    unittest.main()


class NamesTest(unittest.TestCase):
    def test_told_flags_do_not_shadow_the_gate_text(self):
        """MC17: a local REMOVED once hid workspace_gate.REMOVED ("Access removed from #"), and refusal letters timed out."""
        from wingsdesk.server import workspace_access, workspace_gate
        if hasattr(workspace_gate, "REMOVED"):
            self.assertIs(workspace_access.REMOVED, workspace_gate.REMOVED)
        self.assertEqual((workspace_access.TOLD_REMOVED, workspace_access.TOLD_RIGHTS), ("removed", "rights"))


try:  # the owner's channel-scoped access (MC1/MC4); not on an older base
    import tests.test_own_workspace_access as own_access
except ImportError:
    own_access = None

if own_access is not None and hasattr(own_access, "Letters2"):
    class UntaggedLetterTest(own_access.Letters2):
        """The letter for an untagged link must come back with "Access removed from #b", with the merged events in place."""

        def test_untagged_link_letter_says_access_removed(self):
            from fastapi import HTTPException

            async def work():
                await self.maya.answer("b", self.rows["b"]["id"], "b", own_access.RIGHTS)
                await self.settle()
                self.off("b")
                with self.assertRaises(HTTPException) as caught:
                    await asyncio.wait_for(self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt"), 10)
                self.assertEqual(caught.exception.detail, "Access removed from #b")
            self.run_(work)

    for _name in dir(own_access.Letters2):  # only the test above runs here; the others run in their own file
        if _name.startswith("test_"):
            setattr(UntaggedLetterTest, _name, None)
