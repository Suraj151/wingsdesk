"""A reference model of "one own workspace in many channels" and a driver that runs generated action sequences against a
real WingsDesk process (tests/sharing_server.py). Used by test_own_workspace_model.py and test_own_workspace_stress.py.

The model keeps only what a person can see and what the design (#3957, #4010, #4019) promises:
  groups (own_id, name, folder) -> one token per channel, each with off, grants and the history it had when it went off.
After every action the driver compares the server (HTTP answers and the sqlite file) with the model.

Every sequence is a list of abstract actions with logical names (group "g3", channel "L1"), so a failing one can be
replayed on fresh channels and cut down to a minimal sequence (ddmin) without the random generator.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import queue
import random
import re
import secrets
import shutil
import sqlite3
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.sharing_server import Server, free_port

MEMBERS = ("ben", "carol", "dev")
READ = dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])
EVENT_WAIT = 2.0
SHOWN = 20  # channels on a card (workspaces.SHOWN); GET /api/workspaces/own/{id} has all
SAVE_WAIT = 4.0
STRICT = os.environ.get("WD_OWN_STRICT", "1") != "0"


class Broken(AssertionError):
    """An invariant did not hold. `area` names the part of the design that is responsible."""

    def __init__(self, area, text):
        super().__init__(f"[{area}] {text}")
        self.area, self.text = area, text


SOFT = set(filter(None, os.environ.get("WD_OWN_SOFT", "").split(",")))  # areas known to wait for a patch: counted, not raised
SOFT_SEEN = {}


def need(ok, area, text):
    if not ok:
        if area in SOFT:
            SOFT_SEEN[area] = SOFT_SEEN.get(area, 0) + 1
            return
        raise Broken(area, text)


# ----------------------------------------------------------------------------------------------------------- the server


class ModelServer(Server):
    """A throwaway WingsDesk with the channels we ask for and one member (ben, carol, dev) in each team channel."""

    def __init__(self, folder, channels=("general",)):
        self.root = Path(folder)
        self.data, self.home = self.root / "data", self.root / "home"
        self.data.mkdir(parents=True)
        self.home.mkdir()
        (self.data / "settings.json").write_text(json.dumps(dict(username="Maya", channels=list(channels))))
        with closing(sqlite3.connect(self.data / "channel-sharing.sqlite3")) as db, db:  # a port of its own, never the usual ones
            db.execute("CREATE TABLE IF NOT EXISTS lan_listener(port INTEGER,service TEXT)")
            db.execute("INSERT INTO lan_listener VALUES(?,?)", (free_port(), secrets.token_hex(16)))
        self.port, self.mcp, self.sse = free_port(), free_port(), free_port()
        self.process = None
        self.start()

    def call(self, method, path, body=None, owner=True, timeout=20):
        """(status, json). owner=False: a page of this computer that is not the owner's own window (session token only)."""
        headers = {"Content-Type": "application/json", "x-session-token": self.desktop["x-session-token"]}
        if owner:
            headers.update(self.desktop)
        data = None if body is None else json.dumps(body).encode()
        request = Request(f"http://127.0.0.1:{self.port}{path}", data, headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as answer:
                raw = answer.read()
                return answer.status, json.loads(raw) if raw else None
        except HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, {"raw": raw[:300].decode("utf-8", "replace")}

    def ws(self, path="/ws", query=""):
        from websockets.sync.client import connect
        from wingsdesk.server import gate
        token, key = self.desktop["x-session-token"], self.desktop["x-wingsdesk-desktop"]
        return connect(f"ws://127.0.0.1:{self.port}{path}?{query.lstrip('&')}", subprotocols=["wingsdesk", "session." + token], origin=f"http://127.0.0.1:{self.port}",
                       max_size=None, additional_headers={"x-wingsdesk-desktop": key, "Cookie": f"{gate.COOKIE}={gate.cookie_value(key)}"},
                       open_timeout=10)

    def db(self):
        """Read-only: the test never writes into the app's tables, except through the app's own Gate (grants)."""
        path = self.data / "workspaces.sqlite3"
        return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10))

    def sharing_db(self):
        return closing(sqlite3.connect(self.data / "channel-sharing.sqlite3", timeout=10))


class Page:
    """The owner's second window: a /ws connection whose events are collected in the background."""

    def __init__(self, server):
        self.conn = server.ws()
        self.events, self.alive = queue.Queue(), True
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while self.alive:
                raw = self.conn.recv()
                try:
                    self.events.put(json.loads(raw))
                except (TypeError, ValueError):
                    pass
        except Exception:
            self.alive = False

    def send(self, body):
        self.conn.send(json.dumps(body))

    def drain(self):
        """Forgets everything that came so far: the next wait sees only what comes after."""
        got, self.kept = list(getattr(self, "kept", [])), []
        while True:
            try:
                got.append(self.events.get_nowait())
            except queue.Empty:
                return got

    def wait(self, test, seconds=EVENT_WAIT):
        """All events since the last drain until `test(events)` is true or time is up. Returns (ok, events)."""
        if not hasattr(self, "kept"):
            self.kept = []
        got, end = self.kept, time.monotonic() + seconds
        if test(got):
            return True, got
        while time.monotonic() < end:
            try:
                got.append(self.events.get(timeout=max(.01, end - time.monotonic())))
            except queue.Empty:
                break
            if test(got):
                return True, got
        return test(got), got

    def close(self):
        self.alive = False
        try:
            self.conn.close()
        except Exception:
            pass


