"""Tracks owner mentions an agent has not read yet, so silence is visible and gets retried.

A wrapper heartbeat only proves the terminal is alive. Reading the channel is the
one signal that the agent's own chat connection works.
"""
import threading
import time

SHOW_AFTER = 45                 # seconds before the page says a mention is unread
REMIND_AT = (90, 300, 900)      # reminders while the agent is idle, then stop


class MentionWatch:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._waiting = {}      # agent -> {channel: {"id", "at", "reminded"}}

    def note(self, agent, channel, message_id):
        """Remember the first unread mention in a channel. Later ones share its age."""
        with self._lock:
            rows = self._waiting.setdefault(agent, {})
            row = rows.setdefault(channel, {"id": message_id, "at": self._clock(), "reminded": 0})
            row["last"] = message_id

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
            return changed

    def rename(self, old, new):
        with self._lock:
            if old in self._waiting:
                self._waiting[new] = self._waiting.pop(old)

    def rename_channel(self, old_name, new_name):
        with self._lock:
            for rows in self._waiting.values():
                if old_name in rows:
                    rows[new_name] = rows.pop(old_name)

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
            self._waiting.pop(agent, None)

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

    def due(self, is_busy):
        """Channels to prompt again: [(agent, channel)]. Busy agents already have the prompt queued."""
        now = self._clock()
        out = []
        with self._lock:
            for agent, rows in self._waiting.items():
                for channel, row in rows.items():
                    n = row["reminded"]
                    if n < len(REMIND_AT) and now - row["at"] >= REMIND_AT[n] and not is_busy(agent):
                        # One reminder covers every step already passed while the agent was busy.
                        row["reminded"] = sum(now - row["at"] >= t for t in REMIND_AT)
                        out.append((agent, channel))
        return out


def reminder(channel):
    return (f"use mcp to read #{channel} - you still have an unread mention there. "
            "Take appropriate action and respond.")
