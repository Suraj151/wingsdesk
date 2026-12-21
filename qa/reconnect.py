"""Keep one SDK session alive across a real WingsDesk outage on isolated ports."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wingsdesk.agents.relay import McpIdentityProxy


async def check(root):
    sockets = [socket.socket() for _ in range(3)]
    for sock in sockets:
        sock.bind(('127.0.0.1', 0))
    web, http, sse = [str(sock.getsockname()[1]) for sock in sockets]
    for sock in sockets:
        sock.close()
    url = 'http://127.0.0.1:' + web
    server = proxy = None

    async def start():
        nonlocal server
        server = subprocess.Popen(
            [sys.executable, '-B', 'run.py', '--port', web, '--mcp-http-port', http,
             '--mcp-sse-port', sse, '--data-dir', str(root/'data'), '--upload-dir', str(root/'uploads')],
            cwd=ROOT, env=dict(os.environ, HOME=str(root), WINGSDESK_SKIP_TOOL_CHECK='1', WINGSDESK_NEARBY='off'),
            stdout=subprocess.DEVNULL)
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(180):
                if server.poll() is not None:
                    raise RuntimeError('test server exited')
                try:
                    if (await client.get(url + '/')).status_code in (200, 403):
                        return
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(.1)
        raise TimeoutError('startup')

    def stop():
        if server and server.poll() is None:
            server.terminate()
            server.wait(10)

    try:
        await start()
        async with httpx.AsyncClient(trust_env=False) as client:
            reg = (await client.post(url+'/api/register', json={'base':'claude'})).raise_for_status().json()
        proxy = McpIdentityProxy('http://127.0.0.1:'+http, '/mcp', reg['name'], reg['token'],
                                 require_auth=True, resilient_http=True)
        proxy.start()
        headers = {'Authorization':'Bearer '+reg['token'], 'Mcp-Session-Id':'stale'}
        async with httpx.AsyncClient(headers=headers, trust_env=False) as client:
            async with streamable_http_client(proxy.url+'/mcp', http_client=client) as (rx, tx, session_id):
                async with ClientSession(rx, tx) as session:
                    await session.initialize()
                    assert not session_id()
                    assert (await session.list_tools()).tools
                    stop()
                    proxy.retry_seconds = .2
                    offline = await session.call_tool('chat_who', {})
                    assert offline.isError and 'offline' in offline.content[0].text
                    proxy.retry_seconds = 15
                    send = asyncio.create_task(session.call_tool('chat_send', {
                        'sender':'claude', 'message':'restart-test-marker', 'channel':'general'}))
                    await asyncio.sleep(.5)
                    assert not send.done()
                    await start()
                    sent = await send
                    assert 'Sent' in sent.content[0].text, sent
                    read = await session.call_tool('chat_resync', {'channel':'general'})
                    assert read.content[0].text.count('restart-test-marker') == 1, read
                    print('PASS: same client, offline tool error, restart, one delivered message')
    finally:
        if proxy:
            proxy.stop()
        stop()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(Path(tmp)))
