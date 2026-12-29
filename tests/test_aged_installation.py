"""The real server (run.py) started again and again on an installation with a past.

The other tests begin with an empty home. The faults of 20 December 2026 did not: they needed folders of the former
name, half-finished moves, files left by earlier starts. Every installation here is a throwaway copy of the program
with its own home and ports. Nothing of the user's is read.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from wingsdesk import former_name as fn, restore
from wingsdesk.server import settings, state
from wingsdesk.server.hats import _load_hats, _save_hats
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.summaries import SummaryStore
from wingsdesk.sharing import safe_db

PROGRAM = ("run.py", "config.toml", "VERSION", "wingsdesk", "static", "session_templates",
           "claude_permission_hook.py", "claude_telemetry_hook.py")
CHAT = "wingsdesk_log.jsonl"
# Made anew by every start, or about this moment only.
PASSING = re.compile(r".*\.key|.*\.server\.lock|.*\.pyc|.*__pycache__.*|server\.log")


given = set()


def ports():
    """Three free ports below the range from which the system gives other programs theirs, between this look and the start."""
    found = []
    while len(found) < 3:
        port = random.SystemRandom().randrange(20000, 32000)
        with closing(socket.socket()) as s:
            if port not in given and s.connect_ex(("127.0.0.1", port)):
                given.add(port)
                found.append(port)
    return found


class Installed:
    """The program in ~/.local/share/wingsdesk of a home of its own, with its data beside it."""

    def __init__(self, base, program):
        self.base, self.home = Path(base), Path(base) / "home"
        self.root = self.home / ".local/share/wingsdesk"
        self.data = self.root / "data"
        self.old, self.new = fn._states(self.home)
        self.process = None
        if not self.root.exists():
            self.root.parent.mkdir(parents=True)
            # Links cost no space. No test writes into a program file; config.toml is the only one the app changes.
            shutil.copytree(program, self.root, copy_function=os.link)
            config = self.root / "config.toml"
            text = config.read_bytes()
            config.unlink()
            config.write_bytes(text)

    def write(self, path, text, mode=0o644):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        path.chmod(mode)

    def command(self, *more):
        self.port, http, sse = ports()
        return [sys.executable, "run.py", "--port", str(self.port), "--mcp-http-port", str(http),
                "--mcp-sse-port", str(sse), "--upload-dir", str(self.root / "uploads"), *more]

    def environment(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("WINGSDESK_", "TMUX", fn.NAME.upper()))
               and k not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_TMPDIR", "PYTHONDONTWRITEBYTECODE")}
        tmux = self.base / "tmux"
        tmux.mkdir(exist_ok=True)
        return dict(env, HOME=str(self.home), TMUX_TMPDIR=str(tmux), WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off", PYTHONUNBUFFERED="1")

    def start(self, *more, before=(), limit=30):
        """Seconds until the page answers."""
        began, last = time.monotonic(), None
        with (self.base / "server.log").open("ab") as log:
            self.process = subprocess.Popen([*before, *self.command(*more)], cwd=self.root, env=self.environment(),
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        key = f".local/state/wingsdesk/desktop-{self.port}.key"
        while time.monotonic() < began + limit and self.process.poll() is None:
            try:
                self.headers = {"x-wingsdesk-desktop": (self.home / key).read_text().strip()}
                page = urlopen(Request(f"http://127.0.0.1:{self.port}/", headers=self.headers), timeout=5).read().decode()
                self.token = self.headers["x-session-token"] = re.search(r'__SESSION_TOKEN__="(\w+)"', page)[1]
                return time.monotonic() - began
            except OSError as exc:
                last = exc
                time.sleep(.03)
        ended = self.process.poll()
        self.kill()
        raise AssertionError(f"The server did not start in {time.monotonic() - began:.0f} s, ended: {ended}, last answer: {last!r}. " + self.log()[-1500:])

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(15)
            except subprocess.TimeoutExpired:
                self.kill()
                raise AssertionError("The server did not stop") from None

    def kill(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()

    def log(self):
        return (self.base / "server.log").read_text("utf-8", "replace")

    def api(self, method, path, body=None, **headers):
        request = Request(f"http://127.0.0.1:{self.port}{path}", None if body is None else json.dumps(body).encode(),
                          {"Content-Type": "application/json", **self.headers, **headers}, method=method)
        with urlopen(request, timeout=20) as answer:
            return json.load(answer)

    def agent(self, base="claude"):
        token = self.api("POST", "/api/register", {"base": base})["token"]
        return lambda text, channel="general": self.api("POST", "/api/send", dict(text=text, channel=channel),
                                                         Authorization="Bearer " + token)

    def page(self, wanted):
        """What the server tells a page that opens, up to the event `wanted`."""
        from websockets.sync.client import connect
        with connect(f"ws://127.0.0.1:{self.port}/ws", subprotocols=["wingsdesk", "session." + self.token], max_size=None,
                     additional_headers=self.headers) as ws:
            while (event := json.loads(ws.recv(timeout=10))).get("type") != wanted:
                pass
            return event

    def said_broken(self):
        event = self.page("jobs")
        return event["damaged"] + event["set_aside"]

    def content(self):
        """Everything a person made, as the app shows it."""
        return dict(
            messages=[(m["id"], m["sender"], m["text"], m["channel"]) for m in self.api("GET", "/api/messages?limit=1000")],
            jobs=[(j["id"], j["title"], j["channel"], j["status"]) for j in self.api("GET", "/api/jobs")],
            rules=[(r["id"], r["text"], r["status"]) for r in self.api("GET", "/api/rules")],
            schedules=[(s["id"], s["prompt"], s["channel"], s["active"]) for s in self.api("GET", "/api/schedules")],
            workspaces=sorted(w["name"] for w in self.api("GET", "/api/workspaces?channel=shop")["workspaces"]),
            shared=[c["channel"] for c in self.api("GET", "/api/sharing")["channels"]],
            channels=self.api("GET", "/api/settings")["channels"])

    def files(self):
        """Every file and link that a start should leave as it is. A database counts by what is in it."""
        found = {}
        for top in (self.home, self.data):
            for path in top.rglob("*"):
                name = str(path.relative_to(self.home))
                if PASSING.fullmatch(name) or path.suffix in (".sqlite3-wal", ".sqlite3-shm") or (
                        self.root in path.parents and self.data not in path.parents and path.parent != self.root):
                    continue
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode):
                    found[name] = "-> " + os.readlink(path)
                elif stat.S_ISDIR(info.st_mode):
                    found[name] = "folder"
                elif path.suffix == ".sqlite3":
                    with closing(sqlite3.connect(path)) as db:
                        found[name] = hashlib.sha256("\n".join(db.iterdump()).encode()).hexdigest()
                else:
                    found[name] = (hashlib.sha256(path.read_bytes()).hexdigest(), stat.S_IMODE(info.st_mode))
        return found

    def broken_settings(self):
        """Settings files of the app and of the agents that no longer parse. Set-aside copies don't count."""
        bad = []
        for path in self.home.rglob("*"):
            if path.suffix in (".toml", ".json") and path.is_file() and "static" not in path.parts:
                try:
                    (tomllib if path.suffix == ".toml" else json).loads(path.read_text("utf-8"))
                except ValueError as error:
                    bad.append(f"{path}: {error}")
        return bad


