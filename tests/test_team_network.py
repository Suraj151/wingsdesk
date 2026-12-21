"""Local TLS smoke test with an ephemeral CA and no external network access."""
import asyncio
from pathlib import Path
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import uvicorn
from wingsdesk.team.service import create_app
from wingsdesk.team.bridge import Connection


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL required")
class Network(unittest.IsolatedAsyncioTestCase):
    async def test_tls_room(self):
        with tempfile.TemporaryDirectory() as directory, socket.socket() as sock:
            cert = str(Path(directory) / "cert.pem")
            key = str(Path(directory) / "key.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                            "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                            "-keyout", key, "-out", cert], check=True, capture_output=True)
            sock.bind(("127.0.0.1", 0))
            url = "https://127.0.0.1:" + str(sock.getsockname()[1])
            room = create_app(Path(directory) / "test.db")
            server = uvicorn.Server(uvicorn.Config(room, ssl_certfile=cert, ssl_keyfile=key,
                                    log_level="error", log_config=None, ws="none"))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            with patch.dict(os.environ, SSL_CERT_FILE=cert):
                host = Connection(url, room.state.owner_token)
                guest = Connection(url)
            try:
                async with asyncio.timeout(8):
                    while not server.started:
                        if task.done():
                            await task
                            self.fail("Host failed")
                        await asyncio.sleep(.01)
                invite = await host.call("POST", "/invites", {})
                guest.token = (await guest.call("POST", "/join",
                              {"invite": invite["invite"], "name": "Guest"}))["token"]
                sent = await guest.call("POST", "/messages", {"client_id": "t1", "text": "hello"})
                self.assertEqual((await host.call("GET", "/sync"))["messages"], [sent])
            finally:
                await guest.client.aclose()
                await host.client.aclose()
                server.should_exit = True
                await asyncio.wait_for(task, 6)
