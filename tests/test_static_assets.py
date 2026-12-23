"""Static files: the page points at content fingerprints, and only those addresses may be kept without asking again."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from starlette.applications import Starlette
from starlette.testclient import TestClient

from wingsdesk.server import static_assets
from wingsdesk.server.static_assets import IMMUTABLE, Assets, fingerprint, fingerprinted

ROOT = Path(__file__).resolve().parents[1]


class StaticAssetsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "a.js").write_text("let a = 1;\n")
        (self.dir / "vendor").mkdir()
        (self.dir / "vendor" / "b.css").write_text("b {}\n")
        app = Starlette()
        app.mount("/static", Assets(directory=str(self.dir)), name="static")
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp.cleanup()
        static_assets._hashes.clear()

    def test_page_points_at_current_content(self):
        html = '<script src="/static/a.js?v=3"></script><link href="/static/vendor/b.css?v=1">'
        out = fingerprinted(html, self.dir)
        self.assertIn(f'src="/static/a.js?v={fingerprint(self.dir / "a.js")}"', out)
        self.assertIn(f'href="/static/vendor/b.css?v={fingerprint(self.dir / "vendor" / "b.css")}"', out)
        before = fingerprint(self.dir / "a.js")
        (self.dir / "a.js").write_text("let a = 2;\n")  # changed without a v= bump: a new address anyway
        os.utime(self.dir / "a.js", (time.time() + 5, time.time() + 5))
        self.assertNotEqual(before, fingerprint(self.dir / "a.js"))
        self.assertIn(f'a.js?v={fingerprint(self.dir / "a.js")}"', fingerprinted(html, self.dir))

    def test_unknown_outside_and_unversioned_stay_as_written(self):
        html = ('<script src="/static/gone.js?v=2"></script><script src="/static/../secret.js?v=1"></script>'
                '<link rel="icon" href="/static/a.js"><script>import("/static/a.js?v=9")</script>')
        self.assertEqual(fingerprinted(html, self.dir), html)

    def test_only_the_current_fingerprint_is_immutable(self):
        v = fingerprint(self.dir / "a.js")
        r = self.client.get(f"/static/a.js?v={v}")
        self.assertEqual((r.status_code, r.headers.get("cache-control")), (200, IMMUTABLE))
        self.assertEqual(r.text, "let a = 1;\n")
        for url in ("/static/a.js", "/static/a.js?v=3", "/static/a.js?v=000000000000"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertIsNone(r.headers.get("cache-control"), url)
            self.assertTrue(r.headers.get("etag"), url)  # still checked with the server, as before
        r = self.client.get(f"/static/a.js?v={v}", headers={"if-none-match": r.headers["etag"]})
        self.assertEqual((r.status_code, r.headers.get("cache-control")), (304, IMMUTABLE))
        self.assertEqual(self.client.get(f"/static/missing.js?v={v}").status_code, 404)

    def test_real_page_every_reference_is_fingerprinted(self):
        html = (ROOT / "static" / "index.html").read_text("utf-8")
        out = fingerprinted(html, ROOT / "static")
        import re
        refs = re.findall(r'(?:src|href)="/static/([^"?]+)\?v=([^"]*)"', out)
        self.assertGreater(len(refs), 80)
        for name, v in refs:
            self.assertEqual(v, fingerprint(ROOT / "static" / name), name)


if __name__ == "__main__":
    unittest.main()
