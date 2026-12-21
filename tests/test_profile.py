"""The owner's own picture: checked, stored in one place, and gone after Remove."""
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wingsdesk.server import state
from wingsdesk.server.app import app

PATH = "/api/profile/avatar"


def chunk(tag, body):
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))


def png(width=128, height=128, extra=b"", noise=b"\x40"):
    rows = (b"\0" + noise * (width * 3)) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + extra
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.dir / "profile" / "avatar.png"
        self.enterContext(patch.object(state, "config", {"server": {"data_dir": str(self.dir)}}))
        self.enterContext(patch.object(state, "session_token", "secret"))
        self.client = TestClient(app, client=("127.0.0.1", 5), headers={"x-session-token": "secret"})

    def put(self, data, kind="image/png"):
        return self.client.put(PATH, content=data, headers={"content-type": kind}).status_code

    def test_save_show_replace_remove(self):
        self.assertEqual(self.client.get(PATH).status_code, 204)
        self.assertEqual(self.put(png()), 200)
        shown = self.client.get(PATH)
        self.assertEqual((shown.content, shown.headers["content-type"]), (png(), "image/png"))
        self.assertEqual(shown.headers["cache-control"], "no-store")
        self.assertEqual(shown.headers["x-content-type-options"], "nosniff")
        self.assertEqual(self.put(png(noise=b"\x80")), 200)
        self.assertEqual(self.file.read_bytes(), png(noise=b"\x80"))
        self.assertEqual([f.name for f in self.file.parent.iterdir()], ["avatar.png"])
        for _ in range(2):      # removing twice is fine
            self.assertEqual(self.client.delete(PATH).status_code, 200)
        self.assertFalse(self.file.exists())

    def test_metadata_is_not_kept(self):
        self.assertEqual(self.put(png(extra=chunk(b"tEXt", b"GPS 12.9,77.5"))), 200)
        self.assertEqual(self.file.read_bytes(), png())

    def test_other_files_leave_the_picture_alone(self):
        self.put(png())
        svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"
        for data, kind, status in ((svg, "image/svg+xml", 415), (svg, "image/png", 422), (png(), "image/jpeg", 415),
                                   (png(64, 64), "image/png", 422), (png(129, 128), "image/png", 422),
                                   (png() + b"<script>", "image/png", 422), (png()[:-20], "image/png", 422),
                                   (b"", "image/png", 422), (b"\x89PNG\r\n\x1a\n" + b"x" * 70000, "image/png", 413)):
            self.assertEqual(self.put(data, kind), status, (kind, len(data)))
        self.assertEqual(self.file.read_bytes(), png())

    def test_only_this_computers_own_page(self):
        for host, token in (("127.0.0.1", "wrong"), ("192.168.1.9", "secret")):
            other = TestClient(app, client=(host, 5), headers={"x-session-token": token})
            for call in (other.get, other.delete, other.put):
                self.assertEqual(call(PATH).status_code, 403, (host, call))


if __name__ == "__main__":
    unittest.main()
