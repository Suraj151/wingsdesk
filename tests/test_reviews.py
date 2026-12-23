import asyncio
import json
import unittest
from unittest.mock import Mock, patch

from tests import test_changes
from wingsdesk.server import changes, reviews, state, mcp_bridge
from wingsdesk.server.routes import overview


class Reviews(unittest.TestCase):
    def setUp(self):
        f = test_changes.ChangesTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.f = f
        f.config["server"] = {"data_dir": str(f.repo / "data")}
        self.args = (f.config, f.instances)
        self.file = f.root / "script"
        self.file.write_text("before\nkeep\nold\n")
        f.git("add", "project")
        f.git("commit", "-qm", "base")
        self.file.write_text("after\nkeep\nnew\n")
        self.step = dict(title="Replacement", path="script", start=1, note="Reason", agent="spoof")
        self.tool = dict(title="Summary", problem="Problem", fix="Fix", steps=[self.step],
                         tests=["1 passed"], questions=[], channel="general")

    def create(self, **kw):
        return reviews.create(*self.args, "a", **{**self.tool, **kw})

    def test_review_progress_follows_file_version_and_channel(self):
        key = self.create()
        def mark(report):
            return reviews.get(*self.args, report, "script", full=True)["review_key"]
        saved = mark(key)
        self.assertEqual(reviews.get(*self.args, key)["files"][0]["review_key"], saved)
        self.assertEqual(mark(self.create()), saved)
        settings = state.room_settings
        if settings is not None:  # a review opens only while its channel exists
            settings["channels"].append("other")
            self.addCleanup(settings["channels"].remove, "other")
        self.assertNotEqual(mark(self.create(channel="other")), saved)
        self.file.write_text("edited\n")
        self.assertNotEqual(mark(key), saved)

    def test_notes(self):
        key = self.create(steps=[self.step, dict(self.step, start=2)])
        result = reviews.get(*self.args, key)
        self.assertFalse(result["outdated"])
        self.assertEqual([s["state"] for s in result["steps"]], ["matched", "unmatched"])
        self.assertEqual(result["steps"][0]["agent"], "a")
        self.assertEqual([e["explained"] for e in result["files"][0]["edits"]], [True, False])
        self.assertNotIn(str(self.f.repo), json.dumps(result))
        self.assertFalse(reviews.cards(self.f.config, "other"))
        self.assertEqual(reviews.cards(self.f.config, "general")[0]["id"], key)
        self.file.write_text("other\nkeep\nnew\n")
        stale = reviews.get(*self.args, key)
        self.assertTrue(stale["outdated"])
        self.assertEqual(stale["steps"][0]["state"], "outdated")
        self.assertTrue(reviews.get(*self.args, key, "script")["outdated"])
        self.f.git("restore", "project")
        self.assertTrue(reviews.get(*self.args, key)["outdated"])

    def test_readable_after_its_agent_stopped(self):
        key = self.create()
        self.assertFalse(reviews.get(self.f.config, {}, key)["outdated"])
        with self.assertRaises(changes.ChangesError) as other:
            reviews.get({**self.f.config, "agents": {}}, {}, key)
        self.assertEqual(other.exception.status, 409)

    def test_deletion(self):
        self.file.unlink()
        key = self.create(steps=[dict(self.step, side="old", end=3)])
        self.assertTrue(reviews.get(*self.args, key)["files"][0]["edits"][0]["explained"])

    def test_folder(self):
        data = self.f.repo / "data"
        data.mkdir()
        changes.choose(data, self.f.root)
        key = self.create(chosen=True)
        with self.assertRaises(changes.ChangesError):
            reviews.get(*self.args, key, "../other")
        changes.choose(data, self.f.repo)
        with self.assertRaises(changes.ChangesError):
            reviews.get({**self.f.config, "agents": {}}, self.f.instances, key)

    def test_limits(self):
        for bad in [dict(start=-1), dict(end=False), dict(side="both"), dict(note="x"*1001)]:
            with self.assertRaises(changes.ChangesError):
                self.create(steps=[dict(self.step, **bad)])
        (self.f.root / "extra").touch()
        with patch.object(changes, "FILE_LIMIT", 1):
            self.assertTrue(reviews.get(*self.args, self.create())["truncated"])

    def test_many_reviews_survive_activity_in_other_channels(self):
        from contextlib import closing
        first = self.create()
        with closing(reviews._database(self.f.config)) as db, db:
            for n in range(210):
                reviews.keep(db, dict(id=str(n), channel="general" if n % 2 else "elsewhere",
                                      title=f"Review {n}", created=100, agent="codex"))
        page = reviews.card_page(self.f.config, "general")
        ids = []
        while True:
            ids.extend(r["id"] for r in page["reviews"])
            if not page["next"]:
                break
            page = reviews.card_page(self.f.config, "general", page["next"])
        self.assertEqual(ids, [str(i) for i in range(209, 0, -2)] + [first])
        self.assertEqual(reviews.get(*self.args, first)["id"], first)
        self.assertFalse(reviews.card_page(self.f.config, "general", "200")["reviews"])

    def test_review_beyond_forty(self):
        for n in range(45):
            (self.f.root / f"file-{n}").write_text("example\n")
        key = self.create()
        result = reviews.get(*self.args, key)
        self.assertFalse(result["truncated"])
        self.assertEqual(len(result["files"]), 46)
        from wingsdesk.server import review_share
        raw = review_share.export(*self.args, key, [])
        self.assertEqual(len(review_share.validate(raw).files), 46)
        self.assertTrue(all(f.get("review_key") for f in result["files"]))

    def test_routes(self):
        key = self.create()
        request = Mock(headers={"x-session-token": "test"})
        with patch.object(state, "session_token", "test"), patch.object(state, "config", self.f.config), \
                patch.object(state, "registry", Mock(get_all=lambda: self.f.instances)):
            for host, token, code in [("remote", "test", 403), ("127.0.0.1", "", 403),
                                      ("127.0.0.1", "test", 200)]:
                request.client.host = host
                request.headers["x-session-token"] = token
                for call in (overview.review_cards(request), overview.review_detail(request, key),
                             overview.review_file(request, key, "script"),
                             overview.review_file(request, key, "script", full=True)):
                    response = asyncio.run(call)
                    self.assertEqual(response.status_code, code)
                    self.assertEqual(response.headers["cache-control"], "no-store")

    def test_tool(self):
        def invoke(**args):
            return asyncio.run(mcp_bridge.chat_show_changes(**args))

        registry = Mock(get_all=lambda: self.f.instances)
        ctx = Mock()
        ctx.request_context.request.headers = {"authorization": "Bearer test"}
        with patch.object(mcp_bridge, "registry", registry), patch.object(mcp_bridge, "config", self.f.config):
            self.assertIn("Error", invoke(**self.tool))
            registry.resolve_token.return_value = dict(name="a", owner_member_id="guest")
            self.assertIn("Error", invoke(ctx=ctx, **self.tool))
            registry.resolve_token.return_value = dict(name="a")
            self.assertIn("saved", invoke(ctx=ctx, **self.tool))
            self.assertIn("Error", invoke(ctx=ctx, **dict(self.tool, channel="shared-x")))

    def test_two_reporters(self):
        first = self.create()
        second = reviews.create(*self.args, "b", **dict(self.tool, include_reviews=[first],
                                steps=[dict(self.step, start=3)], tests=["other"]))
        result = reviews.get(*self.args, second)
        self.assertEqual([s["agent"] for s in result["steps"]], ["b", "a"])
        self.assertEqual(result["tests"], ["other"])
        with self.assertRaises(changes.ChangesError):
            self.create(channel="different", include_reviews=[first])
        self.file.write_text("different")
        with self.assertRaises(changes.ChangesError):
            self.create(include_reviews=[first])

    def test_binary_revision(self):
        self.file.write_bytes(b"\0x")
        key = self.create()
        self.assertFalse(reviews.get(*self.args, key)["outdated"])
        self.file.write_bytes(b"\0y")
        self.assertTrue(reviews.get(*self.args, key)["outdated"])

    def test_full_rows(self):
        lines = [f"line {i}\n" for i in range(1, 81)]
        self.file.write_text("".join(lines))
        self.f.git("add", "project")
        self.f.git("commit", "-qm", "long")
        lines[19] = "new first\n"
        lines[59] = "new second\n"
        self.file.write_text("".join(lines))
        key = self.create(steps=[dict(self.step, start=60), dict(self.step, path="other")])
        compact = reviews.get(*self.args, key, "script")
        full = reviews.get(*self.args, key, "script", full=True)
        self.assertEqual(full["fingerprint"], compact["fingerprint"])
        self.assertFalse(full["outdated"])
        self.assertTrue(full["full"])
        self.assertIn(" line 80\n", full["diff"])
        self.assertIn(" line 1\n", full["diff"])
        self.assertEqual(len(full["steps"]), 1)
        row = full["steps"][0]["rows"][0]
        self.assertEqual(row, full["edits"][1]["row"])
        self.assertEqual(full["diff"].splitlines()[row-1], "-line 60")
        with patch.object(changes, "FULL_LIMIT", 60):
            small = reviews.get(*self.args, key, "script", full=True)
            self.assertFalse(small["full"])
            self.assertEqual(small["diff"], compact["diff"])
        self.file.write_text("different\n")
        stale = reviews.get(*self.args, key, "script", full=True)
        self.assertTrue(stale["outdated"])
        self.assertEqual(stale["steps"][0]["rows"], [])

    def test_image_versions(self):
        import base64
        image = self.f.root / "picture.png"
        old = b"\x89PNG\r\n\x1a\n\0old"
        new = old + b"new"
        image.write_bytes(old)
        key = self.create()

        def pictures():
            return reviews.get(*self.args, key, image.name, full=True)["images"]

        url = "data:image/png;base64," + base64.b64encode(old).decode()
        self.assertEqual(pictures(), dict(old=None, new=url))
        self.f.git("add", "project/picture.png")
        self.f.git("commit", "-qm", "picture")
        image.write_bytes(new)
        self.assertEqual(pictures()["old"], url)
        self.assertEqual(base64.b64decode(pictures()["new"].split(",")[1]), new)
        with patch.object(changes, "IMAGE_LIMIT", len(old)):
            self.assertEqual(pictures(), dict(old=url, new=None))
        image.unlink()
        self.assertEqual(pictures(), dict(old=url, new=None))
        self.assertIsNone(changes._image_url(b"<svg></svg>"))

    def test_new_full(self):
        (self.f.root / "new").write_text("hello")
        result = reviews.get(*self.args, self.create(), "new", full=True)
        self.assertTrue(result["full"])
        self.assertIn("+hello", result["diff"])

    def test_long_new_file(self):
        (self.f.root / "long").write_text("a" * 256 + "\n")
        with patch.object(changes, "DIFF_LIMIT", 200):
            result = reviews.get(*self.args, self.create(), "long", full=True)
        self.assertTrue(result["full"])
        self.assertFalse(result["truncated"])
        self.assertIsNone(result.get("fingerprint"))
