"""Behind the first door: the host's own routes for members, the routes of the owner's window and the two websockets, asked
with real IDs by those who have no business there. tests/test_route_doors.py asks every route with the ID 1 and no body."""
import asyncio
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import websockets
from fastapi.routing import APIRoute

from tests.sharing_server import ROOT, Door, Server
from wingsdesk.server import gate
from wingsdesk.sharing import network
from wingsdesk.sharing.host import guest_app

OPEN = {"/preview", "/name", "/join"}  # before somebody is a member: the invite is the key there
SECRET = "only for channel one"


def ask(door, method, path, token=None, body=None, **headers):
    """(status, text) from the host's encrypted listener, with headers that an honest app never sends."""
    line = http.client.HTTPSConnection(door.ip, door.port, context=door.context, timeout=20)
    try:
        host = headers.pop("host", f"{door.ip}:{door.port}")
        line.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        line.putheader("Host", host)
        if token is not None:
            line.putheader("Authorization", "Bearer " + token)
        data = b"" if method in ("GET", "DELETE") else json.dumps(body or {}).encode()
        if method not in ("GET", "DELETE"):
            line.putheader("Content-Type", "application/json")
            line.putheader("Content-Length", str(len(data)))
        for name, value in headers.items():
            line.putheader(name, value)
        line.endheaders(data)
        answer = line.getresponse()
        return answer.status, answer.read().decode("utf-8", "replace")
    finally:
        line.close()


VALID = {"/undelivered": dict(agent_id="x", writer="owner", number=1), "/answers": dict(request="r", allow=True), "/live": dict(typing=False, agents=[]), "/react": dict(id=1, emoji="x"), "/messages": dict(client_id="x", text="x"), "/offers": dict(agents=[])}


