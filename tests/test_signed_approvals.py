import json
import tempfile
import unittest
import hmac
from pathlib import Path

import httpx

from wingsdesk.approvals.owner_panel import ORIGIN, create_panel
from wingsdesk.approvals.owner_setup import setup


class SignedRequests(unittest.IsolatedAsyncioTestCase):
    async def test_untrusted_and_signed_defer(self):
        key = b"Q" * 32
        url = "/request"
        data = b'{"provider":"codex","tool":"Bash","detail":"echo synthetic"}'
        nonce = "e" * 48
        headers = {"X-Nonce":nonce, "Content-Type":"application/json"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_panel("fake", key=key)),
                                     base_url=ORIGIN) as client:
            self.assertEqual((await client.post(url, content=data, headers=headers)).status_code, 403)
            headers["X-Signature"] = hmac.digest(key, nonce.encode()+data, "sha256").hex()
            reply = await client.post(url, content=data, headers=headers)
            self.assertEqual(reply.json()["decision"], "defer")
            self.assertEqual(reply.headers["X-Reply"], hmac.digest(key,nonce.encode()+reply.content,"sha256").hex())

    def test_installer_preserves_settings(self):
        with tempfile.TemporaryDirectory() as d:
            room = Path(d)
            path = room / ".claude/settings.local.json"
            path.parent.mkdir()
            path.write_text('{"statusLine":{"type":"command","command":"existing"}}')
            for agent in ("codex","claude"):
                result = setup(room,agent)
                self.assertEqual(result,setup(room,agent))
                hook = json.loads(result.read_text())["hooks"]["PermissionRequest"][0]["hooks"][0]
                self.assertIn("--provider " + agent, hook["command"])
            self.assertEqual(json.loads(path.read_text())["statusLine"]["command"],"existing")
