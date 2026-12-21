import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.agents import claude_overview as co


class ChildCache(unittest.TestCase):
    def test_change_and_age(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "subagents"
            folder.mkdir()
            log = folder / "agent-123.jsonl"
            log.write_text("{}\n")
            with patch.object(co, "_tail_records", wraps=co._tail_records) as read:
                self.assertEqual(co._children(root)[0]["state"], "working")
                with patch.object(co.time, "time", return_value=log.stat().st_mtime + co.RECENT_SECONDS + 1):
                    self.assertEqual(co._children(root)[0]["state"], "unknown")
                self.assertEqual(read.call_count, 1)
                st = log.stat()
                log.write_text("[]\n")
                os.utime(log, ns=(st.st_atime_ns, st.st_mtime_ns + 1000000000))
                co._children(root)
                self.assertEqual(read.call_count, 2)
                with log.open("a") as stream:
                    stream.write("{}\n")
                co._children(root)
                self.assertEqual(read.call_count, 3)
                log.unlink()
                self.assertEqual(co._children(root), [])
