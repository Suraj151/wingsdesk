"""Expectations: what the owner asked for or decided, in their own words, and whether it was delivered.

An agent takes a point down from a message of the owner (the words must stand in that message). A point holds for that request
(task), or it is a lasting decision for its channel, or for everywhere when the person confirmed that. Lasting decisions come
back at the start of later work: the ones that share words in full, all others as a short index, because the agent judges
meaning and the app does not. What was delivered belongs to one request, never to the decision itself: that stays active.

Shared rooms and jobs each use a separate local ledger. A point never leaves the channels it holds in.
"""

from collections import Counter
import hashlib
import json
import logging
import math
import re
import time
import threading

from wingsdesk.server.work_store import Store

MAX_WORDS = 300       # of the quote
MAX_WHEN = 80         # when it applies
MAX_PROOF = 600
KEEP = 1500           # points of one channel; finished requests go first
MAX_LASTING = 500     # decisions of one channel
REPORTS = 20          # newest reports kept with one point
BRIEF = 900           # characters that go with a request
STATES = ("delivered", "not_delivered", "not_tested")
KINDS = ("do", "keep")  # should happen; must stay as it is
SCOPES = ("task", "channel", "everywhere")
ANSWERS = ("replaces", "narrows", "both")  # what a newer point does to an older one
LINKS = (*ANSWERS, "ask")                  # ask: it would replace one that must stay, the person decides
DAY = 24 * 3600                            # an open request says nothing after that
SHOWN = 5                                  # older points shown when a new one is taken down
SHOWN_SIZE = 600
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


def _links(value):
    """A damaged answer is dropped: then both points hold."""
    return [x for x in value if isinstance(x, dict) and _number(x.get("id")) and x.get("how") in LINKS and isinstance(x.get("by"), str)
            ] if isinstance(value, list) else []


def _gone(row):
    """It no longer counts: a newer point took its place, or the person took the request back."""
    return bool(row.get("replaced_by") or row.get("withdrawn"))


def _report(r):
    return (isinstance(r, dict) and r.get("state") in STATES and _number(r.get("request"))
            and all(isinstance(r.get(k, ""), str) for k in ("proof", "by", "checked_by", "note")))


def task_destination(path, raw):
    dest = raw.get("destination") if isinstance(raw, dict) else None
    if not (isinstance(dest, list) and len(dest) == 3 and isinstance(dest[0], str)
            and isinstance(dest[1], str) and _number(dest[2]) and (dest[1] or dest[2])
            and path.stem == hashlib.sha256(json.dumps(dest[1:]).encode()).hexdigest()):
        raise ValueError("Invalid task destination")
    return dest


def task_rows(raw):
    rows = raw.get("points") if isinstance(raw, dict) else None
    Store._check_rows(rows)
    for r in rows:
        if not all(isinstance(r.get(k), str) for k in ("words", "when", "channel", "by")) or not _number(r.get("message_id")):
            raise ValueError("Invalid point")
    if not isinstance(raw.get("waiting", []), list):
        raise ValueError("Invalid waiting list")
    return rows


