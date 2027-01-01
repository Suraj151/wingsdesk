"""Schedule store — recurring prompts fired without human intervention."""

import json
import math
import re
import time
import threading
import uuid
from pathlib import Path

from wingsdesk.server import once
from wingsdesk.server.work_store import read_rows, write_json


# Interval parsing: "every 30m", "every 1h", "every 2h", "daily at 09:00"
_INTERVAL_RE = re.compile(
    r"every\s+(\d+)\s*(m|min|h|hr|d|day)s?\b",
    re.IGNORECASE
)
_DAILY_RE = re.compile(
    r"daily\s+at\s+(\d{1,2}):(\d{2})\b",
    re.IGNORECASE
)

# Upper bound for an explicit send time (2100-01-01). Anything beyond this is
# a mistake or an attack: it never fires, so the row sticks in the list forever.
MAX_SEND_AT = 4102444800.0

MAX_INTERVAL = 366 * 86400  # one year

MAX_PROMPT = 10_000  # characters; more is refused with words, never cut


def parse_schedule_spec(spec: str) -> tuple[int | None, str | None]:
    """Parse natural-language schedule spec.
    Returns (interval_seconds, None) for intervals, or (None, cron_expr) for daily.
    Returns (None, None) if unparseable.
    """
    spec = spec.strip()
    m = _INTERVAL_RE.search(spec)
    if m:
        val = int(m.group(1))
        unit = m.group(2).lower()
        if unit in ("m", "min"):
            secs = val * 60
        elif unit in ("h", "hr"):
            secs = val * 3600
        elif unit in ("d", "day"):
            secs = val * 86400
        else:
            return (None, None)
        if secs > MAX_INTERVAL:
            return (None, None)
        if secs < 60:
            secs = 60  # minimum 1 minute
        return (secs, None)

    dm = _DAILY_RE.search(spec)
    if dm:
        hour, minute = int(dm.group(1)), int(dm.group(2))
        if hour > 23 or minute > 59:
            return (None, None)  # refused with words: 25:00 must not become 01:00
        # Store as "HH:MM" for daily; we compute next_run from current time
        return (86400, f"{hour:02d}:{minute:02d}")  # interval=1 day, time hint

    return (None, None)


def compute_next_run(
    interval_seconds: int,
    last_run: float | None,
    daily_at: str | None = None,
) -> float:
    """Compute next run timestamp. daily_at is "HH:MM" for daily schedules."""
    now = time.time()
    if last_run is None:
        if daily_at:
            # First run: today at HH:MM, or tomorrow if already past
            parts = daily_at.split(":")
            hour, minute = int(parts[0]), int(parts[1])
            from datetime import datetime
            today = datetime.fromtimestamp(now)
            target = today.replace(hour=hour, minute=minute, second=0, microsecond=0)
            ts = target.timestamp()
            if ts <= now:
                from datetime import timedelta
                target = target + timedelta(days=1)
                ts = target.timestamp()
            return ts
        return now + interval_seconds
    if daily_at:
        from datetime import datetime, timedelta
        last_dt = datetime.fromtimestamp(last_run)
        parts = daily_at.split(":")
        hour, minute = int(parts[0]), int(parts[1])
        next_dt = last_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if next_dt <= last_dt:
            next_dt = next_dt + timedelta(days=1)
        return next_dt.timestamp()
    return last_run + interval_seconds


