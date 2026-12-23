"""Many editors on one text at once (operational transformation in live_text.LiveText.push).

The editors here are the real @codemirror/collab of static/vendor/codemirror.js (tests/live_ot_clients.mjs, in Node): the
server must bring every one of them to the same text, with every edit exactly once, whatever the order of arrival.
"""
import json
from collections import Counter
import random
import shutil
import subprocess
import unittest
from pathlib import Path

from wingsdesk.server.changes import ChangesError
from wingsdesk.server import live_text
from wingsdesk.server.live_text import LiveText, over, units

ROOT = Path(__file__).resolve().parents[1]
VENDOR, CLIENTS = ROOT / "static" / "vendor" / "codemirror.js", Path(__file__).with_name("live_ot_clients.mjs")
NODE = shutil.which("node")
BITS = ["a", "bc", "😀", "é", "x\ny", "\n", "🙂z", "日本", ""]


class Editors:
    def __init__(self):
        self.p = subprocess.Popen([NODE, "--experimental-default-type=module", "--no-warnings", str(CLIENTS), str(VENDOR)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  encoding="utf-8")

    def __call__(self, **command):
        self.p.stdin.write(json.dumps(command) + "\n")
        self.p.stdin.flush()
        out = json.loads(self.p.stdout.readline())
        if isinstance(out, dict) and "error" in out:
            raise AssertionError(out["error"])
        return out

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)
        self.p.stdout.close()


def random_set(rng, length):
    """A random ChangeSet JSON for a text of `length` UTF-16 units (positions may split nothing: ASCII base text)."""
    out, at = [], 0
    while at < length or rng.random() < .3 and len(out) < 6:
        kind = rng.random()
        n = min(length - at, rng.randint(0, 4))
        if kind < .4:
            if n:
                out.append(n)
        elif kind < .7:
            out.append([n, *rng.choice(BITS).split("\n")] if rng.random() < .8 else [n])
        else:
            out.append([0, *rng.choice(BITS[:-1]).split("\n")])
            n = 0
        at += n
        if at >= length and rng.random() < .5:
            break
    if at < length:
        out.append(length - at)
    return out


@unittest.skipUnless(NODE and VENDOR.exists(), "needs node and the vendored editor")
class MapLikeTheEditor(unittest.TestCase):
    def test_over_is_changeset_map(self):
        """The server's transform is the editor's ChangeSet.map, in both orders, also around emoji and line breaks."""
        rng, editors = random.Random(7), Editors()
        try:
            pairs = []
            for _ in range(4000):
                n = rng.randint(0, 12)
                pairs.append([random_set(rng, n), random_set(rng, n)])
            got = editors(op="map", pairs=pairs)
            for (a, b), (after, before) in zip(pairs, got):
                self.assertEqual(over(a, b), after, (a, b))
                self.assertEqual(over(a, b, True), before, (a, b))
        finally:
            editors.close()


