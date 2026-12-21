import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore


class DamagedBoard(unittest.TestCase):
    def test_backup_before_first_new_save(self):
        for cls in (RuleStore, JobStore):
            for data in (b'{"unfinished"', b'null', b'[{}]', b'{"rules":false}', b'\xff'):
                with self.subTest(store=cls.__name__, data=data), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "board.json"
                    path.write_bytes(data)
                    with self.assertLogs("wingsdesk.server.work_store", "WARNING"):
                        board = cls(path)
                    self.assertEqual(board.list_all(), [])
                    saved = board.backup
                    self.assertEqual(saved.read_bytes(), data)
                    self.assertEqual(saved.parent, path.parent)
                    if cls is JobStore:
                        board.create("Next", "job", "one", "Maya")
                    else:
                        board.propose("Next", "Maya")
                    self.assertEqual(saved.read_bytes(), data)
                    self.assertEqual(len(cls(path).list_all()), 1)
                    path.write_bytes(data)
                    self.assertEqual(cls(path).backup, saved, "the same damage is kept once")
                    path.write_bytes(data + b"?")
                    self.assertNotEqual(cls(path).backup, saved)
                    self.assertEqual(saved.read_bytes(), data)

    def test_cannot_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jobs.json"
            path.write_bytes(b"broken")
            with patch("wingsdesk.server.work_store.os.fsync", side_effect=OSError("full")):
                with self.assertRaises(OSError):
                    JobStore(path)
            self.assertEqual(path.read_bytes(), b"broken")
            self.assertEqual(list(path.parent.iterdir()), [path])
