"""Run with the desktop Python. Synthetic records only, no live server."""
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fastapi import FastAPI
from fastapi.testclient import TestClient
from wingsdesk.server import find
from wingsdesk.server.store import MessageStore
from wingsdesk.server.jobs import JobStore


def run():
    with tempfile.TemporaryDirectory() as d:
        chat = MessageStore(str(Path(d)/'messages.jsonl'))
        jobs = JobStore(str(Path(d)/'jobs.json'))
        for n in range(300000):
            chat.add(f'user{n%200}', f'Sensor #{n:06d}', channel=f'group-{n%100}', timestamp=n//10, _bulk=True)
        jobs._jobs = [dict(id=n+1, title=f'Ticket #{n:06d}', channel=f'group-{n%100}',
                          created_at=n//10, created_by='test', messages=[], status='open') for n in range(200000)]
        app = FastAPI()
        find.install(app, lambda request: True, lambda: chat, lambda: jobs)
        with TestClient(app) as client:
            def search(name, count, **body):
                start = time.perf_counter()
                r = client.post('/api/find/'+name, json=body)
                data = r.json()
                assert r.is_success and data['total']['value'] == count, str(data)[:200]
                assert len(data['items']) == min(count, 50)
                print(name, body, count, round(time.perf_counter()-start,3), 'seconds', flush=True)
                return data
            page = search("all", 500000)
            for _ in range(4):
                page = search("all", 500000, cursor=page["next_cursor"])
            for name, term in [('chat','299999'),('jobs','199999')]:
                for _ in range(2):
                    search(name, 1, text=term)
            search('all', 5000, filters={'channel':['group-0']})
            search('all', 500000, text='#', sort=[dict(field='size',dir='asc')])
            search('chat', 100, text=r'Sensor #2999\d{2}$', regex=True)
            search('jobs', 100, text=r'Ticket #1999\d{2}$', regex=True)
            chat.add('test','appended marker',_bulk=True)
            search('chat', 1, text='appended marker')


if __name__ == '__main__':
    run()
