import asyncio
import io
import json
import unittest
from unittest.mock import patch
from starlette.datastructures import UploadFile

from tests import test_reviews, test_workspace_tags
from wingsdesk.server import changes, mcp_bridge as bridge, reviews, review_share as share, state


class Export(unittest.TestCase):
    def setUp(self):
        self.fx = test_reviews.Reviews()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        (self.fx.f.root / "private").write_text("UNSELECTED_CONTENT\n")
        self.key = self.fx.create()

    def export(self, paths=()):
        return share.export(*self.fx.args, self.key, paths)

    def test_selection(self):
        blank = self.export()
        self.assertNotIn(b'"diff"', blank)
        full = self.export(["script"])
        for raw in (blank, full):
            for forbidden in (b"UNSELECTED_CONTENT", b"fingerprint", b"link_token", str(self.fx.f.root).encode()):
                self.assertNotIn(forbidden, raw)
        self.assertIn("+after", share.describe(full, "script"))
        self.assertNotIn("+after", share.describe(full, ""))
        with self.assertRaises(ValueError):
            share.describe(full, "private")
        with self.assertRaises(changes.ChangesError):
            self.export(["other"])
        self.fx.file.write_text("changed")
        with self.assertRaises(changes.ChangesError) as exc:
            self.export()
        self.assertEqual(exc.exception.status, 409)

    def test_shape(self):
        raw = self.export()
        with patch.object(share, "LIMIT", 40), self.assertRaises(changes.ChangesError) as exc:
            self.export()
        self.assertEqual(exc.exception.status, 413)
        for change in (dict(format=True), dict(title=1), dict(link_token="x"), dict(files=[])):
            with self.assertRaises(changes.ChangesError):
                share.validate(json.dumps(dict(json.loads(raw), **change)).encode())
        entry = json.loads(raw)
        entry["files"][0]["path"] = "../outside"
        with self.assertRaises(changes.ChangesError):
            share.validate(json.dumps(entry).encode())


class Sharing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_workspace_tags.WorkspaceSharing.asyncSetUp(self)
        self.review = test_reviews.Reviews()
        self.addCleanup(self.review.doCleanups)
        self.review.setUp()
        self.inst = self.fx.instances["codex"]
        self.inst["base"] = "codex"
        state.config["agents"] = self.review.f.config["agents"]
        self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
        self.enterContext(patch.multiple(bridge, config=state.config, registry=state.registry, _work_context={}))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=self.inst))

    async def test_private_and_shared(self):
        fx = self.fx
        room = fx.host.rooms["alpha"]
        async with asyncio.timeout(5):  # what the setup wrote must have arrived before it is counted
            while len(fx.m.messages) < sum(r == room for r, _ in fx.host.ids):
                await asyncio.sleep(.02)
        before = len(fx.m.messages)
        for channel in ("alpha", fx.key):
            result = await bridge.chat_show_changes(**dict(self.review.tool, channel=channel))
            self.assertIn("saved", result)
            key = reviews.cards(state.config, channel)[0]["id"]
            url = "http://localhost/api/reviews/" + key + "/export?path=script"
            self.assertEqual((await fx.client.get(url, headers={"x-session-token":"bad"})).status_code, 403)
            response = await fx.client.get(url)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("no-store", response.headers["cache-control"])
        self.assertEqual(before, len(fx.m.messages))
        raw = response.content
        upload = UploadFile(io.BytesIO(raw), filename="one.wdreview.json", size=len(raw))
        result = await fx.host.files.upload(room, fx.m.member_id, upload, "", lambda: None)
        sent = await fx.guest.post(fx.key, "review", "share-test", [result["file"]["file_id"]])
        mid = sent["message"]["id"]
        async with asyncio.timeout(5):
            while mid not in fx.m.messages:
                await asyncio.sleep(.02)
        local_id = next(i for (r, i), feed in fx.host.ids.items() if r == room and feed == mid)
        for channel, number in (("alpha", local_id), (fx.key, mid)):
            summary = await bridge.chat_read_review(number, channel)
            self.assertIn("Replacement", summary)
            self.assertNotIn("+after", summary)
            self.assertIn("+after", await bridge.chat_read_review(number, channel, "script"))
            self.assertIn("Error", await bridge.chat_read_review(number, channel, "../invalid"))
        self.assertIn("Error", await bridge.chat_read_review(local_id, "beta"))
        bridge._work_context[bridge._key(self.inst)] = ("beta", 0, fx.host.rooms["beta"])
        self.assertIn("Error", await bridge.chat_read_review(local_id, "alpha"))
