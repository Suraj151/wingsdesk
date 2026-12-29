"""One own workspace in many channels: a real WingsDesk in its own process, and what a person does with it.

Helpers for test_own_channels.py and test_own_channels_team.py. Every test says which worker's part it needs (MC1-MC4):
    MC1  the model and its routes: own_links, GET/PUT /api/workspaces/own..., own_id/can_tag/channels, untag/re-tag, migration, relink
    MC2  open things: live editing keyed by folder, terminals and live views closed on untag, "access removed"
    MC3  team channels: hosted and joined tags, guests, host away, older peers, letters
    MC4  the other entry points: search, # paths, job copies, the agent tool, grants ended on untag
"""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.sharing_server import Server
from wingsdesk.server import gate as desktop_gate, workspaces

TMP = os.environ.get("TMPDIR") or None
RIGHTS = dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])


def needs(*workers):
    """Marks a test with the workers whose patches it needs; shown in every failure."""
    def mark(test):
        test.workers = workers
        test.__doc__ = f"[{'+'.join(workers)}] " + (test.__doc__ or test.__name__)
        return test
    return mark


def wait(check, what, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            value = check()
            if value:
                return value
        except (OSError, KeyError, StopIteration):
            pass
        time.sleep(.05)
    raise AssertionError("waited too long: " + what)


class App(Server):
    """A WingsDesk with the channels the tests need. `call` gives (status, body) and never raises for an HTTP status."""

    def __init__(self, folder, name="Maya", channels=("general", "one", "two", "three"), code=None):
        self.name, self.channels, self.code = name, list(channels), Path(code) if code else None
        super().__init__(folder)

    def start(self):
        from tests import sharing_server
        settings = self.data / "settings.json"
        old = json.loads(settings.read_text()) if settings.exists() else {}
        if not old.get("_own_test"):
            settings.write_text(json.dumps(dict(old, username=self.name, channels=self.channels, _own_test=True)))
        before = sharing_server.ROOT
        sharing_server.ROOT = self.code or before  # another version's folder: the app of the version before
        try:
            super().start()
        finally:
            sharing_server.ROOT = before

    def call(self, method, path, body=None, headers=None, owner=True):
        head = {"Content-Type": "application/json", **(self.desktop if owner else {"x-session-token": self.desktop["x-session-token"]}),
                **(headers or {})}
        request = Request(f"http://127.0.0.1:{self.port}{path}", None if body is None else json.dumps(body).encode(), head, method=method)
        try:
            with urlopen(request, timeout=30) as reply:
                raw = reply.read()
                return reply.status, json.loads(raw) if raw else None
        except HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, raw.decode("utf-8", "replace")

    def ok(self, method, path, body=None):
        status, got = self.call(method, path, body)
        assert status == 200, f"{method} {path} {body!r} -> {status} {got!r}"
        return got

    # --- what the page does ---

    def pick(self, folder):
        """The folder the owner chose in the app's own window (the page only knows the token)."""
        return workspaces.pick(self.data, folder)["pick"]

    def make(self, channel, name, folder):
        return self.ok("POST", f"/api/workspaces?channel={channel}", {"name": name, "folder": self.pick(folder)})

    def rows(self, channel):
        return self.ok("GET", f"/api/workspaces?channel={channel}")["workspaces"]

    def row(self, channel, name):
        return next((r for r in self.rows(channel) if r["name"].casefold() == name.casefold()), None)

    def own(self):
        got = self.ok("GET", "/api/workspaces/own")
        return got["workspaces"] if isinstance(got, dict) else got

    def own_row(self, own_id):
        return next((r for r in self.own() if r["own_id"] == own_id), None)

    def tag(self, own_id, channels, previous=None, owner=True):
        body = {"channels": channels} | ({} if previous is None else {"previous": previous})
        return self.call("PUT", f"/api/workspaces/own/{own_id}/channels", body, owner=owner)

    def elsewhere(self, channel):
        return self.ok("GET", f"/api/workspaces/elsewhere?channel={channel}")["workspaces"]

    def paths(self, channel, workspace, q=""):
        return [t.get("path") or t.get("name") or t.get("value") for t in
                self.ok("GET", f"/api/tags?channel={channel}&workspace={workspace}&q={q}")["tags"]]

    def channel(self, kind, **event):
        """Create, rename or delete a channel the way the page does, over its WebSocket."""
        from websockets.sync.client import connect
        with connect(f"ws://127.0.0.1:{self.port}/ws", subprotocols=["wingsdesk", "session." + self.desktop['x-session-token']], open_timeout=10) as ws:
            ws.send(json.dumps(dict(event, type=kind)))
            time.sleep(.6)

    def settings(self):
        return json.loads((self.data / "settings.json").read_text())

    def db(self):
        return sqlite3.connect(self.data / "workspaces.sqlite3", timeout=10)

    def terminal_headers(self):
        from websockets.sync.client import connect  # noqa: F401  (import check)
        key = self.desktop["x-wingsdesk-desktop"]
        return {"Origin": f"http://127.0.0.1:{self.port}", "Cookie": f"{desktop_gate.COOKIE}={desktop_gate.cookie_value(key)}"}


class Events(threading.Thread):
    """The page's WebSocket: every event the app sends, while a test runs."""

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app, self.seen, self.stop, self.ready = app, [], threading.Event(), threading.Event()
        self.start()
        self.ready.wait(10)

    def run(self):
        from websockets.sync.client import connect
        with connect(f"ws://127.0.0.1:{self.app.port}/ws", subprotocols=["wingsdesk", "session." + self.app.desktop['x-session-token']], open_timeout=10,
                     max_size=None) as ws:
            self.ready.set()
            while not self.stop.is_set():
                try:
                    raw = ws.recv(timeout=.2)
                except TimeoutError:
                    continue
                except Exception:
                    return
                try:
                    self.seen.append(json.loads(raw))
                except ValueError:
                    pass

    def of(self, kind, **match):
        return [e for e in self.seen if e.get("type") == kind and all(e.get(k) == v for k, v in match.items())]

    def close(self):
        self.stop.set()
        self.join(5)


class Case(unittest.TestCase):
    """Maya's own app with #one, #two, #three and the project folder `shop` (a Git project with one commit)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="own-", dir=TMP)).resolve()
        self.addCleanup(subprocess.run, ["rm", "-rf", "--", str(self.tmp)])
        self.app = App(self.tmp / "maya")
        self.addCleanup(self.app.stop)
        self.shop = self.project("shop")

    def project(self, name, files=None):
        folder = self.tmp / name
        (folder / "src").mkdir(parents=True)
        for path, text in (files or {"src/main.py": "print('hi')\n", "README.md": "shop\n"}).items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "first"]):
            subprocess.run(["git", *args], cwd=folder, check=True, env=env, capture_output=True)
        return folder

    def made(self, channel="one", name="shop", folder=None):
        """A workspace and its own group, made from #channel. Returns (row, own_id)."""
        row = self.app.make(channel, name, folder or self.shop)
        listed = self.app.row(channel, name)
        self.assertIsNotNone(listed, "the new workspace is listed")
        self.assertTrue(listed.get("own_id"), f"an own row has own_id: {listed}")
        return listed, listed["own_id"]

    def tagged(self, own_id, channels, **more):
        status, got = self.app.tag(own_id, channels, **more)
        self.assertEqual(status, 200, f"tag {channels}: {got}")
        self.assertEqual(got.get("problems"), [], got)
        return got

    def on(self, row):
        """{channel: off} of a row's channels."""
        return {c["channel"]: bool(c.get("off")) for c in row.get("channels") or []}

    def history(self, link, path="src/main.py", text="old words"):
        """A version and a feedback note of a file, as the gate keeps them for one link."""
        with self.app.db() as db:
            for table, extra in (("file_versions", ("maya", text)), ("file_feedback", (json.dumps({"text": "a note"}),))):
                db.execute(f"CREATE TABLE IF NOT EXISTS {table}(id TEXT PRIMARY KEY, link TEXT, root TEXT, path TEXT, at REAL"
                           + (", who TEXT, text TEXT)" if table == "file_versions" else ", data TEXT)"))
                db.execute(f"INSERT INTO {table} VALUES({','.join('?' * (5 + len(extra)))})",
                           (os.urandom(16).hex(), link, "", path, time.time(), *extra))

    def history_of(self, link):
        with self.app.db() as db:
            return [db.execute(f"SELECT count(*) FROM {t} WHERE link=?", (link,)).fetchone()[0] for t in ("file_versions", "file_feedback")]

    def gate(self):
        from wingsdesk.server.workspace_gate import Gate
        return Gate(self.app.data)