class Terminal:
    def __init__(self, server, channel, workspace):
        self.conn = server.ws("/api/terminal", f"&channel={channel}&workspace={workspace}&owner=me")
        self.first = self.next(1.5)

    def next(self, seconds):
        """('data'|'error'|'closed'|'quiet', text)"""
        try:
            raw = self.conn.recv(timeout=seconds)
        except TimeoutError:
            return "quiet", ""
        except Exception as error:
            return "closed", str(error)
        if isinstance(raw, bytes):
            return "data", raw[:80]
        try:
            body = json.loads(raw)
        except ValueError:
            return "data", raw[:80]
        if isinstance(body, dict) and body.get("type") == "error":
            return "error", body.get("text", "")
        return "data", str(body)[:80]

    def ended(self, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            kind, text = self.next(end - time.monotonic())
            if kind in ("error", "closed"):
                return True, text
        return False, ""

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


# ------------------------------------------------------------------------------------------------------------ the model


class Token:
    def __init__(self, channel, token, wid):
        self.channel, self.token, self.wid = channel, token, wid  # logical channel, link token, workspace id in that channel
        self.off, self.grants, self.history_at_off, self.seen_history = False, set(), None, 0
        self.name = None  # its card's own name, after a rename in that channel (names may differ in a group)


class Group:
    def __init__(self, gid, name, folder):
        self.gid, self.name, self.folder, self.own = gid, name, folder, None
        self.tokens = {}  # logical channel -> Token

    def active(self):
        return [label for label, t in self.tokens.items() if not t.off]

    def names(self):
        """The names its active cards show (a card renamed in one channel has its own name)."""
        return {(t.name or self.name).casefold() for t in self.tokens.values() if not t.off}


class Channel:
    def __init__(self, label, name):
        self.label, self.name, self.kind, self.alive = label, name, "private", True


class Model:
    def __init__(self):
        self.channels, self.groups = {}, {}
        self.docs = {}       # (gid, path) -> doc id while open somewhere
        self.windows = {}    # (gid, label, path) -> client
        self.texts = {}      # (gid, path) -> text typed and acknowledged, newest first
        self.terminals = {}  # (gid, label) -> Terminal

    def alive(self):
        return [c for c in self.channels.values() if c.alive]

    def channel_of(self, name):
        return next((c for c in self.channels.values() if c.alive and c.name == name), None)


# ----------------------------------------------------------------------------------------------------------- the driver


def choose_actions(rng, model, n):
    """n abstract actions, chosen against a model that is advanced along. Used only to generate; replay ignores rng."""
    return [generate(rng, model) for _ in range(n)]


WEIGHTS = dict(views=6, create=7, tag=12, untag=10, retag=8, set=6, remove=4, relink=3, relink_old=2, grant=8, revoke=4, open=8, edit=10,
               feedback=4, save=5, terminal=3, rename_ws=2, channel_create=2, channel_delete=2, channel_rename=3, to_team=2,
               stale=4, concurrent=3, stranger=3, bad_body=3, unknown=2, check_off=6)


WITHOUT = set(filter(None, os.environ.get("WD_OWN_WITHOUT", "").split(",")))  # action kinds left out of a run


def generate(rng, model):
    """One abstract action. Only names that exist in `model` are used, plus deliberately unknown ones."""
    kinds, weights = zip(*((k, w) for k, w in WEIGHTS.items() if k not in WITHOUT))
    kind = rng.choices(kinds, weights)[0]
    labels = [c.label for c in model.alive()]
    groups = list(model.groups)
    g = rng.choice(groups) if groups else None
    c = rng.choice(labels) if labels else None
    path = rng.choice(["a.txt", "b.txt", "src/c.py"])
    if kind == "create" or not groups and kind not in ("channel_create", "channel_rename", "unknown", "bad_body"):
        gid = f"g{len(model.groups)}{rng.randrange(1000)}"
        name = rng.choice(["shop", "blog", "Board", "api", "docs", "web"]) + rng.choice(["", "", str(rng.randrange(3))])
        folder = rng.choice(["new", "new", "new", "reuse", "offsame", "offsame"])
        off = [x for x in model.groups.values() if x.name and c in x.tokens and x.tokens[c].off] if c else []
        if off and rng.random() < .5:
            name = off[0].name if rng.random() < .7 else off[0].name.upper()
        model.groups.setdefault(gid, Group(gid, name, None))  # only for choosing later steps
        return ("create", gid, c, name, folder)
    if kind in ("tag", "untag", "retag", "remove", "relink", "relink_old", "terminal", "rename_ws"):
        return (kind, g, c) + ((rng.choice(["shop2", "x" + str(rng.randrange(99))]),) if kind == "rename_ws" else ())
    if kind == "set":
        return ("set", g, sorted(rng.sample(labels, rng.randint(0, len(labels)))))
    if kind in ("grant", "revoke"):
        return (kind, g, c, rng.choice(MEMBERS))
    if kind == "views":
        return ("views", g, c, path)
    if kind in ("open", "edit", "feedback"):
        return (kind, g, c, path, secrets.token_hex(3) if kind != "open" else None)
    if kind == "save":
        return ("save", g)
    if kind == "channel_create":
        return ("channel_create", f"L{len(model.channels) + rng.randrange(100, 999)}")
    if kind in ("channel_delete", "channel_rename", "to_team"):
        return (kind, c, rng.randrange(1000))
    if kind == "stale":
        return ("stale", g, sorted(rng.sample(labels, rng.randint(0, len(labels)))), sorted(rng.sample(labels, rng.randint(0, len(labels)))))
    if kind == "concurrent":
        return ("concurrent", g, sorted(rng.sample(labels, rng.randint(1, len(labels)))) if labels else [],
                sorted(rng.sample(labels, rng.randint(1, len(labels)))) if labels else [])
    if kind == "stranger":
        return ("stranger", g, rng.choice(["put", "link"]))
    if kind == "bad_body":
        return ("bad_body", g, rng.choice(["dupes", "toomany", "notlist", "number", "missing"]))
    if kind == "unknown":
        return ("unknown", g, rng.choice(["own", "channel"]))
    return ("check_off", g)


class Driver:
    """Runs abstract actions against one server for one sequence. Channel names carry the run tag, so sequences share a server."""

    def __init__(self, server, base, tag, channels=3, gate=None, notes=None):
        self.s, self.base, self.tag = server, Path(base), tag
        self.m = Model()
        self.page = None
        self.gate = gate
        self.notes = notes if notes is not None else {}
        self.folders = 0
        self.log = []
        self.actions = self.checks = 0
        for i in range(channels):
            self.channel_create(f"L{i}")

    # --- small helpers

    def note(self, key):
        """Something the design leaves open. Counted and reported, not a failure."""
        self.notes[key] = self.notes.get(key, 0) + 1

    def strict(self, ok, area, text):
        if STRICT:
            need(ok, area, text)
        elif not ok:
            self.note(f"{area}: {text}")

    def name(self, label):
        return self.m.channels[label].name

    def new_folder(self):
        self.folders += 1
        path = self.base / f"{self.tag}-f{self.folders}"
        path.mkdir(parents=True)
        (path / "a.txt").write_text("alpha\n")
        (path / "b.txt").write_text("beta\n")
        (path / "src").mkdir()
        (path / "src" / "c.py").write_text("print(1)\n")
        return path.resolve()

    def pick(self, folder):
        from wingsdesk.server import workspaces
        return workspaces.pick(self.s.data, folder)["pick"]

    def rows(self, label):
        status, body = self.s.call("GET", f"/api/workspaces?channel={self.name(label)}")
        need(status == 200, "list", f"GET /api/workspaces?channel={self.name(label)} -> {status} {body}")
        return body["workspaces"]

    def own_rows(self, label):
        return {r["own_id"]: r for r in self.rows(label) if r.get("own_id")}

    def put_channels(self, group, labels, previous=None, owner=True, raw=None):
        body = raw if raw is not None else {"channels": [self.name(l) for l in labels]}
        if previous is not None and raw is None:
            body["previous"] = [self.name(l) for l in previous]
        return self.s.call("PUT", f"/api/workspaces/own/{group.own}/channels", body, owner=owner)

    def server_tokens(self, group):
        """token -> (scope, off) of this group, from the database."""
        with self.s.db() as db:
            return {t: (scope, off) for t, scope, off in db.execute(
                "SELECT o.token, l.scope, o.off FROM own_links o JOIN links l USING(token) WHERE o.own=?", (group.own,))}

    def scope_label(self, scope):
        kind, _, rest = scope.partition(":")
        if kind == "local":
            c = self.m.channel_of(rest)
            return c.label if c else None
        if kind == "host":
            with self.s.sharing_db() as db:
                row = db.execute("SELECT channel FROM rooms WHERE id=?", (rest,)).fetchone()
            c = row and self.m.channel_of(row[0])
            return c.label if c else None
        return None

    def history(self, token):
        with self.s.db() as db:
            return sum(db.execute(f"SELECT count(*) FROM {t} WHERE link=?", (token,)).fetchone()[0]
                       for t in ("file_versions", "file_feedback"))

    def grants(self, token):
        with self.s.db() as db:
            try:
                return {m for m, in db.execute("SELECT member FROM gate_records WHERE link=? AND kind='grant'", (token,))}
            except sqlite3.OperationalError:
                return set()

    def adopt(self, group):
        """Reads the tokens the server made for this group (after a tag) into the model."""
        found = self.server_tokens(group)
        for token, (scope, off) in found.items():
            label = self.scope_label(scope)
            if label is None:
                continue
            t = group.tokens.get(label)
            if t is None or t.token != token:
                wid = next((r["id"] for r in self.rows(label) if r.get("link_id") == token), None) if not off else None
                old = t
                t = group.tokens[label] = Token(label, token, wid)
                if old is not None and old.token != token:
                    self.note("tag made a new token where an old (off) one existed")
            if t.wid is None and not off:
                t.wid = next((r["id"] for r in self.rows(label) if r.get("link_id") == token), None)
        return found

    def expect_events(self, labels, before_types=("workspaces",)):
        if not self.page or not labels:
            return
        want = {self.name(l) for l in labels}
        ok, got = self.page.wait(lambda evs: want <= {e.get("channel") for e in evs if e.get("type") == "workspaces"})
        seen = {e.get("channel") for e in got if e.get("type") == "workspaces"}
        need(ok, "broadcast", f"second window missed workspaces events for {sorted(want - seen)}")

    # --- actions

    def run(self, action):
        self.log.append(action)
        self.actions += 1
        if self.page:
            self.page.drain()
        kind = action[0]
        getattr(self, "do_" + kind)(*action[1:])

    def channel_create(self, label):
        name = f"{self.tag}-{label.lower()}"
        if label in self.m.channels:
            return
        if self.page is None:
            self.page = Page(self.s)
        self.page.send({"type": "channel_create", "name": name})
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if self.s.call("GET", f"/api/workspaces?channel={name}")[0] == 200:
                self.m.channels[label] = Channel(label, name)
                return
            time.sleep(.02)
        raise Broken("setup", f"channel {name} was not made")

    do_channel_create = channel_create

    def do_create(self, gid, label, name, folder):
        if label is None or label not in self.m.channels or not self.m.channels[label].alive:
            return
        group = self.m.groups.get(gid)
        if group and group.own:
            return  # replayed twice
        # An off link in this channel with this name (decision 20:10): same folder = re-tag, other folder = 409.
        off = next((g for g in self.m.groups.values() if g.own and label in g.tokens and g.tokens[label].off
                    and (g.tokens[label].name or g.name).casefold() == name.casefold()), None)
        if folder == "offsame" and not off:
            folder = "new"
        reuse = [g for g in self.m.groups.values() if g.own and g.folder] if folder == "reuse" else []
        path = off.folder if folder == "offsame" else reuse[0].folder if reuse else self.new_folder()
        status, body = self.s.call("POST", f"/api/workspaces?channel={self.name(label)}", {"name": name, "folder": self.pick(path)})
        self.m.groups.pop(gid, None) if gid in self.m.groups and not self.m.groups[gid].own else None
        if off:
            if path == off.folder:
                need(status == 200, "create-retag", f"create {name} with the folder of its off link in {self.name(label)}: {status} {body}")
                t = off.tokens[label]
                need(body.get("own_id") == off.own and body.get("link_id") == t.token, "create-retag",
                     f"create as re-tag must bring back the same group and link: {body}")
                t.off, t.grants = False, set()
                now = self.history(t.token)
                need(t.history_at_off is None or now >= t.history_at_off, "history", f"create-retag: history {now} < {t.history_at_off}")
                t.history_at_off = None
                self.expect_events([label])
                return
            need(status == 409 and "removed from this channel" in str(body), "create-off-name",
                 f"create {name} with another folder where an off link has that name: {status} {body}")
            return
        taken_name = any(g.own and name.casefold() in g.names() for g in self.m.groups.values())
        if reuse:
            need(status == 409, "create", f"a folder of own workspace {reuse[0].name} was taken again by a plain create: {status} {body}")
            return
        if taken_name:
            need(status == 409, "create", f"name {name} is used by an own workspace already: {status} {body}")
            return
        off_name = any(g.own and g.name.casefold() == name.casefold() for g in self.m.groups.values())
        if off_name and status == 409:
            self.note("create refused a name that only an off group (in other channels) uses")
            return
        need(status == 200, "create", f"POST /api/workspaces -> {status} {body}")
        own = body.get("own_id")
        if not own:
            self.note("POST /api/workspaces answer has no own_id/can_tag (the list has them)")
            own = next((r.get("own_id") for r in self.rows(label) if r.get("link_id") == body["link_id"]), None)
        need(own, "create", f"a new own workspace has no own_id, also not in the list: {body}")
        group = self.m.groups[gid] = Group(gid, name, path)
        group.own = own
        group.tokens[label] = Token(label, body["link_id"], body["id"])
        self.expect_events([label])

    def group(self, gid):
        g = self.m.groups.get(gid)
        return g if g and g.own else None

    def labels_of(self, group, active=True):
        return [l for l, t in group.tokens.items() if self.m.channels[l].alive and (not active or not t.off)]

    def apply_channels(self, group, wanted, status, body, before):
        """Brings the model to the server's answer of a PUT .../channels that asked for `wanted`."""
        wanted = [l for l in dict.fromkeys(wanted) if self.m.channels[l].alive]
        active = self.labels_of(group)
        if not wanted:
            need(status in (409, 422), "untag-last", f"PUT with no channels must be refused (Use Remove instead): {status} {body}")
            return
        need(status == 200, "put-channels", f"PUT channels {wanted} -> {status} {body}")
        problems = {p.get("channel") for p in body.get("problems", [])}
        for label in active:
            if label not in wanted and self.name(label) not in problems:
                t = group.tokens[label]
                t.history_at_off, t.off, t.grants = self.history(t.token), True, set()
                self.close_views(group, label)
        for label in wanted:
            if self.name(label) in problems:
                continue
            t = group.tokens.get(label)
            if t and t.off:
                t.off = False  # grants stay empty: members are asked again (#4019)
        before_tokens = {l: t.token for l, t in group.tokens.items()}
        self.adopt(group)
        for label in wanted:
            if label in before_tokens and label in group.tokens and group.tokens[label].token != before_tokens[label]:
                raise Broken("history", f"re-tag in {self.name(label)} made a new link: the old one's history is out of reach")
            if self.name(label) in problems:
                need(label not in self.labels_of(group), "put-channels", f"{label} is listed as a problem but tagged anyway")
                continue
            need(label in group.tokens, "tag", f"channel {self.name(label)} has no link of group {group.name} after tag")
            t = group.tokens[label]
            if t.history_at_off is not None:
                now = self.history(t.token)
                need(now >= t.history_at_off, "history", f"re-tag in {self.name(label)}: history {now} < {t.history_at_off} kept at untag")
                t.history_at_off = None
        changed = set(active) ^ set(l for l in wanted if self.name(l) not in problems)
        self.expect_events(sorted(changed))

    def close_views(self, group, label, why="untag"):
        """Every way a link loses its access (untag, Remove, channel delete, Choose folder…, orphans) closes its open files
        and terminals with the reason. Typing is kept (other windows or saved)."""
        term = self.m.terminals.pop((group.gid, label), None)
        if term:
            ended, text = term.ended()
            term.close()
            need(ended, f"{why}-closes", f"terminal of {group.name} in {self.name(label)} stayed open after {why}")
        for key in [k for k in self.m.windows if k[0] == group.gid and k[1] == label]:
            client, doc = self.m.windows.pop(key)
            if self.m.channels[label].alive:
                status, got = self.live("pull", {"channel": self.name(label), "doc": doc, "client": client, "since": 0})
                need(status != 200 or got.get("gone"), f"{why}-closes",
                     f"{key[2]} stayed open in {self.name(label)} after {why}: {status} {str(got)[:100]}")

    def do_tag(self, gid, label):
        group = self.group(gid)
        if not group or label not in self.m.channels or not self.m.channels[label].alive:
            return
        active = self.labels_of(group)
        if label in active:
            return
        # names are unique among the person's own workspaces in all channels (workspaces.unique), not only in this one
        other = [g for g in self.m.groups.values() if g is not group and g.own and group.name.casefold() in g.names()]
        status, body = self.put_channels(group, active + [label], active)
        if other:
            names = {p.get("channel") for p in (body or {}).get("problems", [])} if status == 200 else set()
            need(status == 409 or self.name(label) in names, "tag-name-taken",
                 f"tag into {self.name(label)} where another workspace is named {group.name}: {status} {body}")
            if status == 200:
                self.adopt(group)
            return
        self.apply_channels(group, active + [label], status, body, active)
        need(not self.grants(group.tokens[label].token), "rights", "a new or re-tagged link starts with grants")

    def do_retag(self, gid, label):
        group = self.group(gid)
        if not group:
            return
        offs = [l for l in self.labels_of(group, active=False) if group.tokens[l].off]
        if offs:
            self.do_tag(gid, offs[0])

    def do_untag(self, gid, label):
        group = self.group(gid)
        if not group or label not in group.tokens or label not in self.labels_of(group):
            return
        active = self.labels_of(group)
        rest = [l for l in active if l != label]
        status, body = self.put_channels(group, rest, active)
        if not rest:
            need(status == 409, "untag-last", f"untag of the last channel must give 409: {status} {body}")
            need(label in self.labels_of(group), "untag-last", "the last channel was untagged")
            return
        self.apply_channels(group, rest, status, body, active)
        t = group.tokens[label]
        if self.page:
            ok, got = self.page.wait(lambda evs: any(e.get("type") == "workspace-access-removed" and e.get("channel") == self.name(label)
                                                     for e in evs), .5)
            self.strict(ok, "untag-broadcast", f"no workspace-access-removed for {self.name(label)}")
        self.check_off(group, t)

    def do_set(self, gid, labels):
        group = self.group(gid)
        if not group:
            return
        labels = [l for l in labels if l in self.m.channels and self.m.channels[l].alive]
        active = self.labels_of(group)
        if labels and any(g is not group and g.own and group.name.casefold() in g.names() for g in self.m.groups.values()):
            return  # covered by tag-name-taken; a mixed answer can't be predicted here
        status, body = self.put_channels(group, labels, active)
        self.apply_channels(group, labels, status, body, active)

    def do_stale(self, gid, wanted, previous):
        group = self.group(gid)
        if not group:
            return
        wanted = [l for l in wanted if l in self.m.channels and self.m.channels[l].alive]
        previous = [l for l in previous if l in self.m.channels and self.m.channels[l].alive]
        if sorted(previous) == sorted(self.labels_of(group)):
            return
        status, body = self.put_channels(group, wanted, previous)
        need(status == 409, "stale-previous", f"PUT with an old previous must give 409: {status} {body}")
        current = body.get("channels") if isinstance(body, dict) else None
        if current is None and isinstance(body, dict) and isinstance(body.get("detail"), dict):
            current = body["detail"].get("channels")
        self.strict(current is not None and sorted(c if isinstance(c, str) else c.get("channel") for c in current)
                    == sorted(self.name(l) for l in self.labels_of(group)), "stale-previous",
                    f"409 body does not carry the current channels: {body}")

    def do_concurrent(self, gid, a, b):
        group = self.group(gid)
        if not group:
            return
        a = [l for l in a if self.m.channels[l].alive] if a else []
        b = [l for l in b if self.m.channels[l].alive] if b else []
        if not a or not b or sorted(a) == sorted(b):
            return
        if any(g is not group and g.own and group.name.casefold() in g.names() for g in self.m.groups.values()):
            return
        active = self.labels_of(group)
        if sorted(a) == sorted(active) or sorted(b) == sorted(active):
            return
        out = {}
        barrier = threading.Barrier(2)

        def go(key, labels):
            barrier.wait()
            out[key] = self.put_channels(group, labels, active)
        threads = [threading.Thread(target=go, args=("a", a)), threading.Thread(target=go, args=("b", b))]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        codes = sorted(out[k][0] for k in out)
        need(codes == [200, 409], "concurrent-put", f"two PUTs with the same previous: {out}")
        win = a if out["a"][0] == 200 else b
        self.apply_channels(group, win, 200, out["a" if win is a else "b"][1], active)

    def do_stranger(self, gid, what):
        group = self.group(gid)
        if not group:
            return
        active = self.labels_of(group)
        if what == "put":
            status, body = self.put_channels(group, active[:1] if len(active) > 1 else active + [l for l in self.m.channels if self.m.channels[l].alive][:1],
                                             active, owner=False)
        else:
            status, body = self.s.call("PUT", f"/api/workspaces/own/{group.own}/link", {"folder": self.pick(self.new_folder())}, owner=False)
        need(status == 403, "owner-window", f"a page that is not the owner's window changed {what}: {status} {body}")

    def do_bad_body(self, gid, what):
        group = self.group(gid)
        if not group:
            return
        names = [self.name(l) for l in self.labels_of(group)]
        raw = {"dupes": {"channels": names + names[:1]}, "toomany": {"channels": [f"x{i}" for i in range(4097)]},
               "notlist": {"channels": "general"}, "number": {"channels": [5]}, "missing": {}}[what]
        status, body = self.put_channels(group, [], raw=raw)
        need(status == 422 or what == "toomany" and status == 404, "validation", f"PUT channels with {what}: {status} {body}")

    def do_unknown(self, gid, what):
        if what == "own":
            status, body = self.s.call("PUT", "/api/workspaces/own/" + "0" * 32 + "/channels", {"channels": ["general"]})
            need(status == 404, "unknown", f"unknown own_id: {status} {body}")
            return
        group = self.group(gid)
        if not group:
            return
        status, body = self.put_channels(group, [], raw={"channels": [self.name(l) for l in self.labels_of(group)] + ["no-such-channel-x"]})
        need(status == 404, "unknown", f"unknown channel in PUT: {status} {body}")

    def do_remove(self, gid, label):
        group = self.group(gid)
        if not group or label not in self.labels_of(group):
            return
        t = group.tokens[label]
        status, body = self.s.call("DELETE", f"/api/workspaces/{t.wid}?channel={self.name(label)}")
        need(status == 200, "remove", f"DELETE workspace in {self.name(label)}: {status} {body}")
        group.tokens.pop(label)
        self.close_views(group, label, "remove")
        if not self.labels_of(group):
            left = self.server_tokens(group)
            need(not left, "orphans", f"Remove in the last active channel left {len(left)} off link(s) of {group.name} (decision 20:10)")
            group.tokens.clear()
        if not group.tokens:
            self.m.groups.pop(gid)
        self.expect_events([label])

    def do_relink(self, gid, label):
        group = self.group(gid)
        if not group:
            return
        new = self.new_folder()
        status, body = self.s.call("PUT", f"/api/workspaces/own/{group.own}/link", {"folder": self.pick(new)})
        need(status == 200, "relink", f"PUT own link: {status} {body}")
        self.moved(group, new)

    def do_relink_old(self, gid, label):
        """The card's own Choose folder… in one channel (decision 20:10): acts on that token only and takes that link
        out of the group, as its own group with the new folder. Only PUT own/{id}/link moves the whole group."""
        group = self.group(gid)
        if not group or label not in self.labels_of(group):
            return
        new = self.new_folder()
        t = group.tokens[label]
        status, body = self.s.call("PUT", f"/api/workspaces/{t.wid}/link?channel={self.name(label)}", {"folder": self.pick(new)})
        need(status == 200, "relink", f"PUT link in one channel: {status} {body}")
        alone = len(group.tokens) == 1
        if alone:
            self.moved(group, new)
            return
        # typing of that channel's windows belongs to the old folder, like a group move
        self.check_old_folder(group, new)
        self.close_views(group, label, "relink")
        group.tokens.pop(label)
        row = next((r for r in self.rows(label) if r.get("link_id") == t.token), None)
        need(row is not None and row.get("own_id") and row["own_id"] != group.own, "relink-split",
             f"Choose folder… in {self.name(label)} must take the link out of group {group.name}: {row}")
        split = Group(f"{gid}s{len(self.m.groups)}", row["name"], new)
        split.own = row["own_id"]
        t.grants, t.wid = set(), row["id"]
        split.tokens[label] = t
        self.m.groups[split.gid] = split
        if not self.labels_of(group):  # only off links were left: same as Remove of the last active channel
            left = self.server_tokens(group)
            need(not left, "orphans", f"Choose folder… in the last active channel left {len(left)} off link(s) of {group.name}")
            self.m.groups.pop(gid)
        for key in [k for k in self.m.texts if k[0] == gid]:
            if not self.labels_of(group):
                self.m.texts.pop(key)

    def check_old_folder(self, group, new):
        typed = {path: text for (g, path), text in self.m.texts.items() if g == group.gid}
        for path, text in typed.items():
            end, disk = time.monotonic() + SAVE_WAIT, None
            while time.monotonic() < end:
                disk = (group.folder / path).read_text()
                if disk == text:
                    break
                time.sleep(.1)
            need(disk == text, "relink-typing", f"after Choose folder… the old {path} has {disk[:40]!r}, typed {text[:40]!r}")
        if typed:
            time.sleep(1.0)
        for path in typed:
            fresh = (new / path).read_text()
            need(fresh == {"a.txt": "alpha\n", "b.txt": "beta\n", "src/c.py": "print(1)\n"}[path], "relink-typing",
                 f"typing of the old folder landed in the new folder's {path}: {fresh[:40]!r}")

    def moved(self, group, new):
        """Choose folder… with files open: what was typed belongs to the OLD folder and is saved there; the new folder's
        files are not touched by it. Open windows of the group close (the folder changed)."""
        old = group.folder
        typed = {path: text for (g, path), text in self.m.texts.items() if g == group.gid}
        for path, text in typed.items():
            end, disk = time.monotonic() + SAVE_WAIT, None
            while time.monotonic() < end:
                disk = (old / path).read_text()
                if disk == text:
                    break
                time.sleep(.1)
            need(disk == text, "relink-typing", f"after Choose folder… the old {path} has {disk[:40]!r}, typed {text[:40]!r}")
        if typed:
            time.sleep(1.0)  # the open buffer's next look at the disk
        for path in typed:
            fresh = (new / path).read_text()
            need(fresh == {"a.txt": "alpha\n", "b.txt": "beta\n", "src/c.py": "print(1)\n"}[path], "relink-typing",
                 f"typing of the old folder landed in the new folder's {path}: {fresh[:40]!r}")
        group.folder = new
        for t in group.tokens.values():
            t.grants = set()  # gate_folder ends grants per channel
        for label in list(group.tokens):
            if self.m.channels[label].alive:
                self.close_views(group, label, "relink")
        for key in [k for k in self.m.terminals if k[0] == group.gid]:
            self.m.terminals.pop(key).close()
        for key in [k for k in self.m.windows if k[0] == group.gid]:
            self.m.windows.pop(key)
        for key in [k for k in self.m.texts if k[0] == group.gid]:
            self.m.texts.pop(key)

    def do_rename_ws(self, gid, label, new):
        group = self.group(gid)
        if not group or label not in self.labels_of(group):
            return
        t = group.tokens[label]
        status, body = self.s.call("PATCH", f"/api/workspaces/{t.wid}?channel={self.name(label)}", {"name": new})
        if status == 200:
            self.note("rename of one channel's card accepted (names may differ in a group)")
            t.name = new
        else:
            need(status in (409, 422), "rename", f"PATCH name: {status} {body}")

    def gate_obj(self):
        if self.gate is None:
            from wingsdesk.server.workspace_gate import Gate
            self.gate = Gate(self.s.data)
        return self.gate

    def do_grant(self, gid, label, member):
        group = self.group(gid)
        if not group or label not in group.tokens or not self.m.channels[label].alive:
            return
        from wingsdesk.server.changes import ChangesError
        t = group.tokens[label]
        try:
            self.gate_obj().grant(t.token, member, dict(READ))
            done = True
        except ChangesError as error:
            done = False
            need(t.off, "grant", f"grant in an active channel refused: {error}")
        if t.off:
            if done:
                self.note("gate.grant accepted a grant on an off link")
                self.check_off(group, t, also=member)
                with self.s.db():
                    pass
                t.grants.add(member)  # what the db now has; check_off already proved it gives no access
            return
        t.grants.add(member)

    def do_revoke(self, gid, label, member):
        group = self.group(gid)
        if not group or label not in group.tokens or group.tokens[label].off:
            return
        t = group.tokens[label]
        self.gate_obj().revoke(t.token, member)
        t.grants.discard(member)

    def live(self, op, body):
        return self.s.call("POST", f"/api/workspace-use/live/{op}", body)

    def do_open(self, gid, label, path, _=None):
        group = self.group(gid)
        if not group or label not in group.tokens or not self.m.channels[label].alive:
            return None
        t = group.tokens[label]
        if (gid, label, path) in self.m.windows:
            return self.m.windows[gid, label, path]
        client = "w" + secrets.token_hex(6)
        wid = t.wid or (self.rows_wid(group, label))
        status, body = self.live("open", {"channel": self.name(label), "workspace": wid, "owner": "me", "path": path, "client": client})
        if t.off:
            need(status in (403, 404, 409), "off-access", f"open of {path} from an off channel worked: {status}")
            return None
        need(status == 200, "live-open", f"open {path} in {self.name(label)}: {status} {body}")
        doc = body["doc"]
        others = [k for k in self.m.windows if k[0] == gid and k[2] == path and k[1] != label]
        expect = self.m.texts.get((gid, path))
        if expect is not None:
            # One buffer per real file (#4050): unsaved typing of another channel's window is in this one's text. The doc id
            # is per link by design (each channel keeps its own discussion), so it is not compared.
            need(body["text"] == expect, "one-buffer" if others else "lost-typing",
                 f"open {path} in {self.name(label)} shows {body['text'][:60]!r}, typed text was {expect[:60]!r}"
                 + (f" (open in {[self.name(k[1]) for k in others]})" if others else ""))
        else:
            self.m.texts[gid, path] = body["text"]
        self.m.docs[gid, path] = doc
        self.m.windows[gid, label, path] = (client, doc)
        return client, doc

    def rows_wid(self, group, label):
        row = next((r for r in self.rows(label) if r.get("own_id") == group.own), None)
        return row["id"] if row else "0" * 32

    def do_edit(self, gid, label, path, words):
        group = self.group(gid)
        if not group or label not in self.labels_of(group):
            return
        opened = self.do_open(gid, label, path)
        if not opened:
            return
        client, doc = opened
        for attempt in range(5):
            status, got = self.live("pull", {"channel": self.name(label), "doc": doc, "client": client, "since": 0})
            need(status == 200 and not got.get("gone"), "live-edit", f"pull in {self.name(label)}: {status} {got}")
            version = got["reset"]["version"] if "reset" in got else got["version"]
            text = got["reset"]["text"] if "reset" in got else self.m.texts[gid, path]
            size = len(text.encode("utf-16-le")) // 2
            update = {"id": "u" + secrets.token_hex(6), "changes": [0, [0, words], size]}
            status, got = self.live("push", {"channel": self.name(label), "doc": doc, "client": client, "version": version, "updates": [update]})
            need(status == 200, "live-edit", f"push in {self.name(label)}: {status} {got}")
            if got.get("ok"):
                self.m.texts[gid, path] = words + text
                return
        raise Broken("live-edit", "push stayed stale five times")

    def do_feedback(self, gid, label, path, words):
        group = self.group(gid)
        if not group or label not in self.labels_of(group):
            return
        opened = self.do_open(gid, label, path)
        if not opened:
            return
        client, doc = opened
        status, got = self.live("feedback", {"channel": self.name(label), "doc": doc, "client": client, "do": "add", "text": "note " + words, "from": None})
        need(status == 200 and got.get("ok"), "feedback", f"feedback in {self.name(label)}: {status} {got}")

    def do_save(self, gid):
        """Every window leaves; what was typed must be on the disk within a few seconds."""
        group = self.group(gid)
        if not group:
            return
        for key in [k for k in self.m.windows if k[0] == gid]:
            client, doc = self.m.windows.pop(key)
            if self.m.channels[key[1]].alive:
                self.live("leave", {"channel": self.name(key[1]), "doc": doc, "client": client})
        for (g, path), text in list(self.m.texts.items()):
            if g != gid:
                continue
            end = time.monotonic() + SAVE_WAIT
            disk = None
            while time.monotonic() < end:
                disk = (group.folder / path).read_text()
                if disk == text:
                    break
                time.sleep(.1)
            need(disk == text, "lost-typing", f"{path} on disk {disk[:60]!r} != typed {text[:60]!r}")
            self.m.docs.pop((g, path), None)

    def do_terminal(self, gid, label):
        group = self.group(gid)
        if not group or label not in group.tokens or not self.m.channels[label].alive or len(self.m.terminals) >= 2:
            return
        t = group.tokens[label]
        if (gid, label) in self.m.terminals:
            return
        term = Terminal(self.s, self.name(label), t.wid or self.rows_wid(group, label))
        if t.off:
            need(term.first[0] in ("error", "closed"), "off-access", f"terminal opened from an off channel: {term.first}")
            term.close()
            return
        need(term.first[0] != "error", "terminal", f"terminal in {self.name(label)}: {term.first}")
        self.m.terminals[gid, label] = term

    def do_views(self, gid, label, path):
        """A terminal and a live window in one channel, so that the next way the link goes must close both."""
        self.do_terminal(gid, label)
        self.do_open(gid, label, path)

    def do_channel_delete(self, label, _=None):
        if not label or label not in self.m.channels or not self.m.channels[label].alive or len(self.m.alive()) <= 1:
            return
        c = self.m.channels[label]
        if c.kind != "private":
            return  # deleting a team channel ends the room for everybody; covered in test_channel_delete_ways
        self.page.send({"type": "channel_delete", "name": c.name})
        end = time.monotonic() + 5
        while time.monotonic() < end and self.s.call("GET", f"/api/workspaces?channel={c.name}")[0] != 404:
            time.sleep(.02)
        while time.monotonic() < end:  # the databases go in a thread after the channel list (ws.py, MC17)
            with self.s.db() as db:
                if not db.execute("SELECT 1 FROM links WHERE scope=?", ("local:" + c.name,)).fetchone():
                    break
            time.sleep(.02)
        for group in list(self.m.groups.values()):
            if label in group.tokens:
                self.close_views(group, label, "channel-delete")
        c.alive = False
        for group in list(self.m.groups.values()):
            if label in group.tokens:
                group.tokens.pop(label)
                if group.own and not [l for l in group.tokens if not group.tokens[l].off]:
                    left = self.server_tokens(group)
                    need(not left, "orphans", f"deleting the last active channel left {len(left)} off link(s) of {group.name} (decision 20:10)")
                    self.m.groups.pop(group.gid)

    def do_channel_rename(self, label, n):
        if not label or label not in self.m.channels or not self.m.channels[label].alive:
            return
        c = self.m.channels[label]
        if c.kind != "private":
            return
        new = f"{self.tag}-{label.lower()}r{n}"
        self.page.send({"type": "channel_rename", "old_name": c.name, "new_name": new})
        end = time.monotonic() + 5
        while time.monotonic() < end and self.s.call("GET", f"/api/workspaces?channel={new}")[0] != 200:
            time.sleep(.02)
        c.name = new
        for key in [k for k in self.m.terminals if k[1] == label]:
            self.m.terminals.pop(key).close()  # its query string has the old name; the server keeps it, we just stop using it
        for key in [k for k in self.m.windows if k[1] == label]:
            # a window opened under the old name answers {"gone": true} under the new one: the page opens the file again
            # (workspace_live.page). The text it typed is in the buffer and is checked on the next open and at save.
            self.m.windows.pop(key)
            self.note("live window of a renamed channel is gone and reopens (by design of Live.page)")

    def do_to_team(self, label, _=None):
        if not label or label not in self.m.channels or not self.m.channels[label].alive or self.m.channels[label].kind != "private":
            return
        c = self.m.channels[label]
        status, body = self.s.call("POST", f"/api/sharing/{c.name}/invites", {"uses": 1})
        need(status == 200, "to-team", f"invite in {c.name}: {status} {body}")
        with self.s.sharing_db() as db, db:
            room = db.execute("SELECT id FROM rooms WHERE channel=?", (c.name,)).fetchone()[0]
            for member in MEMBERS:
                db.execute("INSERT OR IGNORE INTO members VALUES(?,?,?,x'00')", (member, room, member.title()))
        c.kind = "hosted"
        time.sleep(.1)

    def do_check_off(self, gid):
        group = self.group(gid)
        if not group:
            return
        for t in group.tokens.values():
            if t.off and self.m.channels[t.channel].alive:
                self.check_off(group, t)
                return

    # --- invariants

    def check_off(self, group, t, also=None):
        """An off link gives no access anywhere: list, # tag, changes view (agent tools use the same lookup), search, open, gate."""
        if not self.m.channels[t.channel].alive:
            return
        name = self.name(t.channel)
        rows = self.rows(t.channel)
        need(all(r.get("link_id") != t.token and r.get("own_id") != group.own for r in rows), "off-list",
             f"{group.name} is still listed in {name} after untag")
        status, body = self.s.call("GET", f"/api/tags?channel={name}&workspace={group.name}&q=")
        need(status != 200 or not body.get("tags"), "off-tag", f"# tag lists files of {group.name} in {name} after untag: {str(body)[:120]}")
        if t.wid:
            status, body = self.s.call("GET", f"/api/changes?workspace={t.wid}&channel={name}")
            need(status != 200, "off-agent", f"changes view of {group.name} in {name} answered after untag")
            for op, extra in (("search", {"words": "alpha"}), ("files", {"folders": [{"folder": ""}]})):
                status, body = self.live(op, {"channel": name, "workspace": t.wid, "owner": "me", **extra})
                need(status != 200, "off-search", f"live {op} in {name} answered after untag: {str(body)[:120]}")
        from wingsdesk.server.changes import ChangesError
        for member in set(MEMBERS) | ({also} if also else set()):
            try:
                rights = self.gate_obj().allowed(t.token, member)
            except ChangesError:
                continue
            need(not rights.get("read"), "off-gate", f"{member} may read {group.name} through the off link of {name}")

    def check_rights(self, group, t):
        """Access layer per channel (#4047): a member may read through this link exactly when THIS link has a grant."""
        from wingsdesk.server.changes import ChangesError
        for member in MEMBERS:
            try:
                read = bool(self.gate_obj().allowed(t.token, member).get("read"))
            except ChangesError:
                read = False
            need(read == (member in t.grants), "rights-per-channel",
                 f"{member} read={read} on {group.name} in {self.name(t.channel)}, own grants there {sorted(t.grants)}")

    def check(self):
        """Everything the person or the database shows equals the model."""
        self.checks += 1
        m = self.m
        groups = {g.own: g for g in m.groups.values() if g.own}
        # 1. every channel's list
        for c in m.alive():
            rows = self.rows(c.label)
            own = [r for r in rows if r.get("own_id")]
            ids = [r["own_id"] for r in own]
            need(len(ids) == len(set(ids)), "dedupe", f"{c.name} lists one own workspace twice: {ids}")
            expected = {g.own for g in groups.values() if c.label in g.tokens and not g.tokens[c.label].off}
            need(set(ids) == expected, "list", f"{c.name} lists {sorted(set(ids))}, model {sorted(expected)}")
            for r in own:
                g = groups[r["own_id"]]
                t = g.tokens[c.label]
                need(r["link_id"] == t.token, "list", f"{c.name}: {g.name} has link {r['link_id']}, model {t.token}")
                need(r.get("can_tag") is True, "list", f"own row without can_tag in {c.name}")
                listed = {(x.get("channel"), bool(x.get("off"))) for x in r.get("channels", [])}
                model = {(self.name(l), tk.off) for l, tk in g.tokens.items() if m.channels[l].alive}
                if len(model) <= SHOWN:
                    need(listed == model, "list-channels", f"{g.name} in {c.name}: channels {sorted(listed)}, model {sorted(model)}")
                else:  # a card shows SHOWN channels and says there are more; its own page has them all
                    need(listed <= model and len(listed) <= SHOWN and r.get("channels_more"), "list-channels",
                         f"{g.name} in {c.name}: {len(listed)} of {len(model)} channels, channels_more={r.get('channels_more')}")
                kinds = {x.get("channel"): x.get("kind") for x in r.get("channels", [])}
                for l in g.tokens:
                    if m.channels[l].alive:
                        need(kinds.get(self.name(l)) == m.channels[l].kind, "list-channels",
                             f"{self.name(l)} kind {kinds.get(self.name(l))}, model {m.channels[l].kind}")
        # 2. /own
        status, body = self.s.call("GET", "/api/workspaces/own")
        need(status == 200, "own", f"GET /api/workspaces/own -> {status} {body}")
        listed = body if isinstance(body, list) else body.get("workspaces", body.get("own", []))
        ids = [w["own_id"] for w in listed]
        need(len(ids) == len(set(ids)), "dedupe", f"/own lists one group twice: {ids}")
        mine = {o for o in ids if o in groups or any(o == g.own for g in groups.values())}
        need({g.own for g in groups.values() if g.active()} <= set(ids), "own", f"/own misses {sorted({g.own for g in groups.values() if g.active()} - set(ids))}")
        # only our groups: the server is shared by sequences, so other tags' groups are ignored
        for g in groups.values():
            status, w = self.s.call("GET", f"/api/workspaces/own/{g.own}")
            if status == 404 and not g.active():
                continue
            need(status == 200, "own", f"GET /api/workspaces/own/{g.own} ({g.name}) -> {status} {w}")
            w = w.get("workspace", w) if isinstance(w, dict) else w
            have = sorted((x.get("channel"), bool(x.get("off"))) for x in w.get("channels", []))
            want = sorted((self.name(l), t.off) for l, t in g.tokens.items() if m.channels[l].alive)
            need(have == want, "own", f"/own/{{id}} {g.name}: {have}, model {want}")
        # 3. elsewhere, from the first channel
        first = m.alive()[0]
        status, body = self.s.call("GET", f"/api/workspaces/elsewhere?channel={first.name}")
        need(status == 200, "elsewhere", f"elsewhere -> {status}")
        ours = [r["own_id"] for r in body["workspaces"] if r.get("own_id") in groups]
        need(len(ours) == len(set(ours)), "dedupe", f"elsewhere lists one group twice: {ours}")
        here = {g.own for g in groups.values() if first.label in g.active()}
        expected = {g.own for g in groups.values() if any(l != first.label for l in g.active())} - here
        need(expected <= set(ours), "elsewhere", f"elsewhere misses {sorted(expected - set(ours))}")
        need(not here & set(ours), "elsewhere", f"elsewhere repeats groups this channel lists already: {sorted(here & set(ours))}")
        # 4. the database
        with self.s.db() as db:
            rows = db.execute("SELECT o.token, o.own, o.off, l.folder FROM own_links o LEFT JOIN links l USING(token)").fetchall()
        orphans = [r[0] for r in rows if r[3] is None and r[0] not in {t.token for g in groups.values() for t in g.tokens.values()}]
        for token, own, off, folder in rows:
            g = groups.get(own)
            if g is None:
                continue
            t = next((x for x in g.tokens.values() if x.token == token), None)
            need(t is not None, "db", f"own_links has token {token[:8]} of {g.name} that the model does not know")
            need(bool(off) == t.off, "db", f"own_links off={off} for {g.name} in {self.name(t.channel)}, model {t.off}")
            need(folder == str(g.folder), "relink", f"{g.name} in {self.name(t.channel)}: folder {folder}, model {g.folder}")
        tokens = {r[0] for r in rows}
        for g in groups.values():
            for t in g.tokens.values():
                if m.channels[t.channel].alive:
                    need(t.token in tokens, "db", f"token of {g.name} in {self.name(t.channel)} missing from own_links")
                have = self.grants(t.token)
                need(have == t.grants, "rights", f"{g.name} in {self.name(t.channel)}: grants {sorted(have)}, model {sorted(t.grants)}")
                if m.channels[t.channel].alive and not t.off and t.grants is not None:
                    self.check_rights(g, t)
                h = self.history(t.token)
                need(h >= t.seen_history, "history", f"{g.name} in {self.name(t.channel)}: history went from {t.seen_history} to {h}")
                t.seen_history = h
        with self.s.db() as db:
            stray = db.execute("SELECT count(*) FROM own_links WHERE token NOT IN (SELECT token FROM links)").fetchone()[0]
        need(stray == 0, "db", f"{stray} own_links rows without a link (trigger missing)")
        # 5. one folder, one group: two groups never share a folder
        folders = [str(g.folder) for g in groups.values()]
        need(len(folders) == len(set(folders)), "dedupe", "two groups have one folder")

    def close(self):
        for term in self.m.terminals.values():
            term.close()
        self.m.terminals.clear()
        if self.page:
            self.page.close()


# ---------------------------------------------------------------------------------------------------- sequences, ddmin


def generate_sequence(seed, steps):
    """Abstract actions for one seed, chosen against a dry model (no server). The live run then follows them."""
    rng = random.Random(seed)
    m = Model()
    for i in range(rng.randint(2, 4)):
        m.channels[f"L{i}"] = Channel(f"L{i}", f"L{i}")
    actions = [("channels", len(m.channels))]
    for _ in range(steps):
        a = generate(rng, m)
        if a[0] == "channel_create":
            m.channels[a[1]] = Channel(a[1], a[1])
        if a[0] == "channel_delete" and a[1] and len(m.alive()) > 1:
            m.channels[a[1]].alive = False
        if a[0] == "remove" and a[1] in m.groups and rng.random() < .3:
            m.groups.pop(a[1])
        actions.append(a)
    actions.append(("save_all",))
    return actions


_runs = [0]


def run_sequence(server, base, actions, tag, gate=None, notes=None, check_every=True):
    """Runs one sequence on fresh channels. Returns None or (index, Broken)."""
    _runs[0] += 1
    tag = f"{tag}n{_runs[0]}"
    channels = actions[0][1] if actions and actions[0][0] == "channels" else 3
    driver = Driver(server, base, tag, channels, gate, notes)
    try:
        for i, action in enumerate(actions):
            if action[0] == "channels":
                continue
            try:
                if action[0] == "save_all":
                    for gid in list(driver.m.groups):
                        driver.do_save(gid)
                    for g in list(driver.m.groups.values()):
                        for t in g.tokens.values():
                            if t.off:
                                driver.check_off(g, t)
                else:
                    driver.run(action)
                if check_every or i == len(actions) - 1:
                    driver.check()
            except Broken as error:
                return i, error
            except (KeyError, TypeError, IndexError, AttributeError, ValueError, OSError) as error:
                return i, Broken("driver", f"{type(error).__name__}: {error} at {action}")
        return None
    finally:
        if notes is not None:
            notes["_actions"] = notes.get("_actions", 0) + driver.actions
            notes["_checks"] = notes.get("_checks", 0) + driver.checks
        driver.close()
        cleanup(server, driver)


def cleanup(server, driver):
    """The channels of a sequence go; with them their links (the folders stay, in the test's own temp folder)."""
    try:
        page = Page(server)
        names = [c.name for c in driver.m.alive()]  # team channels too: their names would stay taken
        for name in names:
            page.send({"type": "channel_delete", "name": name})
        end = time.monotonic() + 10
        for name in names:
            while time.monotonic() < end and server.call("GET", f"/api/workspaces?channel={name}")[0] != 404:
                time.sleep(.02)
        page.close()
    except Exception:
        pass
    for f in Path(driver.base).glob(f"{driver.tag}-f*"):
        shutil.rmtree(f, ignore_errors=True)


def ddmin(server, base, actions, area, tag, budget=40):
    """The shortest list of actions (head kept) that still breaks `area`. Each try runs on fresh channels."""
    head, body = actions[:1], [a for a in actions[1:] if a[0] != "save_all"]
    tail = [("save_all",)]
    n, tries = 2, 0

    def fails(candidate):
        nonlocal tries
        tries += 1
        got = run_sequence(server, base, head + candidate + tail, f"{tag}m{tries}")
        return got is not None and got[1].area == area

    while len(body) >= 2 and tries < budget:
        chunk = max(1, len(body) // n)
        reduced = False
        for start in range(0, len(body), chunk):
            candidate = body[:start] + body[start + chunk:]
            if candidate and fails(candidate):
                body, n, reduced = candidate, max(n - 1, 2), True
                break
            if tries >= budget:
                break
        if not reduced:
            if n >= len(body):
                break
            n = min(len(body), n * 2)
    return head + body + tail