class ExpectationStore(Store):
    def __init__(self, path):
        super().__init__(path)
        self._rows = []
        self._waiting = []
        self._load()
        self._ledgers = {}
        self._destination = None
        self._loaded_ledgers = False
        self._scan_lock = threading.Lock()
        self._unreadable = False

    def ledger(self, channel, room, job):
        """Call only after access checks. Room identity survives a reused channel name."""
        if not room and not job:
            return self
        # Job ids are unique on this server or in this team. A rename keeps the same identity.
        key = json.dumps([room or "", job or 0])
        with self._lock:
            if key not in self._ledgers:
                filename = hashlib.sha256(key.encode()).hexdigest() + ".json"
                ledger = ExpectationStore(self._path.parent / "task-ledgers" / filename)
                ledger._destination = (channel, room or "", job or 0)
                ledger.on_change(lambda action, row: self._fire("update", dict(channel=channel, message_id=0, reports=[])))
                self._ledgers[key] = ledger
            return self._ledgers[key]

    def loaded_ledger(self, room, job):
        """Recover local assignments once after restart without contacting any destination."""
        if not room and not job:
            return self
        self.ledgers()
        with self._lock:
            return self._ledgers.get(json.dumps([room or "", job or 0]))

    def ledgers(self):
        """Reopen saved task ledgers once after restart, including jobs with no new mentions."""
        with self._scan_lock:
            if not self._loaded_ledgers:
                for path in (self._path.parent / "task-ledgers").glob("*.json"):
                    if path.name.endswith("-numbers.json"):
                        continue  # next-id metadata, not a destination
                    try:
                        dest = task_destination(path, json.loads(path.read_text("utf-8")))
                        self.ledger(*dest)
                    except (ValueError, OSError, AttributeError, RecursionError):
                        if not self._unreadable:
                            logging.getLogger(__name__).warning("Could not read one or more task ledgers")
                        self._unreadable = True
                self._loaded_ledgers = True
        with self._lock:
            return [self, *self._ledgers.values()]

    def has_unreadable_tasks(self):
        stores = self.ledgers()
        return self._unreadable or any(store.backup for store in stores)

    def _load(self, *, recover=False):
        if recover:
            self._next_id, self._rows = self._kept_next or 1, []
        try:
            raw = json.loads(self._path.read_text("utf-8"))
            rows = task_rows(raw)
            for r in rows:
                if r.get("scope") not in SCOPES:
                    r["scope"] = "task"       # damaged: the narrowest, never everywhere
                if r.get("kind") not in KINDS:
                    r["kind"] = "do"
                reports = r.get("reports")
                r["reports"] = [x for x in reports if _report(x)] if isinstance(reports, list) else []  # never delivered by accident
                if "links" in r:
                    r["links"] = _links(r["links"])
                if "withdrawn" in r and not (isinstance(r["withdrawn"], dict) and _number(r["withdrawn"].get("message_id"))):
                    del r["withdrawn"]
            self._waiting = [r for r in raw.get("waiting", []) if isinstance(r, dict)
                             and all(isinstance(r.get(k), str) for k in ("channel", "by", "words"))
                             and _number(r.get("message_id")) and isinstance(r.get("updated"), (int, float))]
            self._rows = rows
            self._number_rows(rows)
        except FileNotFoundError:
            return
        except (ValueError, KeyError, RecursionError, AttributeError):
            if recover:
                raise
            self._preserve_damage()
            self._rows = []

    def _save(self):
        data = {"points": self._rows, "waiting": self._waiting}
        if self._destination:
            data["destination"] = self._destination
        self._write(data, self._rows)

    # --- Reads ---

    @staticmethod
    def _copy(row):
        return dict(row, reports=[dict(r) for r in row["reports"]], **({"links": [dict(x) for x in row["links"]]} if "links" in row else {}))

    @staticmethod
    def _holds(row, channel):
        return not _gone(row) and (row["scope"] == "everywhere" or row["scope"] == "channel" and row["channel"] == channel)

    def get(self, point_id):
        with self._lock:
            return next((self._copy(r) for r in self._rows if r["id"] == point_id), None)

    def lasting(self, channel):
        """The decisions that hold in this channel, newest first."""
        with self._lock:
            return [self._copy(r) for r in reversed(self._rows) if self._holds(r, channel)]

    def of_request(self, channel, request):
        """The points of one request: taken down from it, or decided earlier and reported for it."""
        with self._lock:
            return [self._copy(r) for r in self._rows
                    if r["channel"] == channel and r["message_id"] == request and not _gone(r)
                    or any(x["request"] == request and x.get("channel", r["channel"]) == channel for x in r["reports"])]

    def open_for(self, channel, request):
        """What was asked in this message and has no report yet."""
        return [r for r in self.of_request(channel, request)
                if r["channel"] == channel and r["message_id"] == request and not self.report_of(r, request)]

    def counts(self, channel):
        """request -> {state: number}, with `open` for what has no report and `checked` for a second look; and what it did
        to earlier points: `retired`, `dropped` (a request), `exceptions` and `ask`."""
        out = {}
        with self._lock:
            for how, older, _, request in self._changes(channel):
                name = {"narrows": "exceptions", "ask": "ask"}.get(how) or ("dropped" if older["scope"] == "task" else "retired")
                one = out.setdefault(request, {})
                one[name] = one.get(name, 0) + 1
            for r in self._rows:
                if _gone(r):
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

    def assigned(self, channel, message, agent):
        """Track a human mention before classification. Never turn questions into decisions."""
        with self._lock:
            if any(r["channel"] == channel and r["message_id"] == message["id"] and r["by"] == agent
                   for r in self._waiting + self._rows):
                return
            self._waiting.append(dict(channel=channel, by=agent, message_id=message["id"],
                                      updated=time.time(), words=plain(message["text"])[:MAX_WORDS]))
            self._save()
        self._fire("update", dict(channel=channel, message_id=message["id"], reports=[]))

    def no_work(self, channel, request, agent, reason):
        reason = _line(reason, MAX_WORDS, "reason")
        with self._lock:
            for row in self._waiting:
                if (row["channel"], row["message_id"], row["by"]) == (channel, request, agent):
                    row["reason"] = reason
                    row["updated"] = time.time()
                    self._save()
                    break
            else:
                raise ExpectationError("No unclassified request here for this agent.")
        self._fire("update", dict(channel=channel, message_id=request, reports=[]))

    def stop_tracking(self, channel, request):
        """Owner only. Old queue entries no longer find a pending task."""
        with self._lock:
            for row in self._waiting + self._rows:
                if row["channel"] == channel and row["message_id"] == request:
                    row["stopped"] = True
            self._save()
        self._fire("update", dict(channel=channel, message_id=request, reports=[]))

    def _ack(self, channel, request, agent):
        count = len(self._waiting)
        self._waiting = [r for r in self._waiting if (r["channel"], r["message_id"], r["by"]) != (channel, request, agent)]
        return len(self._waiting) != count

    def _deadline_group(self, row):
        # A request can have multiple points. Completing one must not repeat
        # the same reminder on the next point, or swallow a different deadline.
        return [r for r in self._rows if not _gone(r) and not r.get("stopped")
                and all(r.get(k) == row.get(k) for k in ("by", "message_id", "channel", "deadline"))]

    def deadline_answer(self, task, at, status, revised=None):
        """Remember an authenticated reply even after it leaves the recent message window."""
        with self._lock:
            row = next((r for r in self._rows if r["id"] == task["id"]), None)
            if (not row or _gone(row) or row.get("stopped") or row["updated"] != task["updated"]
                    or row["channel"] != task["channel"] or row["by"] != task["agent"]
                    or row["message_id"] != task["request"] or status not in ("on_time", "will_slip")
                    or at <= row.get("answered_at", -1) or at < row["deadline_start"]):
                return
            task.pop("deadline_pending", None)
            for point in self._deadline_group(row):
                point.pop("deadline_notice", None)
                point.pop("deadline_pending", None)
                point.update(answered_at=at, deadline_status=status)
                if status == "will_slip" and revised and revised > at:
                    point.update(deadline_start=at, deadline=revised)
            self._save()
            task.update(answered_at=at, deadline_status=status, deadline=row["deadline"], deadline_start=row["deadline_start"])

    def claim_notice(self, task, kind, since, *, retry_at=None, asked_at=None):
        """Persist once per progress interval without making the notice itself progress."""
        with self._lock:
            if task["phase"] == "reply":
                row = next((r for r in self._waiting if r["channel"] == task["channel"]
                            and r["by"] == task["agent"] and r["message_id"] == task["request"]), None)
            else:
                row = next((r for r in self._rows if r["id"] == task["id"]), None)
            if (not row or _gone(row) or row.get("stopped") or row.get("reason") or row["updated"] != task["updated"]
                    or (row.get(kind, -1) >= since and
                        (retry_at is None or retry_at - row.get(kind, -1) < 3600))):
                return False
            if kind.startswith("deadline_"):
                if (row.get("answered_at"), row.get("deadline")) != (task.get("answered_at"), task.get("deadline")):
                    return False
                task["deadline_notice"] = [kind, since, row["deadline"]]
                for point in self._deadline_group(row):
                    point["deadline_pending"] = True
                    point["deadline_notice"] = task["deadline_notice"]
                    point[kind] = since
                    if kind == "deadline_ask":
                        point["deadline_asked_at"] = since if asked_at is None else asked_at
            row[kind] = since if retry_at is None else retry_at
            if kind == "deadline_ask":
                row["deadline_asked_at"] = since if asked_at is None else asked_at
            self._save()
            return True

    def notice_queued(self, events):
        """Acknowledge only the checkpoint actually handed to the agent queue."""
        with self._lock:
            changed = False
            for row in self._rows:
                event = events.get(str(row["id"]))
                if event and row.get("deadline_notice") == event[2]:
                    for point in self._deadline_group(row):
                        if point.get("deadline_notice") == event[2] and point.pop("deadline_pending", False):
                            changed = True
            if changed:
                self._save()

    def pending_tasks(self, channel=None, agent=None, *, include_reasons=False):
        """Unresolved work, separate from decisions and the unread cursor."""
        with self._lock:
            rows = []
            for row in reversed(self._rows):
                if row.get("stopped") or not row.get("watch_task") or row["scope"] != "task" or _gone(row):
                    continue
                if channel is not None and row["channel"] != channel or agent is not None and row["by"] != agent:
                    continue
                report = self.report_of(row, row["message_id"])
                if report and report["state"] == "delivered" and report.get("proof") and report.get("checked_by"):
                    continue
                phase = "review" if report and report["state"] == "delivered" else "work"
                rows.append(dict(id=row["id"], request=row["message_id"], channel=row["channel"],
                                 agent=row["by"], words=row["words"], updated=row["updated"], phase=phase,
                                 **({k: row[k] for k in ("deadline", "deadline_start", "answered_at", "deadline_status", "deadline_slip", "deadline_notice", "deadline_pending", "deadline_ask", "deadline_asked_at") if k in row})))
            for r in self._waiting:
                if r.get("stopped") or (r.get("reason") and not include_reasons):
                    continue
                if (channel is None or r["channel"] == channel) and (agent is None or r["by"] == agent):
                    rows.append(dict(id=-1-r["message_id"], request=r["message_id"], channel=r["channel"],
                                     agent=r["by"], words=r["words"], updated=r["updated"], phase="no_work" if r.get("reason") else "reply",
                                     reason=r.get("reason", ""),
                                     reminded=bool(r.get("reminder")), alerted=bool(r.get("alert"))))
            return sorted(rows, key=lambda r: r["updated"], reverse=True)

    def phase(self, channel, request, agent):
        """How far this agent is with this request: "reply", "work", "" when nothing is open any more, None when it was never listed."""
        with self._lock:
            known = any((r["channel"], r["message_id"], r["by"]) == (channel, request, agent) for r in self._waiting + self._rows)
        live = {r["phase"] for r in self.pending_tasks(channel, agent) if r["request"] == request} - {"review"}
        return ("work" if "work" in live else "reply") if live else "" if known else None

    def unreported(self, channel, by, since):
        """What this agent took down after `since` and hasn't reported."""
        with self._lock:
            return [self._copy(r) for r in self._rows if r["channel"] == channel and r["by"] == by and r["created"] > since
                    and not _gone(r) and not self.report_of(r, r["message_id"])]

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
        except_now = self.exceptions(channel)

        def when_of(r):
            now = f" (except now: point {', '.join(map(str, except_now[r['id']]))})" if r["id"] in except_now else ""
            return f"{r['when']}{' (must stay)' if r['kind'] == 'keep' else ''}{now}"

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
                line = f"[{row['id']}] {when_of(row)}: “{row['words']}”"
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
            line = f" [{r['id']}] {when_of(r)}: \u201c{r['words']}\u201d."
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
            old = {how: p[how] for how in ("replaces", "narrows") if p.get(how) is not None}
            if not all(map(_number, old.values())):
                raise ExpectationError(f"{' and '.join(old)} is the number of the older point.")
            fresh.append((row, old))
        with self._lock:
            # One sentence of one message is one point, whichever agent takes it down and however it words "when".
            known = {self._sentence(r): r for r in sorted(self._rows, key=lambda r: not r.get("replaced_by")) if r["channel"] == channel}
            if any(w.get("stopped") and w["channel"] == channel and w["message_id"] == message["id"] for w in self._waiting + self._rows):
                raise ExpectationError("The person stopped tracking this request.")
            out, made, changed, now = [], [], {}, time.time()  # changed: number of a point here already -> its new fields
            for row, old in fresh:
                key = (message["id"], row["words"].lower())
                here = known.get(key)
                if here is None:
                    here = known[key] = dict(id=self._next_id + len(made), message_id=message["id"], channel=channel, by=str(by)[:64],
                                             created=now, updated=now, reports=[], watch_task=row["scope"] == "task", **row)
                    if here["watch_task"]:
                        from wingsdesk.server.due import due_time
                        start = message.get("timestamp")
                        if not isinstance(start, (int, float)):
                            start = now
                        deadline = due_time(row["words"], start) or due_time(text, start)
                        if deadline is not None:
                            here.update(deadline=deadline, deadline_start=start)
                    made.append(here)
                elif row["scope"] == "channel" and here["scope"] == "task" and here.get("asked_scope") != "":  # "" says: the person chose
                    changed.setdefault(here["id"], {}).update(scope="channel", **({"asked_scope": row["asked_scope"]} if "asked_scope" in row else {}))
                out.append(here)
                for how, number in old.items():
                    older = self._row(number, channel)
                    fields, links = self._answer({**older, **changed.get(number, {})}, {**here, **changed.get(here["id"], {})}, how, by)
                    if fields:
                        if older["kind"] == "keep" and self._sentence(older) == key:
                            changed.setdefault(here["id"], {}).update(kind="keep")
                        changed.setdefault(number, {}).update(fields)
                    if links is not None:
                        changed.setdefault(here["id"], {}).update(links=links)
            count = lambda rows: sum(self._holds(r, channel) and r["channel"] == channel for r in rows)
            before, after = count(self._rows), count([{**r, **changed.get(r["id"], {})} for r in self._rows + made])
            if after > max(before, MAX_LASTING):
                raise ExpectationError(f"#{channel} has {before} lasting decisions, at most {MAX_LASTING} fit. If this one changes an earlier one, "
                                       "give its number as replaces. Otherwise ask the person which ones no longer count.")
            for r in self._rows + made:
                if r["id"] in changed:
                    r.update(changed[r["id"]], updated=now)
            if self._ack(channel, message["id"], by) or made or changed:
                self._rows += made
                self._next_id += len(made)
                self._trim(channel)
                self._save()
            out = [self._copy(r) for r in out]
            other = [self._copy(r) for r in self._rows if r["id"] in changed and all(r is not m for m in made)]
        for row in made:
            self._fire("create", self._copy(row))
        for row in other:
            self._fire("update", row)
        return out

    @staticmethod
    def _sentence(row):
        return row["message_id"], row["words"].lower()

    def _may_replace(self, row, newer):
        """Raises unless `newer` can take the place of `row`: decided later, or the same sentence taken down twice."""
        if newer["id"] == row["id"] or newer.get("replaced_by"):
            raise ExpectationError("A point can't be replaced by itself or by one that was replaced.")
        if row.get("replaced_by"):
            raise ExpectationError(f"Point {row['id']} was replaced by point {row['replaced_by']}.")
        if row.get("withdrawn") or newer.get("withdrawn"):
            raise ExpectationError("The person took one of these points back.")
        if newer["message_id"] <= row["message_id"] and self._sentence(newer) != self._sentence(row):
            raise ExpectationError("Only a point from a newer message, or the same words from the same message, can replace this one.")
        if newer["channel"] != row["channel"]:
            raise ExpectationError("Both points must be from the same channel.")
        if SCOPES.index(newer["scope"]) < SCOPES.index(row["scope"]):
            raise ExpectationError("A point that holds in fewer places can't replace this one.")

    def room(self, channel):
        """How many decisions the channel has, and how many fit."""
        with self._lock:
            return {"count": sum(self._holds(r, channel) and r["channel"] == channel for r in self._rows), "most": MAX_LASTING}

    def _trim(self, channel):
        rows = [r for r in self._rows if r["channel"] == channel]
        old = [r for r in rows if _gone(r) or r["scope"] == "task"]
        old.sort(key=lambda r: (r["scope"] != "task", not r["reports"] and not _gone(r), r["updated"]))  # retired decisions can come back: last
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
            if row.get("withdrawn"):
                raise ExpectationError(f"The person took point {point_id} back in message {row['withdrawn']['message_id']}.")
            from wingsdesk.server.due import may_report
            allowed, reason = may_report(row, state)
            if not allowed:
                raise ExpectationError(reason)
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
            row["rejected"] = True  # also after a later report
        return self._change(point_id, edit)

    def set_scope(self, point_id, scope):
        """Only the person makes a point hold in more places, or in fewer."""
        if scope not in SCOPES:
            raise ExpectationError("Unknown scope.")
        def edit(row):
            if SCOPES.index(scope) < SCOPES.index(row["scope"]):
                # It holds in fewer places now, so it can't stand for a decision that holds in more: that one counts again.
                for older in self._rows:
                    if older.get("replaced_by") == row["id"] and SCOPES.index(older["scope"]) > SCOPES.index(scope) and self._sentence(older) != self._sentence(row):
                        older.update(replaced_by=None, updated=time.time())
                        self._link(row, older["id"], "narrows", "person")
                for x in row.get("links", []):
                    if x["how"] == "ask":
                        x["how"] = "narrows"
            row.update(scope=scope, asked_scope="")
        return self._change(point_id, edit)

    def replace(self, point_id, newer_id):
        """A newer decision of the person takes the place of an older one, or one of two equal points goes. Both are named:
        likeness alone replaces nothing. One that must stay only goes for its double; else settle() asks the person."""
        def edit(row):  # called with the lock held
            newer = next((r for r in self._rows if r["id"] == newer_id), None)
            if newer is None:
                raise ExpectationError(f"There is no point {newer_id}.")
            self._may_replace(row, newer)
            if self._sentence(row) == self._sentence(newer):
                if row["kind"] == "keep":
                    newer["kind"] = "keep"
            elif self._must_stay(row):
                raise ExpectationError(f"Point {point_id} must stay: only the person can let it go. Use settle.")
            row["replaced_by"] = newer_id
        return self._change(point_id, edit)

    # --- A newer word against an older one ---

    def _row(self, number, channel):
        found = next((r for r in self._rows if r["id"] == number and (r["channel"] == channel or self._holds(r, channel))), None)
        if found is None:
            raise ExpectationError(f"There is no point {number}.")
        return found

    @staticmethod
    def _must_stay(row):
        """Only the person lets it go: marked so, or an agent was corrected on it (a report that failed or was rejected).
        One that was delivered and changed later is only a change of mind."""
        return row["kind"] == "keep" or bool(row.get("rejected")) or any(x["state"] == "not_delivered" for x in row["reports"])

    @staticmethod
    def _link(row, older, how, by, **more):
        """Keeps the answer with the newer point; one answer for each older one."""
        row["links"] = [*(x for x in row.get("links", []) if x["id"] != older), dict(id=older, how=how, by=str(by)[:64], at=time.time(), **more)]

    def _answer(self, row, newer, how, by):
        """What an agent's answer changes: (fields of the older point, links of the newer one or None). Raises when it can't be.
        Only here a decision is retired for another one, and never one that must stay: that waits for the person."""
        by = str(by)[:64]
        known = next((x for x in newer.get("links", []) if x["id"] == row["id"]), None)
        if known and known.get("undone"):
            raise ExpectationError(f"The person said that point {row['id']} still counts. Only a newer message of theirs can change that.")
        replaced = row.get("replaced_by") == newer["id"]
        if replaced and how == "replaces" or known and (known["how"] == how or known["how"] == "ask" and how == "replaces"):
            return {}, None  # the other agent said the same
        if known and known["by"] != by or replaced and not known:
            raise ExpectationError(f"Point {row['id']}: {known['by'] if known else 'an agent'} already answered {known['how'] if known else 'replaces'} for point {newer['id']}.")
        if replaced:  # the same agent corrects itself
            row = {**row, "replaced_by": None}
        fields = {"replaced_by": None} if replaced else {}
        if how == "replaces" and newer["scope"] == "task" and row["scope"] != "task":
            how = "narrows"  # a word for one request doesn't end a lasting decision
        if how == "replaces":
            self._may_replace(row, newer)
            if self._sentence(row) == self._sentence(newer):
                return {"replaced_by": newer["id"]}, None
            if self._must_stay(row):
                how = "ask"
            else:
                fields = {"replaced_by": newer["id"]}
        elif newer["message_id"] <= row["message_id"] or _gone(row) or _gone(newer):
            raise ExpectationError("Both points must still count, and the older one must be from an earlier message.")
        kept = dict(newer)
        self._link(kept, row["id"], how, by)
        return fields, kept["links"]

    def settle(self, newer_id, channel, answers, by):
        """The answers of the agent that took a point down: {older number: replaces, narrows or both}. All or none.
        -> [(older point, what it became)], where ask means that the person decides."""
        if not isinstance(answers, dict) or not 1 <= len(answers) <= 20 or not all(_number(n) and how in ANSWERS for n, how in answers.items()):
            raise ExpectationError("older: 1 to 20 of {\"id\": number, \"is\": \"replaces\", \"narrows\" or \"both\"}.")
        with self._lock:
            for number in answers:
                self._row(number, channel)

        def edit(newer):
            if newer["channel"] != channel:
                raise ExpectationError(f"There is no point {newer_id}.")
            plan, links = [], newer
            for number, how in answers.items():
                row = self._row(number, channel)
                fields, new = self._answer(row, links, how, by)
                links = links if new is None else {**links, "links": new}
                plan.append((row, fields))
            for row, fields in plan:
                if fields:
                    if row["kind"] == "keep" and self._sentence(row) == self._sentence(newer):
                        newer["kind"] = "keep"  # the double that stays must stay
                    row.update(fields, updated=time.time())
                    touched.append(row["id"])
            if "links" in links:
                newer["links"] = links["links"]
        touched = []
        newer = self._change(newer_id, edit)
        for number in touched:
            if row := self.get(number):
                self._fire("update", row)
        said = {x["id"]: x["how"] for x in newer.get("links", [])}
        return [(self.get(n), said.get(n, how)) for n, how in answers.items()]

    def withdraw(self, point_id, channel, message_id, by):
        """The person changed their mind about a request, in a later message. A lasting decision only goes for a newer one."""
        def edit(row):
            if row["channel"] != channel:
                raise ExpectationError(f"There is no point {point_id}.")
            if row["scope"] != "task":
                raise ExpectationError(f"Point {point_id} is a lasting decision. Take the person's newer words down with replaces: {point_id}.")
            if row["kind"] == "keep":
                raise ExpectationError(f"Point {point_id} must stay. Take the person's newer words down with replaces: {point_id}; then they are asked.")
            if row.get("replaced_by"):
                raise ExpectationError(f"Point {point_id} was replaced by point {row['replaced_by']}.")
            if message_id <= row["message_id"]:
                raise ExpectationError(f"message_id is the later message in which the person took it back; point {point_id} is from message {row['message_id']}.")
            if message_id in row.get("kept", ()):
                raise ExpectationError(f"The person said that point {point_id} still counts.")
            if not row.get("withdrawn"):
                row["withdrawn"] = dict(message_id=message_id, by=str(by)[:64], at=time.time())
        return self._change(point_id, edit)

    def restore(self, point_id, request=None):
        """The person's Undo, "Keep both" and "Bring back": the older point counts beside the newer one. No agent can end it for
        that newer point again. `request`: only what that message did to it; None: whatever ended it."""
        def edit(row):
            out = row.get("withdrawn")
            if out and request in (None, out["message_id"]):
                row["kept"] = [*row.get("kept", []), out["message_id"]][-20:]
                del row["withdrawn"]
            for newer in self._rows:
                if request not in (None, newer["message_id"]) or newer["id"] == row["id"]:
                    continue
                ended = row.get("replaced_by") == newer["id"]
                if ended or request is not None and any(x["id"] == point_id and x["how"] in ("narrows", "ask") for x in newer.get("links", [])):
                    self._link(newer, point_id, "both", "person", undone=True)
                    if ended:
                        row["replaced_by"] = None
            if request is None:
                row["replaced_by"] = None  # also when the newer point is gone
        return self._change(point_id, edit)

    def confirm(self, point_id, request):
        """The person lets a decision go that had to stay."""
        def edit(row):
            for newer in self._rows:
                link = next((x for x in newer.get("links", []) if x["id"] == point_id and x["how"] == "ask"), None)
                if link and newer["message_id"] == request:
                    self._may_replace(row, newer)
                    link.update(how="replaces", by="person")
                    row["replaced_by"] = newer["id"]
                    return
            raise ExpectationError("There is nothing to decide here any more.")
        return self._change(point_id, edit)

    def _changes(self, channel):
        """What the messages of this channel did to earlier points: (how, older, newer or None, message). Lock held."""
        by_id = {r["id"]: r for r in self._rows}
        out = []
        for r in self._rows:
            newer = by_id.get(r.get("replaced_by"))
            if newer and newer["channel"] == channel and self._sentence(newer) != self._sentence(r):  # a double is no change
                out.append(("replaces", r, newer, newer["message_id"]))
            if r.get("withdrawn") and r["channel"] == channel:
                out.append(("withdrawn", r, None, r["withdrawn"]["message_id"]))
            if r["channel"] == channel and not _gone(r):
                out += [(x["how"], by_id[x["id"]], r, r["message_id"]) for x in r.get("links", [])
                        if x["how"] in ("narrows", "ask") and x["id"] in by_id and not _gone(by_id[x["id"]])]
        return out

    def _shown(self, how, older, newer):
        return dict(self._copy(older), how=how, newer=newer and {k: newer[k] for k in ("id", "words", "when", "message_id", "scope", "created")})

    def changes(self, channel, request):
        """For the tag under one message."""
        with self._lock:
            return [self._shown(how, older, newer) for how, older, newer, at in self._changes(channel) if at == request]

    def earlier(self, channel):
        """The retired decisions of a channel, the last one first. Doubles are not among them."""
        with self._lock:
            by_id = {r["id"]: r for r in self._rows}
            rows = [(r, by_id.get(r["replaced_by"])) for r in self._rows if r.get("replaced_by") and r["channel"] == channel and r["scope"] != "task"]
            rows = [(r, n) for r, n in rows if not n or self._sentence(r) != self._sentence(n)]
            return [self._shown("replaces", r, n) for r, n in sorted(rows, key=lambda x: x[0]["updated"], reverse=True)]

    def exceptions(self, channel):
        """Older point -> the newer ones that narrow it now. One for a request ends when that is delivered, or after a day."""
        out, since = {}, time.time() - DAY
        with self._lock:
            for how, older, newer, request in self._changes(channel):
                if how == "narrows":
                    report = self.report_of(newer, request)
                    if newer["scope"] != "task" or newer["created"] > since and (not report or report["state"] == "not_delivered"):
                        out.setdefault(older["id"], []).append(newer["id"])
        return out

    def older_on_subject(self, channel, points):
        """For the agent that took `points` down: earlier points about the same things, best first, for it to judge. At least two
        shared words; a rare word counts more. The app itself never retires anything for that."""
        if not points:
            return []
        first, since = min(p["message_id"] for p in points), time.time() - DAY
        answered = {x["id"] for p in points for x in p.get("links", [])}
        with self._lock:
            pool, seen = [], set()
            for r in reversed(self._rows):
                if (r["message_id"] >= first and r["channel"] == channel or r["id"] in answered or r["words"].lower() in seen
                        or not (self._holds(r, channel) or r["channel"] == channel and r["scope"] == "task" and not _gone(r)
                                and not r["reports"] and r["created"] > since)):
                    continue
                seen.add(r["words"].lower())
                pool.append((r, terms(r["when"] + " " + r["words"])))
            common = Counter(t for _, words in pool for t in words)
            weight = {t: math.log((len(pool) + 1) / n) for t, n in common.items()}
            asked = [terms(p["when"] + " " + p["words"]) for p in points]
            scored = []
            for r, words in pool:
                shared = max((words & a for a in asked), key=lambda x: sum(weight[t] for t in x))
                if len(shared) > 1:
                    scored.append((sum(weight[t] for t in shared), r["id"], r))
            scored.sort(key=lambda x: x[:2], reverse=True)
            return [self._copy(r) for *_, r in scored[:SHOWN]]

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
        if self._destination is None:
            from wingsdesk.server.store import reserved_channel
            for ledger in self.ledgers()[1:]:
                place, _, job = ledger._destination
                if not job and not reserved_channel(place):
                    ledger._forget(gone, stays)
        with self._lock:
            kept = [r for r in self._rows if r["message_id"] not in gone or stays(r)]
            before = len(self._waiting)
            self._waiting = [r for r in self._waiting if r["message_id"] not in gone]
            lost = len(kept) != len(self._rows) or before != len(self._waiting)
            if lost:
                self._rows = kept
                self._save()
        if lost:
            self._fire("delete", dict(id=0, channel="", message_id=0, reports=[]))

    def rename_channel(self, old_name, new_name):
        if self._destination is None:
            for ledger in self.ledgers()[1:]:
                if ledger._destination[0] == old_name:
                    ledger.rename_channel(old_name, new_name)
        with self._lock:
            changed = False
            if self._destination and self._destination[0] == old_name:
                self._destination = (new_name, *self._destination[1:])
                changed = True
            for r in self._rows + self._waiting:
                for x in (r, *r.get("reports", [])):
                    if x.get("channel") == old_name:
                        x["channel"] = new_name
                        changed = True
            if changed:
                self._save()

    def delete_channel(self, name):
        """Its points go with it, also those that held everywhere: they quote its messages."""
        if self._destination is None:
            for ledger in self.ledgers()[1:]:
                if ledger._destination[0] == name:
                    ledger.delete_channel(name)
        with self._lock:
            waiting = [r for r in self._waiting if r["channel"] != name]
            if len(waiting) != len(self._waiting):
                self._waiting = waiting
                self._save()
            kept = [r for r in self._rows if r["channel"] != name]
            cut = any(x.get("channel") == name for r in kept for x in r["reports"])
            for r in kept:
                r["reports"] = [x for x in r["reports"] if x.get("channel") != name]
            if cut or len(kept) != len(self._rows):
                self._rows = kept
                self._save()
