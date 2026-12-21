"""Known and not repaired: it fails today. Not part of the normal run. Start with: python -m unittest tests.audit_open"""
import json
import tempfile
import unittest
from urllib.request import Request, urlopen

from tests.sharing_server import Server


class Local(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = Server(folder.name)
        self.addCleanup(self.server.stop)

    def test_a_program_without_a_key_cannot_write_as_the_owner(self):
        body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="chat_send", arguments=dict(sender="Maya", message="@claude hi", channel="general")))
        with urlopen(Request(f"http://127.0.0.1:{self.server.mcp}/mcp", json.dumps(body).encode(),
                             {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}), timeout=15) as answer:
            self.assertNotIn("Sent", answer.read().decode())
