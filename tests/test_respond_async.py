"""A slow answer is fetched later instead of holding one of the page's 6 connections (wingsdesk/server/respond_async.py)."""
import asyncio
import json
import time
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from wingsdesk.server import app, respond_async, security, state

TOKEN = 'held-test'
LATER = {'Prefer': 'respond-async, wait=0.1', 'X-Session-Token': TOKEN}


class RespondAsyncTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        api = FastAPI()
        self.calls = []

        @api.get('/api/fast')
        async def fast():
            return {'fast': True}

        @api.post('/api/slow')
        async def slow(request: Request):
            body = await request.json()
            self.calls.append(body)
            await asyncio.sleep(body.get('seconds', .5))
            if body.get('refuse'):
                raise HTTPException(409, 'refused')
            return {'echo': body, 'query': request.query_params.get('q')}

        @api.get('/api/broken')
        async def broken():
            await asyncio.sleep(.3)
            raise RuntimeError('broken')

        config = {'server': {'port': 8300}}
        self.stack.enter_context(patch.object(app, 'app', api))
        for name, value in {'config': config, 'registry': None, 'session_token': TOKEN}.items():
            self.stack.enter_context(patch.object(state, name, value))
        self.stack.enter_context(patch.dict(respond_async._held, clear=True))
        security._install_security_middleware(TOKEN, config)
        self.client = self.stack.enter_context(TestClient(api, raise_server_exceptions=False))

    def follow(self, response, headers=None):
        """What static/held.js does: ask the address again until the real answer is there."""
        asks = 0
        while response.status_code == 202 and response.headers.get('preference-applied') == 'respond-async':
            asks += 1
            time.sleep(.05)
            response = self.client.get(response.headers['location'], headers=headers or {'X-Session-Token': TOKEN})
        return response, asks

    def test_without_the_header_nothing_changes(self):
        started = time.monotonic()
        response = self.client.post('/api/slow', json={'seconds': .3}, headers={'X-Session-Token': TOKEN})
        self.assertGreaterEqual(time.monotonic() - started, .3)
        self.assertEqual((response.status_code, response.json()['echo']), (200, {'seconds': .3}))

    def test_a_quick_answer_comes_at_once(self):
        response = self.client.get('/api/fast', headers=LATER)
        self.assertEqual((response.status_code, response.json()), (200, {'fast': True}))
        self.assertEqual(respond_async._held, {})

    def test_a_slow_answer_frees_the_connection_and_comes_whole_later(self):
        started = time.monotonic()
        first = self.client.post('/api/slow?q=x', json={'seconds': .6, 'text': 'ä'}, headers=LATER)
        self.assertLess(time.monotonic() - started, .45)
        self.assertEqual(first.status_code, 202)
        self.assertTrue(first.headers['location'].startswith('/api/held/'))
        response, asks = self.follow(first)
        self.assertGreater(asks, 1)
        self.assertEqual((response.status_code, response.json()), (200, {'echo': {'seconds': .6, 'text': 'ä'}, 'query': 'x'}))
        self.assertEqual(self.calls, [{'seconds': .6, 'text': 'ä'}])  # served once, not again for each ask
        self.assertEqual(self.client.get(first.headers['location'], headers={'X-Session-Token': TOKEN}).status_code, 404)

    def test_errors_come_as_they_would_have(self):
        refused, _ = self.follow(self.client.post('/api/slow', json={'seconds': .3, 'refuse': True}, headers=LATER))
        self.assertEqual((refused.status_code, refused.json()), (409, {'detail': 'refused'}))
        broken, _ = self.follow(self.client.get('/api/broken', headers=LATER))
        self.assertEqual(broken.status_code, 500)

    def test_the_answer_needs_the_token_like_the_request(self):
        first = self.client.post('/api/slow', json={'seconds': .3}, headers=LATER)
        self.assertEqual(self.client.get(first.headers['location']).status_code, 403)
        self.assertEqual(self.client.get(first.headers['location'], headers={'X-Session-Token': 'wrong'}).status_code, 403)
        self.assertEqual(self.client.post('/api/slow', json={'seconds': .3}, headers={'Prefer': 'respond-async'}).status_code, 403)
        response, _ = self.follow(first)
        self.assertEqual(response.status_code, 200)

    def test_unknown_addresses_and_the_wait_limit(self):
        self.assertEqual(self.client.get('/api/held/nothing', headers={'X-Session-Token': TOKEN}).status_code, 404)
        started = time.monotonic()
        first = self.client.post('/api/slow', json={'seconds': 2}, headers={**LATER, 'Prefer': 'respond-async, wait=30'})
        self.assertLess(time.monotonic() - started, respond_async.MOST + .5)  # held at most 1 s, whatever it asks
        self.assertEqual(first.status_code, 202)

    def test_many_slow_answers_at_once(self):
        firsts = [self.client.post('/api/slow', json={'seconds': .4, 'n': n}, headers=LATER) for n in range(12)]
        self.assertTrue(all(f.status_code == 202 for f in firsts))
        answers = [self.follow(f)[0].json()['echo']['n'] for f in firsts]
        self.assertEqual(answers, list(range(12)))
        self.assertEqual(respond_async._held, {})

    def test_when_full_it_serves_on_the_connection_as_before(self):
        with patch.object(respond_async, 'LIMIT', 0):
            response = self.client.post('/api/slow', json={'seconds': .3}, headers=LATER)
        self.assertEqual(response.status_code, 200)

    def test_finished_answers_nobody_fetched_are_forgotten(self):
        first = self.client.post('/api/slow', json={'seconds': .2}, headers=LATER)
        time.sleep(.4)
        with patch.object(respond_async, 'KEEP', 0):
            self.client.post('/api/slow', json={'seconds': .2}, headers=LATER)
        self.assertEqual(self.client.get(first.headers['location'], headers={'X-Session-Token': TOKEN}).status_code, 404)


