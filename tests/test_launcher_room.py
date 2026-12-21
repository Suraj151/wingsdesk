"""Opt-in smoke test using a disposable local room, independent of desktop agent credentials."""
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.desktop import main as desktop


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_LOCAL_SERVER") == "1", "local server smoke opt-in")
class LocalRoom(unittest.TestCase):
    def test_start_attach_and_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            sockets = [socket.socket() for _ in range(3)]
            try:
                for listener in sockets:
                    listener.bind(("127.0.0.1", 0))
                web, http, sse = [str(s.getsockname()[1]) for s in sockets]
            finally:
                for listener in sockets:
                    listener.close()
            with patch.dict(os.environ, WINGSDESK_DATA_DIR=tmp, WINGSDESK_PORT=web,
                            WINGSDESK_MCP_HTTP_PORT=http, WINGSDESK_MCP_SSE_PORT=sse,
                            WINGSDESK_UPLOAD_DIR=str(Path(tmp) / "uploads")):
                cfg = desktop.load_config(desktop.ROOT)
                server = desktop.Server(cfg)
                other = desktop.Server(cfg)
                self.assertEqual(server.data, Path(tmp).resolve())
                self.assertEqual(server.port, int(web))
                try:
                    server.start()
                    self.assertIsNotNone(server.child)
                    self.assertTrue(desktop.is_chat(server.port))
                    wrong = desktop.Server(cfg)
                    wrong.data = Path(tmp) / "another-room"
                    with self.assertRaisesRegex(desktop.StartupError, "Another WingsDesk room"):
                        wrong.start()
                    other.start()
                    self.assertIsNone(other.child)
                    other.close()
                    self.assertTrue(desktop.is_chat(server.port))
                finally:
                    other.close()
                    server.close()
                self.assertFalse(desktop.listening(server.port))
