"""A throwaway WingsDesk in its own process and folders, and a small HTTP client over plain sockets.

The host's speed is then its own: the hundred members of a test run in another process. Never touches the user's room.
"""
import asyncio
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
from unittest.mock import patch
from urllib.request import Request, urlopen

from tests.loopback import sitecustomize as loopback
from wingsdesk.sharing import network
from wingsdesk.sharing.network import Destination, pinned_context

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, folder):
        self.root = Path(folder)
        self.data, self.home = self.root / "data", self.root / "home"
        self.data.mkdir(parents=True)
        self.home.mkdir()
        (self.data / "settings.json").write_text(json.dumps(dict(username="Maya", channels=["general", "one", "two"])))
        self.port, self.mcp, self.sse = free_port(), free_port(), free_port()
        self.process = None
        self.start()

    def start(self):
        key = self.home / ".local/state/wingsdesk" / f"desktop-{self.port}.key"
        key.unlink(missing_ok=True)
        with (self.root / "server.log").open("ab") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-B", "run.py", "--port", str(self.port), "--mcp-http-port", str(self.mcp),
                 "--mcp-sse-port", str(self.sse), "--data-dir", str(self.data), "--upload-dir", str(self.root / "up")],
                cwd=ROOT, stdout=log, stderr=log, env=dict(os.environ, WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off",
                                                            HOME=str(self.home), PYTHONUNBUFFERED="1"))
        end = time.monotonic() + 40
        while time.monotonic() < end and self.process.poll() is None:
            try:
                self.desktop = {"x-wingsdesk-desktop": key.read_text().strip()}
                page = urlopen(Request(f"http://127.0.0.1:{self.port}/", headers=self.desktop), timeout=2).read().decode()
                self.desktop["x-session-token"] = re.search(r'__SESSION_TOKEN__="(\w+)"', page)[1]
                return
            except OSError:
                time.sleep(.05)
        self.stop()
        raise RuntimeError("The test server did not start: " + self.log()[-2000:])

    def stop(self):
        """Seconds it took to close."""
        began = time.monotonic()
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        return time.monotonic() - began

    def log(self):
        return (self.root / "server.log").read_text("utf-8", "replace")

    def api(self, method, path, body=None, headers=None):
        """One request as the owner's own window."""
        data = None if body is None else json.dumps(body).encode()
        request = Request(f"http://127.0.0.1:{self.port}{path}", data, {
            "Content-Type": "application/json", **self.desktop, **(headers or {})}, method=method)
        with urlopen(request, timeout=20) as answer:
            return json.load(answer)

    def used(self):
        """Open files and resident memory in MiB."""
        proc = Path("/proc") / str(self.process.pid)
        rss = re.search(r"VmRSS:\s+(\d+)", (proc / "status").read_text())[1]
        return len(list((proc / "fd").iterdir())), int(rss) / 1024


def invitation(code):
    """-> (where an invite code leads, its secret). The servers of a test are on 127.0.0.1, which the app itself never accepts."""
    real = network.private
    with patch.object(network, "private", lambda ip: ip == loopback.LOCAL or real(ip)) if not loopback.LAN else nullcontext():
        return Destination.decode(code)


class Door:
    """Where an invite code leads: the host's encrypted listener on this computer's private network address."""

    def __init__(self, code):
        to, self.invite = invitation(code)
        self.ip, self.port, self.context = to.routes[0].ip, to.routes[0].port, pinned_context(to.routes[0], to.pin)


class CutOff(ConnectionError):
    """The plain 500 of a server that stops before it could answer. Members try again. Its log tells whether it was that."""


class Client:
    """One kept connection to the host, over a Door or a plain local port. Raises OSError when it breaks; the next call opens a new one."""

    def __init__(self, to, token=None):
        self.ip, self.port, self.context = (to.ip, to.port, to.context) if isinstance(to, Door) else ("127.0.0.1", to, None)
        self.token, self.io = token, None

    async def send(self, method, path, body=None, kind="application/json"):
        if self.io and self.io[0].at_eof():
            self.close()  # The host ends connections that stay idle.
        if self.io is None:
            self.io = await asyncio.open_connection(self.ip, self.port, ssl=self.context)
        data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
        head = f"{method} {path} HTTP/1.1\r\nHost: {self.ip}:{self.port}\r\n"
        if self.token:
            head += f"Authorization: Bearer {self.token}\r\n"
        if method in ("POST", "PUT"):
            head += f"Content-Type: {kind}\r\nContent-Length: {len(data)}\r\n"
        self.io[1].write(head.encode() + b"\r\n" + data)
        await self.io[1].drain()

    async def call(self, method, path, body=None, kind="application/json", seconds=40):
        """(status, answer). An answer that is not JSON comes as bytes."""
        try:
            async with asyncio.timeout(seconds):
                await self.send(method, path, body, kind)
                head = (await self.io[0].readuntil(b"\r\n\r\n")).decode("latin-1").lower()
                length = re.search(r"content-length: (\d+)", head)
                if not length and head.split()[1] == "500":
                    raise CutOff("the host ended this request while it closed")
                data = await self.io[0].readexactly(int(length[1]))
        except BaseException as error:
            self.close()
            if isinstance(error, EOFError):
                raise ConnectionError("closed") from None
            raise
        if "connection: close" in head:
            self.close()
        return int(head.split()[1]), json.loads(data) if "application/json" in head else data

    def close(self):
        if self.io:
            self.io[1].close()
            self.io = None