class FakePage:
    def __init__(self):
        self.told = []

    async def send_text(self, text):
        self.told.append(json.loads(text))


class ToldOnItsWebsocketTest(RespondAsyncTest):
    """The page that asked is told on its own websocket when its answer is ready; no other page is."""

    PAGE, OTHER = 'a' * 32, 'b' * 32

    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.dict(respond_async._pages, clear=True))
        self.mine, self.other = FakePage(), FakePage()
        self.assertEqual(respond_async.attach(self.PAGE, self.mine), self.PAGE)
        self.assertEqual(respond_async.attach(self.OTHER, self.other), self.OTHER)

    def wait_told(self, page, seconds=2):
        end = time.monotonic() + seconds
        while not page.told and time.monotonic() < end:
            time.sleep(.01)
        return page.told

    def test_only_the_page_that_asked_is_told_at_once(self):
        first = self.client.post('/api/slow', json={'seconds': .4}, headers={**LATER, 'X-Held-Page': self.PAGE})
        key = first.headers['location'].rsplit('/', 1)[1]
        started = time.monotonic()
        self.assertEqual(self.wait_told(self.mine), [{'type': 'held_ready', 'id': key}])
        self.assertLess(time.monotonic() - started, .45)
        self.assertEqual(self.other.told, [])
        response = self.client.get(first.headers['location'], headers={'X-Session-Token': TOKEN})
        self.assertEqual((response.status_code, response.json()['echo']), (200, {'seconds': .4}))  # ready when told

    def test_no_push_without_a_page_or_for_quick_answers(self):
        self.client.get('/api/fast', headers={**LATER, 'X-Held-Page': self.PAGE})
        first = self.client.post('/api/slow', json={'seconds': .2}, headers=LATER)
        self.follow(first)
        time.sleep(.1)
        self.assertEqual((self.mine.told, self.other.told), ([], []))

    def test_bad_ids_and_closed_pages(self):
        self.assertIsNone(respond_async.attach('../x', FakePage()))
        self.assertIsNone(respond_async.attach(None, FakePage()))
        respond_async.detach(self.PAGE, FakePage())  # another websocket of the same id does not remove it
        self.assertIs(respond_async._pages[self.PAGE], self.mine)
        respond_async.detach(self.PAGE, self.mine)
        first = self.client.post('/api/slow', json={'seconds': .2}, headers={**LATER, 'X-Held-Page': self.PAGE})
        response, _ = self.follow(first)  # the timed asks still find it
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.mine.told, [])


class ClientUsesItTest(unittest.TestCase):
    """The requests that can wait for seconds ask for an answer later; the page loads static/held.js first."""

    def test_slow_requests_use_held_fetch(self):
        from pathlib import Path
        static = Path(__file__).resolve().parent.parent / 'static'
        for name, call in {'workspace-use.js': "'/api/workspace-use' + path", 'help.js': 'url, { headers: headers()',
                           'settings-dialog.js': "'/api/version_check'", 'chat.js': "'/resolve_decision'",
                           'search.js': "'/api/shared/'", 'agent-tools.js': "'/api/agent-tools' + path",
                           'overview.js': "'/api/overview', {"}.items():
            text = (static / name).read_text('utf-8')
            line = next(l for l in text.splitlines() if call in l and 'fetch' in l)
            self.assertIn('Held', line, name)
        self.assertIn('page=${window.Held?.page', (static / 'chat.js').read_text('utf-8'))
        html = (static / 'index.html').read_text('utf-8')
        self.assertLess(html.index('/static/held.js'), html.index('/static/core.js'))


if __name__ == '__main__':
    unittest.main()
