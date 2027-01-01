"""Full system orders must remain individual across disk, pause and pickup."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from wingsdesk.agents import wrapper
from wingsdesk.agents.trigger_queue import Snapshot, append
from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.usage_pause import KEEP, UsagePause, handover


def orders():
    return [dict(channel="one", sender="Alex", text="Alex: @bot " + text,
                 selection_version="v1", **fields)
            for text, fields in [
                ("ordinary", {}),
                ("first", dict(system_message=101, system_grant="g1", system_from="user1")),
                ("second", dict(system_message=102, system_grant="g1", system_from="user1")),
                ("third", dict(system_message=103, system_grant="g2", system_from="user2")),
                ("quoted system_grant=g1", {})]]


class OrderQueue(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "bot_queue.jsonl"
        self.trigger = AgentTrigger(Mock(**{"get_instance.return_value": {}}), self.folder)
        self.trigger.selection_version = lambda name, channel: "v1"

    def assert_separate(self, rows):
        expected = orders()[1:4]
        actual = [r for r in rows if r.get("system_grant")]
        keys = ("system_from", "system_grant", "system_message", "text", "selection_version", "channel")
        self.assertEqual([[r.get(k) for k in keys] for r in actual],
                         [[r[k] for k in keys] for r in expected])
        for r in rows:
            if r.get("system_grant"):
                self.assertFalse(r.get("prompt"))
            else:
                for item in expected:
                    self.assertNotIn(item["text"], str(r))

    def test_pause_isolation(self):
        self.assert_separate(handover(orders()))

    def test_restart(self):
        with patch("wingsdesk.server.agent_profile.event"):
            self.trigger.pause = UsagePause(self.folder)
            self.trigger.pause.limit("bot")
            for row in orders():
                fields = {k: v for k, v in row.items() if k.startswith("system_")}
                self.trigger.trigger_sync("bot", row["text"], channel="one", named=True,
                                          guest=True, **fields)
            self.assertFalse(self.path.exists())
            self.trigger.pause = UsagePause(self.folder)
            self.trigger.release("bot")
            self.assertEqual(self.trigger.release("bot"), 0)
        self.assert_separate([json.loads(line) for line in self.path.read_text().splitlines()])

    def test_batch_boundaries(self):
        rows = orders()
        for row in [rows[0], *rows, rows[-1]]:
            append(self.path, row)
        stop = threading.Event()
        observed = []
        original = Snapshot.batches

        def capture(snapshot, selected, destination):
            for end, group in original(snapshot, lambda *_: True, destination):
                observed.append([r["text"] for r in group])
                snapshot.skip(end)
            return ()

        with patch.object(Snapshot, "batches", capture), patch.object(
                wrapper.time, "sleep", side_effect=lambda _: stop.set()):
            wrapper._queue_watcher(lambda: ("bot", self.path), self.fail, stop_event=stop)
        self.assertEqual(observed, [[row["text"]] * (1 if "system_grant" in row else 2)
                                    for row in rows])

    def test_pause_overflow_and_concurrent_release(self):
        from concurrent.futures import ThreadPoolExecutor

        pause = UsagePause(self.folder)
        template = orders()[1]
        with patch("wingsdesk.server.agent_profile.event"):
            pause.limit("bot")
            for n in range(KEEP + 5):
                pause.hold("bot", dict(template, text=f"order {n}", system_grant=f"id{n}"))
            restored = UsagePause(self.folder)
            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(restored.release, ["bot"] * 4))
        self.assertEqual(sorted(len(rows) for rows, _ in results), [0, 0, 0, KEEP])
        self.assertEqual(sum(count for _, count in results), 5)
        rows = [row for held, dropped in results for row in handover(held, dropped)]
        self.assertEqual(len(rows), KEEP)
        self.assertEqual([(r["text"], r["system_grant"]) for r in rows],
                         [(f"order {n}", f"id{n}") for n in range(5, KEEP + 5)])

    def test_corrupt_pause_does_not_restore_orders(self):
        pause = UsagePause(self.folder)
        with patch("wingsdesk.server.agent_profile.event"):
            pause.limit("bot")
            pause.hold("bot", orders()[1])
            raw = pause.path.read_bytes()
            for damage in (raw[:-3], b"\xff", b"[]", b'{"bot":false}'):
                with self.subTest(damage=damage[:10]):
                    pause.path.write_bytes(damage)
                    self.assertEqual(UsagePause(self.folder).release("bot"), ([], 0))

    def test_damaged_queue_restart_preserves_valid_orders_once(self):
        from wingsdesk.agents.trigger_queue import pickup

        rows = orders()
        for row in rows:
            append(self.path, row)
            with self.path.open("ab") as stream:
                stream.write(b'{"system_grant":\n\xff\nnull\n')
        delivered = []
        for restart in (True, False):
            with pickup(self.path) as snapshot:
                self.assertIsNotNone(snapshot)
                for end, batch in snapshot.batches(lambda *_: True, lambda r: r.get("system_message")):
                    self.assertTrue(snapshot.deliver(end, lambda: delivered.extend(batch) or True))
                    if restart and len(delivered) == 2:
                        break
        self.assertEqual(delivered, rows)
        with pickup(self.path) as empty:
            self.assertIsNone(empty)
