"""Shared persistence for everything kept in files, and notifications for messages, jobs and rules."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextlib
from contextlib import asynccontextmanager, contextmanager
import contextvars
import glob
import json
import logging
import os
from pathlib import Path
import stat
import tempfile
import threading

from wingsdesk.sharing import safe_db

log = logging.getLogger(__name__)


class EditConflict(Exception):
    """The text being replaced changed after the editor opened."""


class SaveError(OSError):
    """A job or rule snapshot could not be published."""


@contextmanager
def replacing(path, mode="w"):
    """Write a whole file: it is made beside the old one and then swapped. After a crash or on a full disk the old one
    is still there, and a reader never sees half of it. The file keeps its access rights; a new one is private."""
    path = Path(os.path.realpath(path))  # a link stays a link
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode, encoding=None if "b" in mode else "utf-8", dir=path.parent, delete=False
        ) as stream:
            temp = Path(stream.name)
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            temp.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def write_json(path, data, **options):
    text = json.dumps(data, **options) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with replacing(path) as stream:
        stream.write(text)


def keep_damaged(path):
    """Copy a file that can't be read, and leave it in place: Repair WingsDesk finds it there. Without room for the copy
    this raises, so that nobody goes on with an empty file. Returns the copy, the earlier one if there is one already."""
    path = Path(path)
    data = path.read_bytes()
    for copy in path.parent.glob(glob.escape(path.name) + ".damaged-*"):
        if copy.is_file() and copy.stat().st_size == len(data) and copy.read_bytes() == data:
            return copy
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".damaged-", delete=False) as copy:
        try:
            copy.write(data)
            copy.flush()
            os.fsync(copy.fileno())
        except OSError:
            copy.close()
            Path(copy.name).unlink(missing_ok=True)
            raise
    log.warning("Could not read %s. Preserved the original in %s", path.name, copy.name)
    return Path(copy.name)


def tell_damaged(path, what):
    """Keep the damaged file and let the page say so. `what` is what people read: "scheduled messages"."""
    keep_damaged(path)
    safe_db.tell(what)


def read_json(path, what, good):
    """What is saved in this file, or None. `good` says whether it has the right form. Otherwise it is kept and told."""
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        if good(data):
            return data
    except FileNotFoundError:
        return None
    except (ValueError, RecursionError):
        pass
    tell_damaged(path, what)
    return None


def read_rows(path, what, good):
    """A saved list. One damaged entry doesn't take the others with it."""
    rows = read_json(path, what, lambda data: isinstance(data, list)) or []
    kept = [row for row in rows if isinstance(row, dict) and good(row)]
    if len(kept) != len(rows):
        tell_damaged(path, what)
    return kept


def numbers_file(path):
    return Path(path).with_name(Path(path).stem + "-numbers.json")


def last_next(path):
    """The next number that keep_next() wrote down, or 0."""
    try:
        kept = json.loads(numbers_file(path).read_text("utf-8"))["next"]
        return kept if type(kept) is int and kept > 0 else 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return 0


def keep_next(path, following, rows, kept):
    """A number is given once. Cards, # tags and answers lead to it, and after a deletion they must not lead to
    something else. The next number follows from the saved rows, so it is written down only while the highest row is
    gone, before the rows themselves. Returns what is written down now."""
    if following > max(kept, max((row["id"] for row in rows), default=-1) + 1):
        write_json(numbers_file(path), {"next": following})
        return following
    return kept


class Store:
    def __init__(self, path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._callbacks = []
        self.files = None  # UploadedFiles, for the stores whose messages can have some
        self._kept_next = last_next(self._path)
        self._next_id = self._kept_next or 1
        self.backup = None
        self._finishing = {}  # uid of an item -> [lock, how many wait for it, the steps that are done]: see finishing()

    def _number_rows(self, rows, first=1):
        """After reading: the next number is above every row there is and every one there was."""
        self._next_id = max(self._next_id, self._kept_next, first, max((row["id"] for row in rows), default=-1) + 1)

    def _releasing(self, messages):
        """Around the save that removes these messages for good: files that nobody else uses go too."""
        return self.files.releasing(messages) if self.files else contextlib.nullcontext()

    def _keep_next(self, rows):
        self._kept_next = keep_next(self._path, self._next_id, rows, self._kept_next)

    @staticmethod
    def _check_rows(rows):
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or type(row.get("id")) is not int for row in rows
        ) or len({row["id"] for row in rows}) != len(rows):
            raise ValueError("Invalid board records")

    def _preserve_damage(self):
        # Keep the source in place until a successful save. A failed backup
        # must stop loading rather than give a writer an empty board.
        self.backup = keep_damaged(self._path)

    def _write(self, records, rows=None):
        """`rows`: the numbered ones, when `records` has more than them."""
        if getattr(self, "_reload_failed", False):
            raise SaveError("Reopen the board before saving again")
        try:
            self._keep_next(records if rows is None else rows)
            with self._snapshot() as stream:
                # One job in a line. Every new message in a job writes all jobs, and with indents that took three times as long.
                stream.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n]\n" if isinstance(records, list)
                             else json.dumps(records, ensure_ascii=False, indent=2) + "\n")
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

    def _snapshot(self, path=None, mode="w"):
        return replacing(path or self._path, mode)

    @asynccontextmanager
    async def finishing(self, item):
        """What follows a stored item: its agents are asked, its files belong to it, the chat is told. Gives the set of the
        steps that are done already, by their name, to be added to, or None when all is done. If a step fails, the same
        request sent again (server/once.py) does the rest; while one is at it, the same one sent again waits here."""
        if "client_id" not in item and "request" not in item:
            yield set()
            return
        mine = self._finishing.setdefault(item["uid"], [asyncio.Lock(), 0, set()])
        mine[1] += 1
        try:
            async with mine[0]:
                if not self._unfinished(item):
                    yield None
                    return
                yield mine[2]
                try:
                    await in_order(self._finished, item)
                except SaveError:
                    log.warning("Could not save that a request is through with its steps")
        finally:
            mine[1] -= 1
            if not mine[1] and not self._unfinished(item):
                self._finishing.pop(item["uid"], None)

    def _stored(self, item):
        return next((r for r in self._rows() if r.get("uid") == item["uid"]), {})

    def _unfinished(self, item):
        with self._lock:
            return "unfinished" in self._stored(item)

    def _finished(self, item):
        with self._lock:
            if self._stored(item).pop("unfinished", None):
                self._save()

    def on_change(self, callback):
        self._callbacks.append(callback)

    def _fire(self, action, item):
        for callback in self._callbacks:
            try:
                callback(action, item)
            except Exception:
                continue


# Every change of a board (the own jobs, and the jobs of each team channel this computer hosts) ends in a write of the
# whole board with fsync: 25-35 ms on a laptop disk, 150 ms and more on a busy computer, and nothing else on the page
# server ran meanwhile. One writer thread does them, in the order they were asked; each store has its own lock, and its
# change events already come from any thread (events.py).
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="board-writer")


async def in_order(change, *args, **kwargs):
    """Run a change of a board on the writer thread, in order, and wait for its answer without holding the loop."""
    context = contextvars.copy_context()  # as asyncio.to_thread does
    return await asyncio.get_running_loop().run_in_executor(_writer, lambda: context.run(change, *args, **kwargs))
