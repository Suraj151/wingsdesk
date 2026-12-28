"""Background workers of any agent program, in one shape for the Agents page.

One reader per program (READERS) finds the workers in that program's own session files. Every reader gives
the same fields, each only when the program records it:
  id, name      the worker's ID, and its role or path as before
  title         the short name it was started with
  kind, model   its role and the model of its latest answer
  state         'working' | 'tool' | 'waiting' | 'idle' | 'unknown'
  tool, doing   the tool running now, and the few words the worker wrote about that call (never the call itself)
  said, reported  the first line of its latest message; reported: that message is its final report
  started, updated, tools, tokens
A program without a reader has no list: the page says so instead of showing an empty one.

These texts are for the owner on this computer only (/api/overview needs the page's key and a local address).
"""
from __future__ import annotations

import re
import threading

COUNT_BYTES = 48 * 1024 * 1024  # of all session files together, read per look at the workers
LONG = 20_000  # characters of a task or report sent to the page
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
# Control characters, and marks that turn the direction of the text around them.
_ODD = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


class Counter:
    """Counts something in session files that only grow: a file is read once, then only what was added."""
    def __init__(self, count):
        self.count = count  # one line of the file -> how many
        self.known = {}     # path -> (inode, bytes read, total in them)
        self.lock = threading.Lock()

    def read(self, path, inode, size, budget):
        """The total, or None while the file is not yet read to its end. ``budget``: [bytes left for this look]."""
        with self.lock:
            known, at, total = self.known.get(path, (inode, 0, 0))
            if known != inode or at > size:
                at = total = 0
            if at < size and budget[0] > 0:
                try:
                    with path.open("rb") as stream:
                        stream.seek(at)
                        while budget[0] > 0 and at < size:
                            row = stream.readline()
                            if not row.endswith(b"\n"):
                                size = at  # the last line is still being written
                                break
                            at += len(row)
                            budget[0] -= len(row)
                            total += self.count(row)
                except OSError:
                    return None
                if len(self.known) > 1000:
                    self.known.clear()
                self.known[path] = (inode, at, total)
            return total if at >= size else None


def reader(cli):
    """The module that reads this program's files, or None."""
    if cli == "claude":
        from wingsdesk.agents import claude_overview
        return claude_overview
    if cli == "codex":
        from wingsdesk.agents import codex_overview
        return codex_overview
    return None


def valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def text(value, limit=LONG):
    """Safe to send and show: (text, was it shortened)."""
    if not isinstance(value, str):
        return "", False
    cut = len(value) > limit
    value = value[:limit].encode("utf-8", "replace").decode("utf-8")  # half a character pair cannot be sent
    return _ODD.sub("", value.replace("\r\n", "\n")).strip(), cut


def line(value, limit=120):
    """The first line that says something, without Markdown marks, shortened with an ellipsis."""
    if not isinstance(value, str):
        return ""
    for row in text(value, 4000)[0].splitlines():
        row = " ".join(re.sub(r"^\s*(?:#{1,6}\s|>\s|[-*]\s)+|\*\*|`", "", row).split())
        if re.search(r"\w", row):
            return row if len(row) <= limit else row[:limit - 1].rstrip() + "…"
    return ""


def finish(row):
    """The same activity words for a worker as for an agent in the channel (channel_activity.detail)."""
    from wingsdesk.server.channel_activity import detail
    for child in row.get("children") or ():
        activity = detail(child)
        if activity:
            child["activity"] = activity
    return row
