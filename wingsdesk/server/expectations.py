"""Expectations: what the owner asked for or decided, in their own words, and whether it was delivered.

An agent takes a point down from a message of the owner (the words must stand in that message). A point holds for that request
(task), or it is a lasting decision for its channel, or for everywhere when the person confirmed that. Lasting decisions come
back at the start of later work: the ones that share words in full, all others as a short index, because the agent judges
meaning and the app does not. What was delivered belongs to one request, never to the decision itself: that stays active.

This first version is for this computer's private channels. A point never leaves the channels it holds in.
"""

import json
import re
import time

from wingsdesk.server.work_store import Store

MAX_WORDS = 300       # of the quote
MAX_WHEN = 80         # when it applies
MAX_PROOF = 600
KEEP = 500            # points of one channel; finished requests go first
MAX_LASTING = 200     # decisions of one channel
REPORTS = 20          # newest reports kept with one point
BRIEF = 900           # characters that go with a request
STATES = ("delivered", "not_delivered", "not_tested")
KINDS = ("do", "keep")  # should happen; must stay as it is
SCOPES = ("task", "channel", "everywhere")
COMMON = frozenset("""a all also an and any are as at be been but by can do does done for from get give has have how i if in into is it its just
like make more must need no not of on one only or other our out please same should so some such than that the their them then there these
they this those to too up us use used user want was we what when where which while who will with work would you your""".split())


class ExpectationError(ValueError):
    """Words for the agent or the person: what to change."""


def terms(text):
    """The words that say what a text is about. Plurals count as the same word."""
    found = re.findall(r"[^\W_]{3,}", str(text).lower())
    return {w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in found} - COMMON


def plain(text):
    return " ".join(str(text).split())


def _line(value, most, name, *, needed=True):
    if not isinstance(value, str):
        raise ExpectationError(f"{name} must be text.")
    value = plain(value)
    if needed and not value:
        raise ExpectationError(f"{name} is missing.")
    if len(value) > most:
        raise ExpectationError(f"{name} can have at most {most} characters; this one has {len(value)}.")
    return value


def _number(value):
    return type(value) is int and value >= 0


def _report(r):
    return (isinstance(r, dict) and r.get("state") in STATES and _number(r.get("request"))
            and all(isinstance(r.get(k, ""), str) for k in ("proof", "by", "checked_by", "note")))


