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

    async def test_member_attachment_download(self):
        import hashlib
        from pathlib import Path
        fx = self.fx
        room = fx.host.rooms["alpha"]
        raw = b"PK\x03\x04" + bytes(range(256)) * 19841
        ids = []
        for name in ("bundle.zip", "second.zip"):
            upload = UploadFile(io.BytesIO(raw), filename=name, size=len(raw))
            result = await fx.host.files.upload(room, fx.m.member_id, upload, "", lambda: None)
            ids.append(result["file"]["file_id"])
        sent = await fx.guest.post(fx.key, "@all", "download-test", ids)
        mid = sent["message"]["id"]
        async with asyncio.timeout(5):
            while mid not in fx.m.messages:
                await asyncio.sleep(.02)
        local_id = next(i for (r, i), feed in fx.host.ids.items() if r == room and feed == mid)
        rows = await fx.guest.local.tool(self.inst, fx.key, mid - 1, 10)
        self.assertEqual([f["file_id"] for f in rows[0]["attachments"]], ids)
        for channel, number in (("alpha", local_id), (fx.key, mid)):
            self.assertIn("choose", await bridge.chat_download_attachment(number, channel))
            self.assertIn("Error", await bridge.chat_download_attachment(number, channel, "../file"))
            reply = await bridge.chat_download_attachment(number, channel, ids[0])
            self.assertFalse(reply.startswith("Error"), reply)
            info = json.loads(reply)
            path = Path(info["file_path"])
            self.addCleanup(path.unlink, missing_ok=True)
            self.assertEqual(info["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(info["name"], "bundle.zip")
        self.assertIn("Error", await bridge.chat_download_attachment(local_id, "beta", ids[0]))
        bridge._work_context[bridge._key(self.inst)] = ("beta", 0, fx.host.rooms["beta"])
        self.assertIn("Error", await bridge.chat_download_attachment(mid, fx.key, ids[0]))

    async def test_zip_sender_to_member(self):
        import zipfile
        from pathlib import Path
        fx = self.fx
        archive = fx.root / "one.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("sample", b"payload")
        with patch.object(bridge, "store", fx.host.store):
            state.registry.is_pending.return_value = False
            state.registry.get_bases.return_value = []
            for channel in (fx.key, "alpha"):
                result = await asyncio.to_thread(bridge.chat_send, "codex", "archive" + channel, channel=channel, zip_path=str(archive))
                self.assertIn("Sent", result)
                if channel == "alpha":  # The running app registers this store callback at startup.
                    fx.host.record(fx.host.store.get_by_id(fx.host.store.last_id))
                async with asyncio.timeout(5):
                    while not any(m.get("attachments") and m["text"] == "archive" + channel for m in fx.m.messages.values()):
                        await asyncio.sleep(.02)
                msg = next(m for m in reversed(list(fx.m.messages.values())) if m.get("attachments") and m["text"] == "archive" + channel)
                got = json.loads(await bridge.chat_download_attachment(msg["id"], fx.key))
                self.addCleanup(Path(got["file_path"]).unlink, missing_ok=True)
                self.assertEqual(Path(got["file_path"]).read_bytes(), archive.read_bytes())
