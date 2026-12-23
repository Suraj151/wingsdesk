"""One own workspace in many channels: groups, tag/untag, rights per channel, the routes and the startup migration."""
import asyncio
import json
import time
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from wingsdesk.server import state, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import overview, shared
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.workspace_gate import Gate


try:  # the app's own access_removed hooks register on import: before any test keeps a copy of the list
    from wingsdesk.server import workspace_live  # noqa: F401
    from wingsdesk.server.routes import workspace_terminal  # noqa: F401
except ImportError:
    pass

class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data = self.base / "data"
        self.config = {"server": {"data_dir": str(self.data)}}
        self.settings = {"channels": ["general", "a", "b", "c"]}
        for target, key, value in ((state, "config", self.config), (state, "room_settings", self.settings),
                                   (state, "sharing", None), (shared, "guest", None)):
            change = patch.object(target, key, value, create=True)
            change.start()
            self.addCleanup(change.stop)

    def own_hooks(self, name):
        """This test's hooks go again afterwards; the app's own (live windows, terminals) stay."""
        kept = list(getattr(workspaces, name))
        self.addCleanup(lambda: getattr(workspaces, name).__setitem__(slice(None), kept))

    def folder(self, name):
        (self.base / name).mkdir(exist_ok=True)
        return workspaces.pick(self.data, self.base / name)["pick"]

    def create(self, channel, name, folder):
        return asyncio.run(workspaces.create(channel, name, self.folder(folder)))

    def db(self):
        return workspaces.closing(workspaces.database(self.data))

    def row(self, channel, name):
        return next((r for r in workspaces.local(self.config, channel) if r["name"] == name), None)

    def status(self, work, *args):
        with self.assertRaises(HTTPException) as caught:
            work(*args)
        return caught.exception.status_code, caught.exception.detail


