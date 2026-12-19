import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wingsdesk.server.store import MessageStore


class AtomicLog(unittest.TestCase):
    def test_recovery(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "log"
        store = MessageStore(str(path))
        mid = store.add("me", "hello")["id"]
        store.add_todo(mid)
        original = path.read_bytes()
        for fail, operation in [
            ("fsync", lambda: store.update_message(mid, {"text": "new"})),
            ("replace", lambda: store.delete([mid])),
            ("replace", store.clear),
            ("fsync", store.flush_bulk),
        ]:
            with patch("os." + fail, side_effect=OSError()), self.assertRaises(OSError):
                operation()
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(store.get_by_id(mid)["text"], "hello")
            self.assertEqual(store.get_todo_status(mid), "todo")
            self.assertEqual(len(list(root.iterdir())), 2)
        store.update_message(mid, {"text": "世界"})
        self.assertEqual(MessageStore(str(path)).get_by_id(mid)["text"], "世界")
        store.clear()
        self.assertEqual(path.read_bytes(), b"")

    def test_a_message_after_an_unfinished_line_is_kept(self):
        for unfinished in ('{"id": 1, "te', '{"id": 1, "sender": "a", "text": "whole", "type": "chat"}', b'{"text": "caf\xc3'):
            with self.subTest(unfinished), tempfile.TemporaryDirectory() as root:
                path = Path(root) / "data" / "log.jsonl"
                MessageStore(str(path)).add("a", "one")
                with path.open("ab") as log:
                    log.write(unfinished if isinstance(unfinished, bytes) else unfinished.encode())
                MessageStore(str(path)).add("a", "two")
                texts = [m["text"] for m in MessageStore(str(path)).get_recent(10)]
                self.assertEqual((texts[0], texts[-1]), ("one", "two"))

