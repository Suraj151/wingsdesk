"""A hosted channel with its real listener on a spare loopback port, for the sharing tests.

The same routes also answer on the encrypted network door: test_channel_lan.py and the tests of sharing_server.py use that.
"""
import asyncio
import logging
import os
from pathlib import Path
import random
import shutil
import socket
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
import httpx

from wingsdesk.server import state
from wingsdesk.server.routes import sharing
from wingsdesk.server.store import MessageStore
from wingsdesk.sharing import host as host_module, lan

SEED = int(os.environ.get("WINGSDESK_SEED") or random.randrange(2**32))
DESKTOP = {"x-wingsdesk-desktop": "owner-window"}
# On asyncio's own loop the listener's answers wait 40 ms each (test_sharing_stress.py, Delay). Not here: hundreds of requests.
QUICK = SimpleNamespace(**{k: v for k, v in vars(socket).items() if not k.startswith("__")})
QUICK.socket = lambda *a: socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)


class Traces(logging.Handler):
    """Keeps what the listener says about an error of its own, and puts it into the failure of the test that got the 500."""

    def __init__(self, test, folder):
        super().__init__(logging.ERROR)
        self.found, self.folder = [], folder
        log = logging.getLogger("uvicorn.error")
        log.addHandler(self)
        test.addCleanup(log.removeHandler, self)

    def emit(self, record):
        self.found.append(f"{time.strftime('%H:%M:%S')} {shutil.disk_usage(self.folder).free >> 20} MB free\n{self.format(record)}")

    async def look(self, response):
        if response.status_code == 500:
            await asyncio.sleep(0)  # the answer leaves before the error is written down
            raise AssertionError(f"500 from {response.request.method} {response.request.url.path}:\n" + "\n".join(self.found[-3:]))


def agent(name):
    return dict(name=name, label=name.title(), state="active", identity_id=name, epoch=1)


class Room(unittest.IsolatedAsyncioTestCase):
    """Maya hosts #one and #two. `member` joins someone and gives their own HTTP client."""

    quick = True

    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = MessageStore(str(self.home / "log"))
        self.agents = {n: agent(n) for n in ("claude", "codex")}
        self.settings = dict(username="Maya", channels=["general", "one", "two"])
        registry = Mock(get_all_names=lambda: list(self.agents), get_all=lambda: self.agents)
        if self.quick:
            self.enterContext(patch.object(host_module, "socket", QUICK))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.multiple(
            state, sharing=None, store=self.store, room_settings=self.settings, registry=registry, ws_clients=set(),
            desktop_key="owner-window", session_token="private",
            config={"server": {"data_dir": str(self.home)}, "agents": {"claude": {}, "codex": {}}}))
        async def local_invite(door, channel, options):
            await door.host.start()
            return door.host.invite(channel, options)
        self.enterContext(patch.object(lan.Lan, "invite", local_invite))
        app = FastAPI()
        app.include_router(sharing.routes)
        self.owner = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost/api/sharing/",
            headers={"x-session-token": "private", **DESKTOP}))
        log = logging.getLogger("uvicorn.error")  # It reports every request that closing ended.
        ended = lambda record: not (record.exc_info and isinstance(record.exc_info[1], asyncio.CancelledError))
        log.addFilter(ended)
        self.addCleanup(log.removeFilter, ended)
        self.addAsyncCleanup(sharing.shutdown)

    async def invite(self, channel="one", uses=50, agents=("claude", "codex"), **more):
        res = await self.owner.post(channel + "/invites", json={"uses": uses, "agents": agents, **more})
        res.raise_for_status()
        self.url, code = res.json()["invite"].split("/#")
        return code

    async def client(self, token=None):
        client = httpx.AsyncClient(base_url=self.url, trust_env=False, timeout=30)
        self.addAsyncCleanup(client.aclose)
        if token:
            client.headers["Authorization"] = "Bearer " + token
        return client

    async def member(self, code, name):
        client = await self.client()
        res = await client.post("join", json={"invite": code, "name": name})
        res.raise_for_status()
        client.id, client.token, client.name = res.json()["member_id"], res.json()["token"], name
        client.headers["Authorization"] = "Bearer " + client.token
        return client

    async def say(self, who, text, client_id=None, **more):
        body = dict(text=text, client_id=client_id or os.urandom(8).hex(), **more)
        return await who.post("messages", json=body)

    async def offer(self, who, *names):
        """Brings agents and returns their public IDs."""
        offers = [dict(name=n, label=n.title(), key=os.urandom(16).hex()) for n in names]
        res = await who.post("offers", json={"agents": offers})
        res.raise_for_status()
        ids = {a["key"]: a["id"] for a in res.json()["agents"]}
        return [ids[o["key"]] for o in offers]

    async def allow(self, who, name="claude", channel="one"):
        """The owner lets this member use one of the owner's agents."""
        access = (await who.get("sync")).json()["agent_access"]
        key = next(a["id"] for a in access if a["name"] == name and a["owner_id"] == "owner")
        (await who.post(f"agents/{key}/request")).raise_for_status()
        request = (await self.owner.get(channel)).json()["requests"][0]["id"]
        (await self.owner.post(channel + "/agents/decide", json=dict(id=request, allow=True))).raise_for_status()
        return key

    async def raw(self, data, seconds=3, port=None):
        """Everything the listener answers to these exact bytes, until it closes or stays silent."""
        reader, writer = await asyncio.open_connection("127.0.0.1", port or state.sharing.port)
        answer = b""
        try:
            writer.write(data)
            await writer.drain()
            while part := await asyncio.wait_for(reader.read(65536), seconds):
                answer += part
        except (TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()
        return answer

    async def until(self, check, seconds=8):
        end = time.monotonic() + seconds
        while not (value := check()):
            self.assertLess(time.monotonic(), end, "waited too long")
            await asyncio.sleep(.01)
        return value