class Doors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.object(network, "private", lambda ip: ip == "127.0.0.1"))  # the started app has the same from tests/loopback
        cls.server = s = Server(Path(cls.enterClassContext(tempfile.TemporaryDirectory())) / "app")
        cls.addClassCleanup(s.stop)
        code = s.api("POST", "/api/sharing/one/invites", {"uses": 5})["invite"]
        cls.door, two = Door(code), Door(s.api("POST", "/api/sharing/two/invites", {"uses": 5})["invite"])
        cls.token, cls.id = {}, {}
        for name, door in (("Ann", cls.door), ("Gone", cls.door), ("Other", two)):
            status, said = ask(door, "POST", "/join", body=dict(invite=door.invite, name=name))
            assert status == 200, said
            said = json.loads(said)
            cls.token[name], cls.id[name] = said["token"], said["member_id"]
        status, said = ask(cls.door, "POST", "/messages", cls.token["Ann"], dict(client_id="first", text=SECRET))
        assert status == 200, said
        cls.number = json.loads(ask(cls.door, "GET", "/sync", cls.token["Ann"])[1])["messages"][-1]["id"]
        s.api("POST", "/api/sharing/one/revoke", {"member_id": cls.id["Gone"]})
        cls.routes = sorted((m, r.path) for r in guest_app(Mock()).routes if isinstance(r, APIRoute) for m in r.methods)

    def path(self, path):
        for name, value in (("{number}", self.number), ("{member_id}", self.id["Ann"]), ("{file_id}", "0" * 32), ("{agent_id}", "1")):
            path = path.replace(name, str(value))
        self.assertNotIn("{", path)
        return path

    def test_every_member_route_needs_a_member(self):
        self.assertGreater(len(self.routes), 18)
        unread = 0
        for method, path in self.routes:
            if path in OPEN:
                continue
            for who, token in (("nobody", None), ("empty", ""), ("made up", "x" * 43), ("removed", self.token["Gone"]),
                               ("the page's token", self.server.desktop["x-session-token"]), ("the window's key", self.server.desktop["x-wingsdesk-desktop"])):
                if path == "/heard" and who == "removed":
                    continue  # their app says that it has heard of the end
                status, said = ask(self.door, method, self.path(path), token, VALID.get(path))
                if path in ("/answers", "/offers", "/upload", "/react", "/messages") and status == 422:
                    status, unread = 403, unread + 1  # the form is looked at before the key: no less a refusal, and nothing is said
                    self.assertEqual(json.loads(said), {"detail": "Invalid request"})
                self.assertEqual(status, 403, (who, method, path, said[:200]))
                self.assertNotIn(SECRET, said)
        print(f"\n{unread} requests were refused for their form, before the key")

    def test_control_a_member_gets_in(self):
        status, said = ask(self.door, "GET", "/sync", self.token["Ann"])
        self.assertEqual(status, 200)
        self.assertIn(SECRET, said)

    def test_another_website_or_address(self):
        for method, path in self.routes:
            status, said = ask(self.door, method, self.path(path), self.token["Ann"], origin="https://evil.example")
            self.assertEqual(status, 403, (path, said[:200]))
            status, said = ask(self.door, method, self.path(path), self.token["Ann"], host="evil.example")
            self.assertEqual(status, 503, (path, said[:200]))
            self.assertNotIn(SECRET, said)

    def test_the_member_of_another_channel(self):
        token, n, ann = self.token["Other"], self.number, self.id["Ann"]
        status, said = ask(self.door, "GET", "/sync?since=0", token)
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, said)
        self.assertNotIn(ann, said)
        for method, path, body in (("POST", f"/messages/{n}/remove", {}), ("POST", "/react", dict(id=n, emoji="👍")),
                                   ("POST", f"/messages/{n}/decide", dict(choice="A")), ("GET", f"/avatars/{ann}", None),
                                   ("POST", "/quick", dict(to=ann, body={"live": "x"}))):
            status, said = ask(self.door, method, path, token, body)
            self.assertIn(status, (403, 404, 503), (path, said[:200]))
        self.assertIn(SECRET, ask(self.door, "GET", "/sync", self.token["Ann"])[1], "still there")

    def test_a_member_never_reaches_the_owners_own_routes(self):
        for path in ("/api/status", "/api/workspace-use/answer", "/api/settings", "/ws", "/", "/static/index.html", "/openapi.json", "/docs",
                     "/messages/../api/status", "//api/status", "/%2e%2e/api/status"):
            for method in ("GET", "POST"):
                status, said = ask(self.door, method, path, self.token["Ann"])
                self.assertIn(status, (404, 405), (method, path, said[:100]))

    def test_odd_bodies(self):
        """Nothing but a plain refusal: no server error, and the channel stays usable."""
        deep = {}
        for _ in range(400):
            deep = {"a": deep}
        bodies = (None, [], 1, "x", deep, {"text": {"a": 1}}, {"choice": ["A"]}, {"choice": "\x00\x1b[31m"}, {"method": "POST", "path": "../rules", "data": []},
                  {"method": "TRACE", "path": "rules"}, {"id": 2 ** 70, "emoji": "x" * 5000}, {"to": None, "body": deep}, {"client_id": "a", "text": "\ud800"},
                  {"now": "NaN"}, {"grant": True, "system": {"minutes": 0}, "owner": True, "member_id": "owner"})
        for method, path in self.routes:
            if method not in ("POST", "PUT") or path in ("/leave", "/messages/{number}/remove"):  # her own message may go: by right
                continue
            for body in bodies:
                status, said = ask(self.door, method, self.path(path), self.token["Ann"], body)
                self.assertLess(status, 500, (path, str(body)[:60], said[:200]))
        status, said = ask(self.door, "GET", "/sync", self.token["Ann"])
        self.assertEqual((status, SECRET in said), (200, True))
        with closing(sqlite3.connect(self.server.data / "workspaces.sqlite3")) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
            self.assertEqual(db.execute("SELECT count(*) FROM system_grants").fetchone()[0] if "system_grants" in tables else 0, 0)

    def test_the_page_token_alone_is_not_the_owners_window(self):
        listed = json.loads((ROOT / "tests" / "route_contract.json").read_text())["routes"]
        routes = sorted((m, r["path"]) for r in listed if "owner_window" in r["guards"] for m in r["methods"] if m != "HEAD")
        self.assertGreater(len(routes), 40)
        import re
        for method, path in routes:
            values = {"{channel}": "one", "{member_id}": self.id["Ann"], "{key}": "one"}
            path = re.sub(r"\{[^}]*\}", lambda m: values.get(m[0], "1"), path)
            try:
                self.server.api(method, path, {} if method not in ("GET",) else None, {"x-wingsdesk-desktop": ""})
                status = 200
            except HTTPError as error:
                status = error.code
            self.assertIn(status, (403, 404) if path.endswith("/1") else (403,), (method, path))

    def test_websockets(self):
        port, token = self.server.port, self.server.desktop["x-session-token"]
        cookie = gate.COOKIE + "=" + gate.cookie_value(self.server.desktop["x-wingsdesk-desktop"])
        good = f"http://127.0.0.1:{port}"

        async def first(path, token, origin, cookie=None, host=None):
            headers = {"Cookie": cookie} if cookie else {}
            options = dict(subprotocols=["wingsdesk", "session." + token], origin=origin, additional_headers=headers, open_timeout=10, proxy=None)
            uri = f"ws://127.0.0.1:{port}{path}"
            if host:  # a name of another site that leads here
                options.update(host="127.0.0.1", port=port)
                uri = f"ws://{host}:{port}{path}"
            try:
                async with websockets.connect(uri, **options) as ws:
                    return json.loads(await asyncio.wait_for(ws.recv(), 10)).get("type")
            except (websockets.InvalidStatus, websockets.ConnectionClosed, websockets.InvalidHandshake) as error:
                return type(error).__name__

        run = lambda *a, **k: asyncio.run(first(*a, **k))
        self.assertEqual(run("/ws", token, good), "settings", "control")
        refused = ("InvalidStatus", "ConnectionClosedError", "ConnectionClosedOK", "ConnectionClosed")
        for who, args, more in (("another site", (token, "http://evil.example"), {}), ("null origin", (token, "null"), {}),
                                ("no token", ("", good), {}), ("a member's token", (self.token["Ann"], good), {}),
                                ("another port", (token, "http://127.0.0.1:1"), {}),
                                ("rebound name", (token, f"http://evil.example:{port}"), dict(host="evil.example"))):
            self.assertIn(run("/ws", *args, **more), refused, who)
            self.assertIn(run("/api/terminal?channel=one&workspace=1&owner=me", *args, cookie=cookie, **more), refused, who)
        self.assertIn(run("/api/terminal?channel=one&workspace=1&owner=me", token, good), refused, "no cookie")
        self.assertEqual(run("/api/terminal?channel=one&workspace=1&owner=me", token, good, cookie=cookie), "error", "control: inside, and told why not")


if __name__ == "__main__":
    unittest.main()
