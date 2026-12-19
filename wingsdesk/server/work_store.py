"""Shared persistence and notifications for messages, jobs and rules."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading


class Store:
    def __init__(self, path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._callbacks = []
        self._next_id = 1

    def _write(self, records):
        with self._snapshot() as stream:
            stream.write(json.dumps(records, ensure_ascii=False, indent=2) + "\n")

    @contextmanager
    def _snapshot(self, path=None):
        path = path or self._path
        # Publish a complete snapshot, including when another reader is starting up.
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent, delete=False
            ) as stream:
                temp = Path(stream.name)
                yield stream
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if temp:
                temp.unlink(missing_ok=True)

    def on_change(self, callback):
        self._callbacks.append(callback)

    def _fire(self, action, item):
        for callback in self._callbacks:
            try:
                callback(action, item)
            except Exception:
                continue
