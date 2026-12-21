"""No live terminal is accessed."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wingsdesk.desktop import terminal


class TerminalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.token = 'a' * 32
        self.nonce = b'b' * 32
        self.identity = b'51 $2 %4 123'
        self.info = self.identity + b' 0'
        self.ready = terminal.control_path(self.root, self.token)
        self.ready.touch()
        self.ready.with_suffix('.sessions').write_bytes(self.nonce)
        self.marker = self.ready.with_suffix('.pane')
        self.marker.write_bytes(self.nonce + b' ' + self.identity)
        self.rows = {'codex': {'state': 'active', 'base': 'codex', 'token': self.token}}
        self.replace('live_instances', return_value=self.rows)
        self.replace('desktop_tools', return_value={'tmux': '/test/tmux'})
        self.selected = terminal.target(self.root, 'codex')

    def replace(self, name, **kwargs):
        change = patch.object(terminal, name, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def test_old_ticket_and_queued_stop(self):
        self.marker.write_bytes(b'c' * 32 + b' ' + self.identity)
        with self.assertRaises(ValueError):
            terminal.target(self.root, 'codex')
        self.marker.write_bytes(self.nonce + b' ' + self.identity)
        self.ready.with_suffix('.stop').touch()
        with self.assertRaises(ValueError):
            terminal.target(self.root, 'codex')

    def open(self, *outputs):
        """Whether a window opened, and with which command."""
        self.replace('in_window', side_effect=lambda cmd: (['terminal', *cmd], 0))
        popen = patch.object(terminal.subprocess, 'Popen')
        with popen as window, patch.object(terminal.subprocess, 'run',
                                           side_effect=[SimpleNamespace(stdout=v) for v in outputs]):
            try:
                terminal.open_outside(self.root, self.selected)
            except ValueError:
                window.assert_not_called()
                return None
            return window.call_args.args[0]

    def test_open_terminal(self):
        cmd = self.open(self.info, b'/run/tmux/default\n', self.info)
        self.assertEqual(cmd[-7:], ['/test/tmux', '-u', '-S', '/run/tmux/default', 'attach-session', '-t', '$2'])

    def test_any_program_name_is_shown(self):
        """Updates, versions as names and helper programs change it. The terminal is known by its mark and numbers."""
        self.rows['claude'] = dict(self.rows['codex'], base='claude')
        self.selected = terminal.target(self.root, 'claude')
        self.assertTrue(self.open(self.info, b'/run/tmux/default', self.info))
        self.assertNotIn('pane_current_command', terminal._ID)

    def test_an_ended_or_other_terminal_is_not_shown(self):
        ended = self.identity + b' 1'
        self.assertIsNone(self.open(ended, ended))
        self.assertIsNone(self.open(b'', b''))
        other = b'51 $2 %5 123 0'
        self.assertIsNone(self.open(other, other))

    def test_last_screen(self):
        from wingsdesk.agents.wrapper_unix import _report_stop, last_screen_path
        self.assertEqual(terminal.ended(self.root), [])
        _report_stop(self.root / 'claude_queue.jsonl', 'claude', 'boom')
        path = last_screen_path(self.root, 'claude')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual([(e.name, e.screen) for e in terminal.ended(self.root)], [('claude', 'boom')])
        self.assertTrue((self.root / 'claude_stopped').exists())
        for bad in ('{', '[]', '{"time": "x", "screen": 1}', 'x' * 70000):
            path.write_text(bad)
            self.assertEqual(terminal.ended(self.root), [])
        path.unlink()
        path.symlink_to('/etc/hostname')
        self.assertEqual(terminal.ended(self.root), [])
        terminal.forget_ended(self.root, 'claude')
        terminal.forget_ended(self.root, 'claude')
        self.assertFalse(path.is_symlink())

    def test_native_claude_after_update(self):
        from wingsdesk.agents import claude_command as cc
        versions = self.root.resolve() / 'claude' / 'versions'
        versions.mkdir(parents=True)
        new = versions / '2.1.354'
        new.touch()
        old = str(versions / '2.1.353')
        with patch.object(cc, 'desktop_tools', return_value={'claude': str(new)}), \
                patch.object(cc.sys, 'platform', 'linux'), \
                patch.object(cc.os, 'readlink', return_value=old + ' (deleted)') as read:
            self.assertTrue(cc.is_claude_command('2.1.353', 123))
            read.assert_called_with('/proc/123/exe')
            self.assertFalse(cc.is_claude_command('2.1.354', 123))
        with patch.object(cc, 'desktop_tools', return_value={'claude': str(new)}), \
                patch.object(cc.sys, 'platform', 'darwin'), patch('ctypes.CDLL') as lib:
            def lookup(pid, buf, size):
                buf.value = old.encode()
                return len(buf.value)
            lookup_api = lib.return_value.proc_pidpath
            lookup_api.side_effect = lookup
            self.assertTrue(cc.is_claude_command('2.1.353', 123))
            lookup_api.side_effect = None
            lookup_api.return_value = 0
            self.assertFalse(cc.is_claude_command('2.1.353', 123))

    def test_open_terminal_only_of_the_selected_session(self):
        self.assertIsNone(self.open(self.info, b'/run/tmux/default\n', self.info.replace(b'123', b'124')))
        self.assertIsNone(self.open(self.info, b'\n', self.info))
        # The same name after a stop and a new start.
        self.rows['codex']['token'] = 'd' * 32
        self.assertIsNone(self.open())

    def test_list_leaves_out_what_cannot_be_shown(self):
        self.rows['old'] = {'state': 'active', 'base': 'claude', 'token': 'e' * 32}
        self.assertEqual(terminal.targets(self.root), [self.selected])


if __name__ == '__main__':
    unittest.main()
