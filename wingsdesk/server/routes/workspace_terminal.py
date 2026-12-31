"""An interactive local shell for a desktop user's own workspace copy.

No peer route, arbitrary path or startup command. The workspace sets the
starting directory, not a sandbox: the shell runs as the desktop user.
"""
import asyncio
import codecs
import errno
import hmac
import json
import logging
from datetime import datetime, timezone
import os
import signal
import struct
import sys

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, Request, Depends

from wingsdesk.server import gate, state, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes import workspace_use, sharing
from wingsdesk.server.workspace_live import removed_text, worded

routes = APIRouter()
MAX_SESSIONS = 16
AHEAD = 512 * 1024
_active = {}  # WebSocket -> Opened, once its link is known (None before)


class Opened:
    """A terminal opened through the link of one channel: it closes when that link loses its access."""

    def __init__(self, channel, link):
        self.channel, self.link, self.why = channel, link, ""
        self.loop, self.stop = asyncio.get_running_loop(), asyncio.Event()

    def end(self, why):
        if not self.why:
            self.why = why
            self.loop.call_soon_threadsafe(self.stop.set)


def access_removed(channel, token):
    """For workspaces.access_removed_hooks: the terminals of this link end, those of the same folder in other channels stay."""
    if workspace_use._access is not None:
        workspace_use._access.pairings.invalidate_link(token)
    for opened in list(_active.values()):
        if opened and opened.link == token:
            opened.end(removed_text(channel))


MOVED = "The folder of this workspace moved. Open a new terminal for the new folder."


def folder_moved(channel, token, old, new):
    """For workspaces.folder_moved_hooks (Choose folder… in one channel, or the whole group from its own page): a shell
    started in the old folder must not go on as if it were the workspace. Terminals of other links stay."""
    if workspace_use._access is not None:
        workspace_use._access.pairings.invalidate_link(token)
    for opened in list(_active.values()):
        if opened and opened.link == token:
            opened.end(MOVED)


if access_removed not in workspaces.access_removed_hooks:
    workspaces.access_removed_hooks.append(access_removed)
if folder_moved not in workspaces.folder_moved_hooks:
    workspaces.folder_moved_hooks.append(folder_moved)


def authorized(ws):
    # HTTP middleware does not run on WebSocket upgrades.
    port = state.config.get("server", {}).get("port", 8300)
    token = gate.socket_token(ws)
    return (ws.client and ws.client.host in ("127.0.0.1", "::1")
            and gate.local_socket(ws, port)
            and state.session_token and hmac.compare_digest(token.encode(), state.session_token.encode())
            and gate.has_cookie(ws.cookies, state.desktop_key))


async def ready(fd, writing=False):
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    add = loop.add_writer if writing else loop.add_reader
    remove = loop.remove_writer if writing else loop.remove_reader

    def notify():
        if not future.done():
            future.set_result(None)

    add(fd, notify)
    try:
        await future
    finally:
        remove(fd)


def resize(fd, cols, rows):
    import fcntl
    import termios
    if not all(type(n) is int and 1 <= n <= 1000 for n in (cols, rows)):
        raise ValueError("Invalid terminal size")
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


# Acquire a controlling terminal after setsid, without preexec_fn in the
# multi-threaded server. The isolated interpreter never imports project code.
_START = """import os, sys, fcntl, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
os.fchdir(int(sys.argv[1]))
os.close(int(sys.argv[1]))
os.environ['PWD'] = os.getcwd()
os.execv(sys.argv[2], [sys.argv[2], '-i'])
"""


async def spawn(folder, master, slave):
    import pwd
    shell = pwd.getpwuid(os.getuid()).pw_shell or "/bin/sh"
    env = {k: v for k, v in os.environ.items()
           if k not in ("TMUX", "TMUX_PANE", "OLDPWD") and not k.startswith("WINGSDESK_")}
    env.update(TERM="xterm-256color", COLORTERM="truecolor", SHELL=shell)
    resize(master, 80, 24)
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.path.realpath(folder) != str(folder) or not os.path.samestat(os.fstat(directory), folder.stat()):
            raise OSError("Workspace moved")
        return await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-S", "-c", _START, str(directory), shell,
            stdin=slave, stdout=slave, stderr=slave, pass_fds=(directory,),
            start_new_session=True, env=env)
    finally:
        os.close(directory)


