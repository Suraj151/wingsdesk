"""Quick messages for many members: bounded by bytes per member and in all, a closed window first, answers kept (suraj #4056)."""
import asyncio
import unittest

from wingsdesk.sharing import quick


def events(doc, n, size=100, kind="update"):
    return {"live": "events", "doc": doc, "events": [{"t": kind, "version": n, "pad": "x" * size}]}


class Bounds(unittest.TestCase):
    def setUp(self):
        self.members = {f"m{i}" for i in range(400)} | {"owner"}
        self.q = quick.Quick(lambda room: self.members, lambda *a: None)

    def take(self, member, after=""):
        return asyncio.run(self.q.take("room", member, after, 0, lambda: None))

    def test_bytes_per_member_and_in_all(self):
        self.take("m0")
        for n in range(2000):
            self.q.send("room", "owner", {"to": "m0", "body": events("d", n, 20_000)})
        box = self.q.boxes["room", "m0"]
        self.assertLessEqual(box.bytes, quick.BYTES)
        self.assertEqual(box.bytes, sum(r[4] for r in box.rows))
        self.assertEqual(self.q.total, box.bytes)
        old = quick.TOTAL
        quick.TOTAL = 3_000_000
        try:
            for m in ("m1", "m2", "m3"):
                self.take(m)
                for n in range(200):
                    self.q.send("room", "owner", {"to": m, "body": events("d", n, 20_000)})
            self.assertLessEqual(self.q.total, quick.TOTAL + 30_000)
            self.assertEqual(self.q.total, sum(b.bytes for b in self.q.boxes.values()))
        finally:
            quick.TOTAL = old

    def test_answers_outlive_events(self):
        self.take("m0")
        self.q.send("room", "owner", {"to": "m0", "body": {"live": "reply", "ref": "r1", "data": {"ok": True}}})
        for n in range(quick.COUNT + 50):
            self.q.send("room", "owner", {"to": "m0", "body": events("d", n)})
        refs = [r[2].get("ref") for r in self.q.boxes["room", "m0"].rows]
        self.assertIn("r1", refs)  # the oldest events went, not the answer somebody waits for

    def test_closed_window_is_not_behind_its_old_events(self):
        self.take("m0")
        for n in range(500):
            self.q.send("room", "owner", {"to": "m0", "body": events("d", n, 2000)})
        self.q.send("room", "owner", {"to": "m0", "body": events("other", 1)})
        self.q.send("room", "owner", {"to": "m0", "body": {"live": "events", "doc": "d", "events": [{"t": "closed", "why": "Access removed", "client": "c"}]}})
        got = self.take("m0")
        bodies = [r["body"] for r in got["rows"]]
        self.assertEqual([b["doc"] for b in bodies], ["other", "d"])
        self.assertEqual(bodies[-1]["events"][0]["t"], "closed")
        self.assertEqual(self.q.total, self.q.boxes["room", "m0"].bytes)

    def test_one_answer_is_small_for_a_slow_line(self):
        self.take("m0")
        for n in range(100):
            self.q.send("room", "owner", {"to": "m0", "body": events("d", n, 50_000)})
        got = self.take("m0")
        self.assertLessEqual(sum(len(str(r)) for r in got["rows"]), quick.ANSWER + 60_000)
        rest = self.take("m0", got["next"])  # nothing is lost: the next poll carries on
        self.assertEqual(rest["rows"][0]["body"]["events"][0]["version"], got["rows"][-1]["body"]["events"][0]["version"] + 1)

    def test_forget_frees_the_budget(self):
        self.take("m0")
        self.q.send("room", "owner", {"to": "m0", "body": events("d", 1, 1000)})
        self.q.forget("room", "m0")
        self.assertEqual(self.q.total, 0)


class Burst(unittest.TestCase):
    def test_a_flooding_member_is_slowed_down_typing_is_not(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from fastapi import HTTPException
        from wingsdesk.sharing.host import Host
        host, member, now = SimpleNamespace(rates={}), {"id": "m1"}, [1000.0]
        with patch("wingsdesk.sharing.host.time.monotonic", lambda: now[0]):
            for _ in range(600):  # typing and the pointer, 20 a second for 30 seconds
                Host.rate(host, member, "quick", 1800)
                Host.rate(host, member, "quick_burst", 60, 2)
                now[0] += .05
            refused = 0
            for _ in range(1000):  # then 1,000 in one second
                try:
                    Host.rate(host, member, "quick_burst", 60, 2)
                except HTTPException as error:
                    refused += error.status_code == 429
                now[0] += .001
        self.assertGreater(refused, 900)


if __name__ == "__main__":
    unittest.main()
