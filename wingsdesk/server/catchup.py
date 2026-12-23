"""Catch up after time away, like Slack's "catch up" on unread messages.

For each agent and place (a channel, or a job as "job:N") this keeps the newest message the agent read or wrote
there. Unlike the read positions of mcp_bridge, the mark survives a stop, crash or restart of the agent, a restart
of the app, a usage limit, a time offline and being taken out of a channel and added back. When the agent wakes up
in a place and enough happened since its mark, its prompt says so in a few words: read the gap with one call, post
a short summary first, then answer. Its next read or post there moves the mark, which ends the catch-up.
"""
import json
import os
import threading
import time
from pathlib import Path

FEW = 2           # at least this many messages from others since the mark; one is just the message it is woken for
MANY = 20         # this many is a catch-up even if they came quickly
AWAY = 30 * 60    # or the oldest of them waited this long (seconds)
READ_MAX = 200    # the most messages one catch-up read brings


def place(channel, job_id=0, shared=False):
    """A job of a team channel has the host's number, which can equal a local job's: it is kept with its channel."""
    return (f"{channel}/job:{job_id}" if shared else f"job:{job_id}") if job_id else channel


class Marks:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lock = threading.Lock()
        self.rows = {}  # agent -> {place -> newest message id it read or wrote there}
        if self.path:
            try:
                rows = json.loads(self.path.read_text("utf-8"))
                self.rows = {a: {p: int(i) for p, i in r.items()} for a, r in rows.items() if isinstance(r, dict)}
            except (OSError, ValueError, AttributeError, TypeError):
                self.rows = {}

    def _save(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.rows), "utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def get(self, agent, where):
        with self.lock:
            return self.rows.get(agent, {}).get(where)

    def saw(self, agent, seen):
        """seen: {place: newest id}. Only ever moves forward."""
        changed = False
        with self.lock:
            row = self.rows.setdefault(agent, {})
            for where, msg_id in seen.items():
                if isinstance(msg_id, int) and msg_id >= 0 and msg_id > row.get(where, -1):
                    row[where] = msg_id
                    changed = True
            if changed:
                self._save()
        return changed

    def rename_agent(self, old, new):
        with self.lock:
            if old in self.rows:
                self.rows[new] = {**self.rows.get(new, {}), **self.rows.pop(old)}
                self._save()

    def rename_place(self, old, new):
        with self.lock:
            for row in self.rows.values():
                if old in row:
                    row[new] = row.pop(old)
            self._save()

    def drop_place(self, where):
        with self.lock:
            for row in self.rows.values():
                row.pop(where, None)
            self._save()


marks = Marks()  # run.py gives it a file next to mcp_cursors.json


def last_seen(agent, channel, job_id=0, shared=False):
    """The newest message id this agent read or wrote in this channel (or job), or None if never. Survives restarts.

    shared: a job of a team channel (hosted or joined), numbered by the host."""
    return marks.get(agent, place(channel, job_id, shared))


def mark_seen(agent, channel, msg_id, job_id=0, shared=False):
    """The agent read or wrote up to msg_id here. Only ever moves forward."""
    return marks.saw(agent, {place(channel, job_id, shared): msg_id}) if agent and (channel or job_id) else False


def saw_messages(agent, msgs, channel=None):
    """The agent read or wrote these channel messages."""
    if not agent or not msgs:
        return
    seen = {}
    for m in msgs:
        where = m.get("channel") or channel
        if where and isinstance(m.get("id"), int):
            seen[where] = max(seen.get(where, -1), m["id"])
    marks.saw(agent, seen)


def saw_job(agent, job_id, msg_id):
    if job_id:
        mark_seen(agent, "", msg_id, job_id)


def _when(ts, now):
    if not ts:
        return ""
    return time.strftime("%H:%M" if now - ts < 20 * 3600 else "%b %d %H:%M", time.localtime(ts))


def prompt(agent, channel, job_id=0, *, store=None, jobs=None, paused_after=0.0, covered=False, now=None,
           mirror=None, own=None, read_max=READ_MAX, shared=False):
    """The catch-up words for this wake-up, or "" when nothing worth a summary happened since the agent's mark.

    paused_after: the end of a usage-limit pause; then any two messages are worth a summary.
    covered: the unread messages already come with the wake-up ("New messages: ..."), so no read call is needed.
    mirror: a team channel joined as a guest: the host's messages as this computer keeps them (host numbers);
    own(message) tells the agent's own posts there, read_max is what one shared read may bring."""
    now = time.time() if now is None else now
    mark = last_seen(agent, channel, job_id, shared)
    if mark is None:
        return ""  # never here: its first read brings the recent messages anyway
    if mirror is not None:
        rows = sorted((m for m in mirror if m.get("id", -1) > mark), key=lambda m: m["id"])
    elif job_id:
        rows = [m for m in ((jobs.get_messages(job_id) if jobs else None) or []) if m.get("id", -1) > mark]
    else:
        last = store.last_id if store else -1
        if mark > last:  # numbers began again (fresh start, deleted messages): the old mark means nothing now
            return ""
        rows = store.get_since(mark, channel=channel) if store else []
    others = [m for m in rows if m.get("sender") not in (agent, "system") and m.get("kind") != "system"
              and not (own and own(m))]
    if len(others) < FEW:
        return ""
    first = others[0].get("timestamp") or now
    if not (len(others) >= MANY or now - first >= AWAY or (paused_after and paused_after >= first)):
        return ""
    where = f"job {job_id}" if job_id else f"#{channel}"
    away = f"Catch up first: you were away from {where} since {_when(first, now)}, {len(others)} new."
    if covered:
        read = " They are below."
    else:
        count = min(len(rows), read_max)
        args = f"job_id={job_id}" if job_id and not shared else f"channel='{channel}'" + (f", job_id={job_id}" if job_id else "")
        limit = f", limit={count}" if count > 20 and not job_id else ""  # a job read always brings all of it
        since = mark if mark > 0 else -1  # since_id=0 would mean "from the read position", not "after message 0"
        read = f" Read: chat_read({args}, since_id={since}{limit})."
    return away + read + " Post a plain summary first, max 5 lines: decided, open, your next step. Then the latest mention."
