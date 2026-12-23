"""One text that several people write at the same time.

The editor sends its changes as CodeMirror change sets (ChangeSet.toJSON), made for a certain version. This keeps the one
valid text and puts them in order, as @codemirror/collab expects: who is behind is told so, takes what is new, and sends
again. Positions count UTF-16 units, as in the editor; lines end with a line feed.
"""
from collections import deque
from itertools import islice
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


def shaped(changes):
    """A change set as the editor writes it (ChangeSet.toJSON), before anything is done with it."""
    check(isinstance(changes, list) and len(changes) <= 20000)
    for part in changes:
        if type(part) is int:
            check(part >= 0)
        else:
            check(isinstance(part, list) and part and type(part[0]) is int and part[0] >= 0
                  and all(isinstance(s, str) and not ("\n" in s or "\r" in s or "\0" in s) for s in part[1:]))
    out = []  # as ChangeSet.fromJSON(...).toJSON() would give it: no empty kept parts, kept parts joined
    for part in changes:
        if type(part) is int and out and type(out[-1]) is int:
            out[-1] += part
        elif part != 0:
            out.append(part)
    return out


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


class _Sections:
    """Walks a change set the way CodeMirror's SectionIter does: `ins` -1 unchanged, otherwise the length written there."""

    def __init__(self, changes):
        self.parts, self.i = _pieces(changes), 0
        self.next()

    def next(self):
        if self.i < len(self.parts):
            self.len, self.text = self.parts[self.i]
            self.ins = -1 if self.text is None else units(self.text)
            self.i += 1
        else:
            self.len, self.ins, self.text = 0, -2, None
        self.off = 0

    @property
    def done(self):
        return self.ins == -2

    def forward(self, n):
        if n == self.len:
            self.next()
        else:
            self.len -= n
            self.off += n


def _add(sections, texts, length, ins, text=None):
    """CodeMirror's addSection and addInsert together."""
    if not (length == 0 and ins <= 0):
        last = len(sections) - 1
        if last >= 0 and ins <= 0 and ins == sections[last][1]:
            sections[last][0] += length
        elif last >= 0 and length == 0 and sections[last][0] == 0:
            sections[last][1] += ins
        else:
            sections.append([length, ins])
            texts.append(None)
    if text:
        texts[-1] = (texts[-1] or "") + text


def over(changes, other, first=False):
    """`changes`, made for the same text as `other`, so that they fit the text after `other`: exactly ChangeSet.map(other,
    first) of the editor, ported from @codemirror/state mapSet, so that the server and every editor come to the same text.
    first False: where both wrote at one place, `other` stands first."""
    old = lambda c: sum(p if type(p) is int else p[0] for p in c)
    check(old(changes) == old(other), "The change does not fit the text.")  # also: never an endless loop below
    if len(other) <= 1 and all(type(p) is int for p in other):
        return [p if type(p) is int or p[1:] != [""] else [p[0]] for p in changes]  # as the editor: unchanged
    sections, texts = [], []
    a, b, inserted = _Sections(changes), _Sections(other), -1
    while True:
        if a.done and b.len or b.done and a.len:
            check(False, "The change does not fit the text.")
        elif a.ins == -1 and b.ins == -1:
            n = min(a.len, b.len)
            _add(sections, texts, n, -1)
            a.forward(n)
            b.forward(n)
        elif b.ins >= 0 and (a.ins < 0 or inserted == a.i or a.off == 0 and (b.len < a.len or b.len == a.len and not first)):
            n = b.len
            _add(sections, texts, b.ins, -1)
            while n:
                piece = min(a.len, n)
                check(piece or not a.done, "The change does not fit the text.")
                if a.ins >= 0 and inserted < a.i and a.len <= piece:
                    _add(sections, texts, 0, a.ins, a.text)
                    inserted = a.i
                a.forward(piece)
                n -= piece
            b.next()
        elif a.ins >= 0:
            n, left = 0, a.len
            while left:
                if b.ins == -1:
                    piece = min(left, b.len)
                    n += piece
                    left -= piece
                    b.forward(piece)
                elif b.ins == 0 and b.len < left:
                    left -= b.len
                    b.next()
                else:
                    break
            _add(sections, texts, n, a.ins if inserted < a.i else 0, a.text if inserted < a.i else None)
            inserted = a.i
            a.forward(a.len - left)
        elif a.done and b.done:
            break
        else:
            check(False, "The change does not fit the text.")
    return [n if ins < 0 else [n, *((t or "").split("\n") if ins else [])] for (n, ins), t in zip(sections, texts)]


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


def touched(changes):
    """The places of the old text that a change set replaces, deletes or writes at: [(from, to)], in order."""
    out, at = [], 0
    for part in changes:
        if type(part) is int:
            at += part
        else:
            out.append((at, at + part[0]))
            at += part[0]
    return out


def apart(a, b):
    """No place of `a` touches a place of `b`, not even at one point. Then mapping only moves positions, and gives the same
    in every order and in any grouping: an editor that composes several updates before mapping (@codemirror/collab
    receiveUpdates) ends with exactly the text the server has. Where they touch, ChangeSet.map is not the same over a
    composition as over its parts, so the server must not choose for the editor."""
    x, y, i, j = touched(a), touched(b), 0, 0
    while i < len(x) and j < len(y):
        if x[i][1] < y[j][0]:
            i += 1
        elif y[j][1] < x[i][0]:
            j += 1
        else:
            return False
    return True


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
        """The new updates in order, or None if the sender must pull first. Sent twice counts once. All of them or none.

        Made on an older version (another editor was quicker): rebased on what came since on the server (operational
        transformation, as Google Docs and Wave do), instead of sending the writer back to pull and send again. Each update
        is mapped over the newer ones (ChangeSet.map, `over`), which are in turn mapped over it with themselves first:
        what receiveUpdates() in every editor does with them, so all end with the same text. Only where an update
        touches the same place as a newer one (apart() False) does the editor rebase it itself, as before. None: that
        version left the history, the sender's own newer updates are still to be pulled, the same place, or a repeat."""
        check(isinstance(client, str) and ID.fullmatch(client) and type(version) is int and 0 <= version <= self.version)
        check(isinstance(updates, list) and 0 < len(updates) <= UPDATES and all(
            isinstance(u, dict) and isinstance(u.get("id"), str) and ID.fullmatch(u["id"]) for u in updates))
        check(len({u["id"] for u in updates}) == len(updates))
        if any((client, u["id"]) in self.known for u in updates):
            return None  # an answer got lost: the stream shows what counted already
        newer = self.since_log(version)
        if newer is None or any(u["client"] == client for u in newer):
            return None  # too old to rebase here, or its own updates came back meanwhile: it pulls and sends again
        others, steps, raw = [u["changes"] for u in newer], [], self.raw
        for u in updates:
            changes = shaped(u.get("changes"))
            for i, other in enumerate(others):  # also refuses a set that does not fit the text it was made for
                try:
                    mapped = over(changes, other)
                except ChangesError:
                    return None  # not made for that version: as before, it pulls and sends again
                if not apart(changes, other):
                    return None  # the same place: the editor rebases it itself, as it always did
                changes, others[i] = mapped, over(other, changes, True)
            raw = apply(raw, changes, self.most)
            steps.append((raw, changes))
        return [self._add(step, client, u["id"], changes) for (step, changes), u in zip(steps, updates)]

    def since_log(self, version):
        """The updates after `version` from the history, or None if some of them are no longer there."""
        if version == self.version:
            return []
        if version < self.version - len(self.updates):
            return None
        return [u for u in islice(self.updates, len(self.updates) - (self.version - version), None)]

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
