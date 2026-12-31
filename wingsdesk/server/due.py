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
_PAST = re.compile(r'\b(?:ran|finished|ended|took|completed|was done|was ready)\s*$', re.I)

_PROMISE = re.compile(r'\b(?:results?|list|update|status|checkpoint|delivery|handover|report|ready|finish|'
                      r'deliver|post|send|reply|review|done|ETA)\s*$', re.I)


def _times(text, start, promise=False):
    for m in _REL.finditer(text):
        if _PAST.search(text[:m.start()]) or re.match(r"\s*yesterday\b", text[m.end():], re.I):
            continue
        if promise and not _PROMISE.search(text[:m.start()]):
            continue
        remaining, n, unit = m.groups()
        if remaining and not re.match(r"\s*(?:$|[.,!?;:]|(?:left|remaining|to|more)\b)", text[m.end():], re.I):
            continue
        if not n and not re.search(r'\b(next|the|another)\b', m[0], re.I):
            continue
        count = _NUMBER.get((n or 'one').lower()) or float(n)
        if count:
            yield start + count * ({'h': 3600, 'd': 86400, 'm': 60}[unit[0].lower()])
    for m in _CLOCK.finditer(text):
        if _PAST.search(text[:m.start()]) or re.match(r"\s*yesterday\b", text[m.end():], re.I):
            continue
        if (promise or m[0].lower().startswith('at')) and not m[0].lower().startswith('eta') and not _PROMISE.search(text[:m.start()]):
            continue
        tomorrow, hour, minute, suffix = m.groups()
        if hour.isdigit():
            if minute is None and not suffix and re.match(r"\s+[a-zA-Z]", text[m.end():]):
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
        elif hour > 23 or (minute is None and m[0].lower().startswith("at")):
            continue
        dt = datetime.fromtimestamp(start).replace(hour=hour, minute=int(minute or 0), second=0, microsecond=0)
        if tomorrow or dt.timestamp() < start:
            dt += timedelta(days=1)
        yield dt.timestamp()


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