class Tagging(Base):
    def test_tag_makes_its_own_link_in_the_other_channel(self):
        made = self.create("a", "shop", "p")
        self.assertTrue(made["link_id"])
        own = self.row("a", "shop")["own_id"]
        self.assertTrue(own and self.row("a", "shop")["can_tag"])
        asyncio.run(workspaces.tag(own, "b"))
        a, b = self.row("a", "shop"), self.row("b", "shop")
        self.assertEqual((b["own_id"], b["linked"], b["folder"]), (own, True, "p"))
        self.assertNotEqual(a["link_id"], b["link_id"], "each channel keeps its own link and rights")
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual([(c["channel"], c["kind"], c["off"]) for c in a["channels"]], [("a", "private", False), ("b", "private", False)])
        self.assertEqual(a["channels"], b["channels"])
        self.assertEqual(workspaces.root(self.config, b["link_id"]), self.base / "p")
        asyncio.run(workspaces.tag(own, "b"))  # twice is the same
        self.assertEqual(len(workspaces.local(self.config, "b")), 1)

    def test_a_folder_or_name_of_another_group_is_still_refused(self):
        self.create("a", "shop", "p")
        self.create("b", "blog", "q")
        blog = self.row("b", "blog")["own_id"]
        asyncio.run(workspaces.tag(blog, "a"))  # another workspace in #a is no reason to refuse
        self.assertEqual(sorted(r["name"] for r in workspaces.local(self.config, "a")), ["blog", "shop"])
        self.assertEqual(self.status(self.create, "c", "other", "q")[0], 409, "q belongs to blog")
        self.assertEqual(self.status(self.create, "c", "SHOP", "r")[0], 409, "the name shop is used")
        self.assertEqual(workspaces.local(self.config, "c"), [], "nothing is left behind")
        shop = self.row("a", "shop")["own_id"]
        code, words = self.status(lambda: asyncio.run(workspaces.relink_own(shop, self.folder("q"))))
        self.assertEqual(code, 409)
        self.assertIn("blog", words)

    def test_untag_hides_ends_grants_keeps_history_and_retag_brings_history_back(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        link = self.row("b", "shop")["link_id"]
        gate = Gate(self.data)
        gate.grant(link, "m1", {"read": True})
        with self.db() as db, db:
            db.execute("INSERT INTO gate_records VALUES(?,?,?,?,?,?)", (link, "r", "history", "m1", "h1", "{}"))
            db.execute("INSERT INTO file_versions VALUES(?,?,?,?,?,?,?)", ("v1", link, "r", "x.txt", 1.0, "m1", "old"))
            db.execute("INSERT INTO file_feedback VALUES(?,?,?,?,?,?)", ("f1", link, "r", "x.txt", 1.0, "{}"))
            db.execute("INSERT INTO file_marks VALUES(?,?)", (link, "x.txt"))
        self.assertTrue(gate.allowed(link, "m1")["read"])
        self.assertEqual(workspaces.untag(own, "b"), link)
        self.assertIsNone(self.row("b", "shop"), "hidden in #b")
        self.assertEqual([c["off"] for c in self.row("a", "shop")["channels"]], [False, True])
        with self.assertRaises(ChangesError):
            workspaces.root(self.config, link)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT kind FROM gate_records WHERE link=?", (link,)).fetchall(), [("history",)])
            self.assertEqual(db.execute("SELECT kind,member FROM gate_left WHERE link=?", (link,)).fetchall(), [("grant", "m1")])
            for table in ("file_versions", "file_feedback", "file_marks"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE link=?", (link,)).fetchone()[0], 1, table)
        self.assertIsNone(workspaces.untag(own, "b"), "untagged already")
        asyncio.run(workspaces.tag(own, "b"))
        again = self.row("b", "shop")
        self.assertEqual(again["link_id"], link, "the same link: its history is there again")
        self.assertFalse(gate.allowed(link, "m1")["read"], "the old rights do not come back")
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_versions WHERE link=?", (link,)).fetchone()[0], 1)

    def test_the_last_channel_cannot_be_untagged(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        self.assertEqual(self.status(workspaces.untag, own, "a")[0], 409)
        asyncio.run(workspaces.tag(own, "b"))
        workspaces.untag(own, "a")
        code, words = self.status(workspaces.untag, own, "b")
        self.assertEqual(code, 409)
        self.assertIn("Remove", words)

    def test_rights_stay_per_channel(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        gate = Gate(self.data)
        a, b = self.row("a", "shop")["link_id"], self.row("b", "shop")["link_id"]
        gate.grant(a, "m1", {"read": True, "modify": True})
        self.assertTrue(gate.allowed(a, "m1")["read"])
        self.assertEqual({k for k, v in gate.allowed(b, "m1").items() if v is True}, set(), "a grant in #a gives nothing in #b")

    def test_relink_moves_the_whole_group_in_one_step(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        asyncio.run(workspaces.tag(own, "c"))
        workspaces.untag(own, "c")
        gate = Gate(self.data)
        gate.grant(self.row("a", "shop")["link_id"], "m1", {"read": True})
        row = asyncio.run(workspaces.relink_own(own, self.folder("q")))
        self.assertEqual(row["folder"], "q")
        with self.db() as db:
            folders = {f for f, in db.execute("SELECT folder FROM links JOIN own_links USING(token) WHERE own=?", (own,))}
            self.assertEqual(folders, {str(self.base / "q")}, "the untagged channel too")
            self.assertEqual(db.execute("SELECT count(*) FROM gate_records WHERE kind='grant'").fetchone()[0], 0)
        # a folder of another workspace is refused for the whole group, and nothing moves
        self.create("general", "blog", "s")
        self.assertEqual(self.status(lambda: asyncio.run(workspaces.relink_own(own, self.folder("s"))))[0], 409)
        self.assertEqual(self.row("a", "shop")["folder"], "q")
        # a card's own Choose folder… changes only that channel's link, which then leaves the group
        gate.grant(self.row("a", "shop")["link_id"], "m1", {"read": True})
        moved = asyncio.run(workspaces.relink("b", self.row("b", "shop")["id"], self.folder("r")))
        self.assertEqual(moved["folder"], "r")
        self.assertEqual(self.row("a", "shop")["folder"], "q")
        self.assertTrue(gate.allowed(self.row("a", "shop")["link_id"], "m1")["read"], "#a's rights stay")
        self.assertNotEqual(self.row("b", "shop")["own_id"], own)
        self.assertEqual([c["channel"] for c in self.row("a", "shop")["channels"]], ["a", "c"])
        # back to the group's folder from the card is another workspace's folder now: add the channel from its card instead
        code, _ = self.status(lambda: asyncio.run(workspaces.relink("b", self.row("b", "shop")["id"], self.folder("q"))))
        self.assertEqual(code, 409)

    def test_no_folder_in_one_channel_leaves_the_others_alone(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        gate = Gate(self.data)
        b = self.row("b", "shop")["link_id"]
        gate.grant(b, "m1", {"read": True})
        workspaces.link(self.data, self.row("a", "shop")["link_id"], None)
        self.assertEqual((self.row("a", "shop")["linked"], self.row("b", "shop")["folder"]), (False, "p"))
        self.assertTrue(gate.allowed(b, "m1")["read"], "#b's access layer is untouched")
        self.assertEqual(self.row("a", "shop")["own_id"], own, "still one workspace, without a folder in #a")
        asyncio.run(workspaces.relink("a", self.row("a", "shop")["id"], self.folder("p")))
        self.assertEqual(self.row("a", "shop")["folder"], "p")

    def test_agents_are_not_told_names_taken_out_of_their_channel(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        self.assertEqual(workspaces.local_prompt_names(self.config, "b"), ["shop"])
        workspaces.untag(own, "b")
        self.assertEqual(workspaces.local_prompt_names(self.config, "b"), [])
        self.assertEqual(workspaces.local_prompt_names(self.config, "a"), ["shop"])

    def test_remove_in_one_channel_keeps_the_others(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        asyncio.run(workspaces.edit("b", self.row("b", "shop")["id"]))
        self.assertIsNone(self.row("b", "shop"))
        self.assertEqual([c["channel"] for c in self.row("a", "shop")["channels"]], ["a"])
        asyncio.run(workspaces.tag(own, "c"))
        workspaces.untag(own, "c")
        asyncio.run(workspaces.edit("a", self.row("a", "shop")["id"], "store"))  # rename keeps the untagged link
        self.assertEqual(self.row("a", "store")["channels"][1]["off"], True)

    def test_remove_or_delete_of_the_last_active_channel_takes_the_untagged_links_along(self):
        for remove in ("card", "channel"):
            with self.subTest(remove):
                self.create("a", "shop", "p")
                own = self.row("a", "shop")["own_id"]
                asyncio.run(workspaces.tag(own, "b"))
                hidden = self.row("b", "shop")["link_id"]
                workspaces.untag(own, "b")
                if remove == "card":
                    asyncio.run(workspaces.edit("a", self.row("a", "shop")["id"]))
                else:
                    workspaces.delete_channel(self.config, "a")
                with self.db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM links WHERE folder IS NOT NULL").fetchone()[0], 0)
                    self.assertEqual(db.execute("SELECT count(*) FROM own_links").fetchone()[0], 0)
                    self.assertFalse(db.execute("SELECT 1 FROM workspace_names WHERE scope IN ('a','b')").fetchone())
                self.assertEqual(workspaces.own_rows(self.data), [])
                self.assertEqual(workspaces.local(self.config, "b", hidden=True), [], hidden)

    def test_choosing_another_folder_in_the_last_active_channel_takes_the_untagged_links_along(self):
        self.create("a", "web", "p")
        own = self.row("a", "web")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        workspaces.untag(own, "a")  # only #b is active
        hidden = next(r for r in workspaces.local(self.config, "a", hidden=True))["link_id"]
        asyncio.run(workspaces.relink("b", self.row("b", "web")["id"], self.folder("q")))
        self.assertEqual(self.row("b", "web")["folder"], "q")
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM links WHERE token=?", (hidden,)).fetchone(), "no invisible link left")
            self.assertFalse(db.execute("SELECT 1 FROM own_links WHERE own=?", (own,)).fetchone())
        self.assertEqual(workspaces.local(self.config, "a", hidden=True), [])
        self.assertEqual([r["folder"] for r in workspaces.own_rows(self.data)], ["q"])
        # with another active channel the untagged one stays with the group
        self.create("c", "app", "r")
        app = self.row("c", "app")["own_id"]
        asyncio.run(workspaces.tag(app, "a"))
        asyncio.run(workspaces.tag(app, "general"))
        workspaces.untag(app, "a")
        asyncio.run(workspaces.relink("general", self.row("general", "app")["id"], self.folder("s")))
        self.assertEqual([(c["channel"], c["off"]) for c in self.row("c", "app")["channels"]], [("c", False), ("a", True)])

    def test_remove_with_another_active_channel_keeps_the_untagged_ones(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        asyncio.run(workspaces.tag(own, "c"))
        workspaces.untag(own, "c")
        asyncio.run(workspaces.edit("a", self.row("a", "shop")["id"]))
        self.assertEqual([(c["channel"], c["off"]) for c in self.row("b", "shop")["channels"]], [("b", False), ("c", True)])

    def test_a_new_workspace_with_the_name_of_an_untagged_one(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        link = self.row("b", "shop")["link_id"]
        workspaces.untag(own, "b")
        code, words = self.status(self.create, "b", "SHOP", "q")
        self.assertEqual(code, 409)
        self.assertIn("removed from this channel", words)
        self.assertEqual(self.status(lambda: asyncio.run(workspaces.create("b", "shop")))[0], 409, "without a folder")
        back = self.create("b", "shop", "p")
        self.assertEqual((back["link_id"], back["own_id"]), (link, own), "the same folder: added back, with its history")
        self.assertEqual([c["off"] for c in self.row("a", "shop")["channels"]], [False, False])

    def test_an_untag_survives_an_older_app_moving_another_channel(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        asyncio.run(workspaces.tag(own, "c"))
        b = self.row("b", "shop")["link_id"]
        workspaces.untag(own, "b")
        (self.base / "moved").mkdir()
        with self.db() as db, db:  # an older app knows no groups and moves #a's folder
            db.execute("UPDATE links SET folder=? WHERE token=?", (str(self.base / "moved"), self.row("a", "shop")["link_id"]))
        workspaces.migrate(self.config)
        workspaces.migrate(self.config)
        self.assertIsNone(self.row("b", "shop"), "still taken out of #b")
        with self.db() as db:
            self.assertTrue(workspaces.is_off(b, db=db))
        with self.assertRaises(ChangesError):
            workspaces.root(self.config, b)
        self.assertEqual(self.row("c", "shop")["folder"], "p")
        self.assertNotEqual(self.row("a", "shop")["own_id"], self.row("c", "shop")["own_id"], "#a left the group")

    def test_tagging_after_the_folder_became_a_symlink_never_moves_the_group(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        (self.base / "elsewhere").mkdir()
        (self.base / "p").rename(self.base / "p-real")
        (self.base / "p").symlink_to(self.base / "elsewhere", target_is_directory=True)
        code, words = self.status(lambda: asyncio.run(workspaces.tag(own, "c")))
        self.assertEqual(code, 409)
        self.assertIn("moved", words)
        with self.db() as db:
            self.assertNotIn(str(self.base / "elsewhere"), {f for f, in db.execute("SELECT folder FROM links")})
        self.assertEqual(workspaces.local(self.config, "c"), [])

    def test_set_off_is_the_one_switch(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(own, "b"))
        link = self.row("b", "shop")["link_id"]
        gate = Gate(self.data)
        gate.grant(link, "m1", {"read": True})
        heard = []
        self.own_hooks("access_removed_hooks")
        workspaces.access_removed_hooks.append(lambda c, t: heard.append((c, t)))
        before = workspaces.epoch(link)
        workspaces.set_off(link, True)
        self.assertTrue(workspaces.is_off(link))
        self.assertEqual(heard, [("b", link)], "after the commit")
        self.assertFalse(gate.allowed(link, "m1")["read"])
        self.assertIsNone(self.row("b", "shop"))
        self.assertGreater(workspaces.epoch(link), before)
        middle = workspaces.epoch(link)
        workspaces.set_off(link, False)
        self.assertFalse(workspaces.is_off(link))
        self.assertGreater(workspaces.epoch(link), middle, "a request begun while it was out is stale")
        self.assertFalse(gate.allowed(link, "m1")["read"], "rights do not come back")
        with self.db() as db, db:  # only link_off counts: the copy in own_links.off is never read back
            db.execute("UPDATE own_links SET off=1 WHERE token=?", (link,))
        workspaces._own_made.clear()
        self.assertFalse(workspaces.is_off(link))
        self.assertTrue(self.row("b", "shop"))

    def test_the_older_app_writes_links_with_positional_values(self):
        self.create("a", "shop", "p")
        token = "f" * 32
        (self.base / "old").mkdir()
        with self.db() as db, db:
            db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, "local:general", "e" * 32, str(self.base / "old")))
            db.execute("INSERT INTO links VALUES(?,?,?,NULL)", ("d" * 32, "local:general", "c" * 32))
        self.assertEqual([r["folder"] for r in workspaces.own_rows(self.data)], ["p"], "a read changes nothing")
        workspaces.migrate(self.config)  # the next start
        rows = workspaces.own_rows(self.data)
        self.assertEqual(sorted(r["folder"] or "" for r in rows), ["old", "p"], "its folder is a workspace of this person")
        with self.db() as db:
            self.assertTrue(workspaces.group_of(db, token), "adopted at the next start")
            self.assertIsNone(workspaces.group_of(db, "d" * 32), "no folder, no group")
        with self.db() as db, db:
            db.execute("DELETE FROM links WHERE token=?", (token,))
            self.assertFalse(db.execute("SELECT 1 FROM own_links WHERE token=?", (token,)).fetchone())


class Migration(Base):
    def test_groups_by_real_folder_and_keeps_everything_per_token(self):
        self.data.mkdir()
        for name in ("p", "q"):
            (self.base / name).mkdir()
        os.symlink(self.base / "p", self.base / "p-link")
        db = sqlite3.connect(self.data / "workspaces.sqlite3")
        db.executescript("""CREATE TABLE links(token TEXT PRIMARY KEY, scope TEXT, workspace TEXT, folder TEXT, UNIQUE(scope,workspace));
            CREATE TABLE link_names(token TEXT PRIMARY KEY, name TEXT);
            CREATE TABLE workspace_names(id TEXT PRIMARY KEY, scope TEXT, name TEXT COLLATE NOCASE, UNIQUE(scope,name));
            CREATE TABLE gate_records(link TEXT, root TEXT, kind TEXT, member TEXT, id TEXT PRIMARY KEY, data TEXT);
            CREATE TABLE file_versions(id TEXT PRIMARY KEY, link TEXT, root TEXT, path TEXT, at REAL, who TEXT, text TEXT);
            CREATE TABLE file_feedback(id TEXT PRIMARY KEY, link TEXT, root TEXT, path TEXT, at REAL, data TEXT);""")
        p, plink, q = str(self.base / "p"), str(self.base / "p-link"), str(self.base / "q")
        seed = [("1" * 32, "local:a", "a" * 32, p, "shop"), ("2" * 32, "local:b", "b" * 32, plink, "store"),
                ("3" * 32, "host:room", "c" * 32, p, "shop"), ("4" * 32, "local:a", "d" * 32, p, "twice"),
                ("5" * 32, "guest:j:room2:me", "e" * 32, p, "copy"), ("6" * 32, "local:c", "f" * 32, q, "blog"),
                ("7" * 32, "local:c", "0" * 32, None, "nofolder")]
        for token, scope, key, folder, label in seed:
            db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, scope, key, folder))
            db.execute("INSERT INTO link_names VALUES(?,?)", (token, label))
            if scope.startswith("local:"):
                db.execute("INSERT INTO workspace_names VALUES(?,?,?)", (key, scope[6:], label))
            db.execute("INSERT INTO gate_records VALUES(?,?,?,?,?,?)", (token, "r", "grant", "m", "g" + token, "{}"))
            db.execute("INSERT INTO file_versions VALUES(?,?,?,?,?,?,?)", ("v" + token, token, "r", "x", 1, "m", "t"))
            db.execute("INSERT INTO file_feedback VALUES(?,?,?,?,?,?)", ("f" + token, token, "r", "x", 1, "{}"))
        db.commit()
        before = {t: db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("links", "link_names", "workspace_names", "gate_records", "file_versions", "file_feedback")}
        db.close()
        workspaces.migrate(self.config)
        with self.db() as db:
            groups = dict(db.execute("SELECT token,own FROM own_links"))
            after = {t: db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in before}
        self.assertEqual(after, before, "nothing else moves")
        self.assertEqual(groups["1" * 32], groups["2" * 32], "same real folder, two channels")
        self.assertEqual(groups["1" * 32], groups["3" * 32], "a hosted channel too")
        self.assertNotEqual(groups["4" * 32], groups["1" * 32], "a second one in the same channel gets its own group")
        self.assertNotIn("5" * 32, groups, "a member's copy is not the person's own")
        self.assertNotIn("7" * 32, groups)
        self.assertNotEqual(groups["6" * 32], groups["1" * 32])
        workspaces.migrate(self.config)
        with self.db() as db:
            self.assertEqual(dict(db.execute("SELECT token,own FROM own_links")), groups, "a second start changes nothing")
        row = next(r for r in workspaces.local(self.config, "b") if r["name"] == "store")
        self.assertEqual([c["channel"] for c in row["channels"]], ["a", "b"], "the gone host room is left out")
        self.assertEqual(row["name"], "store", "different names in a group are kept")
        self.assertEqual(next(r for r in workspaces.local(self.config, "a") if r["link_id"] == "1" * 32)["name"], "shop")


class Routes(Base):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        app.include_router(overview.routes)
        self.owner = True

        def window():
            if not self.owner:
                raise HTTPException(403, "Owner window required")
        app.dependency_overrides[guard] = lambda: None
        app.dependency_overrides[owner_window] = window
        self.sent = []

        async def broadcast(raw):
            self.sent.append(json.loads(raw))
        change = patch.object(overview, "_broadcast", broadcast)
        change.start()
        self.addCleanup(change.stop)
        # The app has one event loop, and its tagging lock is module-wide. Here each test has its own loops (TestClient's,
        # asyncio.run): a lock that once waited in an earlier test's loop raises "bound to a different event loop".
        lock = patch.object(overview, "_tagging", asyncio.Lock())
        lock.start()
        self.addCleanup(lock.stop)
        self.client = self.enterContext(TestClient(app))  # one event loop for every request, as in the app
        self.removed = []
        self.own_hooks("access_removed_hooks")
        workspaces.access_removed_hooks.append(lambda c, t: self.removed.append((c, t)))

    def listed(self, want, kind="workspaces"):
        """The channels told that their list changed. Changes within 250 ms of each other are sent together at the end of
        that time (overview.COALESCE), so a second change right after the first is waited for, up to a second."""
        end = time.monotonic() + 1
        while True:
            got = {c for m in list(self.sent) if m["type"] == kind for c in m.get("channels") or [m["channel"]]}
            if got == want or time.monotonic() > end:
                return got
            time.sleep(.02)

    def put(self, own, **body):
        return self.client.put(f"/api/workspaces/own/{own}/channels", json=body)

    def own(self):
        self.create("a", "shop", "p")
        return self.row("a", "shop")["own_id"]

    def test_bulk_tag_rolls_back_and_retries_with_a_reused_link(self):
        self.create("a", "shop", "p")
        own = self.row("a", "shop")["own_id"]
        token = "f" * 32
        with self.db() as db, db:
            db.execute("INSERT INTO workspace_names VALUES(?,?,?)", ("e" * 32, "c", "shop"))
            db.execute("INSERT INTO links VALUES(?,?,?,NULL)", (token, "local:c", "e" * 32))
            workspaces._write_off(db, token, True)
            epoch = workspaces.epoch(token, db=db)
            db.execute("""CREATE TRIGGER stop_second BEFORE INSERT ON own_links
                          WHEN NEW.token = '%s' BEGIN SELECT RAISE(ABORT, 'second link'); END""" % token)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "second link"):
            workspaces.change_private(own, ["b", "c"])
        with self.db() as db, db:
            self.assertIsNone(db.execute("SELECT id FROM workspace_names WHERE scope='b'").fetchone())
            self.assertIsNone(db.execute("SELECT folder FROM links WHERE token=?", (token,)).fetchone()[0])
            self.assertTrue(workspaces.is_off(token, db=db))
            db.execute("DROP TRIGGER stop_second")
        result = self.put(own, channels=["a", "b", "c"], previous=["a"])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["problems"], [])
        with self.db() as db:
            self.assertFalse(workspaces.is_off(token, db=db))
            self.assertEqual(workspaces.epoch(token, db=db), epoch + 1)
        self.assertEqual(self.row("c", "shop")["link_id"], token)
        for channel in ("a", "b", "c"):
            self.assertEqual(self.row(channel, "shop")["own_id"], own)

    def test_list_tag_untag_and_broadcasts(self):
        own = self.own()
        listed = self.client.get("/api/workspaces/own").json()["workspaces"]
        self.assertEqual([(w["own_id"], w["name"], w["folder"]) for w in listed], [(own, "shop", "p")])
        self.assertNotIn(str(self.base), json.dumps(listed), "never the full path")
        got = self.put(own, channels=["a", "b", "c"], previous=["a"])
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual(got.json()["problems"], [])
        self.assertEqual([c["channel"] for c in got.json()["workspace"]["channels"]], ["a", "b", "c"])
        self.assertEqual({m["channel"] for m in self.sent if m["type"] == "workspaces"}, {"a", "b", "c"})
        listed = self.client.get("/api/workspaces", params={"channel": "b"}).json()["workspaces"]
        self.assertEqual((listed[0]["own_id"], listed[0]["can_tag"], len(listed[0]["channels"])), (own, True, 3))
        key, link = listed[0]["id"], listed[0]["link_id"]
        self.sent.clear()
        got = self.put(own, channels=["a", "c"], previous=["c", "b", "a"])
        self.assertEqual(got.status_code, 200, got.text)
        self.assertIn({"type": "workspace-access-removed", "channel": "b", "workspace": key}, self.sent)
        self.assertEqual(self.removed, [("b", link)])
        self.assertEqual(self.listed({"a", "b", "c"}), {"a", "b", "c"})
        self.assertEqual(self.client.get("/api/workspaces", params={"channel": "b"}).json()["workspaces"], [])

    def test_stale_previous_last_channel_owner_and_bad_bodies(self):
        own = self.own()
        got = self.put(own, channels=["a", "b"], previous=["a", "c"])
        self.assertEqual(got.status_code, 409)
        self.assertEqual(got.json()["channels"], ["a"])
        self.assertIsNone(self.row("b", "shop"), "nothing changed")
        self.assertEqual(self.put(own, channels=[]).status_code, 409)
        got = self.put(own, channels=["b"], previous=["a"])
        self.assertEqual(got.status_code, 200, "moved: #b added first, then #a out")
        self.assertEqual(self.put(own, channels=["a", "a"]).status_code, 422)
        self.assertEqual(self.put(own, channels=["a"], previous=["a", "a"]).status_code, 422)
        self.assertEqual(self.put(own, channels=[f"c{i}" for i in range(4097)]).status_code, 422)
        self.assertEqual(self.put(own, channels="a").status_code, 422)
        self.assertEqual(self.put(own, channels=[1]).status_code, 422)
        self.assertEqual(self.client.put(f"/api/workspaces/own/{own}/channels", json={"channels": ["a"], "x": 1}).status_code, 422)
        self.assertEqual(self.put(own, channels=["gone"]).status_code, 404)
        self.assertEqual(self.put("0" * 32, channels=["a"]).status_code, 404)
        self.owner = False
        self.assertEqual(self.put(own, channels=["a", "b"]).status_code, 403)
        self.assertEqual(self.client.get("/api/workspaces/own").status_code, 403)
        self.assertEqual(self.client.get(f"/api/workspaces/own/{own}").status_code, 403)
        self.owner = True
        self.assertEqual(self.client.get("/api/workspaces/own/" + "0" * 32).status_code, 404)
        self.owner = False
        self.assertEqual(self.client.put(f"/api/workspaces/own/{own}/link", json={"folder": self.folder("q")}).status_code, 403)

    def test_name_taken_and_team_channels_are_problems(self):
        own = self.own()
        with self.db() as db, db:  # #c has a workspace named shop without a folder: a teammate's name, the same workspace
            workspaces.catalog(db, "c", "shop")
        state.sharing = SimpleNamespace(rooms={"team": "room1"})

        async def away(own_id, channel):  # the team-channel side (workspace_teams) answers for itself; here: host away
            raise HTTPException(409, "Team channels come next: the channel host is unavailable.")
        change = patch.object(workspaces, "tag_team", away)
        change.start()
        self.addCleanup(change.stop)
        got = self.put(own, channels=["a", "b", "c", "team"])
        self.assertEqual(got.status_code, 200, got.text)
        problems = {p["channel"]: p["error"] for p in got.json()["problems"]}
        self.assertEqual(set(problems), {"team"}, problems)
        self.assertIn("Team channels come next", problems["team"])
        self.assertEqual(self.row("c", "shop")["own_id"], own, "an unlinked workspace of the same name becomes this one")
        got = self.put(own, channels=["a", "b", "c", "team"])
        self.assertEqual(got.status_code, 409, "every change failed")
        self.assertEqual(got.json()["problems"][0]["channel"], "team")

    def test_two_changes_at_once_one_wins(self):
        own = self.own()

        async def both():  # one event loop, as in the app
            put = lambda c: overview.own_channels(own, overview.OwnChannels(channels=["a", c], previous=["a"]))
            return await asyncio.gather(put("b"), put("c"), return_exceptions=True)
        got = asyncio.run(both())
        codes = sorted(200 if isinstance(g, dict) else g.status_code for g in got)
        self.assertEqual(codes, [200, 409], got)
        self.assertEqual(len([c for c in self.client.get("/api/workspaces/own").json()["workspaces"][0]["channels"] if not c["off"]]), 2)

    def test_detached_channels_are_not_part_of_previous(self):
        own = self.own()
        self.assertEqual(self.put(own, channels=["a", "b", "c"], previous=["a"]).status_code, 200)
        self.assertEqual(self.put(own, channels=["a", "c"], previous=["a", "b", "c"]).status_code, 200)
        got = self.put(own, channels=["a"], previous=["a", "c"])
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual([(c["channel"], c["off"]) for c in got.json()["workspace"]["channels"]], [("a", False), ("b", True), ("c", True)])
        stale = self.put(own, channels=["a", "b"], previous=["a", "b", "c"])
        self.assertEqual((stale.status_code, stale.json()["channels"]), (409, ["a"]), "the active ones only")
        self.assertEqual(self.put(own, channels=["a", "b"], previous=["a"]).status_code, 200)

    def test_post_answers_with_the_group(self):
        got = self.client.post("/api/workspaces", params={"channel": "a"}, json={"name": "shop", "folder": self.folder("p")})
        self.assertEqual(got.status_code, 200, got.text)
        self.assertTrue(got.json()["own_id"] and got.json()["can_tag"])
        self.assertEqual([c["channel"] for c in got.json()["channels"]], ["a"])

    def test_read_only_database(self):
        self.create("a", "shop", "p")
        path = self.data / "workspaces.sqlite3"
        db = sqlite3.connect(path)
        db.executescript("DROP TABLE own_links; DROP TABLE link_off")  # an installation from before, which can't be written now
        db.close()
        workspaces._own_made.clear()
        path.chmod(0o444)
        self.addCleanup(path.chmod, 0o644)
        if os.access(path, os.W_OK):
            self.skipTest("root can write anyway")
        got = self.client.get("/api/workspaces", params={"channel": "a"})
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual((got.json()["workspaces"][0]["name"], got.json()["workspaces"][0]["own_id"]), ("shop", None))
        self.assertEqual(self.client.get("/api/workspaces/own").json(), {"workspaces": []})
        workspaces.migrate(self.config)  # logs, raises nothing
        self.assertEqual(workspaces.local_prompt_names(self.config, "a"), ["shop"])

    def test_a_card_lists_the_first_channels_and_the_count(self):
        own = self.own()
        self.settings["channels"] += [f"x{i}" for i in range(40)]
        self.put(own, channels=["a", *(f"x{i}" for i in range(40))])
        card = self.client.get("/api/workspaces", params={"channel": "a"}).json()["workspaces"][0]
        self.assertEqual((len(card["channels"]), card["channel_count"], card["channels_more"]), (workspaces.SHOWN, 41, True))
        whole = self.client.get(f"/api/workspaces/own/{own}").json()["workspace"]
        self.assertEqual(len(whole["channels"]), 41)

    def test_many_channels_one_broadcast(self):
        own = self.own()
        self.settings["channels"] += [f"x{i}" for i in range(30)]
        self.sent.clear()
        self.put(own, channels=["a", *(f"x{i}" for i in range(30))])
        self.assertEqual(len(self.sent), 1, self.sent[:3])
        self.assertEqual(len(self.sent[0]["channels"]), 31)
        self.sent.clear()
        listed = self.client.get(f"/api/workspaces/own/{own}").json()["workspace"]["channels"]
        ids = {c["channel"]: c["id"] for c in listed}
        self.put(own, channels=["a"])
        removed = [m for m in self.sent if m["type"] == "workspace-access-removed"]
        self.assertEqual(len(removed), 1)
        self.assertEqual(len(removed[0]["removed"]), 30)
        self.assertTrue(all(r["workspace"] == ids[r["channel"]] for r in removed[0]["removed"]), "the row id, not the link")
        self.assertEqual(len(self.removed), 30, "every link's live views close")

    def test_2000_channels(self):
        import time
        own = self.own()
        many = [f"x{i}" for i in range(1999)]
        self.settings["channels"] += many
        began = time.perf_counter()
        got = self.put(own, channels=["a", *many], previous=["a"])
        put_time = time.perf_counter() - began
        self.assertEqual(got.status_code, 200, got.text[:300])
        self.assertEqual(len(got.json()["workspace"]["channels"]), 2000)
        self.assertLess(put_time, 10, "one transaction, not one per channel")
        began = time.perf_counter()
        rows = self.client.get("/api/workspaces/elsewhere", params={"channel": "general"}).json()["workspaces"]
        elsewhere = time.perf_counter() - began
        self.assertEqual(len(rows), 1, "listed once")
        began = time.perf_counter()
        self.client.get("/api/workspaces", params={"channel": "x5"})
        card = time.perf_counter() - began
        print(f"\n2000 channels: PUT {put_time * 1000:.0f} ms, /elsewhere {elsewhere * 1000:.0f} ms, one channel {card * 1000:.0f} ms")
        self.assertLess(elsewhere, 3)
        self.assertLess(card, 0.5, "a card does not read all 2000 channels")
        # One more and one less (MC6, MC17): the work grows with the change, and the lock is held only for it.
        self.settings["channels"].append("y")
        held, take, release = [], overview._tagging.acquire, overview._tagging.release

        async def acquire():
            await take()
            held.append(time.perf_counter())

        def let_go():
            held[-1] = time.perf_counter() - held[-1]
            release()
        timings = []
        with patch.object(overview._tagging, "acquire", acquire), patch.object(overview._tagging, "release", let_go):
            for channels, previous in ((["a", *many, "y"], ["a", *many]), (["a", *many], ["a", *many, "y"])):
                cpu = time.process_time()
                got = self.put(own, channels=channels, previous=previous)
                timings.append(time.process_time() - cpu)
                self.assertEqual(got.status_code, 200, got.text[:300])
        print(f"2000 channels, one more / one less: {timings[0] * 1000:.0f} / {timings[1] * 1000:.0f} ms CPU, "
              f"lock held {max(held) * 1000:.0f} ms")
        self.assertLess(max(held), 0.5)
        got = self.put(own, channels=["x5"], previous=["a", *many])
        self.assertEqual(got.status_code, 200)

    def test_256_channels(self):
        own = self.own()
        self.settings["channels"] += [f"x{i}" for i in range(255)]
        wanted = ["a", *(f"x{i}" for i in range(255))]
        got = self.put(own, channels=wanted, previous=["a"])
        self.assertEqual(got.status_code, 200, got.text[:300])
        self.assertEqual(len(got.json()["workspace"]["channels"]), 256)
        got = self.put(own, channels=["x7"], previous=list(reversed(wanted)))
        self.assertEqual(got.status_code, 200)
        self.assertEqual([c["channel"] for c in got.json()["workspace"]["channels"] if not c["off"]], ["x7"])

    def test_no_message_for_a_channel_that_is_gone(self):
        own = self.own()
        self.put(own, channels=["a", "b", "c"])
        self.settings["channels"].remove("c")  # deleted while its link is still in the group
        self.sent.clear()
        got = self.client.put(f"/api/workspaces/own/{own}/link", json={"folder": self.folder("q")})
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual(self.listed({"a", "b"}), {"a", "b"})
        self.assertEqual({m["type"] for m in self.sent}, {"workspaces"})
        self.assertNotIn("c", [c["channel"] for c in got.json()["workspace"]["channels"]])

    def test_no_message_for_a_joined_channel_its_host_deleted(self):
        own = self.own()
        self.put(own, channels=["a", "b"])
        token = "9" * 32
        with self.db() as db, db:  # #j: a joined channel in the group
            db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, "guest:j:room:me", "8" * 32, str(self.base / "p")))
            db.execute("INSERT INTO own_links(token,own) VALUES(?,?)", (token, own))
        member = SimpleNamespace(ended=None)
        change = patch.object(shared, "guest", SimpleNamespace(all={"j": member}))
        change.start()
        self.addCleanup(change.stop)
        self.assertIn("j", [c["channel"] for c in self.client.get(f"/api/workspaces/own/{own}").json()["workspace"]["channels"]])
        member.ended = "deleted"
        self.sent.clear()
        got = self.client.put(f"/api/workspaces/own/{own}/link", json={"folder": self.folder("q")})
        self.assertEqual(got.status_code, 200, got.text)
        self.assertNotIn("j", [c["channel"] for c in got.json()["workspace"]["channels"]])
        self.assertEqual(self.listed({"a", "b"}), {"a", "b"})
        self.assertNotIn("j", {c for m in self.sent for c in m.get("channels") or [m.get("channel")]})

    def test_link_moves_the_group(self):
        own = self.own()
        self.put(own, channels=["a", "b"])
        self.sent.clear()
        got = self.client.put(f"/api/workspaces/own/{own}/link", json={"folder": self.folder("q")})
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual(got.json()["workspace"]["folder"], "q")
        self.assertEqual(self.listed({"a", "b"}), {"a", "b"})
        self.assertEqual(self.client.put(f"/api/workspaces/own/{own}/link", json={"folder": "nope"}).status_code, 409)
        self.assertEqual(self.client.put("/api/workspaces/own/x/link", json={"folder": self.folder("q")}).status_code, 404)

    def test_elsewhere_lists_one_workspace_once(self):
        own = self.own()
        self.put(own, channels=["a", "b", "c"])
        self.create("general", "blog", "q")
        rows = self.client.get("/api/workspaces/elsewhere", params={"channel": "general"}).json()["workspaces"]
        self.assertEqual(sorted(r["name"] for r in rows), ["shop"])
        self.assertEqual((rows[0]["own_id"], len(rows[0]["channels"])), (own, 3))
        rows = self.client.get("/api/workspaces/elsewhere", params={"channel": "b"}).json()["workspaces"]
        self.assertEqual([r["name"] for r in rows], ["blog"], "this channel has shop already")


class AccessEnds(Base):
    """Every path that deletes a link or gives it another folder closes what is open through it, after the commit."""

    def setUp(self):
        super().setUp()
        self.heard = []
        self.own_hooks("access_removed_hooks")
        workspaces.access_removed_hooks.append(lambda c, t: self.heard.append((c, t)))
        self.create("a", "shop", "p")
        self.own = self.row("a", "shop")["own_id"]
        asyncio.run(workspaces.tag(self.own, "b"))
        self.a, self.b = self.row("a", "shop")["link_id"], self.row("b", "shop")["link_id"]
        self.heard.clear()

    def test_remove_closes_only_that_channel(self):
        workspaces.local(self.config, "b")
        self.assertEqual(self.heard, [], "a read ends nothing")
        asyncio.run(workspaces.edit("b", self.row("b", "shop")["id"]))
        self.assertEqual(self.heard, [("b", self.b)])

    def test_channel_delete(self):
        workspaces.delete_channel(self.config, "b")
        self.assertEqual(self.heard, [("b", self.b)])

    def test_untagged_links_without_a_channel(self):
        workspaces.untag(self.own, "a")
        self.assertEqual(self.heard, [("a", self.a)])
        asyncio.run(workspaces.edit("b", self.row("b", "shop")["id"]))  # its last active channel: #a's link goes too
        self.assertEqual(sorted(self.heard), sorted([("a", self.a), ("b", self.b), ("a", self.a)]))

    def moved(self):
        got = []
        self.own_hooks("folder_moved_hooks")
        workspaces.folder_moved_hooks.append(lambda c, t, old, new: got.append((c, t)))
        return got

    def test_another_folder_for_one_channel(self):
        moved = self.moved()
        asyncio.run(workspaces.relink("b", self.row("b", "shop")["id"], self.folder("q")))
        self.assertEqual(moved, [("b", self.b)], "open files stay with the old folder (MC2's folder_moved hooks)")
        self.assertEqual(self.heard, [], "the access itself stays")

    def test_no_folder_for_one_channel(self):
        workspaces.link(self.data, self.b, None)
        self.assertEqual(self.heard, [("b", self.b)])

    def test_moving_the_group(self):
        moved = self.moved()
        asyncio.run(workspaces.relink_own(self.own, self.folder("q")))
        self.assertEqual(sorted(moved), sorted([("a", self.a), ("b", self.b)]))
        self.assertEqual(self.heard, [])

    def test_a_joined_channel_its_host_deleted(self):
        token = "9" * 32
        with self.db() as db, db:
            db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, "guest:j:room:me", "8" * 32, str(self.base / "p")))
        self.heard.clear()
        with self.db() as db, db:  # as workspace_teams.channel_gone does it
            db.execute("DELETE FROM links WHERE token=?", (token,))
        self.assertEqual(self.heard, [("j", token)])

    def becomes_team(self, channel="b", room="r1"):
        """#channel becomes a hosted channel, as routes/sharing.py does it."""
        shared = sqlite3.connect(":memory:")
        shared.executescript("""CREATE TABLE workspace_names(id TEXT PRIMARY KEY, scope TEXT, name TEXT COLLATE NOCASE);
                                CREATE TABLE workspace_off(room TEXT, workspace TEXT, member TEXT, had INTEGER NOT NULL DEFAULT 0,
                                PRIMARY KEY(room,workspace,member))""")
        self.assertTrue(workspaces.to_shared(self.config, shared, channel, room))
        state.room_settings["channels"].remove(channel)
        change = patch.object(state, "sharing", SimpleNamespace(rooms={channel: room}))
        change.start()
        self.addCleanup(change.stop)
        return shared

    def links(self):
        with self.db() as db:
            return {t: scope for t, scope in db.execute("SELECT token,scope FROM links")}

    def test_untagged_then_team_then_another_folder(self):  # MC6, 1
        workspaces.untag(self.own, "b")
        shared = self.becomes_team()
        key = self.row("a", "shop")["id"]
        self.assertEqual(shared.execute("SELECT room,member,had FROM workspace_off").fetchall(), [("r1", "owner", 1)],
                         "still untagged in the team channel: hidden from its members")
        self.assertTrue(workspaces.is_off(self.b))
        self.heard.clear()
        asyncio.run(workspaces.relink("a", key, self.folder("q")))
        self.assertEqual(list(self.links()), [self.a], "no off link left in the team channel")
        self.assertEqual(self.heard, [("b", self.b)])

    def test_team_then_tag_untag_then_another_folder_or_remove(self):  # MC6, 2 and 3
        for how in ("folder", "remove"):
            with self.subTest(how):
                with self.db() as db, db:
                    db.execute("DELETE FROM links")
                self.heard.clear()
                self.create("a", "shop", "p")
                own, a = self.row("a", "shop")["own_id"], self.row("a", "shop")["link_id"]
                token = uuid.uuid4().hex  # the link tag_team makes in the hosted #h
                with self.db() as db, db:
                    db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, "host:r2", uuid.uuid4().hex, str(self.base / "p")))
                    db.execute("INSERT INTO own_links(token,own) VALUES(?,?)", (token, own))
                with patch.object(state, "sharing", SimpleNamespace(rooms={"h": "r2"})):
                    workspaces.set_off(token, True)
                    self.heard.clear()
                    if how == "folder":
                        asyncio.run(workspaces.relink("a", self.row("a", "shop")["id"], self.folder("q")))
                        self.assertEqual(list(self.links()), [a])
                    else:
                        asyncio.run(workspaces.edit("a", self.row("a", "shop")["id"]))
                        self.assertEqual(self.links(), {})
                    self.assertIn(("h", token), self.heard)

    def test_channel_delete_of_the_last_active_channel_leaves_no_orphans(self):  # MC6's model, c10b
        for listed in (True, False):  # the channel list may still name it, or not any more (ws.py removes it first)
            with self.subTest(listed=listed):
                with self.db() as db, db:
                    db.execute("DELETE FROM links")
                    db.execute("DELETE FROM workspace_names")
                self.settings["channels"][:] = ["general", "a", "b"]
                self.create("a", "blog", "p")  # create L1, tag L2, untag L1, delete L2
                own = self.row("a", "blog")["own_id"]
                asyncio.run(workspaces.tag(own, "b"))
                workspaces.untag(own, "a")
                if not listed:
                    self.settings["channels"].remove("b")
                workspaces.delete_channel(self.config, "b")
                self.assertEqual(self.links(), {}, "create, tag, untag, delete the tagged channel")
                self.settings["channels"][:] = ["general", "a", "b"]
                self.create("a", "solo", "p")  # one channel only, deleted
                if not listed:
                    self.settings["channels"].remove("a")
                workspaces.delete_channel(self.config, "a")
                self.assertEqual(self.links(), {}, "create, delete its channel")

    def test_channel_delete_keeps_groups_with_another_active_channel(self):
        workspaces.untag(self.own, "a")
        self.create("a", "other", "p2")
        workspaces.delete_channel(self.config, "a")
        self.assertEqual(set(self.links()), {self.b}, "#b stays; #a's links (off or not) go with #a")

    def test_nothing_when_it_was_not_saved(self):
        with self.assertRaises(RuntimeError):
            with self.db() as db, db:
                db.execute("DELETE FROM links WHERE token=?", (self.b,))
                raise RuntimeError("stopped before the commit")
        with self.db() as db:
            db.execute("DELETE FROM links WHERE token=?", (self.b,))  # closed without a commit
        self.assertEqual(self.heard, [])
        self.assertTrue(self.row("b", "shop"))

    def test_a_channel_whose_host_deleted_it_is_gone(self):
        member = SimpleNamespace(ended=None)
        with patch.object(shared, "guest", SimpleNamespace(all={"j": member})):
            self.assertEqual(workspaces.place("guest:j:room:me"), ("j", "joined"))
            self.assertTrue(workspaces.channel_alive("j"))
            member.ended = "deleted"  # it stays listed until the person leaves it
            self.assertIsNone(workspaces.place("guest:j:room:me"))
            self.assertFalse(workspaces.channel_alive("j"))
            self.assertFalse(overview._known("j"))
            member.ended = "removed"
            self.assertFalse(workspaces.channel_alive("j"))
        self.assertTrue(workspaces.channel_alive("a"))
        self.assertFalse(workspaces.channel_alive("gone"))

    def test_the_real_terminal_and_live_window_close(self):
        from wingsdesk.server import workspace_live
        from wingsdesk.server.routes import workspace_terminal
        if not hasattr(workspace_live, "access_removed") or not hasattr(workspace_terminal, "_active"):
            self.skipTest("live/terminal hooks come with MC2")

        class Terminal:
            why = ""

            def __init__(self, link):
                self.link = link

            def end(self, why):
                self.why = why

        class Live:
            gate, by_path = None, {}

            def __init__(self):
                self.removed = set()

            def stop_sending(self, token):
                self.removed.add(token)
        in_a, in_b, live = Terminal(self.a), Terminal(self.b), Live()
        with patch.dict(workspace_terminal._active, {object(): in_a, object(): in_b}):
            workspace_live._lives.add(live)
            for hook in (workspace_live.access_removed, workspace_terminal.access_removed):
                if hook not in workspaces.access_removed_hooks:
                    workspaces.access_removed_hooks.append(hook)
            asyncio.run(workspaces.edit("b", self.row("b", "shop")["id"]))
        self.assertTrue(in_b.why, "#b's terminal ended")
        self.assertEqual(in_a.why, "", "#a's terminal on the same folder stays")
        self.assertEqual(live.removed, {self.b}, "nothing more is sent through #b's link")


