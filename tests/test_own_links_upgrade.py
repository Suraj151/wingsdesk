"""own_links (one own workspace in many channels) against data of the released app, and back.

The released app (git ref WINGSDESK_OLD_REF, default origin/main, else main) makes a real installation: private
channels, a team channel it hosts, workspaces, the same folder in two channels as older data can have it, grants,
earlier texts, discussions and letters. The new code then starts on it, is killed in the middle of its migration,
starts again, and the released app starts once more on what the new code left. Nothing of the user's is read.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tests.test_aged_installation import PROGRAM, Installed  # noqa: E402

# Tables a migration may not change. own_links is the only new thing.
KEPT = {"workspaces.sqlite3": ("links", "link_names", "workspace_names", "gate_records", "gate_left", "file_versions",
                               "file_feedback", "file_marks"),
        "workspace-letters.sqlite3": ("received", "asked")}
CHANNELS = ["general", "alpha", "beta", "gamma", "team"]


def old_ref():
    for ref in (os.environ.get("WINGSDESK_OLD_REF"), "origin/main", "main"):
        if ref and subprocess.run(["git", "-C", str(REPO), "rev-parse", "-q", "--verify", ref + "^{commit}"],
                                  capture_output=True).returncode == 0:
            return ref
    return None


def program_of(ref, place):
    """The program files of a git ref, or of this tree when ref is None."""
    place.mkdir(parents=True)
    if ref:
        archive = subprocess.run(["git", "-C", str(REPO), "archive", ref, *PROGRAM], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(place)], input=archive, check=True)
    else:
        for name in PROGRAM:
            source = REPO / name
            (shutil.copytree if source.is_dir() else shutil.copy2)(source, place / name, **(
                dict(ignore=shutil.ignore_patterns("__pycache__")) if source.is_dir() else {}))
    subprocess.run([sys.executable, "-m", "compileall", "-q", "wingsdesk"], cwd=place, check=True)
    return place


def use(place, program):
    """The same home and data with another version of the program."""
    for item in place.root.iterdir():
        if item.name == "data":
            continue
        shutil.rmtree(item) if item.is_dir() and not item.is_symlink() else item.unlink()
    for item in program.iterdir():
        (shutil.copytree(item, place.root / item.name, copy_function=os.link) if item.is_dir()
         else shutil.copy2(item, place.root / item.name))


def offline(place, script, *args, wait=True):
    """Python run by the installed program's own code, with its server stopped."""
    env = {k: v for k, v in place.environment().items() if k != "PYTHONPATH"}
    command = [sys.executable, "-c", "import sys; sys.path.insert(0, '.')\n" + script, str(place.data), *map(str, args)]
    if not wait:
        return subprocess.Popen(command, cwd=place.root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    done = subprocess.run(command, cwd=place.root, env=env, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else None


# Run by the released program. Folders the way the old app stored them, and history on them.
SEED = r"""
import json, os, sqlite3
from pathlib import Path
from wingsdesk.server import workspaces
from wingsdesk.server.workspace_gate import Gate
data, proj = Path(sys.argv[1]), Path(sys.argv[2])
with sqlite3.connect(data / "workspaces.sqlite3") as db:
    token = {(s, n): t for t, s, n in db.execute("SELECT token,scope,name FROM links JOIN link_names USING(token)")}
host = next(s for s, n in token if s.startswith("host:"))
want = {("local:alpha", "shop"): proj / "shop", ("local:beta", "shop"): proj / "shop", ("local:alpha", "shopcopy"): proj / "shop",
        ("local:gamma", "shop2"): proj / "shop-link", (host, "shop"): proj / "shop", ("local:beta", "other"): proj / "other"}
for key, folder in want.items():
    # link() does not ask unique(): an old folder of a channel that was away, or of an older version, looks like this.
    workspaces.link(data, token[key], folder)
with sqlite3.connect(data / "workspaces.sqlite3") as db:  # much older versions kept the folder as it was typed
    db.execute("UPDATE links SET folder=? WHERE token=?", (str(proj / "shop-link"), token[("local:gamma", "shop2")]))
gate = Gate(data)
for key, member, text in ((("local:alpha", "shop"), "ben", "from alpha\n"), (("local:beta", "shop"), "cara", "from beta\n"),
                          ((host, "shop"), "dan", "from team\n")):
    gate.grant(token[key], member, dict(read=True, modify=True, review="end"))
    old = (proj / "shop/app.py").read_text()
    assert gate.live_save(token[key], "app.py", old, old + text, dict(name=member))
    def said(items, k=key[0]):
        a, b = os.urandom(12).hex(), os.urandom(12).hex()
        base = dict(at=1, text="why " + k, who=dict(name="Maya"), done=False, answers=[], quote="")
        return {a: dict(base, id=a, **{"from": None, "to": None}), b: dict(base, id=b, quote="print", **{"from": 0, "to": 5})}
    gate.feedback(token[key], "app.py", said)
gate.grant(token[("local:beta", "other")], "ben", dict(read=True, review="before"))
with sqlite3.connect(data / "workspace-letters.sqlite3") as db:
    db.executescript('''CREATE TABLE IF NOT EXISTS received(link TEXT, request TEXT, ref TEXT, member TEXT, note TEXT, PRIMARY KEY(link,request));
        CREATE TABLE IF NOT EXISTS asked(link TEXT, request TEXT, number INTEGER, PRIMARY KEY(link,request));''')
    for i, t in enumerate(token.values()):
        db.execute("INSERT INTO received VALUES(?,?,?,?,?)", (t, "r%d" % i, "f%d" % i, "ben", "please"))
        db.execute("INSERT INTO asked VALUES(?,?,?)", (t, "r%d" % i, i))
print(json.dumps({"%s|%s" % k: v for k, v in token.items()}))
"""

# Run by the new program: the migration, held after its last row and before its commit.
HELD = r"""
import time
from pathlib import Path
from wingsdesk.server import workspaces
done = workspaces.adopt
def adopt(db):
    done(db)
    print("held", flush=True)
    time.sleep(60)
workspaces.adopt = adopt
if hasattr(workspaces, "migrate"):  # at server start
    workspaces.migrate({"server": {"data_dir": sys.argv[1]}})
else:  # in the first database() of the process
    workspaces.database(Path(sys.argv[1])).close()
"""

# Run by the released program after the downgrade: the folder of one channel moves, a new workspace takes the old one.
OLD_MOVE = r"""
import json, sqlite3
from pathlib import Path
from wingsdesk.server import workspaces
data, token, folder = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
workspaces.link(data, token, folder)
print(json.dumps(True))
"""


def tables(data):
    found = {}
    for file, names in KEPT.items():
        with closing(sqlite3.connect(data / file)) as db:
            for name in names:
                rows = db.execute(f"SELECT * FROM {name} ORDER BY 1,2").fetchall() if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() else None
                found[f"{file}:{name}"] = rows
    return found


def own_links(data):
    with closing(sqlite3.connect(data / "workspaces.sqlite3")) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='own_links'").fetchone():
            return None
        return db.execute("SELECT token,own,off FROM own_links ORDER BY rowid").fetchall()


def consistent(case, data):
    """Every own folder has a group; a group has one real folder and each channel at most once."""
    with closing(sqlite3.connect(data / "workspaces.sqlite3")) as db:
        rows = db.execute("""SELECT token,scope,folder,own FROM links LEFT JOIN own_links USING(token)
            WHERE folder IS NOT NULL AND (scope LIKE 'local:%' OR scope LIKE 'host:%')""").fetchall()
        stray = db.execute("SELECT token FROM own_links WHERE token NOT IN (SELECT token FROM links)").fetchall()
    case.assertEqual(stray, [], "own_links rows without a link")
    groups = {}
    for token, scope, folder, own in rows:
        case.assertIsNotNone(own, f"{scope} {folder} has no group")
        groups.setdefault(own, []).append((scope, os.path.realpath(folder)))
    for own, members in groups.items():
        case.assertEqual(len({f for _, f in members}), 1, f"group {own} mixes folders: {members}")
        case.assertEqual(len({s for s, _ in members}), len(members), f"group {own} has a channel twice: {members}")
    return groups


@unittest.skipIf(os.name == "nt", "needs signals")
class Seeded(unittest.TestCase):
    """A copy of one installation made by the released app."""
    @classmethod
    def setUpClass(cls):
        ref = old_ref()
        if not ref:
            raise unittest.SkipTest("No released version in git to compare with")
        tmp = tempfile.TemporaryDirectory(prefix="ownlinks-")
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name).resolve()
        cls.old = program_of(ref, cls.tmp / "old")
        cls.new = program_of(None, cls.tmp / "new")
        cls.proj = cls.tmp / "proj"
        for name in ("shop", "other", "moved"):
            (cls.proj / name).mkdir(parents=True)
            (cls.proj / name / "app.py").write_text("print('hi')\n")
        (cls.proj / "shop-link").symlink_to(cls.proj / "shop")
        seed = cls.seed = Installed(cls.tmp / "seed", cls.old)
        seed.write(seed.data / "settings.json", json.dumps(dict(username="Maya", title="Shop", channels=CHANNELS)))
        try:
            seed.start()
            seed.api("POST", "/api/sharing/team/invites", dict(uses=2))  # team: a channel this person hosts
            for channel, label in (("alpha", "shop"), ("alpha", "shopcopy"), ("alpha", "nofolder"), ("beta", "shop"),
                                   ("beta", "other"), ("gamma", "shop2"), ("team", "shop")):
                seed.api("POST", f"/api/workspaces?channel={channel}", dict(name=label))
            seed.stop()
            cls.tokens = offline(seed, SEED, cls.proj)
        finally:
            seed.kill()
        cls.before = tables(seed.data)

    def copy(self, name):
        place = Installed(self.tmp / f"{self._testMethodName}-{name}", self.old)
        shutil.rmtree(place.data, ignore_errors=True)
        shutil.copytree(self.seed.data, place.data)
        (place.data / ".server.lock").unlink(missing_ok=True)
        self.addCleanup(shutil.rmtree, place.base, True)
        self.addCleanup(place.kill)
        return place

    def listed(self, place):
        return {c: sorted((w["name"], w["linked"]) for w in place.api("GET", f"/api/workspaces?channel={c}")["workspaces"])
                for c in CHANNELS}

    def open_file(self, place, channel, name):
        key = next(w["id"] for w in place.api("GET", f"/api/workspaces?channel={channel}")["workspaces"] if w["name"] == name)
        try:
            got = place.api("POST", "/api/workspace-use/live/open", dict(channel=channel, owner="me", workspace=key, path="app.py", client=os.urandom(16).hex()))
        except HTTPError as exc:
            raise AssertionError(f"{channel} {name}: {exc.code} {exc.read()[:300]!r} " + place.log()[-2500:]) from None
        return got["text"]



class Upgrade(Seeded):
    def test_seed_has_old_duplicates(self):
        """The released app's data really has one folder in several channels, and no own_links."""
        self.assertIsNone(own_links(self.seed.data))
        with closing(sqlite3.connect(self.seed.data / "workspaces.sqlite3")) as db:
            same = db.execute("SELECT count(*) FROM links WHERE folder=?", (str(self.proj / "shop"),)).fetchone()[0]
        self.assertEqual(same, 4)
        self.assertTrue(self.before["workspaces.sqlite3:gate_records"])
        self.assertEqual(len(self.before["workspaces.sqlite3:file_versions"]), 6)

    def test_upgrade_groups_and_keeps_everything_across_restarts(self):
        place = self.copy("up")
        shown = None
        use(place, self.new)
        for start in range(3):
            place.start()
            now = self.listed(place)
            self.assertEqual(now, shown or now)
            shown = now
            self.assertEqual(self.open_file(place, "beta", "shop").count("from"), 3)
            rows = place.api("GET", "/api/workspaces?channel=alpha")["workspaces"]
            shop = next(r for r in rows if r["name"] == "shop")
            self.assertEqual(sorted(c["channel"] for c in shop["channels"]), ["alpha", "beta", "gamma", "team"])
            self.assertTrue(shop["can_tag"])
            self.assertEqual({c["off"] for c in shop["channels"]}, {False})
            place.stop()
            if start == 0:
                first = own_links(place.data)
            self.assertEqual(own_links(place.data), first, f"start {start + 1} changed the groups")
            self.assertEqual(tables(place.data), self.before, f"start {start + 1} changed data other than own_links")
        groups = consistent(self, place.data)
        tok = {tuple(k.split("|")): v for k, v in self.tokens.items()}
        own = dict((t, o) for t, o, _ in first)
        host = next(s for s, _ in tok if s.startswith("host:"))
        same = {tok[("local:alpha", "shop")], tok[("local:beta", "shop")], tok[("local:gamma", "shop2")], tok[(host, "shop")]}
        self.assertEqual(len({own[t] for t in same}), 1, "the folder of four channels is one workspace")
        self.assertNotEqual(own[tok[("local:alpha", "shopcopy")]], own[tok[("local:alpha", "shop")]],
                            "the same folder twice in one channel stays two workspaces")
        self.assertNotIn(tok[("local:alpha", "nofolder")], own, "a workspace without a folder has no group")
        self.assertEqual(len(groups), 3)
        place.start()
        owns = place.api("GET", "/api/workspaces/own")["workspaces"]
        place.stop()
        self.assertEqual(sorted((o["name"], len(o["channels"])) for o in owns), [("other", 1), ("shop", 4), ("shopcopy", 1)])

    def test_downgrade_after_upgrade(self):
        place = self.copy("down")
        use(place, self.new)
        place.start()
        upgraded = self.listed(place)
        place.stop()
        use(place, self.old)
        place.start()
        self.assertEqual(self.listed(place), upgraded)
        for channel, name in (("alpha", "shop"), ("beta", "shop"), ("team", "shop"), ("beta", "other")):
            self.assertIn("print('hi')", self.open_file(place, channel, name), (channel, name))
        # The old app writes links with positional VALUES, renames, and removes: the trigger left by the new code works.
        made = place.api("POST", "/api/workspaces?channel=gamma", dict(name="fresh"))
        place.api("PATCH", f"/api/workspaces/{made['id']}?channel=gamma", dict(name="fresh2"))
        key = next(w["id"] for w in place.api("GET", "/api/workspaces?channel=beta")["workspaces"] if w["name"] == "shop")
        place.api("DELETE", f"/api/workspaces/{key}?channel=beta")
        self.assertNotIn("old app error", place.log())
        self.assertNotIn("Traceback", place.log())
        place.stop()
        consistent(self, place.data)
        tok = {tuple(k.split("|")): v for k, v in self.tokens.items()}
        self.assertNotIn(tok[("local:beta", "shop")], [t for t, _, _ in own_links(place.data)], "removed link left a group row")
        # Back to the new version: the old app's new workspace is listed, groups stay sound.
        use(place, self.new)
        place.start()
        self.assertIn(("fresh2", False), self.listed(place)["gamma"])
        place.stop()
        consistent(self, place.data)

    def tagged(self, place, channels, folder="shop"):
        """Sets the channels of the shop group in the new app, as the page does."""
        own = next(r for r in place.api("GET", "/api/workspaces/own")["workspaces"] if r["name"] == "shop" and r["folder"] == folder)
        current = [c["channel"] for c in own["channels"] if not c["off"]]
        try:
            got = place.api("PUT", f"/api/workspaces/own/{own['own_id']}/channels", dict(channels=channels, previous=current))
        except HTTPError as exc:
            raise AssertionError(f"tag {channels} from {current}: {exc.code} {exc.read()[:600]!r}") from None
        self.assertEqual(got["problems"], [])
        return got["workspace"]

    def shown(self, place, channel):
        return [w["name"] for w in place.api("GET", f"/api/workspaces?channel={channel}")["workspaces"]]

    def off(self, place, token):
        with closing(sqlite3.connect(place.data / "workspaces.sqlite3")) as db:
            return bool(db.execute("SELECT 1 FROM link_off WHERE token=?", (token,)).fetchone())

    def test_folder_moved_by_old_app_leaves_its_group(self):
        """Untagged in beta, then downgraded: the old app moves gamma's folder. Upgraded again, gamma leaves the
        group (a group move may not take it along) and beta stays untagged."""
        place = self.copy("moved")
        tok = {tuple(k.split("|")): v for k, v in self.tokens.items()}
        use(place, self.new)
        place.start()
        self.tagged(place, ["alpha", "gamma", "team"])
        place.stop()
        use(place, self.old)
        offline(place, OLD_MOVE, tok[("local:gamma", "shop2")], self.proj / "moved")
        use(place, self.new)
        for start in range(2):
            place.start()
            shop = next(r for r in place.api("GET", "/api/workspaces?channel=alpha")["workspaces"] if r["name"] == "shop")
            self.assertEqual(sorted((c["channel"], c["off"]) for c in shop["channels"]),
                             [("alpha", False), ("beta", True), ("team", False)])
            self.assertNotIn("shop", self.shown(place, "beta"), "beta must stay untagged")
            moved = next(r for r in place.api("GET", "/api/workspaces?channel=gamma")["workspaces"] if r["name"] == "shop2")
            self.assertEqual((moved["folder"], [c["channel"] for c in moved["channels"]]), ("moved", ["gamma"]))
            place.stop()
            self.assertTrue(self.off(place, tok[("local:beta", "shop")]))
            consistent(self, place.data)

    def test_old_app_unlinks_or_moves_the_untagged_channel(self):
        """Downgraded, the old app shows the untagged beta link again; the user unlinks it, or gives it another folder.
        Upgraded, it stays untagged until the user tags beta again."""
        tok = {tuple(k.split("|")): v for k, v in self.tokens.items()}
        beta = tok[("local:beta", "shop")]
        for how, folder in (("unlinked", ""), ("moved", self.proj / "moved")):
            with self.subTest(how):
                place = self.copy(how)
                use(place, self.new)
                place.start()
                # The old second workspace on the same folder in alpha blocks tagging the folder anywhere else
                # (see test_old_duplicate_in_one_channel); it is removed so that only the untag is tested here.
                key = next(w["id"] for w in place.api("GET", "/api/workspaces?channel=alpha")["workspaces"] if w["name"] == "shopcopy")
                place.api("DELETE", f"/api/workspaces/{key}?channel=alpha")
                self.tagged(place, ["alpha", "gamma", "team"])
                place.stop()
                use(place, self.old)
                place.start()
                self.assertIn("shop", self.shown(place, "beta"))  # known limit: the old app knows no untag
                place.stop()
                offline(place, OLD_MOVE, beta, folder)
                use(place, self.new)
                for start in range(2):
                    place.start()
                    self.assertNotIn("shop", self.shown(place, "beta"), f"{how}: beta came back without a tag")
                    place.stop()
                    self.assertTrue(self.off(place, beta), f"{how}, start {start + 1}")
                    consistent(self, place.data)
                with closing(sqlite3.connect(place.data / "workspaces.sqlite3")) as db:
                    grants = db.execute("SELECT count(*) FROM gate_records WHERE link=? AND kind='grant'", (beta,)).fetchone()[0]
                self.assertEqual(grants, 0, "no grant came back")
                place.start()
                if how == "moved":
                    # The moved link is a workspace of its own now, still untagged: Workspaces lists it so that it can
                    # be tagged again or removed. The name shop is still its name in beta, so the first one can't come.
                    alone = [(r["folder"], r["channels"][0]["channel"], r["channels"][0]["off"])
                             for r in place.api("GET", "/api/workspaces/own")["workspaces"] if r["name"] == "shop" and r["folder"] == "moved"]
                    self.assertEqual(alone, [("moved", "beta", True)])
                    with self.assertRaisesRegex(AssertionError, "409.*already have a workspace named shop"):
                        self.tagged(place, ["alpha", "beta", "gamma", "team"])
                    self.tagged(place, ["beta"], folder="moved")
                    self.assertFalse(self.off(place, beta))
                else:
                    group = self.tagged(place, ["alpha", "beta", "gamma", "team"])
                    self.assertEqual(sorted(c["channel"] for c in group["channels"] if not c["off"]), ["alpha", "beta", "gamma", "team"])
                self.assertIn("shop", self.shown(place, "beta"))
                place.stop()
                consistent(self, place.data)

    def test_old_duplicate_in_one_channel(self):
        """Old data with one folder twice in alpha (shop, shopcopy): two groups. Tagging shop into another channel is
        refused in words that name the other workspace, and nothing changes. Removing shopcopy lets it through."""
        place = self.copy("dup")
        use(place, self.new)
        place.start()
        before = own_links(place.data)
        with self.assertRaisesRegex(AssertionError, "409.*shopcopy"):
            self.tagged(place, ["alpha", "beta", "gamma", "team", "general"])
        self.assertNotIn("shop", self.shown(place, "general"))
        place.stop()
        self.assertEqual(own_links(place.data), before)
        place.start()
        key = next(w["id"] for w in place.api("GET", "/api/workspaces?channel=alpha")["workspaces"] if w["name"] == "shopcopy")
        place.api("DELETE", f"/api/workspaces/{key}?channel=alpha")
        self.tagged(place, ["alpha", "beta", "gamma", "team", "general"])
        self.assertIn("shop", self.shown(place, "general"))
        place.stop()
        consistent(self, place.data)

    def test_untagged_then_downgraded(self):
        """What the released app shows of a link the new one untagged: grants ended, history kept."""
        place = self.copy("untag")
        use(place, self.new)
        place.start()
        own = next(r for r in place.api("GET", "/api/workspaces/own")["workspaces"] if r["name"] == "shop")
        current = [c["channel"] for c in own["channels"]]
        got = place.api("PUT", f"/api/workspaces/own/{own['own_id']}/channels",
                        dict(channels=[c for c in current if c != "beta"], previous=current))
        self.assertEqual(got["problems"], [])
        self.assertNotIn("shop", [w["name"] for w in place.api("GET", "/api/workspaces?channel=beta")["workspaces"]])
        place.stop()
        tok = {tuple(k.split("|")): v for k, v in self.tokens.items()}
        with closing(sqlite3.connect(place.data / "workspaces.sqlite3")) as db:
            grants = db.execute("SELECT count(*) FROM gate_records WHERE link=? AND kind='grant'", (tok[("local:beta", "shop")],)).fetchone()[0]
            versions = db.execute("SELECT count(*) FROM file_versions WHERE link=?", (tok[("local:beta", "shop")],)).fetchone()[0]
        self.assertEqual((grants, versions), (0, 2))
        use(place, self.old)
        place.start()
        # Known limit: the released app does not know off=1. It lists the workspace in beta again, without its grants.
        self.assertIn("shop", [w["name"] for w in place.api("GET", "/api/workspaces?channel=beta")["workspaces"]])
        place.stop()
        use(place, self.new)
        place.start()
        self.assertNotIn("shop", [w["name"] for w in place.api("GET", "/api/workspaces?channel=beta")["workspaces"]],
                         "a start of the released app may not tag it again")
        place.stop()
        consistent(self, place.data)

    def test_killed_in_the_middle_of_the_migration(self):
        place = self.copy("killed")
        use(place, self.new)
        held = offline(place, HELD, wait=False)
        try:
            self.assertEqual(held.stdout.readline().strip(), "held", held.stderr.read() if held.poll() else "")
        finally:
            held.send_signal(signal.SIGKILL)
            held.wait()
        self.assertIn(own_links(place.data), ([], None), "a killed migration left half of its rows")
        self.assertEqual(tables(place.data), self.before)
        # Killed again and again while the server starts, at different moments: always all or nothing.
        for delay in (0.05, 0.2, 0.4, 0.8):
            place.process = subprocess.Popen(place.command(), cwd=place.root, env=place.environment(),
                                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(delay)
            place.kill()
            rows = own_links(place.data)
            if rows:
                consistent(self, place.data)
            self.assertEqual(tables(place.data), self.before)
        place.start()
        place.stop()
        groups = consistent(self, place.data)
        self.assertEqual(len(groups), 3)
        self.assertEqual(tables(place.data), self.before)


# Run by the new program: a folder of the member's own in a private channel.
MINE = r"""
import json
from pathlib import Path
from wingsdesk.server import workspaces
data, folder = Path(sys.argv[1]), sys.argv[2]
cfg = {"server": {"data_dir": str(data)}}
row = workspaces.local(cfg, "mine", "proj")[0]
workspaces.link(data, row["link_id"], folder)
print(json.dumps(row["link_id"]))
"""


def clear(case, answer, who):
    """A change refused by the other app is said in words, never as a crash."""
    case.assertIn(answer[0], (200, 409), f"{who}: {answer}")
    for problem in answer[1].get("problems", []):
        case.assertTrue(problem["error"] and "Traceback" not in problem["error"] and "Internal" not in problem["error"], problem)


class OlderPeer(Seeded):
    """One app of the released version, one new, in one team channel, both on this computer."""

    def call(self, place, method, path, body=None):
        try:
            return 200, place.api(method, path, body)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def join(self, host, guest):
        host.stop()
        for found in host.data.rglob("channel-sharing.sqlite3"):  # the seed's saved port may be another test's now
            with closing(sqlite3.connect(found)) as db, db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='lan_listener'").fetchone():
                    db.execute("DELETE FROM lan_listener")
        host.start()
        for attempt in range(10):  # the host's channel port may still be opening just after its start: 503
            try:
                code = host.api("POST", "/api/sharing/team/invites", {})["invite"]
                return guest.api("POST", "/api/shared/join", {"invite": code, "name": "Ben"})["channel"]["key"]
            except HTTPError as exc:
                if exc.code == 503 and attempt < 9:
                    time.sleep(.5)
                    continue
                raise AssertionError(f"join: {exc.code} {exc.read()[:400]!r}\nHOST " + host.log()[-1500:] + "\nGUEST " + guest.log()[-1500:]) from None

    def guest(self, name, program, folder=None):
        place = Installed(self.tmp / f"{self._testMethodName}-{name}", program)
        self.addCleanup(shutil.rmtree, place.base, True)
        self.addCleanup(place.kill)
        place.write(place.data / "settings.json", json.dumps(dict(username="Ben", title="B", channels=["general", "mine"])))
        if folder:
            offline(place, MINE, folder)
        return place

    def test_new_member_tags_into_a_channel_of_an_older_host(self):
        host = self.copy("oldhost")
        host.start()
        guest = self.guest("newguest", self.new, self.proj / "other")
        guest.start()
        key = self.join(host, guest)
        own = next(r for r in guest.api("GET", "/api/workspaces/own")["workspaces"] if r["name"] == "proj")
        answer = self.call(guest, "PUT", f"/api/workspaces/own/{own['own_id']}/channels", dict(channels=["mine", key], previous=["mine"]))
        clear(self, answer, "tag into the older host's channel")
        self.assertEqual(self.call(guest, "GET", f"/api/workspaces?channel={key}")[0], 200)
        self.assertEqual(self.call(guest, "GET", "/api/workspaces?channel=mine")[0], 200)
        self.assertEqual(self.call(host, "GET", "/api/workspaces?channel=team")[0], 200)
        host.stop()
        guest.stop()
        for place in (host, guest):
            self.assertNotIn("Traceback", place.log())

    def test_older_member_in_a_channel_the_new_host_tags_into(self):
        host = self.copy("newhost")
        use(host, self.new)
        host.start()
        guest = self.guest("oldguest", self.old)
        guest.start()
        key = self.join(host, guest)
        own = next(r for r in host.api("GET", "/api/workspaces/own")["workspaces"] if r["name"] == "other")
        current = [c["channel"] for c in own["channels"]]
        answer = self.call(host, "PUT", f"/api/workspaces/own/{own['own_id']}/channels", dict(channels=[*current, "team"], previous=current))
        clear(self, answer, "tag into a hosted channel with an older member")
        listed = self.call(guest, "GET", f"/api/workspaces?channel={key}")
        self.assertEqual(listed[0], 200, listed)
        self.assertIn("shop", [w["name"] for w in listed[1]["workspaces"]])
        if answer[0] == 200 and "team" not in [p["channel"] for p in answer[1]["problems"]]:
            self.assertIn("other", [w["name"] for w in listed[1]["workspaces"]])
        host.stop()
        guest.stop()
        for place in (host, guest):
            self.assertNotIn("Traceback", place.log())


if __name__ == "__main__":
    unittest.main()