@unittest.skipUnless(NODE and VENDOR.exists(), "needs node and the vendored editor")
class Converge(unittest.TestCase):
    def run_crowd(self, seed, n=6, steps=500, text="hello world\nsecond line\n", deletes=True, history=None, near=False):
        rng, editors = random.Random(seed), Editors()
        server = LiveText(text, 1_000_000)
        ids = [f"client{i:04d}" for i in range(n)]
        made, tokens = [0] * n, []
        stats = dict(accepted=0, stale=0, resets=0)
        try:
            editors(op="init", ids=ids, text=text)

            def pull(i):
                version = editors(op="doc", i=i)["version"]
                late = server.since(version)
                if late is None:  # the history no longer has it: the editor loads the text again (onReset)
                    stats["resets"] += 1
                    editors(op="reset", i=i, me=ids[i], text=server.text, version=server.version)
                    return
                editors(op="receive", i=i, me=ids[i], updates=late)

            def push(i):
                pending = editors(op="pending", i=i)
                if not pending["updates"]:
                    return
                if history is not None and rng.random() < .5:
                    pending["updates"] = pending["updates"][:1]
                got = server.push(ids[i], pending["version"], pending["updates"])
                if got is None:
                    stats["stale"] += 1
                    pull(i)
                else:
                    stats["accepted"] += 1
                    if rng.random() < .15:  # the answer got lost: the same updates again count once
                        self.assertIsNone(server.push(ids[i], pending["version"], pending["updates"]))

            for _ in range(steps):
                i, act = rng.randrange(n), rng.random()
                if act < .45:
                    token = f"<{len(tokens)}>" if not deletes else rng.choice(BITS[:-1])
                    tokens.append(token)
                    where = .5 if near else rng.random()
                    editors(op="edit", i=i, **{"from": where, "del": rng.random() if deletes else 0}, insert=token)
                    made[i] += 1
                elif act < .8:
                    push(i)
                else:
                    pull(i)
            for _ in range(200):  # everyone sends what is left and takes what is new
                left = 0
                for i in range(n):
                    pull(i)
                    push(i)
                    left += editors(op="doc", i=i)["pending"]
                if not left:
                    break
            for i in range(n):
                pull(i)
            final = server.text
            for i in range(n):
                doc = editors(op="doc", i=i)
                self.assertEqual(doc["text"], final, f"seed {seed}: editor {i} differs")
                self.assertEqual(doc["version"], server.version)
                self.assertEqual(doc["pending"], 0)
            if not deletes:  # nothing lost, nothing twice: every character typed is there exactly once
                self.assertEqual(Counter(final), Counter(text + "".join(tokens)), f"seed {seed}")
            if history is None and not stats["resets"]:
                counted = [sum(1 for u in server.updates if u["client"] == c) for c in ids]
                self.assertEqual(counted, made, f"seed {seed}: every edit once in the history")
            return stats
        finally:
            editors.close()

    def test_random_inserts_and_deletes_many_seeds(self):
        total = dict(accepted=0, stale=0)
        for seed in range(40):
            got = self.run_crowd(seed)
            total["accepted"] += got["accepted"]
            total["stale"] += got["stale"]
        self.assertGreater(total["accepted"], 0, total)
        print(f"\nrandom crowd: {total}", flush=True)

    def test_different_lines_never_sent_back(self):
        """20 editors, each on its own line, all on old versions: every push taken, the same text everywhere."""
        rng, editors = random.Random(5), Editors()
        n = 20
        lines = [f"line {k:02d} " for k in range(n)]
        server = LiveText("\n".join(lines) + "\n", 1_000_000)
        ids = [f"client{i:04d}" for i in range(n)]
        try:
            editors(op="init", ids=ids, text=server.text)
            stale = accepted = 0
            for round_ in range(15):
                for i in range(n):
                    doc = editors(op="doc", i=i)["text"]
                    start = sum(len(line) + 1 for line in doc.split("\n")[:i])
                    end = start + len(doc.split("\n")[i])
                    where = start + 2 + rng.randrange(max(1, end - start - 4))  # inside its own line, never at its ends
                    editors(op="edit", i=i, **{"from": where / (len(doc) + 1) + 1e-9, "del": 0}, insert=rng.choice("ab😀"))
                for i in rng.sample(range(n), n):  # all made on the same old version, sent in any order
                    pending = editors(op="pending", i=i)
                    if server.push(ids[i], pending["version"], pending["updates"]) is None:
                        stale += 1
                    else:
                        accepted += 1
                for i in range(n):
                    editors(op="receive", i=i, me=ids[i], updates=server.since(editors(op="doc", i=i)["version"]))
            for i in range(n):
                self.assertEqual(editors(op="doc", i=i)["text"], server.text)
            self.assertEqual((stale, accepted), (0, 15 * n))
        finally:
            editors.close()

    def test_inserts_only_nothing_lost_or_doubled(self):
        for seed in range(100, 120):
            self.run_crowd(seed, n=8, deletes=False)

    def test_same_line_many_editors(self):
        """Everybody types and deletes in the middle of the same line at once."""
        for seed in range(200, 215):
            self.run_crowd(seed, n=10, text="one line only", near=True)
        for seed in range(215, 225):
            self.run_crowd(seed, n=10, text="one line only", near=True, deletes=False)

    def test_around_emoji(self):
        for seed in range(300, 320):
            self.run_crowd(seed, n=5, text="😀😀a😀\n🙂b🙂\n")

    def test_history_overflow_forces_a_reset_and_still_converges(self):
        old = live_text.HISTORY
        live_text.HISTORY = 5
        try:
            resets = sum(self.run_crowd(seed, n=6, history=5)["resets"] for seed in range(400, 410))
        finally:
            live_text.HISTORY = old
        self.assertGreater(resets, 0)


