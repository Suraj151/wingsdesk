import unittest
from unittest.mock import AsyncMock, patch

from wingsdesk.server.channel_activity import Activity


class AfterReply(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1000
        self.a = Activity(AsyncMock(), lambda: self.now)

    def tearDown(self):
        if self.a.timer:
            self.a.timer.cancel()

    def reply(self, channel='general'):
        self.a.queued('a', channel)
        self.a.replied('a', channel)
        self.assertFalse(self.a.rows)

    async def test_work_resumes_until_idle(self):
        self.reply()
        self.now += 3
        self.a.heartbeat('a', True)
        self.assertFalse(self.a.rows)
        self.now += 3
        self.a.heartbeat('a', True, 'tool:edit')
        self.assertEqual(self.a.rows['a']['activity'], 'tool:edit')
        self.a.heartbeat('a', False)
        self.assertFalse(self.a.rows)
        self.assertFalse(self.a.resumed)

    async def test_cancel(self):
        for event in (lambda: self.a.delete_channel('general'), lambda: self.a.finish('a'),
                      lambda: self.a.heartbeat('a', False), lambda: self.a.expire(set()),
                      lambda: self.a.overview([dict(name='a', state='offline')])):
            self.reply()
            event()
            self.now += 6
            self.a.heartbeat('a', True)
            self.assertFalse(self.a.rows)
        self.reply()
        self.now += 13
        self.a.heartbeat('a', True)
        self.assertFalse(self.a.rows)

    async def test_new_work_and_overlap(self):
        self.reply()
        self.a.queued('a', 'two')
        self.a.queued('a', 'three')
        self.a.replied('a', 'three')
        self.now += 6
        self.a.heartbeat('a', True)
        self.assertEqual(self.a.rows['a']['channel'], 'two')
        self.assertNotIn('also', self.a.rows['a'])
        self.assertFalse(self.a.answered)
        self.a.replied('a', 'two')
        self.a.rename_channel('two', 'four')
        self.now += 6
        self.a.heartbeat('a', True)
        self.assertEqual(self.a.rows['a']['channel'], 'four')
        self.a.queued('a', 'five')
        self.assertNotIn('also', self.a.rows['a'])

    async def test_team_and_transition(self):
        self.reply('shared-abc')
        self.assertFalse(self.a.answered)
        self.reply()
        self.now += 6
        with patch('wingsdesk.server.mcp_bridge.shared_destination', return_value=True):
            self.a.heartbeat('a', True)
            self.assertFalse(self.a.rows)
