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

    def task_file(self, job):
        from wingsdesk.server.expectations import ExpectationStore
        store = ExpectationStore(self.data / "expectations.json").ledger("general", "room", job)
        store._save()
        return store._path

    def test_task_repair_preserves_original_and_healthy_neighbour(self):
        from wingsdesk.server.expectations import ExpectationStore
        path, other = self.task_file(1), self.task_file(2)
        original = path.read_bytes()
        point = restore.save(self.place)
        name = "data/task-ledgers/" + path.name
        other.write_bytes(other.read_bytes() + b"  ")
        healthy = other.read_bytes()
        path.write_text('{"points":[],"destination":["general","room",3]}')
        broken = path.read_bytes()
        def warning():
            return ExpectationStore(self.data / "expectations.json").has_unreadable_tasks()
        self.assertTrue(warning())
        self.assertIsNone(restore.save(self.place))
        changed, lost, kept = restore.go_back(self.place, point)
        self.assertEqual((changed, lost), ([name], []))
        self.assertEqual((kept / name).read_bytes(), broken)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(other.read_bytes(), healthy)
        self.assertFalse(warning())
        self.assertEqual(restore.go_back(self.place, point), ([], [], None))

    def test_task_restore_without_good_copy_keeps_original_and_recovers_settings(self):
        empty = restore.save(self.place)
        path = self.task_file(1)
        point = restore.save(self.place)
        saved = point / "data/task-ledgers" / path.name
        path.write_bytes(b"broken")
        settings = self.data / "settings.json"
        for corrupt in (True, False):
            with self.subTest(corrupt=corrupt):
                path.write_bytes(b"broken")
                settings.write_text("{}")
                if corrupt:
                    saved.write_text('{"points":null}')
                else:
                    saved.unlink()
                changed, lost, kept = restore.go_back(self.place, empty)
                self.assertIn("data/settings.json", changed)
                self.assertEqual(json.loads(settings.read_text()), {"title": "Shop"})
                self.assertEqual(lost, ["data/task-ledgers/" + path.name])
                self.assertEqual((kept / lost[0]).read_bytes(), b"broken")
                self.assertFalse(path.exists())

    def test_bad_task_shapes_are_unreadable(self):
        from wingsdesk.server.expectations import task_rows, task_destination
        path = self.data / "expectations.json"
        for raw in ([], {"points": [1]}, {"points": "x"}, {"points": [], "waiting": 2}):
            with self.subTest(raw=raw):
                path.write_text(json.dumps(raw))
                self.assertFalse(restore.readable(path))
                with self.assertRaises(ValueError):
                    task_rows(raw)
        ledger = self.task_file(1)
        bad = {"points": [], "destination": [1, 2]}
        ledger.write_text(json.dumps(bad))
        with self.assertRaises(ValueError):
            task_destination(ledger, bad)
        self.assertFalse(restore.readable(ledger))
        numbers = ledger.with_name(ledger.stem + "-numbers.json")
        numbers.write_text("[]")
        self.assertFalse(restore.readable(numbers))

    def test_historical_tasks_without_waiting_or_deadlines(self):
        from wingsdesk.server.expectations import ExpectationStore
        path = self.data / "expectations.json"
        row = dict(id=1, words="keep", when="always", channel="general", by="codex", message_id=12)
        path.write_text(json.dumps({"points": [row]}))
        ledger = self.task_file(1)
        ledger.write_text(json.dumps({"points": [row], "destination": ["general", "room", 1]}))
        store = ExpectationStore(path)
        self.assertFalse(store.has_unreadable_tasks())
        self.assertEqual([s._rows[0]["words"] for s in store.ledgers()], ["keep", "keep"])
        self.assertIsNotNone(restore.save(self.place))

    def test_task_start_fresh_undo_and_linked_directory(self):
        path = self.task_file(1)
        old = path.read_bytes()
        kept = restore.start_fresh(self.place)
        self.assertFalse(path.exists())
        restore.undo_fresh(self.place, kept)
        self.assertEqual(path.read_bytes(), old)
        outside = self.home / "outside"
        path.parent.rename(outside)
        path.parent.symlink_to(outside, target_is_directory=True)
        point = restore.save(self.place)
        self.assertFalse((point / "data/task-ledgers").exists())
        restore.start_fresh(self.place)
        self.assertEqual(path.read_bytes(), old)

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
