"""Channel boundaries for concurrent guided sessions, using real local stores."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest

from tests.test_session_choices import setup_session, ask
from wingsdesk.server.session_store import SessionStore


class SessionChannels(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store, self.messages, self.engine, self.trigger, self.pending = setup_session(self.root, stack)
        self.first = self.store.get_active('general')['id']

    def start(self, channel='checkout'):
        return self.engine.start_session('test', channel, {'asker': 'claude', 'finisher': 'codex'},
                                         'Ben', 'Review payment retry')

    def test_same_agents_separate_channels(self):
        second = self.start()['id']
        self.messages.add('claude', 'A', channel='general')
        self.messages.add('claude', 'B', channel='checkout')
        self.assertEqual(len(self.pending), 2)
        self.pending.pop()()
        self.assertEqual(self.store.get(self.first)['current_turn'], 0)
        self.assertEqual(self.store.get(second)['current_turn'], 1)
        sent = self.trigger.trigger_sync.call_args.kwargs
        self.assertEqual(sent['channel'], 'checkout')
        self.assertIn('Review payment retry', sent['prompt'])
        self.pending.pop()()
        sent = self.trigger.trigger_sync.call_args.kwargs
        self.assertEqual(sent['channel'], 'general')
        self.assertNotIn('Review payment retry', sent['prompt'])

    def test_a_turn_of_a_removed_agent_pauses_and_says_so(self):
        from unittest.mock import patch
        from wingsdesk.server import channel_agents
        second, out = self.start()['id'], {('checkout', 'claude'), ('general', 'codex')}
        with patch.object(channel_agents, 'allowed', lambda channel, name: (channel, name) not in out):
            asked = self.trigger.trigger_sync.call_count
            self.engine.settle()
            self.engine.settle()  # said once
            self.assertEqual((self.store.get(second)['state'], self.store.get(self.first)['state']), ('paused', 'waiting'))
            self.assertEqual([m['text'][:22] for m in self.messages.get_recent(9, channel='checkout')].count('The session is paused:'), 1)
            self.messages.add('claude', 'A', channel='general')  # now it is the turn of one that left before
            self.pending.pop()()
            self.assertEqual(self.store.get(self.first)['state'], 'paused')
            self.assertEqual(self.trigger.trigger_sync.call_count, asked)
            out.clear()
            self.engine.control(self.first, 'continue')
            self.engine.control(self.first, 'ask')
            self.assertEqual(self.store.get(self.first)['state'], 'waiting')
            self.assertEqual(self.trigger.trigger_sync.call_args.args[0], 'codex')

    def test_decision_in_one_channel_does_not_block_another(self):
        second = self.start()['id']
        question = ask(self.messages)
        self.messages.add('claude', 'done', channel='checkout')
        self.pending.pop()()
        self.assertEqual(self.store.get(second)['current_turn'], 1)
        self.assertEqual(self.store.get(self.first)['choice_message_id'], question['id'])

    def test_paused_slot_stays_reserved(self):
        self.store.pause(self.first)
        self.assertIsNone(self.start('general'))
        self.assertIsNotNone(self.start())
        self.assertEqual(self.store.get(self.first)['state'], 'paused')
        self.assertEqual(self.trigger.trigger_sync.call_count, 2)

    def test_rename_while_turn_queued(self):
        self.start()
        self.messages.add('claude', 'reviewed', channel='checkout')
        self.store.rename_channel('checkout', 'payments')
        self.pending.pop()()
        self.assertIsNone(self.engine.get_active('checkout'))
        self.assertEqual(self.trigger.trigger_sync.call_args.kwargs['channel'], 'payments')
        self.messages.add('codex', 'old channel', channel='checkout')
        self.assertFalse(self.pending)

    def test_old_callback_cannot_advance_replacement(self):
        self.messages.add('claude', 'old response')
        self.engine.end_session(self.first)
        new = self.start('general')
        self.pending.pop()()
        self.assertEqual(self.store.get(new['id'])['current_turn'], 0)
        self.assertEqual(self.trigger.trigger_sync.call_count, 2)

    def test_result_remains_linked_after_next_run_and_reload(self):
        self.messages.add('claude', 'review')
        self.pending.pop()()
        result = self.messages.add('codex', 'final')
        self.pending.pop()()
        self.assertEqual(self.engine.get_active('general')['state'], 'review')
        self.engine.control(self.first, 'accept')
        self.assertIsNone(self.engine.get_active('general'))
        new = self.start('general')
        restored = SessionStore(str(self.root / 'session_runs.json'))
        self.assertEqual(restored.get(self.first)['output_message_id'], result['id'])
        self.assertEqual(restored.get_active('general')['id'], new['id'])
        self.assertEqual(len(restored.list_all('general')), 2)

    def test_reply_to_previous_session_does_not_finish_new_turn(self):
        old = self.messages.add('Ben', 'First request')
        self.engine.end_session(self.first)
        new = self.start('general')
        self.messages.add('claude', 'Late reply', reply_to=old['id'])
        for callback in list(self.pending):
            callback()
        self.assertEqual(self.store.get(new['id'])['current_turn'], 0)