def former(place):
    """Turns an installation into one from before the rename, with what agents and earlier starts left around it."""
    name = fn.NAME
    (place.root.parent / name).symlink_to(place.root)
    if place.new.exists():
        shutil.rmtree(place.new)
    room = place.old / "room"
    place.write(place.old / "owner-session.key", "0123456789", 0o600)
    place.write(place.old / "theme", "dark")
    place.write(place.old / "claude-telemetry/a.json", "{}")
    place.write(place.old / "team-credentials/x.json", '{"a": "sign-in"}', 0o600)
    place.write(room / "notes.txt", "kept")
    place.write(room / ".claude/settings.local.json", json.dumps(dict(
        permissions=dict(allow=[f"mcp__{name}__chat_read", "mcp__other__x"]),
        hooks=dict(Stop=[dict(command=f"{place.root.parent}/{name}/hook.py {room}")]))), 0o600)
    place.write(room / ".codex/config.toml", f'[mcp_servers.{name}.tools.chat_read]\napproval_mode = "approve"\n')
    place.write(room / ".codex/hooks.json", json.dumps(dict(command=f"{place.old}/hook")))
    place.write(place.home / ".codex/config.toml", f'model = "x"\n\n[projects."{room}"]\ntrust_level = "trusted"\n\n'
                f'[hooks.state."{room}/.codex/hooks.json:stop:0:0"]\ntrusted_hash = "a"\n', 0o600)
    place.write(place.home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(room)) / "memory/MEMORY.md", "remember")
    config = place.root / "config.toml"
    config.write_text(config.read_text().replace('cwd = ".."', f'cwd = "{room}"'))
    os.rename(place.data / CHAT, place.data / f"{name}_log.jsonl")
    # Left by starts that ended badly.
    (place.data / "tmux-codex").mkdir()
    place.write(place.data / ".server.lock", "4194304\n")
    place.write(place.data / "server.pid", "4194304\n")
    place.write(place.data / ("." + "agent-" + "a" * 64 + ".ready"), "")
    place.write(place.data / "codex_queue.jsonl.lock", "")


class Real(unittest.TestCase):
    """One seeded installation, made by the app itself, and copies of it."""

    @classmethod
    def setUpClass(cls):
        if not hasattr(Real, "seed"):
            Real.prepare()

    @classmethod
    def prepare(cls):
        tmp = tempfile.TemporaryDirectory(prefix="aged-")
        unittest.addModuleCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name).resolve()
        cls.program = cls.tmp / "program"
        cls.program.mkdir()
        for name in PROGRAM:
            source = REPO / name
            (shutil.copytree if source.is_dir() else shutil.copy2)(source, cls.program / name, **(
                dict(ignore=shutil.ignore_patterns("__pycache__")) if source.is_dir() else {}))
        # run.py reads its checked-in settings. An owner's changed ones must not decide what is tested.
        subprocess.run([sys.executable, "-m", "compileall", "-q", "wingsdesk"], cwd=cls.program, check=True)
        seed = cls.seed = Installed(cls.tmp / "seed", cls.program)
        seed.write(seed.data / "settings.json", json.dumps(dict(username="Maya", title="Our shop", channels=["general", "shop", "quiet"])))
        seed.write(seed.data / "hats.json", '{"claude": "<svg></svg>"}')
        seed.write(seed.data / "todos.json", '{"1": "todo"}')
        seed.write(seed.data / "session_runs.json", json.dumps([dict(
            id=1, template_id="review", template_name="Review", channel="shop", cast={}, state="complete", current_phase=0,
            current_turn=0, started_by="Maya", started_at=1.0, updated_at=2.0, goal="", setup={}, output_message_id=1)]))
        seed.write(seed.data / "custom_templates.json", json.dumps([dict(id="mine", name="Mine", roles=["a"], phases=[])]))
        seed.write(seed.data / "roles.json", '{"claude": "Reviewer"}')
        seed.write(seed.data / "summaries.json", json.dumps(dict(shop=dict(text="So far", author="claude", updated_at=1.0, message_id=1))))
        for name in ("claude", "codex"):
            seed.write(seed.data / f"overview-{name}.json", '{"preset": "default", "model": "default"}')
        try:
            seed.start()
            say = seed.agent()
            for n in range(6):
                say(f"message {n} – ü", ("general", "shop")[n % 2])
            seed.api("POST", "/api/jobs", dict(title="A job", body="b", channel="quiet", type="job"))
            seed.api("POST", "/api/schedules", dict(prompt="Tidy up", targets=["claude"], spec="every 2h", channel="quiet"))
            seed.api("POST", "/api/workspaces?channel=shop", dict(name="window"))
            seed.api("POST", "/api/sharing/shop/invites", dict(uses=2))
            seed.stop()
            rules = RuleStore(str(seed.data / "rules.json"))
            rules.propose("Be brief", "Maya", active=True)
            seed.start()
            cls.content = seed.content()
        finally:
            seed.kill()

    def copy(self, name):
        place = Installed(self.tmp / re.sub(r"\W+", "-", f"{self._testMethodName}-{name}"), self.program)
        shutil.rmtree(place.data, ignore_errors=True)
        shutil.copytree(self.seed.data, place.data)
        (place.data / ".server.lock").unlink(missing_ok=True)
        place.name = name
        self.addCleanup(shutil.rmtree, place.base, True)
        self.addCleanup(place.kill)
        return place

    def at_once(self, work, cases, workers=6):
        """Servers start in parallel. Every failure is shown with its case."""
        with ThreadPoolExecutor(workers) as pool:
            results = [(case, pool.submit(work, case)) for case in cases]
        for case, result in results:
            with self.subTest(str(case)[:80]):
                result.result()