class ScheduleStore:
    def __init__(self, path: str):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._schedules: list[dict] = []
        self._lock = threading.Lock()
        self._callbacks: list = []
        self._load()

    def _load(self):
        self._schedules = read_rows(self._path, "scheduled messages", lambda s: isinstance(s.get("id"), str)
                                    and type(s.get("next_run", 0)) in (int, float))
        self._kept = json.dumps(self._schedules)

    def _save(self, refused=True):
        """What could not be saved is not shown either: back to how it was before. Not after a message was sent, or it
        would be sent again and again. The file may still have it then, so never go back to the file."""
        try:
            write_json(self._path, self._schedules, indent=2, ensure_ascii=False)
        except Exception:
            if refused:
                self._schedules = json.loads(self._kept)
            else:
                self._kept = json.dumps(self._schedules)
            raise
        self._kept = json.dumps(self._schedules)

    def on_change(self, callback):
        """Register callback(action, schedule) on any change."""
        self._callbacks.append(callback)

    def _fire(self, action: str, schedule: dict):
        for cb in self._callbacks:
            try:
                cb(action, schedule)
            except Exception:
                pass

    def list_all(self, active_only: bool = False) -> list[dict]:
        with self._lock:
            result = list(self._schedules)
        if active_only:
            result = [s for s in result if s.get("active", True)]
        return result

    def get(self, schedule_id: str) -> dict | None:
        with self._lock:
            for s in self._schedules:
                if s.get("id") == schedule_id:
                    return dict(s)
            return None

    def create(
        self,
        prompt: str,
        targets: list[str],
        channel: str = "general",
        interval_seconds: int | None = None,
        daily_at: str | None = None,
        one_shot: bool = False,
        send_at: float | None = None,
        created_by: str = "user",
        refs: list[dict] | None = None,
        request: str | None = None,
        co_owner: dict | None = None,
    ) -> dict:
        """Create a schedule. Either interval_seconds or daily_at must be set.
        If one_shot=True, the schedule auto-deletes after firing once.
        If send_at is provided (epoch), use it as next_run directly.
        `refs`: the # tags picked in the message; they are checked again when it is sent.
        `request`: once.mark(). The same one again gives the schedule that is there. A single one that was sent already is
        gone, and its time is over: it is refused below, so nothing is sent twice.
        `co_owner`: the member with Full system access whose message it is, see server/co_owner.py.
        """
        schedule_id = str(uuid.uuid4())[:8]
        now = time.time()
        last_run = None
        if daily_at:
            interval_seconds = 86400
        if send_at is not None:
            try:
                send_at = float(send_at)
            except (TypeError, ValueError, OverflowError):
                # OverflowError: JSON ints are arbitrary precision, so a
                # 400-digit literal reaches float() and blows up there.
                raise ValueError("That time is not a real moment")
            # NaN loses every comparison, so an unchecked NaN would slip past
            # the past-time guard below and then be written to the JSON store
            # as a bare NaN, which no later read of that file can parse.
            if not math.isfinite(send_at) or send_at > MAX_SEND_AT:
                raise ValueError("That time is not a real moment")
            if send_at <= now:
                raise ValueError("That time has already passed. This message may have been sent already: look in the chat first, then choose a later time." if request
                                 else "That time has already passed - pick a later one")
            next_run = send_at
            if one_shot:
                # A one-shot is defined solely by next_run. Keeping daily_at
                # would claim a daily recurrence the schedule does not have,
                # and the schedules bar renders that field verbatim.
                daily_at = None
        else:
            next_run = compute_next_run(
                interval_seconds or 86400,
                last_run,
                daily_at=daily_at,
            )
        with self._lock:
            if before := once.find(self._schedules, request):
                return dict(before)
            s = {
                "id": schedule_id,
                "prompt": prompt.strip(),
                "targets": [t.strip().lstrip("@") for t in targets if t.strip()],
                "channel": channel or "general",
                "interval_seconds": interval_seconds or 86400,
                "daily_at": daily_at,
                "next_run": next_run,
                "created_at": now,
                "last_run": None,
                "active": True,
                "one_shot": one_shot,
                "created_by": created_by,
            }
            if refs:
                s["refs"] = refs
            if request:
                s["request"] = request
            if co_owner:
                s["co_owner"] = co_owner
            self._schedules.append(s)
            self._save()
        self._fire("create", s)
        return dict(s)

    def run_due(self) -> list[dict]:
        """Return list of schedules that are due (next_run <= now). Does not update."""
        now = time.time()
        with self._lock:
            for s in self._schedules:
                # The clock was ahead and is right again: don't wait for the time it showed then.
                if (s.get("last_run") or 0) > now and not s.get("one_shot"):
                    s["next_run"] = min(s.get("next_run", 0), compute_next_run(
                        s.get("interval_seconds", 3600), now, daily_at=s.get("daily_at")))
            due = [s for s in self._schedules if s.get("active") and s.get("next_run", 0) <= now]
        return [dict(s) for s in due]

    def still_due(self, schedule_id: str) -> dict | None:
        """The schedule as it is now, if it is still to be sent. Others were sent since run_due(), and meanwhile
        somebody may have paused, moved, changed or deleted this one."""
        s = self.get(schedule_id)
        return s if s and s.get("active") and s.get("next_run", 0) <= time.time() else None

    def sent(self, schedule: dict) -> dict | None:
        """`schedule` (from still_due) was sent: once is over, a repeating one gets its next time.
        A new time chosen while it was being sent stays, so it is compared under the same lock that writes."""
        with self._lock:
            s = next((s for s in self._schedules if s.get("id") == schedule["id"]), None)
            if not s or s.get("next_run") != schedule.get("next_run"):
                return None
            if s.get("one_shot") and not (s.get("before") or {"one_shot": True}).get("one_shot"):
                self._restore(s)  # a co-owner made the owner's repeating message a single one: that one was sent
            elif s.get("one_shot"):
                self._schedules.remove(s)
            else:
                now = time.time()
                s["last_run"] = now
                s["next_run"] = compute_next_run(s.get("interval_seconds", 3600), now, daily_at=s.get("daily_at"))
            self._save(refused=False)
            result = dict(s)
            there = s in self._schedules
        self._fire("update" if there else "delete", result)
        return result

    def update(self, schedule_id: str, prompt: str, when: dict | None = None, refs: list[dict] | None = None,
               by: str = "", co_owner: dict | None = None) -> dict | None:
        """Change the words, and the time when `when` is given: {interval_seconds, daily_at, one_shot, next_run}.
        A paused schedule stays paused. Without a new time the next run stays where it was.
        `refs`: the # tags in the new words; None leaves them as they are.
        `by`, `co_owner`: whose words they are now. What a co-owner changes is kept as it was, and comes back when that
        person's access ends (co_owner_ended)."""
        with self._lock:
            s = next((s for s in self._schedules if s.get("id") == schedule_id), None)
            if not s:
                return None
            before = dict(s)
            s.update(when or {}, prompt=prompt.strip())
            if co_owner:
                if (s.get("co_owner") or {}).get("member") != co_owner["member"]:
                    s["before"] = before
                    s.pop("toggled", None)
                s.update(co_owner=co_owner, created_by=by)
            else:
                s.pop("before", None)
                if s.pop("co_owner", None):
                    s["created_by"] = by
            if refs is not None:
                s.pop("refs", None)
                if refs:
                    s["refs"] = refs
            try:
                self._save()
            except Exception:
                s.clear()
                s.update(before)
                raise
            result = dict(s)
        self._fire("update", result)
        return result

    def rename_channel(self, old_name: str, new_name: str):
        self._move(old_name, channel=new_name)

    def delete_channel(self, name: str):
        """Paused and kept in #general: it must not go on in a channel that is gone."""
        self._move(name, channel="general", active=False)

    def _move(self, name, **values):
        with self._lock:
            moved = [s for s in self._schedules if s.get("channel", "general") == name]
            for s in moved:
                while s:
                    s.update(values)
                    s = s.get("before")
            if moved:
                self._save()
        for s in moved:
            self._fire("update", dict(s))

    def delete(self, schedule_id: str, sent=False) -> dict | None:
        with self._lock:
            for i, s in enumerate(self._schedules):
                if s.get("id") == schedule_id:
                    removed = self._schedules.pop(i)
                    self._save(refused=not sent)
                    result = dict(removed)
                    break
            else:
                return None
        self._fire("delete", result)
        return result

    @staticmethod
    def _restore(s):
        """The version from before a co-owner changed it. A single one whose time passed meanwhile waits for its owner, paused."""
        before, now = s["before"], time.time()
        s.clear()
        s.update(before)
        if s.get("next_run", 0) <= now:
            if s.get("one_shot"):
                s["active"] = False
            else:
                s["next_run"] = compute_next_run(s.get("interval_seconds", 3600), now, daily_at=s.get("daily_at"))

    def co_owner_ended(self, member, holds) -> tuple[int, int, int]:
        """The access of this member is over: his messages go, those he changed are again as they were, and those of others that he
        started are paused again. `holds`: who still is a co-owner. -> (deleted, put back, left paused)"""
        deleted, back, paused, fired = 0, 0, 0, []
        with self._lock:
            for s in list(self._schedules):
                his = (s.get("co_owner") or {}).get("member") == member
                if not his and (s.get("toggled") or {}).get("member") != member:
                    continue
                was = s.get("active", True)
                while (who := s.get("co_owner")) and not holds(who["member"]) and "before" in s:
                    self._restore(s)
                if s.get("co_owner") and not holds(s["co_owner"]["member"]):
                    self._schedules.remove(s)
                    deleted += 1
                    fired.append(("delete", dict(s)))
                    continue
                back += his
                toggled = s.pop("toggled", None)
                if toggled and toggled["member"] == member and not toggled["active"]:
                    s["active"] = False  # he started what was paused
                elif toggled and toggled["member"] != member:
                    s["toggled"] = toggled
                if not s.get("active", True) and (was or toggled and toggled["member"] == member):
                    paused += 1
                fired.append(("update", dict(s)))
            if fired:
                self._save(refused=False)
        for action, s in fired:
            self._fire(action, s)
        return deleted, back, paused

    def toggle(self, schedule_id: str, co_owner: dict | None = None) -> dict | None:
        """`co_owner`: who did it, with how it stood before, if it is not his own message."""
        with self._lock:
            for s in self._schedules:
                if s.get("id") == schedule_id:
                    if not co_owner:
                        s.pop("toggled", None)
                    elif (s.get("co_owner") or {}).get("member") != co_owner["member"]:
                        s["toggled"] = dict(member=co_owner["member"], active=(s.get("toggled") or {"active": s.get("active", True)})["active"])
                    s["active"] = not s.get("active", True)
                    self._save()
                    result = dict(s)
                    break
            else:
                return None
        self._fire("update", result)
        return result
