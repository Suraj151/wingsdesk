import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.server import find
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.store import MessageStore


class Find(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.chat = MessageStore(str(root/'history'))
        self.jobs = JobStore(str(root/'jobs'))
        app = FastAPI()
        find.install(app, lambda req: req.headers.get('x-session-token') == 'yes', lambda: self.chat, lambda: self.jobs)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.chat.add('Ana', '🌍 Cat #code', channel='team', timestamp=10, _bulk=True,
                      metadata={'refs':[dict(label='code'),dict(label='code')]})
        self.chat.add('Ben', 'caterpillar', timestamp=10, _bulk=True)
        self.jobs.create('cat','task','team','Ana',created_at=10)
        self.jobs.add_message(1,'Ben','Cat',timestamp=10)
        self.chat.add('Ana', 'not included', msg_type='leave', _bulk=True)

    def query(self, scope='all', status=200, **query):
        response = self.client.post('/api/find/'+scope, json=query, headers={'x-session-token':'yes'})
        self.assertEqual(response.status_code, status, response.text[:150])
        self.assertEqual(response.headers['cache-control'],'no-store')
        return response.json()

    def test_every_match_is_highlighted(self):
        row = {'text': 'cat \U0001F600 cat dog cat', 'item': {}, 'key': 'k'}
        hit = find._hit(row, (0, 3), find.matcher(dict(text='cat')).every)
        self.assertEqual(hit['highlights'], [[0, 3], [7, 10], [15, 18]], 'every match, in UTF-16 units as the page counts')
        long = dict(row, text='x' * 500 + ' cat cat')
        hit = find._hit(long, (501, 504), find.matcher(dict(text='cat', regex=True)).every)
        self.assertEqual([hit['excerpt'][a:b] for a, b in hit['highlights']], ['cat', 'cat'], 'only the matches inside the excerpt')

    def test_options_tags_and_utf16(self):
        self.assertEqual(self.query(text='Cat', word=True)['total']['value'],3)
        self.assertEqual(self.query(text='Cat', case=True)['total']['value'],2)
        result = self.query(text='Cat', word=True, case=True, filters={'channel':['team'],'tag':['code']})
        self.assertEqual(result['facets']['tag'],[dict(value='code',count=1)])
        self.assertEqual(result['items'][0]['highlights'],[[3,6]])
        self.assertEqual(self.query(text='.', word=False)['items'],[])
        self.assertEqual(self.query(filters={'timestamp':{'from':0,'to':10}})['items'],[])
        self.assertEqual(self.query('jobs',filters={'status':['done']})['total']['value'],2)

    @unittest.skipUnless(find.re2, 'google-re2 not installed')
    def test_regex(self):
        self.assertEqual(self.query('jobs',regex=True,text='^cat$',case=True)['total']['value'],1)
        self.assertEqual(self.query(regex=True,text='C.t',word=True)['total']['value'],3)
        self.assertIn('error',self.query(regex=True,text='[',status=400))
        self.assertIn("error",self.query(regex=True,word=True,text="[",status=400))
        self.assertIsNone(find.matcher(dict(regex=True,text='(a+)+$'))('a'*100000+'!'))

    def test_permissions_and_bad_input(self):
        self.assertEqual(self.client.post('/api/find/chat', json={}).status_code,403)
        self.query('other',status=404)
        for query in (dict(cursor='no'),dict(sort=[dict(field='text',dir='asc')]),
                      dict(filters={'channel':[1]}),dict(filters={'timestamp':{'from':5,'to':4}}),
                      dict(case='false'),dict(limit=201),dict(filters={'unknown':[]})):
            self.query(status=400,**query)
        with patch.object(find,'re2',None):
            self.query(regex=True,text='cat',status=400)
            self.assertEqual(len(self.query(text='cat')['items']),4)

    def test_paging_sort_and_ties(self):
        for n in range(112):
            self.chat.add('Ana', 'x'*(1+n%5), timestamp=10, _bulk=True)
        for field in ('timestamp','size','name'):
            for direction in ('asc','desc'):
                query = dict(limit=17,sort=[dict(field=field,dir=direction)])
                keys = []
                while True:
                    page = self.query(**query)
                    keys.extend(h['key'] for h in page['items'])
                    if not page['next_cursor']:
                        break
                    query['cursor'] = page['next_cursor']
                self.assertEqual(len(keys),116)
                self.assertEqual(len(set(keys)),116)
                self.query(**query,text='different',status=400)

    def test_index_append_edit_delete(self):
        for n in range(1000):
            self.chat.add('member'+str(n), f'board-{n}',_bulk=True)
        self.assertEqual(self.query('chat',text='board-999')['total']['value'],1)
        self.assertTrue(self.query('chat',text='board')['facet_more']['sender'])
        m = self.chat.add('Ana','π "delta"',_bulk=True)
        self.assertEqual(self.query('chat',text='"delta"')['total']['value'],1)
        self.chat.update_message(m['id'],{'text':'new value'})
        self.assertFalse(self.query('chat',text='delta')['items'])
        self.assertTrue(self.query('chat',text='new value')['items'])
        self.chat.delete([m['id']])
        self.assertFalse(self.query('chat',text='new value')['items'])

    def test_timeline_reuses_order_and_invalidates(self):
        page = self.query(limit=1)
        with patch.object(find.Index, 'candidates', side_effect=AssertionError('second scan')):
            second = self.query(limit=1, cursor=page['next_cursor'])
            self.assertNotEqual(page['items'], second['items'])
            self.assertEqual(page['facets'], second['facets'])
        m = self.chat.add('Ben', 'newest', timestamp=99, _bulk=True)
        self.assertEqual(self.query(limit=1)['items'][0]['excerpt'], 'newest')
        self.chat.update_message(m['id'], {'text':'revised'})
        self.assertEqual(self.query(limit=1)['items'][0]['excerpt'], 'revised')
        self.chat.delete([m['id']])
        self.assertEqual(self.query(limit=1), page)
        self.jobs.add_message(1,'Ana','reply',timestamp=100)
        self.assertEqual(self.query(limit=1)['total']['value'], 5)

    def test_timeline_matches_streaming(self):
        for scope in ('all', 'jobs', 'chat'):
            for term in ('', 'cat'):
                with patch.object(find.Timeline, 'MAX_ENTRIES', 0):
                    streamed = self.query(scope, text=term, limit=2)
                self.assertEqual(self.query(scope, text=term, limit=2), streamed)

    def test_channel_pages_isolated(self):
        query = dict(filters={'channel':['TEAM']}, limit=1)
        first = self.query(**query)
        self.assertEqual(first['total']['value'], 3)
        with patch.object(find.Index, 'candidates', side_effect=AssertionError('second scan')):
            second = self.query(**query, cursor=first['next_cursor'])
        self.assertEqual(second['items'][0]['channel'], 'team')
        self.query(status=400, filters={'channel':['general']}, limit=1, cursor=first['next_cursor'])
        self.assertEqual(self.query(filters={'channel':['general']})['total']['value'], 1)

    def test_authorized_adapter(self):
        def rows(context):
            yield dict(key='abc',text='open',item={'id':1},channel=['one','two'],name='Example')
        with patch.dict(find._sources,{}):
            find.register('rules',rows,filters={'channel':'keyword'},sorts=('name',),facets=('channel',),default='name')
            self.assertEqual(self.query('rules',filters={'channel':['two']})['total']['value'],1)
            self.assertFalse(self.query('rules',filters={'channel':['other']})['items'])

    def test_probe_and_cancellation(self):
        import threading
        self.assertTrue(self.query(probe=True)['available'])
        cancel = threading.Event()
        def rows(context):
            for n in range(5000):
                if n == 100:
                    cancel.set()
                self.assertLess(n, 300)
                yield dict(key=str(n), text='x', item={}, timestamp=n)
        spec = find.Collection(rows, {}, ('timestamp',), (), 'timestamp')
        with self.assertRaisesRegex(find.Invalid, 'cancelled'):
            find.execute('chat', {}, spec, cancel)


class FindOwnThread(unittest.TestCase):
    def test_answers_while_default_executor_is_saturated(self):
        import asyncio, os, threading, time
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        chat, jobs = MessageStore(str(Path(temp.name)/'history')), JobStore(str(Path(temp.name)/'jobs'))
        chat.add('Ana', 'hello', timestamp=10, _bulk=True)
        app = FastAPI()
        find.install(app, lambda req: True, lambda: chat, lambda: jobs)
        release, busy = threading.Event(), []

        @app.post('/busy')
        async def fill():  # as at startup: more slow to_thread jobs than the shared executor has threads
            workers = min(32, (os.cpu_count() or 1) + 4)
            busy.extend(asyncio.create_task(asyncio.to_thread(release.wait, 30)) for _ in range(workers * 2))
            await asyncio.sleep(.2)
            return {}

        with TestClient(app) as client:
            try:
                client.post('/busy')
                start = time.monotonic()
                response = client.post('/api/find/all', json={})
                took = time.monotonic() - start
            finally:
                release.set()
        self.assertEqual(response.status_code, 200, response.text[:150])
        self.assertEqual(response.json()['total']['value'], 1)
        self.assertLess(took, 1)
