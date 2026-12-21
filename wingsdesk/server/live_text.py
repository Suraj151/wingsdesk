"""One text that several people write at the same time.

The editor sends its changes as CodeMirror change sets (ChangeSet.toJSON), made for a certain version. This keeps the one
valid text and puts them in order, as @codemirror/collab expects: who is behind is told so, takes what is new, and sends
again. Positions count UTF-16 units, as in the editor; lines end with a line feed.
"""
from collections import deque
import difflib
import re

from .changes import ChangesError

UPDATES, HISTORY = 100, 4000     # updates in one push, and kept for those who are behind
BYTES, ANSWER = 8_000_000, 1_000_000  # kept at most, and sent at most to one who is behind: then the whole text is shorter
ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
WIDE = "utf-16-le"


def check(ok, message="Invalid change", status=422):
    if not ok:
        raise ChangesError(status, message)


def units(text):
    return len(text.encode(WIDE)) // 2


def apply(raw, changes, most):
    """The text after one change set, both as UTF-16 bytes. Refuses a set that does not fit the text exactly."""
    check(isinstance(changes, list) and len(changes) <= 20000)
    out, at, size = [], 0, 0
    for part in changes:
        if type(part) is int:
            keep, text = part, None
        else:
            check(isinstance(part, list) and part and type(part[0]) is int and all(isinstance(s, str) for s in part[1:]))
            keep, text = part[0], part[1:]
            check(not any("\n" in s or "\r" in s or "\0" in s for s in text))
        check(keep >= 0 and at + 2 * keep <= len(raw))
        if text is None:
            out.append(raw[at:at + 2 * keep])
        else:
            try:
                out.append("\n".join(text).encode(WIDE))
            except UnicodeEncodeError:
                check(False)
        at += 2 * keep
        size += len(out[-1])
        check(size <= 4 * most, "The file is too large to edit here.", 413)
    check(at == len(raw))
    new = b"".join(out)
    try:
        text = new.decode(WIDE)  # half of an emoji would not decode
    except UnicodeDecodeError:
        check(False)
    check(len(text.encode()) <= most, "The file is too large to edit here.", 413)
    return new


def between(old, new):
    """The change set that makes `new` out of `old`: what another program wrote into the file, as edits of those places."""
    if old == new:
        return None
    a, b = old.splitlines(True), new.splitlines(True)
    parts = []

    def keep(n):
        if n:
            if parts and type(parts[-1]) is int:
                parts[-1] += n
            else:
                parts.append(n)

    def put(x, y):
        # Within changed lines only what really differs, so that a cursor beside it stays where it is.
        start = 0
        while start < min(len(x), len(y)) and x[start] == y[start]:
            start += 1
        end = 0
        while end < min(len(x), len(y)) - start and x[-1 - end] == y[-1 - end]:
            end += 1
        keep(units(x[:start]))
        gone, came = x[start:len(x) - end], y[start:len(y) - end]
        if gone or came:
            parts.append([units(gone), *(came.split("\n") if came else [])])
        keep(units(x[len(x) - end:]))

    head = tail = 0  # the same at both ends: comparing every line with every other takes seconds in a long file
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    keep(units("".join(a[:head])))
    rest = units("".join(a[len(a) - tail:]))
    a, b = a[head:len(a) - tail], b[head:len(b) - tail]
    if len(a) * len(b) > 25_000_000:
        put("".join(a), "".join(b))  # very long files: one piece is quicker, and as right
    else:
        for kind, i, j, k, l in difflib.SequenceMatcher(None, a, b).get_opcodes():
            x, y = "".join(a[i:j]), "".join(b[k:l])
            keep(units(x)) if kind == "equal" else put(x, y)
    keep(rest)
    return parts


def _pieces(changes):
    """(length in the old text, what stands there now or None for unchanged)."""
    return [[p, None] if type(p) is int else [p[0], "\n".join(p[1:])] for p in changes]


