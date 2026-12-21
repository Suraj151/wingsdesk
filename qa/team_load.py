"""50 local HTTP participants, a slow reader, a restart and idempotent retries."""
import asyncio
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


async def run(folder):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    child = None

    async def start():
        nonlocal child
        child = subprocess.Popen([sys.executable, '-B', 'team_host.py', '--data-dir', str(folder),
                                  '--port', str(port)], cwd=ROOT)
        for _ in range(150):
            if child.poll() is not None:
                raise RuntimeError('Team host exited')
            try:
                if (await client.get('/info')).is_success:
                    return
            except httpx.ConnectError:
                pass
            await asyncio.sleep(.05)
        raise TimeoutError('Team host startup')

    def stop():
        if child and child.poll() is None:
            child.terminate()
            child.wait(10)

    async def call(token, path, data=None):
        response = await client.request('GET' if data is None else 'POST', path,
                                        headers={'Authorization': 'Bearer ' + token} if token else {}, json=data)
        return response.raise_for_status().json()

    async def join(i):
        invite = await call(owner, '/invites', {})
        return (await call('', '/join', {'invite':invite['invite'], 'name':f'Participant {i}'}))['token']

    async def burst(n):
        start_time = time.perf_counter()
        async def post(i, token):
            answer = await call(token, '/messages', {'client_id':str(n), 'text':f'Round {n} from {i}'})
            return answer['id'], time.perf_counter() - start_time
        results = await asyncio.gather(*(post(i, token) for i, token in enumerate(tokens)))
        times = sorted(ms for _, ms in results)
        print(f'50 sends p95={times[47]*1000:.0f}ms max={times[-1]*1000:.0f}ms', flush=True)
        return {mid for mid, _ in results}

    async def catch_up(i, token):
        since = 0
        ids = []
        while True:
            if i == 1:
                await asyncio.sleep(.3)
            page = await call(token, f'/sync?since={since}')
            assert len(page['members']) == 50
            ids.extend(m['id'] for m in page['messages'])
            if not page['more']:
                assert ids == sorted(expected), (i, len(ids))
                return
            since = ids[-1]

    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=15,
                                 limits=httpx.Limits(max_connections=130, max_keepalive_connections=110)) as client:
        try:
            await start()
            owner = (folder/'owner.key').read_text().strip()
            tokens = [owner, *await asyncio.gather(*(join(i) for i in range(49)))]
            expected = set()
            for n in range(3):
                readers = asyncio.gather(*(call(t, f'/sync?since={max(expected, default=0)}&wait=4') for t in tokens))
                await asyncio.sleep(.25)
                expected.update(await burst(n))
                assert all(page['messages'] for page in await readers)
            assert len(expected) == 150
            stop()
            await start()
            assert await burst(2) <= expected
            await asyncio.gather(*(catch_up(i,t) for i,t in enumerate(tokens)))
            print('PASS: 50 members, 150 messages, restart, 50 retries, all histories identical')
        finally:
            stop()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(run(Path(tmp)))
