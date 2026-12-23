"""One own workspace in many channels, at size: 2,100 channels, one workspace tagged in 2,000 of them (cap 4,096; 4,097
must give 422), a different set of members granted in each channel, 2,000 open/close cycles of a file. Shows that memory and open files stay level, and times the lists and the PUT.

Slow (minutes), so only with WD_OWN_STRESS=1. Anything over 100 ms is printed as FLAG; the test fails on a leak, on a
request over WD_OWN_CEILING ms (default 2000), or on a wrong answer.
"""
import os
from pathlib import Path
import random
import secrets
import statistics
import tempfile
import time
import unittest

from tests.own_model import ModelServer

CHANNELS, TAGGED, CYCLES = (int(os.environ.get(k, d)) for k, d in (("WD_OWN_CHANNELS", 2100), ("WD_OWN_TAGGED", 2000), ("WD_OWN_CYCLES", 2000)))
FLAG = 100
CEILING = int(os.environ.get("WD_OWN_CEILING", 2000))


@unittest.skipUnless(os.environ.get("WD_OWN_STRESS") == "1", "WD_OWN_STRESS=1 runs the 500-channel stress test")
class OwnWorkspaceStress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="wd-own-stress-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.names = [f"s{i:03}" for i in range(CHANNELS)]
        cls.server = ModelServer(cls.tmp.name + "/app", channels=["general", *cls.names])
        cls.addClassCleanup(cls.server.stop)
        cls.folder = Path(cls.tmp.name) / "project"
        (cls.folder / "src").mkdir(parents=True)
        for n in range(50):
            (cls.folder / "src" / f"f{n}.txt").write_text(f"file {n}\n")
        (cls.folder / "a.txt").write_text("alpha\n")
        cls.timings, cls.flags = {}, []

    def pick(self, folder):
        from wingsdesk.server import workspaces
        return workspaces.pick(self.server.data, folder.resolve())["pick"]

    def timed(self, label, method, path, body=None, expect=200):
        began = time.perf_counter()
        status, got = self.server.call(method, path, body, timeout=60)
        ms = (time.perf_counter() - began) * 1000
        self.timings.setdefault(label, []).append(ms)
        self.assertEqual(status, expect, f"{label}: {status} {str(got)[:300]}")
        return got

    def report(self):
        lines = []
        for label, values in self.timings.items():
            values = sorted(values)
            p95 = values[min(len(values) - 1, int(len(values) * .95))]
            line = f"{label:38} n={len(values):5} median {statistics.median(values):7.1f} ms  p95 {p95:7.1f} ms  max {values[-1]:7.1f} ms"
            if p95 > FLAG:
                line += "  FLAG >100 ms"
                self.flags.append(label)
            lines.append(line)
        return "\n".join(lines)

    def member_rights(self, own, current):
        """Each channel has its own access layer: a different pair of 300 members in each, none shared by accident."""
        from wingsdesk.server.changes import ChangesError
        from wingsdesk.server.workspace_gate import Gate
        gate = Gate(self.server.data)
        with self.server.db() as db:
            tokens = dict(db.execute("SELECT l.scope, o.token FROM own_links o JOIN links l USING(token) WHERE o.own=?", (own,)))
        members = [f"m{i:03}" for i in range(300)]
        expected = {}
        began = time.perf_counter()
        for n, channel in enumerate(current):
            token = tokens["local:" + channel]
            chosen = {members[n % 300], members[(n * 7 + 3) % 300]}
            for member in chosen:
                gate.grant(token, member, dict(read=True, create=False, modify=n % 2 == 0, delete=False, review="end", exceptions=[]))
            expected[token] = chosen
        grant_ms = (time.perf_counter() - began) * 1000 / max(1, 2 * len(current))
        rng, checks, began = random.Random(4067), 0, time.perf_counter()
        for _ in range(3000):
            token = rng.choice(list(expected))
            member = rng.choice(members) if rng.random() < .5 else rng.choice(sorted(expected[token]))
            try:
                read = gate.allowed(token, member)["read"]
            except ChangesError:
                read = False
            checks += 1
            self.assertEqual(read, member in expected[token], f"{member} in {token[:8]}: a grant leaked across channels")
        check_ms = (time.perf_counter() - began) * 1000 / checks
        self.timings.setdefault("gate grant (per call)", []).append(grant_ms)
        self.timings.setdefault("gate allowed (per call)", []).append(check_ms)
        print(f"\nper-channel rights: {len(current)} channels x 2 members of 300, {checks} random checks, none leaked")

    def test_size(self):
        s = self.server
        made = self.timed("POST create", "POST", f"/api/workspaces?channel={self.names[0]}", {"name": "shop", "folder": self.pick(self.folder)})
        own = made.get("own_id") or next(r["own_id"] for r in s.call("GET", f"/api/workspaces?channel={self.names[0]}")[1]["workspaces"]
                                          if r["link_id"] == made["link_id"])
        for n in range(1, 10):  # other workspaces of this person, in other channels
            other = Path(self.tmp.name) / f"other{n}"
            other.mkdir()
            self.timed("POST create (others)", "POST", f"/api/workspaces?channel={self.names[n * 40]}", {"name": f"w{n}", "folder": self.pick(other)})
        # Tag: the whole list in one PUT, as the picker sends it. Cap 4,096 (decision 20:11): 4,097 is refused, nothing changes.
        self.timed("PUT 4,097 channels (422)", "PUT", f"/api/workspaces/own/{own}/channels",
                   {"channels": [f"x{i}" for i in range(4097)], "previous": [self.names[0]]}, expect=422)
        tagged = TAGGED
        began = time.perf_counter()
        status, got = s.call("PUT", f"/api/workspaces/own/{own}/channels", {"channels": self.names[:tagged], "previous": [self.names[0]]}, timeout=600)
        self.timings.setdefault(f"PUT tag {tagged} at once", []).append((time.perf_counter() - began) * 1000)
        if status == 422 and "256" in str(got):
            self.cap_finding = f"PUT of {tagged} channels -> 422, the cap is still 256 (decision 20:11: 4,096)"
            print("\nFINDING: " + self.cap_finding)
            tagged = 255  # room for the +1 timing below
            got = self.timed(f"PUT tag {tagged} at once", "PUT", f"/api/workspaces/own/{own}/channels",
                             {"channels": self.names[:tagged], "previous": [self.names[0]]})
        else:
            self.assertEqual(status, 200, str(got)[:300])
        current = self.names[:tagged]
        self.assertFalse(got.get("problems"), got.get("problems"))
        self.member_rights(own, current)
        # The lists at this size
        for _ in range(20):
            self.timed("GET /api/workspaces (tagged ch)", "GET", f"/api/workspaces?channel={random.choice(current)}")
            self.timed("GET /api/workspaces (untagged ch)", "GET", f"/api/workspaces?channel={random.choice(self.names[tagged:])}")
            self.timed("GET /api/workspaces/own", "GET", "/api/workspaces/own")
        for _ in range(5):
            rows = self.timed("GET /elsewhere (all channels)", "GET", "/api/workspaces/elsewhere?channel=general")["workspaces"]
            ours = [r for r in rows if r.get("own_id") == own]
            self.assertEqual(len(ours), 1, "elsewhere shows one row per own workspace")
            self.assertLessEqual(len(ours[0]["channels"]), 20, "a card shows at most 20 channels")
            self.assertTrue(ours[0].get("channels_more"), "and says there are more")
        for _ in range(10):
            full = self.timed("GET /api/workspaces/own/{id}", "GET", f"/api/workspaces/own/{own}")
            full = full.get("workspace", full)
            self.assertEqual(len([c for c in full["channels"] if not c["off"]]), tagged, "its own page lists every channel")
        # PUT latency: one more, one less, with previous
        for n in range(20):
            extra = self.names[tagged + n]
            self.timed("PUT +1 channel", "PUT", f"/api/workspaces/own/{own}/channels", {"channels": current + [extra], "previous": current})
            self.timed("PUT -1 channel (untag)", "PUT", f"/api/workspaces/own/{own}/channels", {"channels": current, "previous": current + [extra]})
        # WS frames a second window gets for ONE channel more and one less (decision: coalesced, one frame per 250 ms)
        from tests.own_model import Page
        page = Page(s)
        time.sleep(.5)
        page.drain()
        extra = self.names[tagged + 30]
        self.timed("PUT +1 channel", "PUT", f"/api/workspaces/own/{own}/channels", {"channels": current + [extra], "previous": current})
        self.timed("PUT -1 channel (untag)", "PUT", f"/api/workspaces/own/{own}/channels", {"channels": current, "previous": current + [extra]})
        time.sleep(1.5)
        frames = [e for e in page.drain() if e.get("type") in ("workspaces", "workspace-access-removed")]
        named = {c for e in frames for c in ([e["channel"]] if e.get("channel") else e.get("channels") or [])}
        page.close()
        print(f"\nWS frames for PUT +1 then -1 with {tagged} channels: {len(frames)} frames naming {len(named)} channels")
        self.frames = len(frames)
        self.timed("PUT stale previous", "PUT", f"/api/workspaces/own/{own}/channels", {"channels": current, "previous": current[:1]}, expect=409)
        # 2,000 open/close cycles of one file from random tagged channels: one buffer, no growth
        ids = {}

        def wid(channel):
            if channel not in ids:
                ids[channel] = next(r["id"] for r in s.call("GET", f"/api/workspaces?channel={channel}")[1]["workspaces"] if r.get("own_id") == own)
            return ids[channel]

        def cycle(n):
            channel = random.choice(current)
            client = "s" + secrets.token_hex(6)
            got = self.timed("live open", "POST", "/api/workspace-use/live/open",
                             {"channel": channel, "workspace": wid(channel), "owner": "me", "path": "a.txt" if n % 2 else f"src/f{n % 50}.txt", "client": client})
            self.timed("live leave", "POST", "/api/workspace-use/live/leave", {"channel": channel, "doc": got["doc"], "client": client})
            return got["doc"]

        for n in range(100):
            cycle(n)
        time.sleep(1.5)
        fds0, rss0 = s.used()
        random.seed(4010)
        for n in range(CYCLES):
            cycle(n)
        time.sleep(1.5)  # closed files leave the server's list at the next look
        fds1, rss1 = s.used()
        # one buffer: typing in one channel is in the text another channel opens, before any save
        a, b = current[1], current[2]
        c1 = "one" + secrets.token_hex(4)
        one = s.call("POST", "/api/workspace-use/live/open", {"channel": a, "workspace": wid(a), "owner": "me", "path": "a.txt", "client": c1})[1]
        size = len(one["text"].encode("utf-16-le")) // 2
        s.call("POST", "/api/workspace-use/live/push", {"channel": a, "doc": one["doc"], "client": c1, "version": one["version"],
                                                         "updates": [{"id": "u" + secrets.token_hex(5), "changes": [0, [0, "SHARED"], size]}]})
        two = s.call("POST", "/api/workspace-use/live/open", {"channel": b, "workspace": wid(b), "owner": "me", "path": "a.txt", "client": "two" + secrets.token_hex(4)})[1]
        print(f"\n{self.report()}\nmemory: RSS {rss0:.1f} -> {rss1:.1f} MiB ({rss1 - rss0:+.1f}), open files {fds0} -> {fds1} over {CYCLES} open/close cycles"
              f"\nchannels {CHANNELS}, tagged {tagged}, flags: {self.flags or 'none'}")
        self.assertTrue(two["text"].startswith("SHARED"), "one buffer per real file across channels")
        self.assertLess(rss1 - rss0, 25, "memory grew over the open/close cycles")
        self.assertLess(fds1 - fds0, 10, "open files grew over the open/close cycles")
        self.assertFalse(getattr(self, "cap_finding", None))
        self.assertLessEqual(self.frames, 20, "one change of one channel sends a few coalesced frames, not one per channel")
        slow = [label for label, values in self.timings.items() if max(values) > CEILING]
        self.assertEqual(slow, [], f"requests over {CEILING} ms")


if __name__ == "__main__":
    unittest.main()
