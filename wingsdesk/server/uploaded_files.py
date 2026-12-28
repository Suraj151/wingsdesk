"""An uploaded file is deleted together with the last message that uses it, as in Slack.

Everything that removes messages for good goes through releasing(): deleted messages, Clear chat, deleted channels, jobs and
job messages. Nothing else deletes an upload. A file that any saved text still names stays: another message, a job, a rule, a
summary, an expectation and its proof, a session's result, a schedule, or a copy that was kept of a damaged file.

The names are written down before the messages go. After a stop in between, the next start looks at them again: whatever is
still in use then stays, the rest goes.
"""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
import contextlib
import json
import logging
from pathlib import Path
import re
import threading

from wingsdesk.server.work_store import write_json

log = logging.getLogger(__name__)
NAME = re.compile(r"/uploads/([A-Za-z0-9_-][A-Za-z0-9_.-]*)")
SAVED = re.compile(NAME.pattern.encode())
LIST = "removed-uploads.json"
# Not kept texts: this list itself, and what only waits to be handed to an agent.
PASSING = re.compile(re.escape(LIST) + r"|.*_queue\.jsonl|(?:registry|renames|mcp_cursors)\.json")
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uploads")


def names(messages):
    """The uploads that these messages have as attachments."""
    found = set()
    for message in messages:
        files = message.get("attachments") if isinstance(message, dict) else None
        for file in files if isinstance(files, list) else ():
            url = file.get("url") if isinstance(file, dict) else None
            if isinstance(url, str) and (match := NAME.fullmatch(url)):
                found.add(match[1])
    return found


class UploadedFiles:
    def __init__(self, folder, data):
        self.folder, self.data = Path(folder), Path(data)
        self._list = self.data / LIST
        self._lock = threading.Lock()      # the list
        self._sweeping = threading.Lock()  # one look through the saved texts at a time
        self._again = set()                # asked for since that look began: it may have seen a text that is gone by now

    def _waiting(self):
        try:
            rows = json.loads(self._list.read_text("utf-8"))
            return {n for n in rows if isinstance(n, str) and NAME.fullmatch("/uploads/" + n)} if isinstance(rows, list) else set()
        except (OSError, ValueError, RecursionError):
            return set()

    def _write(self, waiting):
        if waiting:
            write_json(self._list, sorted(waiting))
        else:
            self._list.unlink(missing_ok=True)

    def _ask(self, mine):
        with self._lock:
            waiting = self._waiting()
            if not mine <= waiting:
                self._write(waiting | mine)
            self._again |= mine

    @contextlib.contextmanager
    def releasing(self, messages):
        """Around the save that removes `messages`. A failure here is only a file left behind: it never stops the save."""
        mine = names(messages)
        if mine:
            try:
                self._ask(mine)
            except OSError:
                log.warning("Uploaded files stay: the list of what to delete can't be saved", exc_info=True)
                mine = set()
        yield
        if mine:
            try:
                self._ask(mine)  # a look that ended before the save still found them in use and took them off the list
            except OSError:
                log.warning("Uploaded files stay: the list of what to delete can't be saved", exc_info=True)
            self.later()

    def later(self):
        """Reading a long history takes a moment, and the caller holds the lock of its store."""
        _worker.submit(self.sweep)

    @staticmethod
    def wait():
        """Until everything asked so far is done."""
        _worker.submit(int).result()

    def _used(self, waiting):
        """Those that a saved text still names. OSError: something can't be read, so nobody knows."""
        found = set()
        for path in self.data.iterdir():
            if ".json" in path.name and path.is_file() and not PASSING.fullmatch(path.name):
                with contextlib.suppress(FileNotFoundError):  # a save swaps its file in at this moment
                    found.update(name.decode() for name in SAVED.findall(path.read_bytes()))
        rows = sorted(found)  # "see /uploads/x.pdf." has the full stop behind the name: whatever begins with the name counts
        return {name for name in waiting if (at := bisect_left(rows, name)) < len(rows) and rows[at].startswith(name)}

    def sweep(self):
        """Delete what is on the list and no longer in use. What can't be deleted stays on it for the next start."""
        with self._sweeping:
            try:
                with self._lock:
                    waiting, self._again = self._waiting(), set()
                if not waiting:
                    return
                used, stuck = self._used(waiting), set()
                for name in waiting - used:
                    try:
                        (self.folder / name).unlink(missing_ok=True)
                    except OSError as error:
                        log.warning("The uploaded file %s could not be deleted: %s", name, error)
                        stuck.add(name)
                with self._lock:
                    self._write(self._waiting() - (waiting - self._again) | stuck)
            except OSError:
                log.warning("Uploaded files that nobody uses could not be deleted. The next start tries again", exc_info=True)
