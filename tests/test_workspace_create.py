"""A workspace needs a name and a folder that this person uses only once. Change tracking starts when asked."""
import asyncio
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from wingsdesk.server import state, workspaces
from wingsdesk.server.changes import ChangesError


class Create(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data = self.base / "data"
        self.config = {"server": {"data_dir": str(self.data)}}
        self.settings = {"channels": ["general", "other"]}
        for key, value in (("config", self.config), ("room_settings", self.settings), ("sharing", None)):
            change = patch.object(state, key, value, create=True)
            change.start()
            self.addCleanup(change.stop)

    def test_a_new_window_starts_with_its_folder_as_first_workspace(self):
        project = self.base / "2 my shop"
        project.mkdir()
        workspaces.first(self.config, str(project))
        row, = workspaces.local(self.config, "general")
        self.assertEqual((row["name"], row["linked"], row["folder"]), ("project-2-my-shop", True, "2 my shop"))
        workspaces.first(self.config, str(project))
        self.assertEqual(len(workspaces.local(self.config, "general")), 1, "a restart adds nothing")
        with workspaces.closing(workspaces.database(self.data)) as db, db:
            db.execute("DELETE FROM workspace_names")
            db.execute("DELETE FROM links")
        workspaces.first(self.config, str(project))
        self.assertEqual(workspaces.local(self.config, "general"), [], "removed stays removed")

    def test_rename_and_remove(self):
        made = self.create("general", "shop", self.folder("a"))
        self.create("general", "blog", self.folder("b"))
        edit = lambda *a: asyncio.run(workspaces.edit("general", *a))
        self.refused("named blog", edit, made["id"], "Blog")
        edit(made["id"], "store")
        row = next(r for r in workspaces.local(self.config, "general") if r["id"] == made["id"])
        self.assertEqual((row["name"], row["folder"], row["link_id"]), ("store", "a", made["link_id"]))
        (self.base / "a" / "note.txt").write_text("kept")
        edit(made["id"])
        self.assertEqual([r["name"] for r in workspaces.local(self.config, "general")], ["blog"])
        self.assertEqual((self.base / "a" / "note.txt").read_text(), "kept")
        with self.assertRaises(ChangesError):
            workspaces.root(self.config, made["link_id"])
        again = self.create("other", "store", self.folder("a"))
        self.assertNotIn(again["id"], (made["id"],), "what was approved for the old one can't reach the new one")
        self.assertNotEqual(again["link_id"], made["link_id"])

    def folder(self, name):
        (self.base / name).mkdir(exist_ok=True)
        return workspaces.pick(self.data, self.base / name)["pick"]

    def create(self, channel, name, pick=None):
        return asyncio.run(workspaces.create(channel, name, pick))

    def refused(self, words, work, *args):
        with self.assertRaises(HTTPException) as caught:
            work(*args)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn(words, caught.exception.detail)

    def test_name_and_folder_are_used_once_in_all_own_channels(self):
        made = self.create("general", "shop", self.folder("a"))
        self.assertTrue(made["linked"])
        self.assertFalse(made["git"])
        self.refused("named shop", self.create, "other", "SHOP", self.folder("b"))
        self.refused("belongs to your workspace shop", self.create, "other", "blog", self.folder("a"))
        self.assertEqual(workspaces.local(self.config, "other"), [], "nothing is left behind")
        blog = self.create("other", "blog", self.folder("b"))
        move = lambda pick: asyncio.run(workspaces.relink("other", blog["id"], pick))
        self.refused("belongs to your workspace shop", move, self.folder("a"))
        self.assertTrue(move(self.folder("b"))["linked"], "its own folder again is fine")
        self.assertNotIn(str(self.base), str(workspaces.local(self.config, "general")))

    def test_a_deleted_channel_or_an_unlinked_folder_blocks_nothing(self):
        made = self.create("other", "shop", self.folder("a"))
        workspaces.link(self.data, made["link_id"], None)
        again = self.create("general", "shop", self.folder("a"))
        self.settings["channels"].remove("general")
        self.settings["channels"].append("new")
        self.assertTrue(self.create("new", "shop", self.folder("a"))["linked"])
        self.assertNotEqual(again["id"], made["id"])

    def test_only_a_folder_chosen_in_the_app(self):
        for bad in ("0" * 32, str(self.base), 5, ""):
            self.refused("Choose the folder again", self.create, "general", "shop", bad)
        self.assertEqual(workspaces.local(self.config, "general"), [])

    def test_tracking_starts_once_and_keeps_the_files(self):
        pick = self.folder("a")
        (self.base / "a" / "note.txt").write_text("mine")
        made = self.create("general", "shop", pick)
        workspaces.track(self.config, made["link_id"])
        workspaces.track(self.config, made["link_id"])
        self.assertEqual((self.base / "a" / "note.txt").read_text(), "mine")
        self.assertTrue(workspaces.local(self.config, "general")[0]["git"])
        count = subprocess.run(["git", "-C", str(self.base / "a"), "rev-list", "--all", "--count"], capture_output=True, text=True)
        self.assertEqual(count.stdout.strip(), "0", "nothing is committed")

    def test_never_the_whole_home_folder(self):
        made = self.create("general", "home", self.folder("a"))
        with patch.object(Path, "home", return_value=self.base / "a"), self.assertRaises(ChangesError):
            workspaces.track(self.config, made["link_id"])
        self.assertFalse((self.base / "a" / ".git").exists())

    def test_an_older_database_gets_the_new_column(self):
        self.data.mkdir()
        db = sqlite3.connect(self.data / "workspaces.sqlite3")
        db.execute("CREATE TABLE links(token TEXT PRIMARY KEY, scope TEXT, workspace TEXT, folder TEXT, UNIQUE(scope,workspace))")
        db.commit()
        db.close()
        self.assertTrue(self.create("general", "shop", self.folder("a"))["linked"])
        self.assertTrue(self.create("general", "blog", self.folder("b"))["linked"])

    def shared(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE workspace_names(id TEXT PRIMARY KEY, scope TEXT, name TEXT COLLATE NOCASE, UNIQUE(scope,name))")
        return db

    def links(self):
        with workspaces.closing(workspaces.database(self.data)) as db:
            return {token: (scope, folder) for token, scope, folder in db.execute("SELECT token,scope,folder FROM links")}

    def test_a_channel_that_becomes_shared_keeps_its_workspaces(self):
        made = self.create("other", "shop", self.folder("a"))
        stays = self.create("general", "blog", self.folder("b"))
        db = self.shared()
        self.assertTrue(workspaces.to_shared(self.config, db, "other", "r1"))
        self.assertEqual(db.execute("SELECT * FROM workspace_names").fetchall(), [(made["id"], "r1", "shop")])
        self.assertEqual(self.links(), {made["link_id"]: ("host:r1", str(self.base / "a")), stays["link_id"]: ("local:general", str(self.base / "b"))})
        self.assertEqual(workspaces.root(self.config, made["link_id"]), self.base / "a")
        self.assertEqual(workspaces.local(self.config, "other"), [])
        self.assertFalse(workspaces.to_shared(self.config, db, "other", "r1"), "a second time there is nothing to do")

    def test_an_interrupted_move_is_finished_at_the_next_start(self):
        made = self.create("other", "shop", self.folder("a"))
        db = self.shared()
        db.execute("INSERT INTO workspace_names VALUES(?,?,?)", (made["id"], "r1", "shop"))  # the first step was done
        workspaces.decorate(self.data, "host:r1", [dict(id=made["id"], name="shop")])  # and the list was opened
        self.assertEqual(len(self.links()), 2)
        workspaces.to_shared(self.config, db, "other", "r1")
        self.assertEqual(self.links(), {made["link_id"]: ("host:r1", str(self.base / "a"))})
        self.assertEqual(db.execute("SELECT count(*) FROM workspace_names").fetchone()[0], 1)

    def test_a_member_made_one_with_the_same_name_meanwhile(self):
        made = self.create("other", "Shop", self.folder("a"))
        db = self.shared()
        db.execute("INSERT INTO workspace_names VALUES(?,?,?)", ("b" * 32, "r1", "shop"))
        workspaces.to_shared(self.config, db, "other", "r1")
        self.assertEqual(dict(db.execute("SELECT id,name FROM workspace_names")), {"b" * 32: "shop", made["id"]: "Shop-2"})


if __name__ == "__main__":
    unittest.main()
