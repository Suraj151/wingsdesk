"""No live terminal is accessed."""
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wingsdesk.desktop import peek


class PeekTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.token = 'a' * 32
        self.nonce = b'b' * 32
        self.identity = b'51 $2 %4 123'
        self.info = self.identity + b' codex 0 0'
        self.ready = peek.control_path(self.root, self.token)
        self.ready.touch()
        self.ready.with_suffix('.sessions').write_bytes(self.nonce)
        self.marker = self.ready.with_suffix('.pane')
        self.marker.write_bytes(self.nonce + b' ' + self.identity)
        self.rows = {'codex': {'state': 'active', 'base': 'codex', 'token': self.token}}
        self.replace('live_instances', return_value=self.rows)
        self.replace('desktop_tools', return_value={'tmux': '/test/tmux'})
        self.selected = peek.target(self.root, 'codex')

    def replace(self, name, **kwargs):
        change = patch.object(peek, name, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def test_pathological_output(self):
        self.assertIn("too large", peek.masked(b"!" * 300000))
        self.assertEqual(peek.masked(b"!" * 10000), "[Long line hidden]")
        self.assertLessEqual(len(peek.masked(b"ok\n" * 50000).splitlines()), 500)
        self.assertIn("Private key", peek.masked(b"PRIVATE KEY\n" + b"ok\n" * 600))

    def test_private_capture(self):
        outputs = [self.info, b'hello\nAuthorization: Bearer secretvalue\nhttps://example/#code\n', self.info]
        with patch.object(peek.subprocess, 'run',
                          side_effect=[SimpleNamespace(stdout=v) for v in outputs]) as run:
            text = peek.capture(self.root, self.selected)
            self.assertEqual(text, 'hello\n[Sensitive line hidden]\n[Sensitive line hidden]')
            self.assertEqual([c.args[0][1] for c in run.call_args_list],
                             ['display-message', 'capture-pane', 'display-message'])
            self.assertEqual(run.call_args_list[1].args[0][-1], '%4')

    def test_replaced_pane(self):
        outputs = [self.info, b'private', self.info.replace(b'123', b'124')]
        with patch.object(peek.subprocess, 'run',
                          side_effect=[SimpleNamespace(stdout=v) for v in outputs]):
            with self.assertRaises(ValueError):
                peek.capture(self.root, self.selected)

    def test_old_ticket_and_queued_stop(self):
        self.marker.write_bytes(b'c' * 32 + b' ' + self.identity)
        with self.assertRaises(ValueError):
            peek.target(self.root, 'codex')
        self.marker.write_bytes(self.nonce + b' ' + self.identity)
        self.ready.with_suffix('.stop').touch()
        with self.assertRaises(ValueError):
            peek.target(self.root, 'codex')

    def open(self, *outputs):
        """Whether a window opened, and with which command."""
        self.replace('in_window', side_effect=lambda cmd: (['terminal', *cmd], 0))
        popen = patch.object(peek.subprocess, 'Popen')
        with popen as window, patch.object(peek.subprocess, 'run',
                                           side_effect=[SimpleNamespace(stdout=v) for v in outputs]):
            try:
                peek.open_terminal(self.root, self.selected)
            except ValueError:
                window.assert_not_called()
                return None
            return window.call_args.args[0]

    def test_open_terminal(self):
        cmd = self.open(self.info, b'/run/tmux/default\n', self.info)
        self.assertEqual(cmd[-6:], ['/test/tmux', '-S', '/run/tmux/default', 'attach-session', '-t', '$2'])
        scrolled = self.info[:-1] + b'1'
        self.assertTrue(self.open(scrolled, b'/run/tmux/default\n', scrolled))

    def test_open_terminal_only_of_the_selected_session(self):
        self.assertIsNone(self.open(self.info, b'/run/tmux/default\n', self.info.replace(b'123', b'124')))
        self.assertIsNone(self.open(self.info, b'\n', self.info))
        # The same name after a stop and a new start.
        self.rows['codex']['token'] = 'd' * 32
        self.assertIsNone(self.open())

    def test_rate_limit(self):
        capture = self.replace('capture', return_value='safe')
        with patch.object(peek, '_next', 0):
            self.assertEqual(peek.snapshot(self.root, self.selected), 'safe')
            self.assertIn('Wait', peek.snapshot(self.root, self.selected))
        capture.assert_called_once()

    @unittest.skipUnless(os.environ.get("AGENTCHATTR_TEST_APP") == "1", "Qt opt-in")
    def test_dialog(self):
        from qtpy import QtWidgets as W
        app = W.QApplication.instance() or W.QApplication([])
        ui = SimpleNamespace(data_dir=self.root)
        ids = []

        def read(*args):
            ids.append(threading.get_ident())
            return 'safe'

        self.replace('snapshot', side_effect=read)
        def registry(*args):
            ids.append(threading.get_ident())
            return self.rows
        self.replace('live_instances', side_effect=registry)
        dialog = peek.show_peek(ui, None)
        try:
            self.assertIs(peek.show_peek(ui, None), dialog)
            view = dialog.findChild(W.QPlainTextEdit)
            end = time.monotonic() + 2
            while view.toPlainText() != 'safe' and time.monotonic() < end:
                app.processEvents()
                time.sleep(.01)
            self.assertEqual(view.toPlainText(), 'safe')
            self.assertTrue(view.isReadOnly())
            self.assertLessEqual(dialog.width(), dialog.screen().availableGeometry().width())
            self.assertEqual(len(ids), 2)
            self.assertNotIn(threading.get_ident(), ids)
            live = next(b for b in dialog.findChildren(W.QPushButton) if b.text() == 'Open terminal')
            while not live.isEnabled() and time.monotonic() < end:
                app.processEvents()
                time.sleep(.01)
            opened = self.replace('open_terminal')
            live.click()
            opened.assert_called_once_with(self.root, self.selected)
        finally:
            dialog.reject()
        self.assertIsNone(ui._peek_dialog)
