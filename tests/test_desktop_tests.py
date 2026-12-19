import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wingsdesk.desktop import test_runs as dt


@unittest.skipUnless(os.name == "posix", "Process group cleanup requires POSIX")
class LocalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ui = SimpleNamespace(data_dir=self.root, server_url="http://127.0.0.1:8300")
        self.config = dict(server=dict(data_dir=str(self.root)), agents={"example": dict(cwd=str(self.root))})
        config = patch.object(dt, "load_config", return_value=self.config)
        config.start()
        self.addCleanup(config.stop)
        self.runner = dt.Runner(self.ui)
        self.addCleanup(self.runner.close)
        (self.root / "tests").mkdir()

    def fixture(self, code):
        (self.root / "tests" / "test_example.py").write_text(code + "\nimport unittest\nclass Case(unittest.TestCase):\n    def test_smoke(self): pass\n")
        return dt.discover(self.root)[0]

    def wait(self, check):
        deadline = time.monotonic() + 10
        while not check() and time.monotonic() < deadline:
            time.sleep(.03)
        self.assertTrue(check(), self.runner.snapshot()[-1][1])

    def test_display_handles_long_lines_and_many_lines(self):
        self.assertEqual(dt._display_log(b"normal\n"), "normal\n")
        self.assertLessEqual(len(dt._display_log(b"a" * dt.LOG_BYTES)), 2049)
        tail = dt._display_log(b"old\n" * 9000 + b"latest")
        self.assertTrue(tail.endswith("latest"))
        self.assertLessEqual(len(tail.splitlines()), 1001)

    def test_fifo_rerun_and_log_bound(self):
        script = self.fixture("print('A' * 100000)\nprint('last line')")
        jobs = [self.runner.enqueue(script) for _ in range(2)]
        self.wait(lambda: jobs[-1].state == "Passed")
        for job in jobs:
            self.assertEqual(job.state, "Passed")
            self.assertEqual(len(job.log), dt.LOG_BYTES)
            self.assertIn(b"last line", job.log)

    def test_cancel_queue_and_process_group(self):
        script = self.fixture("""import subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', "import time; time.sleep(1); open('unexpected', 'w').close()"])
print('waiting')
time.sleep(20)
""")
        running = self.runner.enqueue(script)
        pending = self.runner.enqueue(script)
        self.wait(lambda: b"waiting" in running.log)
        self.assertEqual(pending.state, "Queued")
        self.runner.cancel(pending)
        self.runner.close()
        self.assertEqual([running.state, pending.state], ["Cancelled", "Cancelled"])
        time.sleep(1.1)
        self.assertFalse((self.root / "unexpected").exists())
        with self.assertRaises(ValueError):
            self.runner.enqueue(script)

    def test_script_change_or_folder_removal_prevents_launch(self):
        package = self.root / "package.json"
        package.write_text(json.dumps({"scripts": {"test:unit": "echo test", "build": "no",
                                                    "pretest": "no", "test;no": "no"}}))
        with patch.object(dt.shutil, "which", return_value="/usr/bin/npm"), \
                patch.object(dt.subprocess, "Popen") as popen:
            scripts = dt.discover(self.root)
            self.assertEqual(len(scripts), 1)
            self.assertIn("--ignore-scripts", scripts[0].argv)
            self.assertIn("echo test", scripts[0].description())
            package.write_text('{"scripts":{"test:unit":"unexpected"}}')
            job = self.runner.enqueue(scripts[0])
            self.wait(lambda: job.state.startswith("Project changed"))
            self.config["agents"].clear()
            job = self.runner.enqueue(dt.discover(self.root)[0])
            self.wait(lambda: job.state.startswith("Project changed"))
            popen.assert_not_called()

    def test_failure(self):
        job = self.runner.enqueue(self.fixture("raise AssertionError('fixture')"))
        self.wait(lambda: job.state.startswith("Failed"))
        self.assertIn(b"AssertionError", job.log)

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_dialog_confirmation(self):
        try:
            import qtpy
        except ImportError:
            self.skipTest("Qt unavailable")
        self.fixture("print('fixture')")
        code = """
import time, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from qtpy import QtWidgets as W
from wingsdesk.desktop import test_runs as dt
app = W.QApplication([])
folder = Path(sys.argv[1])
ui = SimpleNamespace()
with patch.object(dt, 'projects', return_value=[folder]):
    dt.show_tests(ui, None)
    dialog = ui._tests_dialog
    assert dialog.width() <= dialog.screen().availableGeometry().width()
    def wait(check):
        end = time.monotonic() + 8
        while not check() and time.monotonic() < end:
            app.processEvents()
            time.sleep(.02)
        assert check()
    wait(dialog.start.isEnabled)
    with patch.object(W.QMessageBox, 'exec', return_value=W.QMessageBox.StandardButton.Cancel):
        dialog.start.click()
        assert not dialog.runner.jobs
    with patch.object(W.QMessageBox, 'exec', return_value=W.QMessageBox.StandardButton.Yes):
        dialog.start.click()
        wait(dialog.rerun.isEnabled)
        assert 'fixture' in dialog.log.toPlainText()
        dialog.rerun.click()
        wait(dialog.rerun.isEnabled)
        assert len(dialog.runner.jobs) == 2
    dialog.hide()
    assert not dialog.timer.isActive()
    dialog.shutdown()
"""
        subprocess.run([sys.executable, "-B", "-c", code, str(self.root)],
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_API="pyside6", HOME=str(self.root)),
                       cwd=dt.ROOT, check=True, timeout=25)