class Session:
    def __init__(self, ws, fd):
        self.ws, self.fd = ws, fd
        self.pending = 0
        self.room = asyncio.Event()
        self.room.set()

    async def output(self):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            await self.room.wait()
            await ready(self.fd)
            try:
                chunk = os.read(self.fd, 32768)
            except BlockingIOError:
                continue
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            text = decoder.decode(chunk, final=not chunk)
            if text:
                self.pending += len(text.encode("utf-16-le")) // 2  # JavaScript string.length
                if self.pending >= AHEAD:
                    self.room.clear()
                await self.ws.send_json({"type": "output", "data": text})
            if not chunk:
                return

    async def receive(self):
        while True:
            raw = await self.ws.receive_text()
            if len(raw) > 1024 * 1024:
                raise ValueError
            msg = json.loads(raw)
            if not isinstance(msg, dict):
                raise ValueError
            kind = msg.get("type")
            if kind == "ack":
                count = msg.get("size")
                if type(count) is not int or not 0 < count <= self.pending:
                    raise ValueError
                self.pending -= count
                if self.pending < AHEAD:
                    self.room.set()
            elif kind == "resize":
                resize(self.fd, msg.get("cols"), msg.get("rows"))
            elif kind == "input" and isinstance(msg.get("data"), str):
                data = memoryview(msg["data"].encode())
                while data:
                    try:
                        data = data[os.write(self.fd, data):]
                    except BlockingIOError:
                        await asyncio.wait_for(ready(self.fd, True), 5)
            else:
                raise ValueError


async def run(ws, folder, opened=None, *, peer=None):
    """`opened`: when its access ends, the shell ends and the terminal says why."""
    master, slave = os.openpty()
    process = None
    tasks = []
    try:
        try:
            os.set_blocking(master, False)
            with CancelScope(shield=True):
                process = await spawn(folder, master, slave)
        finally:
            os.close(slave)
        if peer:
            started = datetime.now(timezone.utc)
        session = Session(ws, master)
        tasks = [asyncio.create_task(session.output()), asyncio.create_task(session.receive())]
        if opened:
            tasks.append(asyncio.create_task(opened.stop.wait()))
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if opened and opened.why:
            raise HTTPException(403, opened.why)
        for task in done:
            task.result()
        code = await asyncio.wait_for(process.wait(), 2)
        await ws.send_json({"type": "exit", "code": code})
    finally:
        if peer and process is not None:
            logging.getLogger(__name__).info("Shared terminal %s", json.dumps({
                "member": peer.name, "member_id": peer.peer, "channel": peer.channel,
                "workspace": peer.project, "workspace_id": peer.workspace,
                "opened": started.isoformat(), "closed": datetime.now(timezone.utc).isoformat(),
            }))
        # A closing WebSocket may cancel us again while the child is being reaped.
        with CancelScope(shield=True):
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if process and process.returncode is None:
                try:
                    group = os.tcgetpgrp(master)
                    if group > 0 and group != os.getpgrp():
                        os.killpg(group, signal.SIGHUP)
                except OSError:
                    pass
            os.close(master)
            if process and process.returncode is None:
                try:
                    await asyncio.wait_for(process.wait(), 0.5)
                except asyncio.TimeoutError:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()


@routes.post("/api/workspace-use/terminal-pair", dependencies=[Depends(sharing.guard)])
async def pair(request: Request, body: workspace_use.Sent):
    if not gate.has_cookie(request.cookies, state.desktop_key):
        raise HTTPException(403, "Local desktop required")
    return await workspace_use.access().pairings.signal(body.get("channel", ""), body.get("member"), body)


@routes.websocket("/api/terminal")
async def workspace_terminal(ws: WebSocket):
    if not authorized(ws):
        await ws.close(code=1008)
        return
    await ws.accept(subprotocol="wingsdesk" if "wingsdesk" in ws.scope.get("subprotocols", []) else None)
    try:
        if os.name != "posix":
            raise HTTPException(400, "The workspace terminal requires Linux or macOS.")
        if len(_active) >= MAX_SESSIONS:
            raise HTTPException(409, "16 terminals are open across your workspaces. Close a terminal tab first.")
        _active[ws] = None
        q = ws.query_params
        channel, key, owner = (q.get(k, "") for k in ("channel", "workspace", "owner"))
        if owner not in ("me", workspace_use.whose(channel)[1]):
            raise HTTPException(403, "Open your own local copy to use a terminal.")
        link = await workspace_use.access().linked(channel, key)
        if await asyncio.to_thread(workspaces.is_off, link):
            raise HTTPException(403, removed_text(channel))
        opened = _active[ws] = Opened(channel, link)
        folder = await asyncio.to_thread(workspaces.root, state.config, link)
        if opened.why:
            raise HTTPException(403, opened.why)
        pairing = q.get("pair")
        if pairing:
            sessions = workspace_use.access().pairings
            sessions.bind(pairing, channel, key, opened)
            try:
                await run(ws, folder, opened, peer=sessions.current(pairing))
            finally:
                sessions.release(pairing, opened)
        else:
            await run(ws, folder, opened)
    except WebSocketDisconnect:
        return
    except (HTTPException, ChangesError, OSError, ValueError, KeyError, asyncio.TimeoutError) as exc:
        text = exc.detail if isinstance(exc, HTTPException) else "Terminal unavailable. Check the workspace folder and reopen it."
        text = worded(ws.query_params.get("channel", ""), text)  # also a sentence of the Gate: with the channel's name
        await ws.send_json({"type": "error", "text": text})
    finally:
        _active.pop(ws, None)
    await ws.close()
