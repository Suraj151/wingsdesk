import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from wingsdesk.server import voice_engine as voice


class Audio:
    def __init__(self, *chunks, media="application/octet-stream"):
        self.headers = {"content-type": media}
        self.chunks = chunks

    async def stream(self):
        for chunk in self.chunks:
            yield chunk


class VoiceTests(unittest.TestCase):
    def test_reject_invalid_streams(self):
        for audio, code in [(Audio(), 400), (Audio(b"x"), 400),
                            (Audio(media="text/plain"), 415),
                            (Audio(bytes(voice.MAX_BYTES), b"12"), 413)]:
            with patch.object(voice, "transcribe") as decode:
                self.assertEqual(asyncio.run(voice.recognize(audio)).status_code, code)
                decode.assert_not_called()

    def test_checksum_rejects_corruption(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "model.zip"
            file.write_bytes(b"wrong")
            self.assertFalse(voice.verified(file))

    def test_busy(self):
        with voice._lock:
            self.assertIn("busy", voice.transcribe(b"00")["error"])

    def test_missing_engine_releases_lock(self):
        with patch.dict("sys.modules", {"vosk": None}):
            self.assertIn("error", voice.transcribe(b"00"))
        self.assertFalse(voice._lock.locked())