class Server(unittest.TestCase):
    def test_stale_only_out_of_history(self):
        t = LiveText("abcdef", 1000)
        sets = [[[0, "0"], 6], [3, [0, "1"], 3], [6, [0, "2"]]]
        for k in (2, 0, 1):
            self.assertIsNotNone(t.push(f"writer{k:04d}", 0, [{"id": f"id{k:06d}", "changes": sets[k]}]))
        self.assertEqual((t.text, t.version), ("0abc1def2", 3))  # each made on version 0, rebased on the others
        self.assertIsNone(t.push("writer0007", 0, [{"id": "id000007", "changes": [3, [0, "x"], 3]}]))  # the same place
        old = live_text.HISTORY
        live_text.HISTORY = 2
        try:
            t.push("writer9999", 3, [{"id": "id999999", "changes": [9, [0, "!"]]}])
            self.assertIsNone(t.push("writer0005", 0, [{"id": "idlate001", "changes": [1, [0, "x"], 5]}]))
            self.assertIsNone(t.since(0))
        finally:
            live_text.HISTORY = old

    def test_refuses_what_does_not_fit_the_old_text(self):
        t = LiveText("abc", 1000)
        t.push("writer0000", 0, [{"id": "id000000", "changes": [[0, "zz"], 3]}])
        for bad in ([-1, 4], [[0, "a\nb"], 3], [[1, 1], 2], [[0, "\0"], 3], "x"):  # not a change set at all
            with self.assertRaises(ChangesError):
                t.push("writer0001", 0, [{"id": "id000001", "changes": bad}])
        for bad in ([[0, "x"], 4], [5], [[4, "bc"], [0, ""], [1, "é"]], [[0, "a"], 2]):  # not for version 0's text
            self.assertIsNone(t.push("writer0001", 0, [{"id": "id000001", "changes": bad}]))  # it pulls, as before
        for bad in ([[0, "x"], 4], [[0, "a"], 2], [6]):
            with self.assertRaises(ChangesError):  # on the newest version (5 long) it is refused
                t.push("writer0001", 1, [{"id": "id000001", "changes": bad}])
        self.assertEqual((t.text, t.version), ("zzabc", 1))

    def test_all_or_nothing(self):
        t = LiveText("abc", 1000)
        t.push("writer0000", 0, [{"id": "id000000", "changes": [[0, "z"], 3]}])
        with self.assertRaises(ChangesError):
            t.push("writer0001", 0, [{"id": "id000001", "changes": [3, [0, "q"]]}, {"id": "id000002", "changes": [-9]}])
        self.assertEqual((t.text, t.version), ("zabc", 1))

    def test_lost_echo_resent_with_the_same_id_counts_once(self):
        """MC25: the owner applied an update but its answer was lost. The editor keeps it pending and sends the same id
        again: on the old version, on a newer one after others typed at the same place, as part of a batch, and after
        its own update left the history. It never counts twice, and nothing else is refused because of it."""
        t = LiveText("x", 1000)
        mine = {"id": "idmine01", "changes": [[0, "<a1>"], 1]}
        self.assertIsNotNone(t.push("writera000", 0, [mine]))  # applied; the answer never arrives
        self.assertIsNone(t.push("writera000", 0, [mine]))  # the same again on the old version
        for k in range(3):  # others type at the same place meanwhile
            size = len(t.text)
            self.assertIsNotNone(t.push("writerb000", t.version, [{"id": f"idb{k:05d}", "changes": [[0, f"<b{k}>"], size]}]))
        rebased = {"id": "idmine01", "changes": [[0, "<a1>"], len(t.text)]}  # as if rebased on top of a pull without it
        self.assertIsNone(t.push("writera000", t.version, [rebased]))
        self.assertIsNone(t.push("writera000", t.version, [rebased, {"id": "idmine02", "changes": [[0, "<a2>"], len(t.text)]}]))
        self.assertEqual(t.text.count("<a1>"), 1)
        self.assertNotIn("<a2>", t.text)  # all or nothing: the batch with the repeat waits for the pull
        self.assertEqual([u["id"] for u in t.since(0) if u["client"] == "writera000"], ["idmine01"])  # the pull confirms it
        old = live_text.HISTORY
        live_text.HISTORY = 2
        try:
            for k in range(3, 6):
                t.push("writerb000", t.version, [{"id": f"idb{k:05d}", "changes": [[0, f"<b{k}>"], len(t.text)]}])
            self.assertIsNone(t.push("writera000", 0, [mine]))  # out of the history: the editor is reset, never doubled
            self.assertIsNone(t.since(0))
        finally:
            live_text.HISTORY = old
        self.assertEqual(t.text.count("<a1>"), 1)

    def test_own_newer_updates_first(self):
        """A writer whose own update came back meanwhile is behind its own text: it pulls, never rebased on itself."""
        t = LiveText("abc", 1000)
        t.push("writer0000", 0, [{"id": "id000000", "changes": [[0, "z"], 3]}])
        self.assertIsNone(t.push("writer0000", 0, [{"id": "id000001", "changes": [[0, "y"], 3]}]))

    def test_utf16_positions(self):
        t = LiveText("😀ab", 1000)
        self.assertEqual(units(t.text), 4)
        t.push("writer0000", 0, [{"id": "id000000", "changes": [3, [1, "c"]]}])
        t.push("writer0001", 0, [{"id": "id000001", "changes": [[2], 2]}])  # deletes the emoji meanwhile
        self.assertEqual(t.text, "ac")
        with self.assertRaises(ChangesError):  # half an emoji
            LiveText("😀", 100).push("writer0000", 0, [{"id": "id000000", "changes": [1, [0, "x"], 1]}])


if __name__ == "__main__":
    unittest.main()
