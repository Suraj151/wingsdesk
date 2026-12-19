"""Shared persistence and notifications for messages, jobs and rules."""

from contextlib import contextmanager
import json
import logging
import shutil
import os
from pathlib import Path
import tempfile
import threading


class SaveError(OSError):
    """A job or rule snapshot could not be published."""


class Store:
    def __init__(self, path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._callbacks = []
        self._next_id = 1
        self.backup = None

    @staticmethod
    def _check_rows(rows):
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or type(row.get("id")) is not int for row in rows
        ) or len({row["id"] for row in rows}) != len(rows):
            raise ValueError("Invalid board records")

    def _preserve_damage(self):
        # Keep the source in place until a successful save. A failed backup
        # must stop loading rather than give a writer an empty board.
        path = self._path
        with path.open("rb") as source, tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=path.name + ".damaged-", delete=False
        ) as copy:
            try:
                shutil.copyfileobj(source, copy)
                copy.flush()
                os.fsync(copy.fileno())
            except OSError:
                copy.close()
                Path(copy.name).unlink(missing_ok=True)
                raise
        self.backup = Path(copy.name)
        logging.getLogger(__name__).warning(
            "Could not read %s. Preserved the original in %s", path.name, self.backup)


    def _write(self, records):
        if getattr(self, "_reload_failed", False):
            raise SaveError("Reopen the board before saving again")
        try:
            with self._snapshot() as stream:
                stream.write(json.dumps(records, ensure_ascii=False, indent=2) + "\n")
        except (OSError, ValueError, TypeError) as error:
            # The caller still holds the board lock. Discard unpublished changes
            # before another operation can read or persist them.
            self._reload_failed = True
            try:
                self._load(recover=True)
            except (OSError, ValueError, TypeError, KeyError) as recovery:
                raise SaveError("Could not reload the saved board") from recovery
            self._reload_failed = False
            raise SaveError("Could not save the board") from error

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
