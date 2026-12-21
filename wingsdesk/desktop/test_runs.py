"""Desktop-only, explicitly approved local test runs. No web or team API."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from wingsdesk.server.config import ROOT, load_config

LOG_BYTES = 64 * 1024
MAX_RUNS = 20
ACTIVE = {"Queued", "Running", "Stopping"}


@dataclass(frozen=True)
class Script:
    folder: Path
    name: str
    argv: tuple[str, ...]
    body: str = ""

    def description(self):
        return f"{self.folder}\n\n{shlex.join(self.argv)}\n\n{self.body}".rstrip()


def projects(ui):
    if os.name != "posix" or getattr(getattr(ui, "room_server", None), "guest", False):
        return []
    cfg = load_config(ROOT)
    server = cfg.get("server", {})
    if ((ROOT / server.get("data_dir", "./data")).resolve() != ui.data_dir.resolve()
            or urlsplit(ui.server_url).port != server.get("port", 8300)):
        return []
    folders = {(ROOT / row.get("cwd", ".")).resolve() for row in cfg.get("agents", {}).values()}
    return sorted(p for p in folders if p.is_dir() and p != Path(p.anchor) and str(p).isprintable())


def discover(folder):
    scripts = []
    tests = folder / "tests"
    if tests.is_dir() and not tests.is_symlink() and any(
            p.is_file() and not p.is_symlink() for p in tests.glob("test*.py")):
        scripts.append(Script(folder, "Python unittest", (sys.executable, "-B", "-m",
                                                         "unittest", "discover", "-s", "tests")))
    package = folder / "package.json"
    npm = shutil.which("npm")
    if npm and os.path.isabs(npm) and package.is_file() and not package.is_symlink():
        with package.open("rb") as fp:
            data = fp.read(512 * 1024 + 1)
        if len(data) <= 512 * 1024:
            try:
                manifest = json.loads(data)
            except (ValueError, RecursionError):
                return scripts
            entries = manifest.get("scripts") if isinstance(manifest, dict) else None
            if isinstance(entries, dict):
                for name, body in entries.items():
                    if (re.fullmatch(r"test(?::[A-Za-z0-9_.:-]{1,100})?", name)
                            and isinstance(body, str) and body.strip() and body.isprintable()
                            and len(body) <= 2048):
                        # Run just the approved script, without npm pre/post lifecycle hooks.
                        scripts.append(Script(folder, name, (npm, "--ignore-scripts", "run", name), body))
    return scripts


@dataclass(eq=False)
class Run:
    script: Script
    state: str = "Queued"
    log: bytes = b""
    stop: threading.Event = field(default_factory=threading.Event)


def _display_log(output):
    # Bound both paragraph count and layout of pathological single-line output.
    lines = output.decode(errors="replace").rsplit("\n", 1000)
    clipped = len(lines) > 1000
    rows = [line if len(line) <= 2048 else "…" + line[-2048:] for line in lines[-1000:]]
    return ("… earlier lines hidden …\n" if clipped else "") + "\n".join(rows)


class Runner:
    def __init__(self, ui):
        self.ui = ui
        self.lock = threading.Lock()
        self.jobs = []
        self.worker = None
        self.closed = False

    def enqueue(self, script):
        with self.lock:
            if self.closed:
                raise ValueError("Tests are shutting down.")
            if len(self.jobs) >= MAX_RUNS:
                old = next((j for j in self.jobs if j.state not in ACTIVE), None)
                if not old:
                    raise ValueError("Test queue is full.")
                self.jobs.remove(old)
            job = Run(script)
            self.jobs.append(job)
            if not self.worker:
                self.worker = threading.Thread(target=self._work, daemon=True, name="local-tests")
                self.worker.start()
            return job

    def snapshot(self):
        with self.lock:
            return [(job, job.state, job.log) for job in self.jobs]

    def cancel(self, job):
        with self.lock:
            if job in self.jobs and job.state in ACTIVE:
                job.stop.set()
                job.state = "Cancelled" if job.state == "Queued" else "Stopping"

    def close(self):
        with self.lock:
            self.closed = True
            worker = self.worker
            jobs = list(self.jobs)
        for job in jobs:
            self.cancel(job)
        if worker and worker is not threading.current_thread():
            worker.join(timeout=2)

    def _work(self):
        while True:
            with self.lock:
                job = next((j for j in self.jobs if j.state == "Queued"), None)
                if not job or self.closed:
                    self.worker = None
                    return
                job.state = "Running"
            try:
                state = self._run(job)
            except (OSError, ValueError, RuntimeError) as exc:
                state = "Failed"
                self._append(job, str(exc).encode(errors="replace"))
            with self.lock:
                job.state = "Cancelled" if job.stop.is_set() else state

    def _append(self, job, chunk):
        with self.lock:
            job.log = (job.log + chunk)[-LOG_BYTES:]

    def _run(self, job):
        script = job.script
        if script.folder not in projects(self.ui) or script not in discover(script.folder):
            return "Project changed · refresh"
        if job.stop.is_set():
            return "Cancelled"
        env = {k: v for k, v in os.environ.items()
               if k in {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER"}}
        env.update(CI="1", PYTHONUNBUFFERED="1", NO_COLOR="1")
        proc = subprocess.Popen(script.argv, cwd=script.folder, env=env, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout, selectors.EVENT_READ)
                while not job.stop.is_set():
                    if poll.select(.1):
                        chunk = os.read(proc.stdout.fileno(), LOG_BYTES)
                        if chunk:
                            self._append(job, chunk)
                            continue
                        poll.unregister(proc.stdout)
                    if proc.poll() is not None:
                        return "Passed" if proc.returncode == 0 else f"Failed ({proc.returncode})"
            return "Cancelled"
        finally:
            # The child has its own session. Stop remaining test helpers as well.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                except ProcessLookupError:
                    break
                if sig == signal.SIGTERM:
                    time.sleep(.2)
            proc.stdout.close()
            proc.wait(timeout=1)


def show_tests(ui, parent):
    """Open one modeless view; hidden views do no polling."""
    from qtpy import QtCore, QtWidgets as W
    from wingsdesk.desktop.theme import Dialog, MessageBox
    if getattr(ui, "_tests_dialog", None):
        ui._tests_dialog.show()
        ui._tests_dialog.raise_()
        ui._tests_dialog.activateWindow()
        return

    class Tests(Dialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle("Tests and runs")
            area = self.screen().availableGeometry()
            self.resize(min(740, int(area.width() * .9)), min(510, int(area.height() * .85)))
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test-discovery")
            self.runner = ui._test_runner = Runner(ui)
            self.scan = None
            self.rows = []
            self.display = None
            self.timer = QtCore.QTimer(self)
            self.timer.setInterval(300)
            self.timer.timeout.connect(self.update_view)
            layout = W.QVBoxLayout(self)
            notice = W.QLabel("Local tests run one at a time. Closing this window keeps jobs running.")
            notice.setWordWrap(True)
            layout.addWidget(notice)
            row = W.QHBoxLayout()
            self.scripts = W.QComboBox()
            self.scripts.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            row.addWidget(self.scripts, 1)
            layout.addLayout(row)

            def button(text, callback):
                btn = W.QPushButton(text)
                btn.setAutoDefault(False)
                btn.clicked.connect(callback)
                row.addWidget(btn)
                return btn

            self.refresh = button("Refresh", self.discover)
            self.start = button("Run…", lambda: self.confirm(self.scripts.currentData()))
            self.list = W.QListWidget()
            self.list.currentRowChanged.connect(self.update_view)
            layout.addWidget(self.list)
            row = W.QHBoxLayout()
            label = W.QLabel("Recent output")
            label.setToolTip("Latest 64 KiB, up to 1,000 lines. Long lines show their last 2,048 characters.")
            row.addWidget(label, 1)
            self.rerun = button("Run again…", lambda: self.confirm(self.current().script))
            self.cancel = button("Cancel job", lambda: self.runner.cancel(self.current()))
            layout.addLayout(row)
            self.log = W.QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setUndoRedoEnabled(False)
            self.log.setLineWrapMode(W.QPlainTextEdit.LineWrapMode.NoWrap)
            layout.addWidget(self.log, 2)
            self.discover()

        def current(self):
            index = self.list.currentRow()
            return self.rows[index][0] if 0 <= index < len(self.rows) else None

        def discover(self):
            self.refresh.setEnabled(False)
            self.start.setEnabled(False)
            self.scripts.clear()
            self.scripts.addItem("Looking for test scripts…")
            self.scan = self.pool.submit(lambda: [s for p in projects(ui) for s in discover(p)])
            self.timer.start()

        def confirm(self, script):
            if not script:
                return
            box = MessageBox(self)
            box.setWindowTitle("Queue local test?")
            box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            box.setText("This runs project code with your account’s permissions. Only run trusted projects.\n\n"
                        + script.description())
            box.setStandardButtons(MessageBox.StandardButton.Yes | MessageBox.StandardButton.Cancel)
            box.setDefaultButton(MessageBox.StandardButton.Cancel)
            if box.exec() == MessageBox.StandardButton.Yes:
                try:
                    self.runner.enqueue(script)
                    self.timer.start()
                    self.update_view()
                    self.list.setCurrentRow(len(self.rows) - 1)
                except ValueError as exc:
                    MessageBox.warning(self, "Tests", str(exc))
            box.deleteLater()

        def showEvent(self, event):
            super().showEvent(event)
            self.timer.start()
            self.update_view()

        def hideEvent(self, event):
            self.timer.stop()
            super().hideEvent(event)

        def update_view(self, *_):
            if self.scan and self.scan.done():
                self.scripts.clear()
                try:
                    for script in self.scan.result():
                        self.scripts.addItem(f"{script.folder} · {script.name}", script)
                    if not self.scripts.count():
                        self.scripts.addItem("No supported test scripts in configured projects")
                except (OSError, ValueError, RuntimeError):
                    self.scripts.addItem("Could not read project configuration")
                self.scan = None
                self.refresh.setEnabled(True)
                self.start.setEnabled(bool(self.scripts.currentData()))
            rows = self.runner.snapshot()
            if [(j, s) for j, s, _ in rows] != [(j, s) for j, s, _ in self.rows]:
                previous = self.current()
                self.list.blockSignals(True)
                self.list.clear()
                for j, s, _ in rows:
                    self.list.addItem(f"{s}    {j.script.folder.name} · {j.script.name}")
                self.list.setCurrentRow(next((i for i, (j, _, _) in enumerate(rows)
                                              if j == previous), len(rows) - 1))
                self.list.blockSignals(False)
            self.rows = rows
            current = self.current()
            active = bool(current and current.state in ACTIVE)
            self.cancel.setEnabled(active)
            self.rerun.setEnabled(bool(current and not active))
            output = next((data for job, _, data in rows if job == current), b"")
            if self.display != output:
                self.display = output
                bar = self.log.verticalScrollBar()
                old_position = bar.value()
                follow = old_position == bar.maximum() or getattr(self, "_shown", None) != current
                self._shown = current
                self.log.setPlainText(_display_log(output))
                bar.setValue(bar.maximum() if follow else old_position)
            if not self.scan and not any(state in ACTIVE for _, state, _ in rows):
                self.timer.stop()

        def shutdown(self):
            self.timer.stop()
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.runner.close()

    ui._tests_dialog = Tests()
    W.QApplication.instance().aboutToQuit.connect(ui._tests_dialog.shutdown)
    ui._tests_dialog.show()