def over(changes, other):
    """`changes`, made for the same text as `other`, so that they fit the text after `other`. Nothing that `other` wrote is
    deleted. Where both wrote at one place, `other` stands first. The same as changes.map(other) in the editor."""
    a, b, out = _pieces(changes), _pieces(other), []

    def add(length, text=None):
        if text is None and not length:
            return
        last = out[-1] if out else None
        if last and text is None and last[1] is None:
            last[0] += length
        elif last and text is not None and last[1] is not None:
            last[0] += length
            last[1] += text
        else:
            out.append([length, text])

    i = j = 0
    while i < len(a) or j < len(b):
        if j < len(b) and b[j][1]:  # written by the other: kept
            add(units(b[j][1]))
            b[j][1] = ""
        if i < len(a) and a[i][1]:
            add(0, a[i][1])
            a[i][1] = ""
        if j < len(b) and not b[j][0]:
            j += 1
            continue
        if i < len(a) and not a[i][0]:
            i += 1
            continue
        if i >= len(a) or j >= len(b):
            check(i >= len(a) and j >= len(b))
            break
        n = min(a[i][0], b[j][0])
        if b[j][1] is None:  # still there
            add(n, None if a[i][1] is None else "")
        a[i][0] -= n
        b[j][0] -= n
    return [n if text is None else [n, *(text.split("\n") if text else [])] for n, text in out]


def moved(changes, places):
    """Where these places of the old text are in the new one: [(position, side)]. side 1: behind what is written there."""
    result = []
    for place, side in places:
        old = new = 0
        for gone, text in _pieces(changes):
            end = old + gone
            size = gone if text is None else units(text)
            if text is None:
                if place < end or place == end and side < 0:
                    break
            elif place < end or place == old and side < 0:
                old, new = place, new if side < 0 else new + size  # its text was replaced
                break
            old, new = end, new + size
        result.append(new + max(0, place - old))
    return result


def weight(update):
    return 100 + sum(len(part) + 4 for c in update["changes"] if isinstance(c, list) for part in c[1:]) + 8 * len(update["changes"])


class LiveText:
    def __init__(self, text, most):
        self.raw, self.most = text.encode(WIDE), most
        self.version, self.updates, self.size = 0, deque(), 0
        self.known = {}  # (client, id) -> version, for what is still in the history

    @property
    def text(self):
        return self.raw.decode(WIDE)

    def _add(self, raw, client, key, changes):
        self.raw, self.version = raw, self.version + 1
        update = dict(version=self.version, client=client, id=key, changes=changes)
        self.updates.append(update)
        self.known[client, key] = self.version
        self.size += weight(update)
        while len(self.updates) > HISTORY or self.size > BYTES and len(self.updates) > 1:
            old = self.updates.popleft()
            self.size -= weight(old)
            self.known.pop((old["client"], old["id"]), None)
        return update

    def push(self, client, version, updates):
        """The new updates in order, or None if the sender is behind. Sent twice counts once. All of them or none."""
        check(isinstance(client, str) and ID.fullmatch(client) and type(version) is int and 0 <= version <= self.version)
        check(isinstance(updates, list) and 0 < len(updates) <= UPDATES and all(
            isinstance(u, dict) and isinstance(u.get("id"), str) and ID.fullmatch(u["id"]) for u in updates))
        check(len({u["id"] for u in updates}) == len(updates))
        if any((client, u["id"]) in self.known for u in updates) or version != self.version:
            return None  # an answer got lost: the stream shows what counted already
        raw, steps = self.raw, []
        for u in updates:
            raw = apply(raw, u.get("changes"), self.most)
            steps.append(raw)
        return [self._add(step, client, u["id"], u["changes"]) for step, u in zip(steps, updates)]

    def since(self, version):
        """What came after this version, or None if that is no longer known here."""
        check(type(version) is int and version >= 0)
        if version > self.version or version < self.version - len(self.updates):
            return None
        late = [u for u in self.updates if u["version"] > version]
        return None if sum(map(weight, late)) > ANSWER else late

    def merge(self, base, text, client, key):
        """Another program changed the file from `base` to `text`: an ordinary update, so nobody loses the place or what is
        not sent yet. What was typed here since `base` stays."""
        changes = between(base, text)
        if changes and (typed := between(base, self.text)):
            changes = over(changes, typed)
        if not changes or all(type(p) is int for p in changes):
            return None
        return self._add(apply(self.raw, changes, self.most), client, key, changes)