class Hooks(unittest.TestCase):
    own_hooks = Base.own_hooks

    def test_every_hook_runs_at_once_also_after_one_fails(self):
        got = []

        def broken(channel, token):
            raise RuntimeError("closed already")
        self.own_hooks("access_removed_hooks")
        workspaces.access_removed_hooks.extend([broken, lambda c, t: got.append((c, t))])
        with self.assertLogs("wingsdesk.server.workspaces", "ERROR"):
            workspaces.on_access_removed("b", "t" * 32)
        self.assertEqual(got, [("b", "t" * 32)], "synchronously, before the PUT returns")

    def test_live_and_terminal_listen_to_the_list_that_untag_calls(self):
        """From MC9 (LiveFanOut). Needs the live and terminal work of MC2: skipped in a copy without it."""
        from wingsdesk.server import workspace_live
        from wingsdesk.server.routes import workspace_terminal
        if not hasattr(workspace_live, "access_removed"):
            self.skipTest("live/terminal hooks come with MC2")
        hooks = workspaces.access_removed_hooks
        self.assertIn(workspace_live.access_removed, hooks, "live views never hear of an untag")
        self.assertIn(workspace_terminal.access_removed, hooks, "terminals of #b keep running after untag")


if __name__ == "__main__":
    unittest.main()
