import json
import tempfile
import unittest
from pathlib import Path

from wingsdesk.server.store import MessageStore


class HistorySeek(unittest.TestCase):
    def test_sparse_and_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "room.jsonl"
            rows = [dict(sender="a", text="x", id=i*3, channel="ab"[i%2],
                         type="leave" if i%9 == 0 else "chat") for i in range(3200)]
            for legacy in (False, True):
                if legacy:
                    rows[4], rows[-1] = rows[-1], rows[4]
                path.write_text("".join(json.dumps(row)+"\n" for row in rows))
                store = MessageStore(path)
                for cursor in (-1, 18, 3500, 9597, 9999):
                    for ch in "ab":
                        visible = [r for r in rows if r["channel"] == ch and r["type"] != "leave"]
                        self.assertEqual(store.get_since(cursor, ch), [r for r in visible if r["id"] > cursor])
                        older = [r for r in visible if r["id"] < cursor]
                        for limit in (0, 1, 50, 1000, 1100, None):
                            page, more = store.history_page([ch], limit, cursor)
                            expected = older[-min(limit or 1000, 1000):] if limit != 0 else []
                            self.assertEqual(page, expected)
                            extra = len(older) > 1000 and (limit is None or limit > 1000)
                            self.assertEqual(more, {ch: [expected[0]["id"], None if limit is None else limit-1000]} if extra else {})
