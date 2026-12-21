"""Real JSONL files, independent writers and simulated terminal acknowledgements."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from wingsdesk.agents import wrapper
from wingsdesk.server.agents import AgentTrigger


class QueueRecovery(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "bot_queue.jsonl"
        self.sender = AgentTrigger(None, self.folder)
        self.seen = []

    def put(self, n):
        self.sender.trigger_sync("bot", channel=f"item{n}", prompt=f"request {n}")

    def poll(self, inject=None, interrupt=False):
        stop = threading.Event()
        def pause(seconds):
            if seconds == wrapper.QUEUE_CHECK or interrupt:
                stop.set()
        def accept(text):
            self.seen.append(text)
            return True
        with patch.object(wrapper, "_fetch_active_rules", return_value=None), \
             patch.object(wrapper, "_fetch_role", return_value=""), \
             patch.object(wrapper.time, "sleep", side_effect=pause):
            wrapper._queue_watcher(lambda: ("bot", self.path), inject or accept, stop_event=stop)

    def test_writers_during_pickup(self):
        self.put(0)
        write = Path.write_text
        called = False
        def burst():
            nonlocal called
            if not called:
                called = True
                with ThreadPoolExecutor(12) as pool:
                    list(pool.map(self.put, range(1, 49)))
                asyncio.run(self.sender.trigger("bot", channel="async", prompt="request 49"))
        def clear(path, text, *a, **kw):
            if path == self.path and not text:
                burst()
            return write(path, text, *a, **kw)
        def deliver(prompt):
            burst()
            self.seen.append(prompt)
            return True
        with patch.object(Path, "write_text", clear):
            self.poll(deliver)
        self.poll()
        self.assertCountEqual(self.seen, [f"request {i}" for i in range(50)])

    def test_stop_before_delivery(self):
        self.put(1)
        self.poll(interrupt=True)
        self.put(2)
        self.poll()
        self.poll()
        self.assertEqual(self.seen, ["request 1", "request 2"])

    def test_false_or_exception_keeps_evidence_without_replaying(self):
        for i in (1, 2):
            self.put(i)
            def failed(text):
                if i == 2:
                    raise OSError("unknown result")
                return False
            with patch("builtins.print") as warning:
                self.poll(failed)
                self.assertIn("uncertain", str(warning.call_args_list).lower())
        self.poll()
        self.assertFalse(self.seen)
        copies = list(self.folder.glob("*.uncertain-*.jsonl"))
        self.assertCountEqual([json.loads(p.read_text())["prompt"] for p in copies], ["request 1", "request 2"])

    def test_interrupted_delivery_only_holds_current_request(self):
        for i in range(3):
            self.put(i)
        def crash(text):
            if text == "request 1":
                raise SystemExit
            self.seen.append(text)
            return True
        with self.assertRaises(SystemExit):
            self.poll(crash)
        with patch("builtins.print") as warning:
            self.poll()
            self.assertIn("uncertain", str(warning.call_args_list).lower())
        self.assertEqual(self.seen, ["request 0", "request 2"])
        self.assertEqual(json.loads(next(self.folder.glob("*.uncertain-*.jsonl")).read_text())["prompt"], "request 1")

    def test_distinct_prompts_in_one_channel(self):
        for prompt in ("one", "two"):
            self.sender.trigger_sync("bot", prompt=prompt)
        self.poll()
        self.assertEqual(self.seen, ["one", "two"])

    def test_competing_writers_and_watchers(self):
        import subprocess
        import sys
        from wingsdesk.agents.trigger_queue import pickup
        self.put(0)
        with pickup(self.path) as owner:
            self.assertIsNotNone(owner)
            self.poll()
            self.assertFalse(self.seen)
        code = """
import sys
from wingsdesk.server.agents import AgentTrigger
sender = AgentTrigger(None, sys.argv[1])
for i in range(int(sys.argv[2]), int(sys.argv[2]) + 10):
    sender.trigger_sync("bot", prompt=f"request {i}")
"""
        writers = [subprocess.Popen([sys.executable, "-c", code, str(self.folder), str(i)])
                   for i in range(1, 41, 10)]
        try:
            self.poll()
            while any(p.poll() is None for p in writers):
                self.poll()
                threading.Event().wait(.01)
            self.assertTrue(all(p.returncode == 0 for p in writers))
            self.poll()
            self.poll()
            self.assertCountEqual(self.seen, [f"request {i}" for i in range(41)])
        finally:
            for proc in writers:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()

    def test_process_exit_inside_send(self):
        import subprocess
        import sys
        self.put(1)
        self.put(2)
        code = """
import os, sys
from pathlib import Path
from wingsdesk.agents.trigger_queue import pickup
with pickup(Path(sys.argv[1])) as snapshot:
    snapshot.deliver(1, lambda: os._exit(73))
"""
        result = subprocess.run([sys.executable, "-c", code, str(self.path)], timeout=15)
        self.assertEqual(result.returncode, 73)
        with patch("builtins.print") as warning:
            self.poll()
            self.assertIn("uncertain", str(warning.call_args_list).lower())
        self.assertEqual(self.seen, ["request 2"])

    def test_partial_tail_does_not_consume_next_record(self):
        self.path.write_bytes(b'{"channel":')
        self.put(1)
        self.poll()
        self.assertEqual(self.seen, ["request 1"])
