"""One own workspace in many channels, model-based: generated action sequences against a real WingsDesk process.

Fixed seeds, so a failure is reproduced by its seed. The failure message has the seed, the area of the design that is
responsible, and a minimal sequence (ddmin). Sizes come from the environment:
  WD_OWN_SEQUENCES  random sequences            (default 24; thousands in a long run)
  WD_OWN_STEPS      actions per sequence        (default 20)
  WD_OWN_SEED       first seed                  (default 4010)
  WD_OWN_PAIRS      1: every ordered pair of action kinds after a create, in every channel kind (26 x 26 sequences)
  WD_OWN_SHARD      "i/n": this process runs every n-th sequence, starting at i (at most 4 processes on the laptop)
  WD_OWN_STRICT     0: points the design leaves open are counted as notes instead of failing
  WD_OWN_SOFT       areas (comma list) that only count, for a run while their patch is missing
  WD_OWN_WITHOUT    action kinds (comma list) left out of the generated sequences
"""
import os
from pathlib import Path
import tempfile
import time
import unittest

from tests import own_model
from tests.own_model import ModelServer, WEIGHTS, ddmin, generate_sequence, run_sequence


def env(name, default):
    return int(os.environ.get(name, default))


def shard(items):
    at, _, of = os.environ.get("WD_OWN_SHARD", "0/1").partition("/")
    return items[int(at)::int(of)]


def pair_sequences():
    """[create in L0, (team L1), a, b, save] for every ordered pair of kinds: depth-2 coverage of all combinations."""
    kinds = [k for k in WEIGHTS if k != "create"]
    out = []
    for team in (False, True):
        for a in kinds:
            for b in kinds:
                acts = [("channels", 3), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("grant", "g0", "L1", "ben")]
                if team:
                    acts.insert(1, ("to_team", "L1", 0))
                acts += [step(a, 1), step(b, 2), ("save_all",)]
                out.append((f"pair:{'team' if team else 'private'}:{a}>{b}", acts))
    return out


def step(kind, n):
    """A concrete action of each kind on the fixed scene of pair_sequences."""
    return {
        "tag": ("tag", "g0", "L2"), "untag": ("untag", "g0", "L1"), "retag": ("retag", "g0", "L1"),
        "set": ("set", "g0", ["L0", "L2"] if n == 1 else ["L1"]), "remove": ("remove", "g0", "L1"),
        "relink": ("relink", "g0", "L0"), "relink_old": ("relink_old", "g0", "L1"), "grant": ("grant", "g0", "L1", "carol"),
        "revoke": ("revoke", "g0", "L1", "ben"), "open": ("open", "g0", "L0", "a.txt", None),
        "edit": ("edit", "g0", f"L{n - 1}", "a.txt", f"t{n}"), "feedback": ("feedback", "g0", "L1", "a.txt", f"f{n}"),
        "save": ("save", "g0"), "terminal": ("terminal", "g0", "L1"), "rename_ws": ("rename_ws", "g0", "L1", "shop2"),
        "channel_create": ("channel_create", f"L{10 + n}"), "channel_delete": ("channel_delete", "L1", n),
        "channel_rename": ("channel_rename", "L1", n), "to_team": ("to_team", "L2", n),
        "stale": ("stale", "g0", ["L0"], ["L2"]), "concurrent": ("concurrent", "g0", ["L0", "L2"], ["L0"]),
        "stranger": ("stranger", "g0", "put" if n == 1 else "link"), "bad_body": ("bad_body", "g0", ["dupes", "toomany"][n - 1]),
        "unknown": ("unknown", "g0", ["own", "channel"][n - 1]), "check_off": ("check_off", "g0"),
        "views": ("views", "g0", "L1", "a.txt"),
    }[kind]


class OwnWorkspaceModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="wd-own-model-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.server = ModelServer(cls.tmp.name + "/app", channels=["general"])
        cls.addClassCleanup(cls.server.stop)
        cls.base = Path(cls.tmp.name) / "folders"
        cls.base.mkdir()

    def run_all(self, named, label):
        notes, failures, began = {}, [], time.monotonic()
        for n, (name, actions) in enumerate(named):
            got = run_sequence(self.server, self.base, actions, f"q{n}x{os.getpid() % 1000}", notes=notes)
            if got:
                index, error = got
                failures.append((name, actions, index, error))
        runtime = time.monotonic() - began
        print(f"\n[{label}] sequences {len(named)}, actions {notes.get('_actions', 0)}, invariant checks {notes.get('_checks', 0)}, "
              f"failures {len(failures)}, {runtime:.0f} s, server {self.server.used()[1]:.0f} MiB")
        for key, count in sorted(own_model.SOFT_SEEN.items()):
            print(f"  soft (WD_OWN_SOFT) x{count}: {key}")
        for key, count in sorted(notes.items()):
            if not key.startswith("_"):
                print(f"  note x{count}: {key}")
        if failures:
            report, areas = [], {}
            for name, actions, index, error in failures:
                areas.setdefault(error.area, []).append((name, actions, index, error))
            for area, cases in sorted(areas.items()):
                name, actions, index, error = min(cases, key=lambda c: c[2])
                small = ddmin(self.server, self.base, actions[:index + 1] + [("save_all",)], area, f"d{len(report)}",
                              budget=env("WD_OWN_DDMIN", 30)) if area not in ("setup", "driver") else actions[:index + 1]
                report.append(f"{area}: {len(cases)} sequence(s), first {name} at step {index}: {error.text}\n"
                              f"    minimal: {small}")
            self.fail(f"{len(failures)} of {len(named)} sequences broke an invariant:\n" + "\n".join(report))

    def test_generated_sequences(self):
        first, count, steps = env("WD_OWN_SEED", 4010), env("WD_OWN_SEQUENCES", 24), env("WD_OWN_STEPS", 20)
        named = shard([(f"seed {seed}", generate_sequence(seed, steps)) for seed in range(first, first + count)])
        self.run_all(named, "generated")

    @unittest.skipUnless(os.environ.get("WD_OWN_PAIRS") == "1", "WD_OWN_PAIRS=1 runs every ordered pair of actions")
    def test_every_pair_of_actions(self):
        self.run_all(shard(pair_sequences()), "pairs")

    def test_fixed_scenes(self):
        """The promises one by one, readable, before the generated ones."""
        scenes = [
            ("untag keeps history, re-tag brings it back, grants end", [
                ("channels", 2), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("grant", "g0", "L1", "ben"),
                ("edit", "g0", "L1", "a.txt", "one"), ("feedback", "g0", "L1", "a.txt", "n1"), ("save", "g0"),
                ("untag", "g0", "L1"), ("check_off", "g0"), ("retag", "g0", "L1"), ("save_all",)]),
            ("the last channel can't be untagged", [
                ("channels", 2), ("create", "g0", "L0", "shop", "new"), ("untag", "g0", "L0"), ("set", "g0", []), ("save_all",)]),
            ("one buffer for one real file, typing survives an untag", [
                ("channels", 3), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("tag", "g0", "L2"),
                ("open", "g0", "L0", "a.txt", None), ("open", "g0", "L1", "a.txt", None), ("edit", "g0", "L1", "a.txt", "x"),
                ("edit", "g0", "L0", "a.txt", "y"), ("untag", "g0", "L1"), ("edit", "g0", "L0", "a.txt", "z"), ("save", "g0"),
                ("save_all",)]),
            ("rights stay per channel", [
                ("channels", 3), ("create", "g0", "L0", "shop", "new"), ("to_team", "L1", 0), ("to_team", "L2", 0),
                ("tag", "g0", "L1"), ("tag", "g0", "L2"), ("grant", "g0", "L1", "ben"), ("grant", "g0", "L2", "carol"),
                ("revoke", "g0", "L1", "ben"), ("relink", "g0", "L0"), ("grant", "g0", "L2", "ben"), ("save_all",)]),
            ("refusals change nothing", [
                ("channels", 2), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("stale", "g0", ["L0"], ["L0"]),
                ("stranger", "g0", "put"), ("stranger", "g0", "link"), ("bad_body", "g0", "dupes"), ("bad_body", "g0", "toomany"),
                ("bad_body", "g0", "notlist"), ("bad_body", "g0", "number"), ("bad_body", "g0", "missing"),
                ("unknown", "g0", "own"), ("unknown", "g0", "channel"), ("concurrent", "g0", ["L0"], ["L1"]), ("save_all",)]),
            ("a name or folder of another group", [
                ("channels", 2), ("create", "g0", "L0", "shop", "new"), ("create", "g1", "L1", "shop", "new"),
                ("create", "g2", "L1", "Shop", "new"), ("create", "g3", "L1", "blog", "reuse"), ("create", "g4", "L1", "shop", "new"),
                ("tag", "g0", "L1"), ("save_all",)]),
            ("create where an off link has the name: same folder re-tags, another folder 409", [
                ("channels", 2), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("grant", "g0", "L1", "ben"),
                ("edit", "g0", "L1", "a.txt", "h"), ("save", "g0"), ("untag", "g0", "L1"), ("create", "g1", "L1", "SHOP", "new"),
                ("create", "g2", "L1", "shop", "offsame"), ("save_all",)]),
            ("no invisible orphans: Remove or channel delete of the last active channel", [
                ("channels", 3), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("tag", "g0", "L2"),
                ("untag", "g0", "L1"), ("untag", "g0", "L2"), ("remove", "g0", "L0"),
                ("create", "g1", "L1", "blog", "new"), ("tag", "g1", "L2"), ("untag", "g1", "L1"), ("channel_delete", "L2", 0),
                ("save_all",)]),
            ("every way a link goes closes its terminal and live window", [
                ("channels", 4), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("tag", "g0", "L2"), ("tag", "g0", "L3"),
                ("views", "g0", "L1", "a.txt"), ("untag", "g0", "L1"),
                ("views", "g0", "L2", "b.txt"), ("remove", "g0", "L2"),
                ("views", "g0", "L3", "a.txt"), ("channel_delete", "L3", 0),
                ("retag", "g0", "L1"), ("views", "g0", "L1", "a.txt"), ("relink_old", "g0", "L1"),
                ("views", "g0", "L0", "src/c.py"), ("relink", "g0", "L0"), ("save_all",)]),
            ("channels renamed, deleted, made a team", [
                ("channels", 3), ("create", "g0", "L0", "shop", "new"), ("tag", "g0", "L1"), ("tag", "g0", "L2"),
                ("untag", "g0", "L2"), ("channel_rename", "L1", 1), ("to_team", "L2", 0), ("retag", "g0", "L2"),
                ("channel_delete", "L1", 0), ("terminal", "g0", "L2"), ("untag", "g0", "L2"), ("save_all",)]),
        ]
        self.run_all(scenes, "scenes")


if __name__ == "__main__":
    unittest.main()
