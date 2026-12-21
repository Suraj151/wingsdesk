"""JSONL handoff. Writers share only the short append/rename lock.

One watcher owns the immutable snapshot. Its cursor advances before a paste,
marking that batch uncertain until the terminal confirms delivery. A restart
never silently replays an attempted paste, even after a partial write.
"""
from contextlib import contextmanager
from itertools import groupby
import json
import os
from pathlib import Path
import tempfile
import uuid


@contextmanager
def _lock(path, *, wait=True):
    with open(path, "a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            except OSError:
                if wait:
                    raise
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
        # Closing the file releases the OS lock, also on process exit.
        yield True


def append(path, entry):
    line = (json.dumps(entry) + "\n").encode()
    with _lock(Path(str(path) + ".lock")):
        with open(path, "ab+", opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
            # A writer killed mid-line must not spoil the following record.
            if out.tell():
                out.seek(-1, os.SEEK_END)
                if out.read(1) != b"\n":
                    out.write(b"\n")
            out.write(line)
            out.flush()
            os.fsync(out.fileno())


def _publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)


class Snapshot:
    def __init__(self, path, pending):
        self.path = path
        self.pending = pending
        self.cursor = Path(str(path) + ".cursor")
        self.lines = pending.read_bytes().splitlines(keepends=True)
        self.done = 0
        if self.cursor.exists():
            try:
                state = json.loads(self.cursor.read_bytes())
                self.done = state["done"]
            except (ValueError, KeyError, TypeError):
                # Nobody knows what was delivered. Keep all of it aside, or the agent would never be called again.
                state = dict(done=len(self.lines), start=0, attempt=uuid.uuid4().hex)
            if "attempt" in state:
                self._uncertain(state)

    def _save(self, done, **more):
        state = dict(done=done, **more)
        _publish(self.cursor, json.dumps(state).encode())
        self.done = done
        return state

    def _uncertain(self, state):
        copy = Path(f"{self.path}.uncertain-{state['attempt']}.jsonl")
        _publish(copy, b"".join(self.lines[state["start"]:state["done"]]))
        print(f"Delivery uncertain. Not resent. Check the conversation before retrying. Saved in {copy}", flush=True)
        self._save(state["done"])

    def skip(self, end):
        self._save(end)

    def deliver(self, end, send):
        state = self._save(end, start=self.done, attempt=uuid.uuid4().hex)
        try:
            confirmed = send()
        except Exception:
            self._uncertain(state)
            raise
        if confirmed:
            self._save(end)
        else:
            self._uncertain(state)
        return confirmed

    def batches(self, selected, destination):
        rows = []
        for i in range(self.done, len(self.lines)):
            try:
                item = json.loads(self.lines[i])
            except (ValueError, UnicodeError):
                print(f"Skipping malformed trigger in {self.path.name} at line {i + 1}", flush=True)
                continue
            if isinstance(item, dict) and selected(self.path, item):
                rows.append((i + 1, item))
        for _, group in groupby(rows, key=lambda row: destination(row[1])):
            batch = list(group)
            end = batch[-1][0]
            yield end, [item for _, item in batch]
            if self.done < end:
                return  # stopped before delivery, e.g. rules temporarily unavailable
        self.pending.unlink()
        self.cursor.unlink(missing_ok=True)


@contextmanager
def pickup(path):
    pending = Path(str(path) + ".pending")
    if not pending.exists() and not (path.exists() and path.stat().st_size):
        yield None
        return
    with _lock(Path(str(path) + ".watcher"), wait=False) as owner:
        if not owner:
            yield None
            return
        if not pending.exists():
            with _lock(Path(str(path) + ".lock")):
                if not path.exists() or not path.stat().st_size:
                    yield None
                    return
                Path(str(path) + ".cursor").unlink(missing_ok=True)
                os.replace(path, pending)
        yield Snapshot(path, pending)
