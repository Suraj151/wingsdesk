"""Delivery clocks use the original message time, independently of activity."""
from datetime import datetime, timedelta
import re

_NUMBER = dict(half=0.5, an=1, a=1, one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10)
_REL = re.compile(r"\b(?:(?:in|within|by|next)\s+(?:(?:the|next)\s+)?"
                  r"|i(?:'ll| will| can)\s+(?:give you(?: another)?|wait (?:only for|for only))\s+"
                  r"|take another\s+|(?P<remaining>you have)\s+)"
                  r'(?:(\d{1,4}(?:\.\d+)?|' + '|'.join(_NUMBER) + r')\s*(?:an?\s+)?)?(days?|hours?|hrs?|minutes?|mins?)\b', re.I)
_CLOCK = re.compile(r'\b(?:(?:by|at|till|until|before|ETA)\s+|(?=tomorrow\s+morning))(?:(tomorrow)\s+)?'
                    r'(morning|noon|eod|midnight|\d{1,2})(?:[:.]([0-5]\d))?(?:\s*(am|pm))?\b'
                    r'(?![:.]\d|\s*(?:hours?|minutes?|days?|hrs?|mins?)\b)', re.I)
_PAST = ("ran", "finished", "ended", "took", "completed", "was done", "was ready")
_PROMISE = ("result", "results", "list", "update", "status", "checkpoint", "delivery", "handover", "report", "ready", "finish",
            "deliver", "post", "send", "reply", "review", "done", "eta")
_YESTERDAY = re.compile(r"\s*yesterday\b", re.I)
_LEFT = re.compile(r"\s*(?:$|[.,!?;:]|(?:left|remaining|to|more)\b)", re.I)
_WORD = re.compile(r"\s+[a-zA-Z]")


def _ends(before, words):
    """Whether it ends in one of these as a whole word: "ran", not "Iran"."""
    before = before.casefold()
    return before.endswith(words) and re.search(rf"\b(?:{'|'.join(words)})$", before)


def _before(text, end):
    """The last words before a time. Only these are looked at, not the whole text again for every time in it."""
    words = text[max(0, end - 32):end].rstrip()
    if len(words) >= 16 or end <= 32:  # the longest word looked for has ten letters
        return words
    while end and text[end - 1].isspace():
        end -= 1
    return text[max(0, end - 32):end]


def _times(text, start, promise=False):
    for m in _REL.finditer(text):
        before = _before(text, m.start())
        if promise and not _ends(before, _PROMISE) or _ends(before, _PAST) or _YESTERDAY.match(text, m.end()):
            continue
        remaining, n, unit = m.groups()
        if remaining and not _LEFT.match(text, m.end()):
            continue
        if not n and not re.search(r'\b(next|the|another)\b', m[0], re.I):
            continue
        count = _NUMBER.get((n or 'one').lower()) or float(n)
        if count:
            yield start + count * ({'h': 3600, 'd': 86400, 'm': 60}[unit[0].lower()])
    day = datetime.fromtimestamp(start)
    seen = {}
    for m in _CLOCK.finditer(text):
        at = m[0][:2].lower() == "at"
        if at and m[2].isdigit() and not m[3] and not m[4]:
            continue  # "at 5" is no time of day
        before = _before(text, m.start())
        if (promise or at) and m[0][:3].lower() != 'eta' and not _ends(before, _PROMISE):
            continue
        if _ends(before, _PAST) or _YESTERDAY.match(text, m.end()):
            continue
        tomorrow, hour, minute, suffix = m.groups()
        if hour.isdigit():
            if minute is None and not suffix and _WORD.match(text, m.end()):
                continue
            hour = int(hour)
        else:
            if minute or suffix:
                continue
            hour, minute = {"morning": (7, 0), "noon": (12, 0), "midnight": (0, 0), "eod": (23, 59)}[hour.lower()]
        if suffix:
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if suffix.lower() == 'pm' else 0)
        elif hour > 23:
            continue
        key = hour, int(minute or 0), bool(tomorrow)
        if key not in seen:
            dt = day.replace(hour=hour, minute=key[1], second=0, microsecond=0)
            if tomorrow or dt.timestamp() < start:
                dt += timedelta(days=1)
            seen[key] = dt.timestamp()
        yield seen[key]


def due_time(words, said_at):
    return min(_times(words, said_at), default=None)


def revised_time(words, said_at):
    """An explicit replacement takes precedence over earlier times in the explanation."""
    parts = re.split(r"\bnew\s+time\b\s*(?:is\s+|[:=-]\s*)?", words, flags=re.I)
    if len(parts) == 1:
        return due_time(words, said_at)
    return due_time("ETA " + parts[-1], said_at)


def promised_times(text, said_at):
    return sorted(set(_times(text, said_at, True)))


def checkpoints(said_at, due):
    return sorted({t for t in ((said_at + due) / 2, due - 600) if said_at < t < due})


def slip_state(now, due, last_answer, *, start=None):
    if now >= due:
        return 'overdue'
    if last_answer and last_answer[1] == 'will_slip':
        return 'warn_owner'
    marks = checkpoints(due - 7200 if start is None else start, due)
    missing = [t for t in marks if t <= now and (not last_answer or last_answer[0] < t)]
    if not missing:
        return 'ok'
    return 'warn_owner' if now - missing[0] >= 300 else 'ask'


def may_report(point, state):
    if state == 'delivered':
        for gate in point.get('gates', []):
            if not isinstance(gate, dict) or not isinstance(gate.get('name'), str) or not gate['name'].strip():
                return False, 'Delivery check has no name'
            if gate.get('passed') is not True:
                return False, 'Blocked by ' + gate['name']
    return True, ''
