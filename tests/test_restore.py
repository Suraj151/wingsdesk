import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk import restore  # noqa: E402


class Restore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root, self.data, self.room = self.home / "app", self.home / "app/data", self.home / "room"
        for path, text in ((self.root / "config.toml", "[server]\nport = 8300\n"), (self.data / "jobs.json", '[{"id": 1}]'),
                           (self.data / "settings.json", '{"title": "Shop"}'), (self.data / "registry.json", "{}"),
                           (self.data / "wingsdesk_log.jsonl", '{"id": 1, "text": "hello"}\n'),
                           (self.room / ".codex/config.toml", "a = 1\n"), (self.room / "notes.txt", "mine")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.db("workspaces", "shop")
        self.place = restore.Place(self.root, self.data, self.room, self.home)

    def db(self, name, value):
        conn = sqlite3.connect(self.data / (name + ".sqlite3"))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS t(v)")
        conn.execute("INSERT INTO t VALUES(?)", (value,))
        conn.commit()
        conn.close()

    def values(self, name):
        conn = sqlite3.connect(self.data / (name + ".sqlite3"))
        try:
            return [v for v, in conn.execute("SELECT v FROM t")]
        finally:
            conn.close()

    def test_a_point_has_everything_and_is_private(self):
        point = restore.save(self.place)
        names = {p.relative_to(point).as_posix() for p in point.rglob("*") if p.is_file()}
        self.assertEqual(names, {"complete", "config.toml", "data/jobs.json", "data/settings.json", "data/wingsdesk_log.jsonl",
                                 "data/workspaces.sqlite3", "room/.codex/config.toml"})
        self.assertFalse(point.is_relative_to(self.root), "survives a new installation")
        if os.name != "nt":
            self.assertEqual(point.stat().st_mode & 0o777, 0o700)

    def test_going_back_changes_settings_and_keeps_newer_work(self):
        point = restore.save(self.place)
        (self.root / "config.toml").write_text("not toml [")
        (self.room / ".codex/hooks.json").write_text("{}")  # came later
        (self.data / "jobs.json").write_text('[{"id": 1}, {"id": 2}]')
        with (self.data / "wingsdesk_log.jsonl").open("a") as f:
            f.write('{"id": 2, "text": "newer"}\n')
        self.db("workspaces", "second")
        changed, lost, kept = restore.go_back(self.place, point)
        self.assertEqual(sorted(changed), ["config.toml", "room/.codex/hooks.json"])
        self.assertEqual((self.root / "config.toml").read_text(), "[server]\nport = 8300\n")
        self.assertFalse((self.room / ".codex/hooks.json").exists())
        self.assertEqual(len(json.loads((self.data / "jobs.json").read_text())), 2)
        self.assertIn("newer", (self.data / "wingsdesk_log.jsonl").read_text())
        self.assertEqual(self.values("workspaces"), ["shop", "second"])
        self.assertEqual((kept / "config.toml").read_text(), "not toml [")

    def test_a_broken_content_file_comes_from_the_point(self):
        point = restore.save(self.place)
        (self.data / "jobs.json").write_text('[{"id": 1')
        (self.data / "workspaces.sqlite3").write_bytes(b"rubbish" * 400)
        changed, lost, kept = restore.go_back(self.place, point)
        self.assertEqual(sorted(changed), ["data/jobs.json", "data/workspaces.sqlite3"])
        self.assertEqual(json.loads((self.data / "jobs.json").read_text()), [{"id": 1}])
        self.assertEqual(self.values("workspaces"), ["shop"])
        self.assertTrue((kept / "data/workspaces.sqlite3").read_bytes().startswith(b"rubbish"))
        self.assertEqual(restore.go_back(self.place, point), ([], [], None))

    def test_a_broken_file_without_a_copy_is_put_aside(self):
        point = restore.save(self.place)
        (self.data / "rules.json").write_text("{")
        self.assertEqual(restore.go_back(self.place, point)[:2], ([], ["data/rules.json"]))
        self.assertFalse((self.data / "rules.json").exists())
        self.assertEqual(restore.broken(self.place), [])

    def test_a_broken_content_file_takes_the_newest_copy(self):
        old = restore.save(self.place)
        (self.data / "jobs.json").write_text('[{"id": 1}, {"id": 2}]')
        restore.save(self.place)
        (self.data / "jobs.json").write_text("[")
        restore.go_back(self.place, old)
        self.assertEqual(len(json.loads((self.data / "jobs.json").read_text())), 2)

    def test_a_broken_state_is_never_kept_as_a_way_back(self):
        (self.data / "jobs.json").write_text("{")
        self.assertIsNone(restore.save(self.place))
        self.assertEqual(restore.points(self.place), [])

    def test_an_interrupted_copy_is_no_point(self):
        with patch.object(restore, "_copy", side_effect=OSError("disk full")), self.assertRaises(OSError):
            restore.save(self.place)
        self.assertEqual(list(self.place.store.iterdir()), [])
        (self.place.store / "20260101-000000").mkdir()
        self.assertEqual(restore.points(self.place), [])
        with self.assertRaises(ValueError):
            restore.go_back(self.place, self.place.store / "20260101-000000")

    def test_only_the_last_few_stay(self):
        made = [restore.save(self.place) for _ in range(restore.KEEP + 3)]
        self.assertEqual(len(restore.points(self.place)), restore.KEEP)
        self.assertIn(made[-1], restore.points(self.place))

    def test_earlier_days_stay_after_many_starts(self):
        for day in range(10, 18):
            for clock in ("080000", "200000"):
                folder = self.place.store / f"202001{day}-{clock}"
                folder.mkdir(parents=True)
                (folder / "complete").touch()
        for _ in range(6):
            restore.save(self.place)
        self.assertEqual([p.name for p in restore.points(self.place)][restore.KEEP:],
                         ["20200117-200000", "20200116-200000", "20200115-200000", "20200114-200000"])

    def test_an_extra_window_leaves_the_apps_settings(self):
        place = restore.Place(None, self.data, None, self.home)
        point = restore.save(place)
        self.assertFalse((point / "config.toml").exists())
        (self.root / "config.toml").write_text("[")
        self.assertEqual(restore.broken(place), [])
        self.assertEqual(restore.go_back(place, point), ([], [], None))
        restore.start_fresh(place)
        self.assertEqual((self.root / "config.toml").read_text(), "[")

    def test_start_fresh_and_back(self):
        kept = restore.start_fresh(self.place)
        self.assertEqual([p.name for p in self.data.iterdir()], ["registry.json"])
        self.assertTrue((self.root / "config.toml").is_file(), "it can be read, so it stays")
        self.assertEqual((self.room / "notes.txt").read_text(), "mine")
        (self.data / "jobs.json").write_text('[{"id": 9}]')
        again = restore.undo_fresh(self.place, kept)
        self.assertEqual(json.loads((self.data / "jobs.json").read_text()), [{"id": 1}])
        self.assertEqual(self.values("workspaces"), ["shop"])
        self.assertEqual(json.loads((again / "data/jobs.json").read_text()), [{"id": 9}])
        with self.assertRaises(ValueError):
            restore.undo_fresh(self.place, self.room)

    def test_a_project_as_the_agents_folder_is_not_touched(self):
        place = restore.Place(self.root, self.data, None, self.home)
        restore.start_fresh(place)
        self.assertEqual((self.room / ".codex/config.toml").read_text(), "a = 1\n")
        point = restore.save(place)
        self.assertFalse((point / "room").exists())


if __name__ == "__main__":
    unittest.main()