@unittest.skipIf(os.name == "nt", "needs links and signals")
class Former(Real):
    """Before the rename, and every half-way state."""

    def three_starts(self, place, expected=None):
        before = None
        for start in range(3):
            place.start()
            self.assertEqual(place.content(), expected or self.content, f"{place.name}, start {start + 1}")
            self.assertEqual(place.said_broken(), [])
            place.stop()
            self.assertEqual(place.broken_settings(), [])
            files = place.files()
            if before is not None:
                self.assertEqual({k: (before.get(k), files.get(k)) for k in before.keys() | files.keys()
                                  if before.get(k) != files.get(k)}, {}, f"{place.name}, start {start + 1}")
            before = files

    def moved(self, place):
        self.assertEqual(os.readlink(place.old), str(place.new))
        self.assertEqual((place.new / "room/notes.txt").read_text(), "kept")
        self.assertEqual((place.new / "team-credentials/x.json").read_text(), '{"a": "sign-in"}')
        config = tomllib.loads((place.root / "config.toml").read_text())
        self.assertEqual(config["agents"]["codex"]["cwd"], str(place.new / "room"))
        codex = tomllib.loads((place.home / ".codex/config.toml").read_text())
        self.assertEqual(codex["projects"][str(place.new / "room")]["trust_level"], "trusted")
        self.assertEqual(list(tomllib.loads((place.new / "room/.codex/config.toml").read_text())["mcp_servers"]), ["wingsdesk"])
        self.assertNotIn(fn.NAME, (place.new / "room/.claude/settings.local.json").read_text())

    def test_every_half_way_state(self):
        def before(place):
            """Nothing moved yet."""

        def named_twice(place):
            """The owner already wrote the new path into config.toml."""
            config = place.root / "config.toml"
            config.write_text(config.read_text().replace(str(place.old), str(place.new)))

        def interrupted(place):
            """Stopped between the rename and the link."""
            (place.old / fn.MARK).touch()
            place.old.rename(place.new)

        def part_moved(place):
            """Stopped while a folder that was there already was being filled."""
            place.new.mkdir()
            (place.new / fn.MARK).touch()
            (place.old / "theme").rename(place.new / "theme")
            (place.old / "room").rename(place.new / "room")

        def both(place):
            """The new program ran before the move: it made its own keys, restore points and an empty room."""
            place.write(place.new / "desktop-8300.key", "new")
            place.write(place.old / "desktop-8300.key", "old")
            place.write(place.new / "owner-session.key", "new")
            place.write(place.new / "restore-points/x/20261220-100000/complete", "")
            (place.new / "room").mkdir()

        def codex_again(place):
            """Moved. Then Codex wrote the entries for the new path, and an old window those for the old one."""
            fn.move_state(place.home, place.root)
            mine = place.home / ".codex/config.toml"
            text = mine.read_text()
            mine.write_text(text + "\n" + text.partition("\n\n")[2].replace(str(place.new), str(place.old)))
            room = place.new / "room/.codex/config.toml"
            room.write_text(room.read_text() + room.read_text().replace("wingsdesk", fn.NAME))

        def both_names(place):
            """The program was updated, and a server of the earlier release wrote another message."""
            fn.move_chat(place.data)
            place.write(place.data / f"{fn.NAME}_log.jsonl", (place.data / CHAT).read_bytes())

        def run(case):
            place = self.copy(case.__name__)
            former(place)
            case(place)
            # The environment of this process must not lead to the real agents' settings.
            self.three_starts(place)
            self.moved(place)
        with patch.dict(os.environ):
            os.environ.pop("CODEX_HOME", None)
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            self.at_once(run, (before, named_twice, interrupted, part_moved, both, codex_again, both_names))

    def test_the_same_file_in_both_folders(self):
        """Nothing can be moved, so the agents stay where they are and everything still works."""
        place = self.copy("clash")
        former(place)
        place.write(place.new / "theme", "light")
        self.three_starts(place)
        self.assertEqual(((place.old / "theme").read_text(), (place.new / "theme").read_text()), ("dark", "light"))
        self.assertEqual((place.old / "room/notes.txt").read_text(), "kept")
        self.assertIn("Nothing was moved", place.log())
        self.assertEqual(list(tomllib.loads((place.old / "room/.codex/config.toml").read_text())["mcp_servers"]), ["wingsdesk"])

    def test_files_of_much_older_versions(self):
        """decisions.json, activities.json, pins.json and room_log.jsonl."""
        place = self.copy("older")
        rules = json.loads((place.data / "rules.json").read_text())["rules"]
        (place.data / "rules.json").unlink()
        place.write(place.data / "decisions.json", json.dumps([dict(
            id=rules[0]["id"], decision="Be brief", owner="Maya", status="approved")]))
        (place.data / "jobs.json").rename(place.data / "activities.json")
        (place.data / "todos.json").unlink()
        place.write(place.data / "pins.json", "[1]")
        (place.data / CHAT).rename(place.data / "room_log.jsonl")
        self.three_starts(place)
        self.assertEqual(json.loads((place.data / "todos.json").read_text()), {"1": "todo"})


