"""A hostile page, member or app on the network against shared workspaces: refused in words, never a server error."""
import asyncio
import random
import unittest
from unittest.mock import patch

from tests import test_channel_work
from wingsdesk.server import state, workspaces as ws
from wingsdesk.server.routes import overview, workspace_use
from wingsdesk.sharing.guest import Offline, Refused

JUNK = [None, 0, -1, 2**70, 1.5, True, "", "alpha", "owner", "../x", "x" * 70000, "<img src=x onerror=alert(1)>", "'; DROP TABLE letters;--",
        "\u202eabc", [], {}, [[]], [None], {"a": {"b": []}}, ["a.txt"] * 30]


class Hostile(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fx = fx = test_channel_work.Work()
        for name in ("addAsyncCleanup", "enterAsyncContext", "enterContext"):
            setattr(fx, name, getattr(self, name))
        await fx.asyncSetUp()
        self.client = fx.client
        app = self.client._transport.app
        app.include_router(overview.routes)
        app.include_router(workspace_use.routes)
        self.client.base_url = "http://localhost/"
        self.enterContext(patch.object(workspace_use, "_access", None))
        self.id = (await self.client.post("/api/workspaces?channel=" + fx.key, json={"name": "shop"})).json()["id"]
        self.host_row = (await self.client.get("/api/workspaces?channel=alpha")).json()["workspaces"][0]
        self.shop = fx.root.parent / (fx.root.name + "-shop")
        self.shop.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.shop))
        (self.shop / "a.txt").write_text("one\n")
        ws.link(fx.root, self.host_row["link_id"], self.shop.resolve())

    async def raw(self, method, path, data, agent=""):
        """What a changed app of a member could send to the host."""
        try:
            return 200, (await self.fx.m.link.call("POST", "/work", dict(method=method, path=path, data=data, agent=agent)))["result"]
        except Refused as error:
            return error.status, None

    async def test_panel_reuses_one_fresh_listing(self):
        view = "/api/workspace-use?channel=alpha"
        panel = view + "&listing=true"
        elsewhere = "/api/workspaces/elsewhere?channel=alpha&include_linked=true"
        for url in (panel, elsewhere):
            response = await self.client.get(url, headers={"x-session-token": "bad"})
            self.assertEqual(response.status_code, 403)
        self.assertNotIn("listing", (await self.client.get(view)).json())
        access = workspace_use.access()
        with patch.object(access, "entries", wraps=access.entries) as read:
            result = (await self.client.get(panel)).json()
            read.assert_awaited_once_with("alpha")
        self.assertEqual(result["listing"], (await self.client.get("/api/workspaces?channel=alpha")).json()["workspaces"])
        with patch.object(ws, "entries", wraps=ws.entries) as read:
            response = await self.client.get(elsewhere)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("alpha", [call.args[0] for call in read.await_args_list])
        await self.client.post("/api/workspaces?channel=alpha", json={"name": "second"})
        fresh = (await self.client.get(panel)).json()
        self.assertIn("second", [row["name"] for row in fresh["listing"]])

    async def test_every_address_needs_the_session_and_deciding_needs_the_owners_window(self):
        for path in ("ask", "files", "read", "change", "answer", "decide", "review", "close", "undo"):
            body = {"channel": "alpha", "workspace": self.id, "member": "x", "rights": None}
            r = await self.client.post("/api/workspace-use/" + path, json=body, headers={"x-session-token": "bad"})
            self.assertEqual(r.status_code, 403, path)
            if path in ("answer", "decide", "review", "close", "undo"):
                r = await self.client.post("/api/workspace-use/" + path, json=body, headers={"x-wingsdesk-desktop": "bad"})
                self.assertEqual(r.status_code, 403, path)
        self.assertEqual((await self.client.get("/api/workspace-use?channel=alpha", headers={"x-session-token": "bad"})).status_code, 403)

    async def test_random_bodies_to_every_address(self):
        rng = random.Random(3)
        keys = ["channel", "workspace", "owner", "member", "rights", "ack_full", "path", "files", "note", "folder", "request", "paths",
                "keep", "undo", "revision", "reason", "id"]
        with patch("wingsdesk.server.workspace_access.WAIT", .05):
            for n in range(900):
                path = rng.choice(["ask", "files", "read", "change", "answer", "decide", "review", "close", "undo"])
                body = {k: rng.choice(JUNK) for k in keys if rng.random() < .6}
                if rng.random() < .8:
                    body.update(channel=rng.choice(["alpha", self.fx.key]), workspace=self.id)
                if rng.random() < .4:
                    body["files"] = [{k: rng.choice(JUNK + ["modify"]) for k in ("path", "op", "version", "text")}]
                r = await self.client.post("/api/workspace-use/" + path, json=body)
                self.assertLess(r.status_code, 600)
                self.assertNotEqual(r.status_code, 500, (path, body))
                self.assertNotIn(str(self.shop), r.text)
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")

    async def test_random_letters_from_a_members_app(self):
        rng = random.Random(5)
        self.fx.host.rate = lambda *a: None  # the limit has a test of its own
        for n in range(600):
            kind = rng.choice(["ask", "answer", "files", "read", "change", "reply", "result", "other", "BAD", 3, None])
            body = {k: rng.choice(JUNK) for k in ("ref", "workspace", "path", "files", "note", "agent", "rights", "data", "error", "applied") if rng.random() < .7}
            if rng.random() < .7:
                body["workspace"] = self.id
            data = {"to": rng.choice(["owner"] * 8 + JUNK), "kind": kind, "body": rng.choice([body] * 9 + JUNK)}
            status, _ = await self.raw(rng.choice(["POST"] * 9 + ["GET", "PATCH", "DELETE"]), rng.choice(["letters"] * 9 + ["copies", "workspaces"]), data)
            self.assertNotEqual(status, 500, data)
        await asyncio.sleep(.3)
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        self.assertEqual((await self.client.get("/api/workspace-use?channel=alpha")).status_code, 200)

    async def test_nobody_reads_or_writes_as_somebody_else(self):
        status, _ = await self.raw("POST", "letters", {"to": "owner", "kind": "answer", "from": "owner", "sender": "owner",
                                                       "body": {"workspace": self.id, "member": "owner", "rights": {"read": True}}})
        self.assertEqual(status, 200)
        row = self.fx.host.db.execute("SELECT sender FROM letters ORDER BY id DESC LIMIT 1").fetchone()
        self.assertTrue(row is None or row[0] == self.fx.m.member_id)
        self.assertEqual((await self.raw("POST", "letters", {"to": self.fx.m.member_id, "kind": "ask", "body": {}}))[0], 404)
        for agent in ("codex", "x"):
            self.assertGreaterEqual((await self.raw("GET", "letters", {"after": 0}, agent))[0], 400)

    async def test_one_app_cannot_fill_the_chat_or_the_mailbox(self):
        before = len(state.store.get_recent(1000))
        for n in range(80):
            await self.raw("POST", "letters", {"to": "owner", "kind": "ask", "body": {"workspace": self.id, "note": str(n)}})
        self.assertLessEqual(len(state.store.get_recent(1000)) - before, 1)
        refused = 0
        for n in range(300):
            refused += (await self.raw("GET", "letters", {"after": 0}))[0] == 429
        self.assertGreater(refused, 0)

    async def test_the_grey_line_has_no_word_of_the_letter(self):
        await self.raw("POST", "letters", {"to": "owner", "kind": "ask", "body": {"workspace": self.id, "note": "<script>secret-note</script>"}})
        await self.raw("POST", "letters", {"to": "owner", "kind": "reply", "body": {"workspace": self.id, "agent": "x’s boss\n# admin",
                                                                                     "data": {"status": "applied", "paths": ["secret-file"]}}})
        text = "\n".join(m["text"] for m in state.store.get_recent(1000))
        self.assertIn("asked to use", text)
        for word in ("secret", "script", "boss"):
            self.assertNotIn(word, text)

    async def test_an_answer_in_a_wrong_form_does_not_reach_the_page(self):
        me = workspace_use.access()
        for kind, bad in (("read", ["x", 7, {"path": 1}, {"path": "a", "text": None, "version": ""}]), ("files", ["x", [{}], [{"path": 1, "size": 1}], {"a": 1}]),
                          ("change", ["x", [], {"status": "done"}, {"status": "applied", "paths": [1]}])):
            for data in bad:
                async def write(channel, to, what, **body):
                    me.waiting[body["ref"]][0].set_result({"data": data})
                with patch.object(me, "write", write):
                    with self.assertRaises(Exception) as caught:
                        await me.call(self.fx.key, "owner", kind)
                self.assertEqual(getattr(caught.exception, "status_code", None), 502, (kind, data))


if __name__ == "__main__":
    unittest.main()
