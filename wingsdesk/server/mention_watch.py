"""Tracks owner mentions an agent has not read yet, so silence is visible and gets retried.

A wrapper heartbeat only proves the terminal is alive. Reading the channel is the
one signal that the agent's own chat connection works.
"""
import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

SHOW_AFTER = 45                 # seconds before the page says a mention is unread
REMIND_AT = (90, 300, 900)      # reminders while the agent is idle, then stop


class MentionWatch:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._waiting = {}      # agent -> {channel: {"id", "at", "reminded"}}
        self._path = None

    def keep_in(self, path):
        """From now on a restart of the app keeps them: "it gets your message when it starts" stays true."""
        now, wall = self._clock(), time.time()
        try:
            saved = json.loads(Path(path).read_text("utf-8"))
            found = {agent: {channel: dict(id=int(r["id"]), last=int(r["last"]), at=now - max(0, wall - float(r["at"])),
                                           reminded=int(r["reminded"]), all=[int(n) for n in r.get("all", ())][-32:]) for channel, r in rows.items()}
                     for agent, rows in saved.items()}
        except FileNotFoundError:
            found = {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            log.warning("The unread mentions of the last start could not be read")
            found = {}
        with self._lock:
            self._path, self._waiting = Path(path), found

    def _save(self):
        """Inside the lock. Each message writes it, so it is not forced to the disk; it is never half written."""
        if not self._path:
            return
        now, wall = self._clock(), time.time()
        saved = {agent: {channel: dict(r, at=round(wall - (now - r["at"]), 1)) for channel, r in rows.items()}
                 for agent, rows in self._waiting.items() if rows}
        part = self._path.with_suffix(".part")
        try:
            part.write_text(json.dumps(saved), "utf-8")
            os.replace(part, self._path)
        except OSError as error:
            log.warning("The unread mentions could not be saved: %s", error.strerror)

    def note(self, agent, channel, message_id):
        """Remember the first unread mention in a channel. Later ones share its age."""
        with self._lock:
            rows = self._waiting.setdefault(agent, {})
            row = rows.setdefault(channel, {"id": message_id, "at": self._clock(), "reminded": 0})
            row["last"] = message_id
            row["all"] = (row.get("all", []) + [message_id])[-32:]
            self._save()

    def asked(self, agent, channel):
        """The unread messages that are for this agent here: the next prompt of this channel hands them over."""
        with self._lock:
            return list(self._waiting.get(agent, {}).get(channel, {}).get("all", ()))

    def read(self, agent, channel=None):
        """The agent read this channel, or every channel when none is given."""
        with self._lock:
            rows = self._waiting.get(agent)
            if not rows:
                return False
            if channel is None:
                changed = bool(rows)
                rows.clear()
            else:
                changed = rows.pop(channel, None) is not None
            if not rows:
                self._waiting.pop(agent, None)
            if changed:
                self._save()
            return changed

    def rename(self, old, new):
        with self._lock:
            if old in self._waiting:
                self._waiting[new] = self._waiting.pop(old)
                self._save()

    def rename_channel(self, old_name, new_name):
        with self._lock:
            for rows in self._waiting.values():
                if old_name in rows:
                    rows[new_name] = rows.pop(old_name)
            self._save()

    def delete_channel(self, name):
        for agent in list(self._waiting):
            self.read(agent, name)

    def settle(self, allowed):
        """Nobody waits for the answer of an agent that is not in the channel any more."""
        with self._lock:
            waiting = [(agent, channel) for agent, rows in self._waiting.items() for channel in rows]
        return any([self.read(agent, channel) for agent, channel in waiting if not allowed(channel, agent)])

    def forget(self, agent):
        with self._lock:
            if self._waiting.pop(agent, None) is not None:
                self._save()

    def waiting_agents(self):
        """Include new mentions before the dashboard reminder delay."""
        with self._lock:
            return {name for name, rows in self._waiting.items() if rows}

    def unread(self, agent):
        """The mentions that have waited long enough to say so, each in its own channel: {channel: {"id", "seconds"}}."""
        now = self._clock()
        with self._lock:
            return {ch: {"id": row["id"], "seconds": int(now - row["at"])}
                    for ch, row in self._waiting.get(agent, {}).items() if now - row["at"] >= SHOW_AFTER}

    def due(self, is_busy, is_there=lambda agent: True):
        """Channels to prompt again: [(agent, channel)]. Busy agents already have the prompt queued. One that is not
        running is asked when it starts, however late that is."""
        now = self._clock()
        out = []
        with self._lock:
            for agent, rows in self._waiting.items():
                if not is_there(agent):
                    continue
                for channel, row in rows.items():
                    n = row["reminded"]
                    if n < len(REMIND_AT) and now - row["at"] >= REMIND_AT[n] and not is_busy(agent):
                        # One reminder covers every step already passed while the agent was busy.
                        row["reminded"] = sum(now - row["at"] >= t for t in REMIND_AT)
                        out.append((agent, channel))
            if out:
                self._save()
        return out


def reminder(channel):
    return (f"use mcp to read #{channel} - you still have an unread mention there. "
            "Take appropriate action and respond.")
