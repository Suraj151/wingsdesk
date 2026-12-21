import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.server import find, find_lists, state, workspaces
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.store import MessageStore


class FakeSessions:
    def __init__(self, rows):
        self.rows = rows

    def list_all(self, channel=None):
        return [dict(s) for s in self.rows if not channel or s['channel'] == channel]


class FindLists(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        app = FastAPI()
        find.install(app, lambda req: req.headers.get('x-session-token') == 'yes',
                     lambda: MessageStore(str(root/'history')), lambda: JobStore(str(root/'jobs')))
        find_lists.install()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        rules = RuleStore(str(root/'rules.json'))
        rules.propose('Run the Tests before a push', 'suraj', active=True)          # every channel
        rules.propose('Use plain words in the UI', 'claude', channel='design')
        rules.propose('tests stay tough', 'codex', channels=['team', 'design'])
        rules.propose('Nowhere at all', 'codex', channels=[])
        sessions = FakeSessions([
            dict(id=1, template_name='Code review', goal='Check the find bar', channel='general', state='active',
                 started_by='suraj', started_at=100, updated_at=120),
            dict(id=2, template_name='Design talk', goal='Rules page layout', channel='design', state='complete',
                 output_message_id=7, started_by='claude', started_at=200, updated_at=250, setup={'origin': 'general'}),
            dict(id=3, template_name='Hosted elsewhere', goal='secret review', channel='hosted', state='active',
                 started_by='x', started_at=300),
            dict(id=4, template_name='Removed result', goal='gone review', channel='general', state='complete',
                 output_message_id=8, removed=True, started_by='x', started_at=300),
            dict(id=5, template_name='Ended without result', goal='stopped review', channel='general', state='ended',
                 started_by='x', started_at=300),
            dict(id=6, template_name='Planning', goal='Next steps', result_name='My plan', channel='design',
                 state='complete', output_message_id=9, started_by='suraj', started_at=50),
        ])
        config = {'server': {'data_dir': str(root)}}
        patches = [patch.object(state, 'rules', rules), patch.object(state, 'session_store', sessions),
                   patch.object(state, 'config', config),
                   patch.object(state, 'room_settings', {'channels': ['general', 'design', 'hosted', 'empty']}),
                   patch.object(state, 'sharing', type('S', (), {'rooms': {'hosted': 'room1'}})())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        workspaces.local(config, 'general', 'helloworldapp')
        workspaces.local(config, 'design', 'Mockups')
        with patch.object(state, 'sharing', None):
            workspaces.local(config, 'hosted', 'hostsecret')   # a catalog row that the host's list owns

    def query(self, name, status=200, **body):
        r = self.client.post('/api/find/' + name, json=body, headers={'x-session-token': 'yes'})
        self.assertEqual(r.status_code, status, r.text[:200])
        return r.json()

    def titles(self, name, **body):
        return sorted(i['title'] for i in self.query(name, **body)['items'])

    def test_local_desktop_only(self):
        r = self.client.post('/api/find/rules', json={'text': ''}, headers={'x-session-token': 'no'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.query('rules', probe=True)['available'], True)

    def test_rules_channels_and_visibility(self):
        self.assertEqual(self.query('rules', text='')['total']['value'], 4)
        # In #design: the rule for all channels, its own two; the empty list holds nowhere.
        self.assertEqual(self.titles('rules', context={'channel': 'design'}),
                         ['Run the Tests before a push', 'Use plain words in the UI', 'tests stay tough'])
        self.assertEqual(self.titles('rules', context={'channel': 'general'}), ['Run the Tests before a push'])
        hit = self.query('rules', text='push')['items'][0]
        self.assertEqual(hit['channels'], ['*'])
        self.assertEqual(hit['key'], 'rule:1')
        facets = {f['value']: f['count'] for f in self.query('rules')['facets']['channel']}
        self.assertEqual(facets, {'*': 1, 'design': 2, 'team': 1})
        self.assertEqual(self.titles('rules', filters={'author': ['codex']}), ['Nowhere at all', 'tests stay tough'])
        self.assertEqual(self.titles('rules', filters={'status': ['active']}), ['Run the Tests before a push'])

    def test_rules_case_word_regex(self):
        self.assertEqual(self.query('rules', text='tests')['total']['value'], 2)
        self.assertEqual(self.titles('rules', text='Tests', case=True), ['Run the Tests before a push'])
        self.assertEqual(self.query('rules', text='test', word=True)['total']['value'], 0)
        if find.re2 is not None:
            self.assertEqual(self.titles('rules', text='^(use|nowhere)', regex=True), ['Nowhere at all', 'Use plain words in the UI'])
            self.query('rules', 400, text='(', regex=True)
        hit = self.query('rules', text='plain')['items'][0]
        self.assertEqual(hit['excerpt'][hit['highlights'][0][0]:hit['highlights'][0][1]], 'plain')

    def test_sessions(self):
        # As the list shows them: running ones and results. Not removed or ended ones, not a channel someone else hosts.
        self.assertEqual(self.titles('sessions'), ['Code review', 'My plan', 'Rules page layout'])
        for hidden in ('secret', 'gone', 'stopped'):
            self.assertEqual(self.query('sessions', text=hidden)['total']['value'], 0, hidden)
        self.assertEqual(self.titles('sessions', text='find bar'), ['Code review'])
        # A result is listed in its channel and in the one it was started from.
        self.assertEqual(self.titles('sessions', context={'channel': 'general'}), ['Code review', 'Rules page layout'])
        self.assertEqual(self.titles('sessions', context={'channel': 'design'}), ['My plan', 'Rules page layout'])
        self.assertEqual(self.titles('sessions', filters={'status': ['complete']}), ['My plan', 'Rules page layout'])
        self.assertEqual(self.titles('sessions', filters={'timestamp': {'from': 150}}), ['Rules page layout'])
        self.assertEqual(self.titles('sessions', text='planning'), ['My plan'])   # the template's name is searched too
        self.assertEqual(self.query('sessions', text='REVIEW', case=True)['total']['value'], 0)
        self.assertEqual(self.query('sessions', text='review', word=True)['total']['value'], 1)
        self.assertEqual(self.query('sessions', text='revie', word=True)['total']['value'], 0)
        if find.re2 is not None:
            self.assertEqual(self.titles('sessions', text=r'^(code|my)\b', regex=True), ['Code review', 'My plan'])
        items = self.query('sessions', sort=[{'field': 'timestamp', 'dir': 'asc'}])['items']
        self.assertEqual([i['id'] for i in items], [6, 1, 2])
        self.assertEqual([i['result'] for i in items], [True, False, True])

    def test_workspaces(self):
        self.assertEqual(self.titles('workspaces'), ['Mockups', 'helloworldapp'])
        self.assertEqual(self.query('workspaces', text='hostsecret')['total']['value'], 0)
        self.assertEqual(self.titles('workspaces', text='mock'), ['Mockups'])
        self.assertEqual(self.titles('workspaces', text='Mock', case=True), ['Mockups'])
        self.assertEqual(self.query('workspaces', text='mock', case=True)['total']['value'], 0)
        self.assertEqual(self.query('workspaces', text='hello', word=True)['total']['value'], 0)
        self.assertEqual(self.titles('workspaces', context={'channel': 'general'}), ['helloworldapp'])
        self.assertEqual(self.titles('workspaces', filters={'channel': ['design']}), ['Mockups'])
        item = self.query('workspaces', text='hello')['items'][0]
        self.assertEqual((item['channel'], item['linked']), ('general', False))
        self.assertNotIn('link_id', item)   # the token that leads to the folder stays out of the answer
        if find.re2 is not None:
            self.assertEqual(self.titles('workspaces', text='^h.*app$', regex=True), ['helloworldapp'])

    def test_bad_requests(self):
        self.query('sessions', 400, sort=[{'field': 'size', 'dir': 'asc'}])
        self.query('workspaces', 400, filters={'timestamp': 'x'})
        self.query('nothing', 404)


if __name__ == '__main__':
    unittest.main()
