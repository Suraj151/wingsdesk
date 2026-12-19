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
        self.info = self.identity + b' codex 0 0'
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
        scrolled = self.info[:-1] + b'1'
        self.assertTrue(self.open(scrolled, b'/run/tmux/default\n', scrolled))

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