class ExpectationStore(Store):
    def __init__(self, path):
        super().__init__(path)
        self._rows = []
        self._load()

    def _load(self, *, recover=False):
        if recover:
            self._next_id, self._rows = 1, []
        try:
            raw = json.loads(self._path.read_text("utf-8"))
            rows = raw.get("points") if isinstance(raw, dict) else None
            self._check_rows(rows)
            for r in rows:
                if not all(isinstance(r.get(k), str) for k in ("words", "when", "channel", "by")) or not _number(r.get("message_id")):
                    raise ValueError("Invalid point")
                if r.get("scope") not in SCOPES:
                    r["scope"] = "task"       # damaged: the narrowest, never everywhere
                if r.get("kind") not in KINDS:
                    r["kind"] = "do"
                reports = r.get("reports")
                r["reports"] = [x for x in reports if _report(x)] if isinstance(reports, list) else []  # never delivered by accident
            self._rows = rows
            if rows:
                self._next_id = max(r["id"] for r in rows) + 1
        except FileNotFoundError:
            return
        except (ValueError, KeyError, RecursionError, AttributeError):
            if recover:
                raise
            self._preserve_damage()
            self._rows = []

    def _save(self):
        self._write({"points": self._rows})

    # --- Reads ---

    @staticmethod
    def _copy(row):
        return dict(row, reports=[dict(r) for r in row["reports"]])

    @staticmethod
    def _holds(row, channel):
        return not row.get("replaced_by") and (row["scope"] == "everywhere" or row["scope"] == "channel" and row["channel"] == channel)

    def get(self, point_id):
        with self._lock:
            return next((self._copy(r) for r in self._rows if r["id"] == point_id), None)

    def lasting(self, channel):
        """The decisions that hold in this channel, newest first."""
        with self._lock:
            return [self._copy(r) for r in reversed(self._rows) if self._holds(r, channel)]

    def lasting_in(self, point_id, channel):
        """Refuses a point of another channel, with the same words as one that isn't there."""
        if not any(r["id"] == point_id for r in self.lasting(channel)):
            raise ExpectationError(f"There is no point {point_id}.")

    def of_request(self, channel, request):
        """The points of one request: taken down from it, or decided earlier and reported for it."""
        with self._lock:
            return [self._copy(r) for r in self._rows
                    if r["channel"] == channel and r["message_id"] == request and not r.get("replaced_by")
                    or any(x["request"] == request and x.get("channel", r["channel"]) == channel for x in r["reports"])]

    def open_for(self, channel, request):
        """What was asked in this message and has no report yet."""
        return [r for r in self.of_request(channel, request)
                if r["channel"] == channel and r["message_id"] == request and not self.report_of(r, request)]

    def counts(self, channel):
        """request -> {state: number}, with `open` for what has no report and `checked` for a second look."""
        out = {}
        with self._lock:
            for r in self._rows:
                if r.get("replaced_by"):
                    continue
                if r["channel"] == channel and not self.report_of(r, r["message_id"]):
                    one = out.setdefault(r["message_id"], {})
                    one["open"] = one.get("open", 0) + 1
                for x in r["reports"]:
                    if x.get("channel") == channel:
                        one = out.setdefault(x["request"], {})
                        one[x["state"]] = one.get(x["state"], 0) + 1
                        if x["checked_by"] and x["state"] == "delivered":
                            one["checked"] = one.get("checked", 0) + 1
        return out

    def unreported(self, channel, by, since):
        """What this agent took down after `since` and hasn't reported."""
        with self._lock:
            return [self._copy(r) for r in self._rows if r["channel"] == channel and r["by"] == by and r["created"] > since
                    and not r.get("replaced_by") and not self.report_of(r, r["message_id"])]

    @staticmethod
    def report_of(row, request):
        return next((x for x in row["reports"] if x["request"] == request), None)

    def brief(self, channel, text, most=BRIEF, *, focused=False, first=()):
        """The lasting decisions for the start of work, as one line, or "". Those that share words with the request come
        with the person's words. Of the others only when they apply: the agent sees that one fits, also without a shared word."""
        rows = self.lasting(channel)
        if not rows:
            return ""
        asked = terms(text)

        def fit(r):
            when = asked & terms(r["when"])
            return len(when) * 2 + len((asked & terms(r["words"])) - when)
        rows.sort(key=lambda r: (fit(r), r["channel"] == channel, r["id"]), reverse=True)
        if first:
            # Decisions the agent was corrected on lead, newest correction first, whatever the request says.
            order = {n: i for i, n in enumerate(first)}
            rows.sort(key=lambda r: order.get(r["id"], len(order)))
        if focused and (asked or first):
            # Keep the owner's wording. The full list remains available on demand.
            selected = []
            seen = set()
            for row in rows:
                if not (fit(row) or row["id"] in first) or row["words"] in seen:
                    continue
                line = f"[{row['id']}] {row['when']}{' (must stay)' if row['kind'] == 'keep' else ''}: “{row['words']}”"
                if sum(map(len, selected)) + len(line) + 100 <= most:
                    selected.append(line)
                    seen.add(row["words"])
                if len(selected) == 5:
                    break
            return ("Owner decisions: " + " ".join(selected) + " " if selected else "") + "Other decisions if needed: chat_expect(action='list')."
        head = "OWNER'S EARLIER DECISIONS (their words; apply each one that fits this work):"
        out, used, rest = [], len(head), []
        room = most - 90  # for the count at the end
        for r in rows:
            line = f" [{r['id']}] {r['when']}{' (must stay)' if r['kind'] == 'keep' else ''}: \u201c{r['words']}\u201d."
            if fit(r) and used + len(line) <= room * 2 // 3:
                out.append(line)
                used += len(line)
            else:
                rest.append(r)
        left = 0
        for n, r in enumerate(rest):
            line = f"{' Others, by number:' if not n else ';'} [{r['id']}] {r['when']}"
            if used + len(line) > room:
                left = len(rest) - n
                break
            out.append(line)
            used += len(line)
        if rest:
            out.append(f"{f'; {left} more' if left else ''}. Read them with chat_expect(action='list').")
        return head + "".join(out)

    # --- Writes ---

    def add(self, message, points, by):
        """Take points down from one message of the owner. All of them or none."""
        text, channel = plain(message["text"]).lower(), message["channel"]
        if not isinstance(points, list) or not 1 <= len(points) <= 20:
            raise ExpectationError("Give 1 to 20 points.")
        fresh = []
        for p in points:
            if not isinstance(p, dict):
                raise ExpectationError("Each point has words, when, kind and scope.")
            words = _line(p.get("words"), MAX_WORDS, "words")
            if len(words) < 4 or words.lower() not in text:
                raise ExpectationError(f"\u201c{words[:80]}\u201d is not in message {message['id']}. Quote the person's own words.")
            kind, scope = p.get("kind", "do"), p.get("scope", "task")
            if kind not in KINDS:
                raise ExpectationError("kind is do (should happen) or keep (must stay as it is).")
            if scope not in SCOPES:
                raise ExpectationError("scope is task, channel or everywhere.")
            row = dict(words=words, when=_line(p.get("when"), MAX_WHEN, "when"), kind=kind, scope=scope)
            if scope == "everywhere":
                row.update(scope="channel", asked_scope="everywhere")  # only the person makes it hold everywhere
            fresh.append(row)
        with self._lock:
            known = {(r["message_id"], r["words"].lower(), r["when"].lower()): r for r in self._rows if r["channel"] == channel}
            out, made, now = [], [], time.time()
            for row in fresh:
                key = (message["id"], row["words"].lower(), row["when"].lower())
                if key not in known:
                    known[key] = dict(id=self._next_id + len(made), message_id=message["id"], channel=channel, by=str(by)[:64],
                                      created=now, updated=now, reports=[], **row)
                    made.append(known[key])
                out.append(known[key])  # or the other agent took the same point down
            if sum(self._holds(r, channel) and r["channel"] == channel for r in self._rows + made) > MAX_LASTING:
                raise ExpectationError(f"#{channel} has {MAX_LASTING} lasting decisions. Ask the person which ones no longer count.")
            if made:
                self._rows += made
                self._next_id += len(made)
                self._trim(channel)
                self._save()
            out = [self._copy(r) for r in out]
        for row in made:
            self._fire("create", self._copy(row))
        return out

    def _trim(self, channel):
        rows = [r for r in self._rows if r["channel"] == channel]
        old = [r for r in rows if not self._holds(r, channel)]
        old.sort(key=lambda r: (not r["reports"] and not r.get("replaced_by"), r["updated"]))
        gone = {r["id"] for r in old[:max(0, len(rows) - KEEP)]}
        if gone:
            self._rows = [r for r in self._rows if r["id"] not in gone]

    def _change(self, point_id, edit):
        with self._lock:
            row = next((r for r in self._rows if r["id"] == point_id), None)
            if row is None:
                raise ExpectationError(f"There is no point {point_id}.")
            edit(row)
            row["updated"] = time.time()
            self._save()
            result = self._copy(row)
        self._fire("update", result)
        return result

    def report(self, point_id, channel, request, state, proof, by):
        """What came of a point in one request. `request` is the message with the request, in `channel`."""
        if state not in STATES:
            raise ExpectationError("state is delivered, not_delivered or not_tested.")
        proof = _line(proof, MAX_PROOF, "proof", needed=state == "delivered")

        def edit(row):
            if row.get("replaced_by"):
                raise ExpectationError(f"Point {point_id} was replaced by point {row['replaced_by']}.")
            own = row["channel"] == channel and row["message_id"] == request
            if not own and not (self._holds(row, channel) and (row["channel"] != channel or request > row["message_id"])):
                raise ExpectationError(f"Point {point_id} doesn't hold for message {request}.")
            others = [r for r in row["reports"] if (r["request"], r.get("channel")) != (request, channel)]
            row["reports"] = [*others, dict(request=request, channel=channel, state=state, proof=proof, by=str(by)[:64],
                                            at=time.time(), checked_by="")][-REPORTS:]  # new proof needs a new look
        return self._change(point_id, edit)

    def _find_report(self, row, channel, request):
        found = next((r for r in row["reports"] if (r["request"], r.get("channel")) == (request, channel)), None)
        if found is None:
            raise ExpectationError(f"Point {row['id']} has no report for message {request}.")
        return found

    def check(self, point_id, channel, request, ok, note, by):
        """A second look, by another agent than the one that reported."""
        note = _line(note, MAX_PROOF, "proof")

        def edit(row):
            found = self._find_report(row, channel, request)
            if found["state"] != "delivered":
                raise ExpectationError(f"Point {point_id} is not reported as delivered.")
            if found["by"] == by:
                raise ExpectationError("Another agent has to check this point.")
            found.update(checked_by=str(by)[:64], note=note, **({} if ok else {"state": "not_delivered"}))
        return self._change(point_id, edit)

    def reject(self, point_id, channel, request, note=""):
        """The person says: this is not what I meant."""
        note = _line(note, MAX_WORDS, "note", needed=False)

        def edit(row):
            self._find_report(row, channel, request).update(state="not_delivered", checked_by="", rejected=True, note=note)
        return self._change(point_id, edit)

    def set_scope(self, point_id, scope):
        """Only the person makes a point hold in more places, or in fewer."""
        if scope not in SCOPES:
            raise ExpectationError("Unknown scope.")
        return self._change(point_id, lambda row: row.update(scope=scope, asked_scope=""))

    def replace(self, point_id, newer_id):
        """A newer decision of the person takes the place of an older one. Both are named: likeness alone replaces nothing."""
        def edit(row):  # called with the lock held
            newer = next((r for r in self._rows if r["id"] == newer_id), None)
            if newer is None or newer["message_id"] <= row["message_id"] or newer.get("replaced_by"):
                raise ExpectationError("Only a point from a newer message can replace this one.")
            if newer["channel"] != row["channel"]:
                raise ExpectationError("Both points must be from the same channel.")
            if SCOPES.index(newer["scope"]) < SCOPES.index(row["scope"]):
                raise ExpectationError("A point that holds in fewer places can't replace this one.")
            row["replaced_by"] = newer_id
        return self._change(point_id, edit)

    def delete(self, point_id):
        with self._lock:
            row = next((r for r in self._rows if r["id"] == point_id), None)
            if row is None:
                return None
            self._rows.remove(row)
            self._save()
        self._fire("delete", self._copy(row))
        return row

    def cleared(self, ids):
        """These messages are gone, for example with "Clear chat": requests of them go too, lasting decisions stay."""
        self._forget(ids, lambda r: r["scope"] != "task")

    def deleted(self, ids):
        """A person deleted exactly these messages: nothing that quotes them stays."""
        self._forget(ids, lambda r: False)

    def _forget(self, ids, stays):
        gone = set(ids)
        with self._lock:
            kept = [r for r in self._rows if r["message_id"] not in gone or stays(r)]
            lost = len(kept) != len(self._rows)
            if lost:
                self._rows = kept
                self._save()
        if lost:
            self._fire("delete", dict(id=0, channel="", message_id=0, reports=[]))

    def rename_channel(self, old_name, new_name):
        with self._lock:
            changed = False
            for r in self._rows:
                for x in (r, *r["reports"]):
                    if x.get("channel") == old_name:
                        x["channel"] = new_name
                        changed = True
            if changed:
                self._save()

    def delete_channel(self, name):
        """Its points go with it, also those that held everywhere: they quote its messages."""
        with self._lock:
            kept = [r for r in self._rows if r["channel"] != name]
            cut = any(x.get("channel") == name for r in kept for x in r["reports"])
            for r in kept:
                r["reports"] = [x for x in r["reports"] if x.get("channel") != name]
            if cut or len(kept) != len(self._rows):
                self._rows = kept
                self._save()