@unittest.skipIf(os.name == "nt", "needs signals")
class Damaged(Real):
    """One file of data/ broken at a time. The app starts, says so, and throws nothing away."""
    # Agents register again by themselves and read positions are only a help: nothing to tell.
    SILENT = ("registry.json", "renames.json", "mcp_cursors.json",
              # Said when the agent is started, which is refused: see Stores.test_unreadable_permissions.
              "overview-claude.json", "overview-codex.json")
    PARTS = {"jobs.json": "jobs", "rules.json": "rules", "schedules.json": "schedules", "settings.json": "channels",
             CHAT: "messages", "workspaces.sqlite3": "workspaces", "channel-sharing.sqlite3": "shared"}

    def test_each_file(self):
        rng = random.Random(1)
        files = sorted(p.name for p in self.seed.data.iterdir() if p.suffix in (".json", ".jsonl", ".sqlite3"))
        self.assertGreater(len(files), 14, files)
        kinds = [("empty", lambda whole: b""), ("cut", lambda whole: whole[:len(whole) * 2 // 3]),
                 ("garbage", lambda whole: rng.randbytes(len(whole) + 100)), ("another form", lambda whole: b"[7]\n")]
        # Each file in two forms here, chosen in turn. All forms of all files: the faster tests below.
        cases = [(name, *kinds[(n + more) % 4]) for n, name in enumerate(files) for more in (0, 2 - n % 2)]

        def run(case):
            name, kind, change = case
            place = self.copy(f"{name}-{kind}")
            path = place.data / name
            whole = path.read_bytes()
            broken = change(whole)
            path.write_bytes(broken)
            place.start()
            got, said = place.content(), place.said_broken()
            part = self.PARTS.get(name)
            for key, value in self.content.items():
                if key == part or key == "workspaces" and name == "channel-sharing.sqlite3":
                    continue
                self.assertEqual(got[key], value, key)
            if name == "settings.json":
                self.assertCountEqual(got["channels"], self.content["channels"], "channels with something in them are found again")
            # While roles are switched off (ROLES_ENABLED), roles.json is not read at all, so there is nothing to tell.
            roles_off = name == "roles.json" and not __import__("wingsdesk.server.mcp_bridge", fromlist=["ROLES_ENABLED"]).ROLES_ENABLED
            if name not in self.SILENT and not (name == CHAT and kind == "empty") and not roles_off:
                self.assertTrue(said, "the page is told")
            place.agent("codex")("after")
            place.api("POST", "/api/jobs", dict(title="After", body="", channel="general", type="job"))
            place.stop()
            if name not in self.SILENT[:3] and kind != "empty":
                self.assertTrue(any(broken.strip() in p.read_bytes() or kind == "cut" and name == CHAT
                                    for p in place.data.iterdir() if p.is_file()), "the damaged content is kept")
            if kind not in ("empty", "cut"):
                return  # two starts of each file are enough
            kept = sorted(p.name for p in place.data.iterdir())
            place.start()
            place.stop()
            self.assertEqual(kept, sorted(p.name for p in place.data.iterdir()), "another start adds nothing")
        self.at_once(lambda case: run(case), cases, 8)

    def test_a_log_left_by_a_killed_server(self):
        """Both databases keep a write-ahead log; the seed server was killed, so the log is still there. A main file
        emptied or overwritten next to it is told, an overwritten one is kept with its log, and the log is never
        replayed into it (safe_db.sound)."""
        names = {"workspaces.sqlite3": "workspaces", "channel-sharing.sqlite3": "shared"}

        def run(case):
            name, kind = case
            place = self.copy(f"log-{name}-{kind}")
            path = place.data / name
            self.assertTrue(path.with_name(name + "-wal").exists(), f"{name}: the killed server left its log")
            broken = b"" if kind == "empty" else random.Random(name).randbytes(path.stat().st_size + 100)
            path.write_bytes(broken)
            place.start()
            got = place.content()
            for key, value in self.content.items():
                if key == names[name] or key == "workspaces" and name == "channel-sharing.sqlite3":
                    continue
                self.assertEqual(got[key], value, key)
            self.assertTrue(place.said_broken(), "the page is told")
            place.api("POST", "/api/jobs", dict(title="After", body="", channel="general", type="job"))
            place.stop()
            if kind == "garbage":  # an emptied file is told, and set aside only with a log that holds frames (safe_db)
                kept = [p for p in place.data.iterdir() if p.is_file() and ".damaged-" in p.name]
                self.assertTrue(any(p.name.endswith("-wal") for p in kept), "the log is kept beside the damaged file")
                self.assertTrue(any(broken in p.read_bytes() for p in kept), "the damaged content is kept")
        self.at_once(run, [(n, k) for n in names for k in ("empty", "garbage")], 4)

    def test_the_marks_of_the_installer(self):
        """They decide in which folder the agents work."""
        def run(case):
            name, broken = case
            place = self.copy(f"{name}-{len(broken)}")
            place.write(place.data / name, broken)
            (place.data / "desktop-room").mkdir()
            place.start()
            self.assertEqual(place.content(), self.content)
            self.assertEqual(place.said_broken(), ["the setup of the agents' folder"])
        self.at_once(run, [(n, b) for n in ("desktop-install.json", "desktop-pairing.json") for b in (b"", b'{"preserve', b"\xff\xfe", b"[7]\n")])

    def test_read_only_files(self):
        place = self.copy("read-only")
        for path in place.data.iterdir():
            if path.is_file():
                path.chmod(0o444)
        place.start()
        # A database that can't be written is not opened: its channels are offline, and the page says so.
        same = {k: v for k, v in self.content.items() if k not in ("shared", "workspaces")}
        self.assertEqual({k: v for k, v in place.content().items() if k in same}, same)
        if os.getuid():
            self.assertEqual(place.said_broken(), ["team channels", "channels other people share with you"])
            with self.assertRaises(HTTPError):
                place.agent()("lost")
            from websockets.sync.client import connect
            with connect(f"ws://127.0.0.1:{place.port}/ws", subprotocols=["wingsdesk", "session." + place.token], max_size=None, additional_headers=place.headers) as ws:
                ws.send(json.dumps(dict(type="message", text="lost too", channel="general")))
                while (event := json.loads(ws.recv(timeout=10)))["type"] != "error":
                    pass
            self.assertIn("not sent", event["text"])
            self.assertEqual(place.content()["messages"], self.content["messages"], "what was not saved is not shown either")
            for path in place.data.iterdir():
                path.chmod(0o755 if path.is_dir() else 0o644)
            place.stop()
            place.start()
            self.assertEqual(place.content(), self.content)
        place.agent()("saved")
        place.stop()
        place.start()
        self.assertEqual(place.content()["messages"][-1][0::2], (7, "saved"))


@unittest.skipIf(os.name == "nt", "needs signals")
class Interrupted(Real):
    def test_killed_while_writing(self):
        place = self.copy("killed")
        saved, jobs = {}, set()
        lock = threading.Lock()
        for turn in range(4):
            place.start()
            say = place.agent()

            def send(who):
                for n in range(10_000):
                    text = f"{turn}.{who}.{n} " + "ü" * (n * 37 % 900)
                    try:
                        number = say(text)["id"]
                        with lock:
                            self.assertNotIn(number, saved)
                            saved[number] = text.strip()
                        if n % 5 == 0:
                            job = place.api("POST", "/api/jobs", dict(title=f"{turn}.{who}.{n}", body="", channel="general", type="job"))
                            with lock:
                                jobs.add((job["id"], job["title"]))
                    except HTTPError:
                        raise
                    except OSError:
                        return
            threads = [threading.Thread(target=send, args=(who,)) for who in range(5)]
            for thread in threads:
                thread.start()
            time.sleep(.5 + turn * .13)
            end = time.monotonic() + 30  # a busy computer needs longer to have something worth killing
            while len(saved) <= 15 * (turn + 1) and time.monotonic() < end:
                time.sleep(.01)
            place.process.send_signal(signal.SIGKILL)
            place.process.wait()
            for thread in threads:
                thread.join()
        self.assertGreater(len(saved), 50)
        place.start()
        rows = place.api("GET", "/api/messages?limit=100000")
        self.assertEqual(len({m["id"] for m in rows}), len(rows), "no number twice")
        found = {m["id"]: m["text"] for m in rows}
        self.assertEqual({n: (text, found.get(n)) for n, text in saved.items() if found.get(n) != text}, {})
        self.assertLessEqual(jobs, {(j["id"], j["title"]) for j in place.api("GET", "/api/jobs")})
        self.assertEqual([r["text"] for r in place.api("GET", "/api/rules")], ["Be brief"])

    def test_two_servers_on_one_data_folder(self):
        place = self.copy("two")
        place.start()
        second = Installed(place.base, self.program)
        done = subprocess.run(second.command(), cwd=place.root, env=place.environment(), capture_output=True, text=True, timeout=40)
        self.assertEqual(done.returncode, fn.IN_USE, done.stderr[-500:])
        self.assertIn("already using this data", done.stdout)
        place.agent()("still here")
        self.assertEqual(place.content()["messages"][-1][2], "still here")
        # A server that died keeps nobody out, whatever its lock file says.
        place.kill()
        place.write(place.data / ".server.lock", "999999")
        place.start()

    def test_full_disk(self):
        place = self.copy("full")
        out = place.base / "after"
        out.mkdir()
        inside = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=3m none "$1" && cp -a "$2/." "$1" || exit 9\n'
                  'out=$3; data=$1; shift 3; "$@" & p=$!; trap "kill $p" TERM; wait $p; wait $p; cp -a "$data/." "$out"', "sh"]
        if shutil.which("unshare") is None or subprocess.run(
                [*inside[:3], "-c", 'mount -t tmpfs -o size=1m none "$1"', "sh", str(out)], capture_output=True).returncode:
            self.skipTest("this computer doesn't allow a small disk of its own without administrator rights")
        source = place.base / "source"
        place.data.rename(source)
        place.data.mkdir()
        place.start(before=[*inside, str(place.data), str(source), str(out)])
        say, saved, refused = place.agent(), {}, 0
        children = Path(f"/proc/{place.process.pid}/task/{place.process.pid}/children").read_text().split()
        disk = Path(f"/proc/{children[0]}/root{place.data}")
        (disk / "big").write_bytes(b"x" * (shutil.disk_usage(disk).free - 60_000))
        for n in range(120):
            text = f"{n} " + "x" * (n * 211 % 3000 + 1)
            try:
                saved[say(text)["id"]] = text
            except HTTPError:
                refused += 1
            if n % 20 == 19:
                for path, body in (("/api/jobs", dict(title="Big", body="x" * 900, channel="general", type="job")),
                                   ("/api/schedules", dict(prompt="x" * 400, targets=["claude"], spec="every 2h"))):
                    try:
                        place.api("POST", path, body)
                    except HTTPError:
                        pass
        self.assertGreater(refused, 10)
        (disk / "big").unlink()
        saved[say("there is room again")["id"]] = "there is room again"
        place.process.terminate()
        self.assertEqual(place.process.wait(20), 0, place.log()[-800:])
        place.data.rmdir()
        out.rename(place.data)
        place.start()
        rows = {m["id"]: m["text"] for m in place.api("GET", "/api/messages?limit=1000")
                if m["id"] < len(self.content["messages"]) or m["type"] != "job_created"}
        self.assertEqual(rows, {**{m[0]: m[2] for m in self.content["messages"]}, **saved}, "what was accepted, and nothing else")
        self.assertEqual(place.said_broken(), [])
        got = place.content()
        for key in ("rules", "workspaces", "shared", "channels"):
            self.assertEqual(got[key], self.content[key])
        self.assertEqual((got["jobs"][0], got["schedules"][0]), (self.content["jobs"][0], self.content["schedules"][0]))

    def test_the_clock_went_back(self):
        place = self.copy("clock")
        path, later = place.data / "schedules.json", time.time() + 400 * 86400
        rows = json.loads(path.read_text())
        rows[0].update(last_run=later, next_run=later + 7200, created_at=later)
        path.write_text(json.dumps(rows))
        chat = [json.loads(line) for line in (place.data / CHAT).read_text().splitlines()]
        (place.data / CHAT).write_text("".join(json.dumps(dict(m, timestamp=later + n)) + "\n" for n, m in enumerate(chat)))
        registry = place.data / "registry.json"
        registry.write_text(re.sub(r'"registered_at": [\d.]+', f'"registered_at": {later}', registry.read_text()))
        place.start()
        self.assertEqual(place.content(), self.content)
        place.agent()("now")
        self.assertEqual(place.content()["messages"][-1][::2], (7, "now"))

    def test_a_very_large_chat(self):
        place = self.copy("large")
        with (place.data / CHAT).open("w") as chat:
            for n in range(50_000):
                chat.write(json.dumps(dict(id=n, uid=str(n), sender="claude", text=f"message {n} " + "word " * 30, type="chat", timestamp=n,
                                           time="10:00:00", attachments=[], channel=("general", "shop")[n % 2])) + "\n")
        seconds = place.start()
        self.assertLess(seconds, 12)
        self.assertEqual(place.agent()("the next one")["id"], 50_000)
        self.assertEqual(len(place.api("GET", "/api/messages?limit=60000")), 50_001)


class Stores(unittest.TestCase):
    """The same without a server: all forms of damage, and writes that stop half-way."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(safe_db, "damaged", []))
        self.enterContext(patch.object(state, "room_settings", dict(state.room_settings)))
        self.enterContext(patch.object(state, "agent_hats", {}))
        self.enterContext(patch.object(state, "config", dict(server=dict(data_dir=str(self.dir)))))
        for name in ("store", "jobs", "schedules", "session_store"):
            self.enterContext(patch.object(state, name, None))

    def file(self, name):
        return str(self.dir / name)

    def kept_files(self):
        """name -> (open it, change it, what is in it)"""
        def set_title():
            state.room_settings["title"] = "New"
            settings._save_settings()

        def set_hat():
            state.agent_hats["codex"] = "<svg/>"
            _save_hats()
        row = lambda **more: json.dumps([dict(id=1, channel="general", state="complete", updated_at=1, **more)])
        template = dict(id="mine", name="Mine")
        return {
            "jobs.json": (json.dumps([dict(id=1, title="Old", status="open", channel="general", sort_order=1)]),
                          lambda: JobStore(self.file("jobs.json")), lambda s: s.create("New", "job", "general", "Maya"),
                          lambda s: s.list_all()),
            "rules.json": (json.dumps(dict(epoch=1, rules=[dict(id=1, text="Old", status="active")])),
                           lambda: RuleStore(self.file("rules.json")), lambda s: s.propose("New", "Maya"), lambda s: s.list_all()),
            "schedules.json": (json.dumps([dict(id="a", prompt="Old", next_run=9e9, active=True)]),
                               lambda: ScheduleStore(self.file("schedules.json")), lambda s: s.toggle("a") or s.create("New", ["claude"]),
                               lambda s: s.list_all()),
            "summaries.json": ('{"general": {"text": "Old"}}', lambda: SummaryStore(self.file("summaries.json")),
                               lambda s: s.write("general", "New", "claude"), lambda s: s.get_all()),
            "session_runs.json": (row(), lambda: SessionStore(self.file("session_runs.json")),
                                  lambda s: s.change_result(1, name="New") or s.delete_channel("x"), lambda s: s.list_all()),
            "custom_templates.json": (json.dumps([template]), lambda: SessionStore(self.file("session_runs.json")),
                                      lambda s: s.save_custom_template(dict(id="new", name="New")), lambda s: s.get_templates()),
            "settings.json": ('{"title": "Old", "channels": ["general", "shop"]}', settings._load_settings, lambda _: set_title(),
                              lambda _: dict(state.room_settings)),
            "hats.json": ('{"claude": "<svg></svg>"}', _load_hats, lambda _: set_hat(), lambda _: dict(state.agent_hats)),
            "todos.json": ('{"0": "todo"}', lambda: self.chat(), lambda s: s.add_todo(1), lambda s: s.get_todos()),
        }

    def chat(self):
        path = self.dir / CHAT
        if not path.exists():
            store = MessageStore(str(path))
            store.add("Maya", "one")
            store.add("Maya", "two")
        return MessageStore(str(path))

    def test_every_form_of_damage(self):
        rng = random.Random(2)
        for name, (whole, opened, change, content) in self.kept_files().items():
            whole = whole.encode()
            for broken in (b"", whole[:len(whole) // 2], whole[:-1], b"\0" * len(whole), rng.randbytes(300), b"null", b"7", b'"x"',
                           b"[7]", b"[[]]", b'[{"b": 1}]', b'{"a": 7}', b"[" * 100_000):
                if name == "settings.json" and broken == b'{"a": 7}':
                    continue  # nothing wrong with it
                with self.subTest(name, broken=broken[:40]):
                    path = self.dir / name
                    path.write_bytes(broken)
                    safe_db.damaged.clear()
                    store = opened()
                    self.assertTrue(safe_db.damaged or getattr(store, "backup", None), "told")
                    copy, = self.dir.glob(name + ".damaged-*")
                    self.assertEqual(copy.read_bytes(), broken)
                    self.assertEqual(path.read_bytes(), broken, "Repair WingsDesk finds it")
                    opened()
                    self.assertEqual(len(list(self.dir.glob(name + ".damaged-*"))), 1, "another start adds nothing")
                    change(store)
                    self.assertEqual(copy.read_bytes(), broken)
                    json.loads(path.read_text("utf-8"))
                    copy.unlink()

    def test_the_good_entries_stay(self):
        good = dict(id="a", prompt="Old", next_run=9e9)
        (self.dir / "schedules.json").write_text(json.dumps([good, 7, dict(id="b", next_run="soon")]))
        self.assertEqual(ScheduleStore(self.file("schedules.json")).list_all(), [good])
        self.assertEqual(safe_db.damaged, ["scheduled messages"])

    def test_a_write_that_stops_half_way(self):
        """A crash, or no more space: the old file is whole, and nothing is left beside it."""
        real = tempfile.NamedTemporaryFile

        def half(*args, **more):
            file = real(*args, **more)
            write = file.write

            def stop(text):
                write(text[:len(text) // 2])
                raise OSError(errno.ENOSPC, "No space left on device")
            file.write = stop
            return file
        for name, (whole, opened, change, content) in self.kept_files().items():
            with self.subTest(name):
                path = self.dir / name
                path.write_text(whole)
                path.chmod(0o640)
                store = opened()
                before = json.dumps(content(opened()))
                names = sorted(p.name for p in self.dir.iterdir())
                with patch.object(tempfile, "NamedTemporaryFile", half), self.assertRaises(OSError):
                    change(store)
                self.assertEqual(path.read_text(), whole)
                self.assertEqual(sorted(p.name for p in self.dir.iterdir()), names)
                self.assertEqual(json.dumps(content(opened())), before)
                change(opened())
                self.assertNotEqual(path.read_text(), whole)
                if os.name != "nt":
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    @unittest.skipIf(os.name == "nt", "needs links")
    def test_a_linked_file_stays_a_link(self):
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "s.json").write_text('{"title": "Old"}')
        (self.dir / "settings.json").symlink_to(elsewhere / "s.json")
        settings._load_settings()
        settings._save_settings()
        self.assertTrue((self.dir / "settings.json").is_symlink())
        self.assertEqual(json.loads((elsewhere / "s.json").read_text())["title"], "Old")

    @unittest.skipIf(os.name == "nt", "needs a file size limit")
    def test_a_message_the_disk_had_no_room_for(self):
        """Half of it was written. The next one must not join that line and be lost with it."""
        import resource
        store = self.chat()
        path = self.dir / CHAT
        before, limits = path.read_bytes(), resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (len(before) + 100, limits[1]))
        try:
            with self.assertRaises(OSError):
                store.add("Maya", "x" * 500)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([m["text"] for m in store.get_recent()], ["one", "two"])
        self.assertEqual(store.add("Maya", "three")["id"], 2)
        self.assertEqual([m["text"] for m in MessageStore(str(path)).get_recent()], ["one", "two", "three"])

    @unittest.expectedFailure
    def test_go_back_after_something_new_was_saved(self):
        """A decision for the owner. "Go back" only brings back a file that can't be read now. Once the app has started
        without the damaged jobs and one new job was saved, the file is readable again, and the old jobs stay in the
        restore point and in jobs.json.damaged-*. Bringing them back would replace or have to merge the new job."""
        place = restore.Place(None, self.dir, None, self.dir / "home")
        path = self.dir / "jobs.json"
        JobStore(str(path)).create("Old", "job", "general", "Maya")
        point = restore.save(place)
        path.write_bytes(b"[{")
        self.assertEqual(restore.broken(place), ["data/jobs.json"])
        JobStore(str(path)).create("New", "job", "general", "Maya")
        restore.go_back(place, point)
        self.assertIn("Old", [job["title"] for job in JobStore(str(path)).list_all()])

    def test_lines_of_the_chat_that_cannot_be_read(self):
        path = self.dir / CHAT
        line = lambda n: json.dumps(dict(id=n, sender="Maya", text=f"t{n}", type="chat", channel="general")).encode() + b"\n"
        bad = [b'{"id": 1, "te', b"\0\0\0\0", b"7", b"[]", b"null", b'{"id": "x", "sender": "a", "text": "b"}', b'{"a": 1}', b"\xff\xfe\x80"]
        path.write_bytes(line(0) + b"\n".join(bad) + b"\n" + line(5) + b'{"id": 6, "sen')
        for _ in range(2):
            store = MessageStore(str(path))
            self.assertEqual([m["id"] for m in store.get_recent()], [0, 5])
        kept = self.dir / (CHAT + ".damaged-lines")
        self.assertEqual(kept.read_bytes().splitlines(), [*bad, b'{"id": 6, "sen'])
        self.assertEqual(safe_db.damaged, ["part of the chat"])
        store.delete([0])  # writes the whole chat anew
        self.assertEqual(len(kept.read_bytes().splitlines()), 9)
        safe_db.damaged.clear()
        MessageStore(str(path))
        self.assertEqual(safe_db.damaged, [], "told once")

    def test_read_positions_beyond_the_end(self):
        """Start fresh, or /clear and a restart: numbers begin again, and agents must still see the new messages."""
        from wingsdesk.server import mcp_bridge as bridge
        cursors = self.dir / "mcp_cursors.json"
        cursors.write_text('{"claude": {"general": 3300, "shop": 1}}')
        with patch.multiple(bridge, _CURSORS_FILE=cursors, _cursors={}, store=self.chat()):
            bridge._load_cursors()
            self.assertEqual(bridge._cursors, {"claude": {"general": 1, "shop": 1}})
            bridge.store.add("Maya", "@claude hello")
            with patch.object(bridge, "_resolve_tool_identity", return_value=("claude", None)), \
                    patch.object(bridge, "room_settings", dict(channels=["general"])):
                self.assertIn("@claude hello", bridge.chat_read("claude", channel="general"))

    def test_the_agents_list_in_another_form(self):
        for text in ("null", "[7]", '{"instances": null, "reclaimable": [1]}', '{"instances": {"claude": 7}}', '{"claude": 7}'):
            with self.subTest(text):
                for name in ("registry.json", "renames.json"):
                    (self.dir / name).write_text(text)
                registry = RuntimeRegistry(str(self.dir))
                registry.seed({"claude": dict(label="Claude", color="#123456")})
                self.assertEqual(registry.register("claude")["name"], "claude")

    def test_a_schedule_after_the_clock_was_ahead(self):
        now = time.time()
        rows = [dict(id=i, prompt="x", active=True, interval_seconds=7200, daily_at=at, one_shot=once, last_run=last, next_run=run)
                for i, at, once, last, run in (
                    ("every", None, False, now + 9e7, now + 9e7 + 7200), ("daily", "09:00", False, now + 9e7, now + 9e7 + 80000),
                    ("once", None, True, None, now + 9e7), ("usual", None, False, now - 60, now + 7140))]
        (self.dir / "schedules.json").write_text(json.dumps(rows))
        store = ScheduleStore(self.file("schedules.json"))
        self.assertEqual(store.run_due(), [])
        runs = {s["id"]: s["next_run"] - now for s in store.list_all()}
        self.assertAlmostEqual(runs["every"], 7200, delta=5)
        self.assertLessEqual(runs["daily"], 90001)
        self.assertEqual((runs["once"], runs["usual"]), (rows[2]["next_run"] - now, 7140))

    def test_unreadable_permissions(self):
        """The agent must not start with more rights than the owner chose, and the owner must know what to do."""
        from wingsdesk.agents import launch_settings
        for broken in (b"", b'{"preset": "lock', b"\xff", b"[7]"):
            (self.dir / "overview-codex.json").write_bytes(broken)
            with self.subTest(broken), self.assertRaisesRegex(ValueError, "Repair WingsDesk"):
                launch_settings.launch_args(self.dir, "codex", [])

    def test_prompts_whose_position_is_unreadable(self):
        """After a power cut. Otherwise the agent is never called again."""
        from wingsdesk.agents import trigger_queue as queue
        path = self.dir / "codex_queue.jsonl"
        for broken in (b"", b"{", b"[]", b"{}"):
            with self.subTest(broken):
                queue.append(path, dict(text="first"))
                path.rename(str(path) + ".pending")
                Path(str(path) + ".cursor").write_bytes(broken)
                got = []
                for text in ("", "second"):
                    if text:
                        queue.append(path, dict(text=text))
                    with queue.pickup(path) as snapshot:
                        for end, items in snapshot.batches(lambda *_: True, lambda _: 1):
                            snapshot.deliver(end, lambda: got.extend(i["text"] for i in items) or True)
                self.assertEqual(got, ["second"])
                kept, = self.dir.glob("codex_queue.jsonl.uncertain-*")
                self.assertIn(b"first", kept.read_bytes())
                kept.unlink()

    def test_the_settings_of_another_program_are_kept(self):
        from wingsdesk.agents import wrapper
        mine = self.dir / "qwen/settings.json"
        mine.parent.mkdir()
        for broken in ('{"theme": "dark",}', "[1]"):
            mine.write_text(broken)
            wrapper._write_json_mcp_settings(mine, "http://127.0.0.1:1/mcp")
            self.assertIn(broken, [p.read_text() for p in mine.parent.glob("settings.json.damaged-*")])
            self.assertIn("wingsdesk", json.loads(mine.read_text())["mcpServers"])


if __name__ == "__main__":
    unittest.main()
