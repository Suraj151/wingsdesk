"""What the app learned about each agent, kept per agent and used when it builds that agent's context.

Stored like catchup.Marks: one small JSON file (agent_profiles.json in the data folder), written whole and
atomically under a lock. Deterministic: every number comes from an event the app already sees; no model is asked.

Behaviour is kept as exponentially weighted counts (half-life 3 days, context_math.bump), so old mistakes fade.
Rates are Beta-Binomial posteriors with a Beta(1, 1) prior and a 90 % credible interval (context_math.beta_rate);
a rate is "weak" only when the interval's upper end is below 0.6, so a tiny sample never earns a label.

Measures (formula; source event):
- identity: kind, model, context window, first and last seen, channels (registry, overview poll, own posts);
- availability: share of polled time active = t_active / (t_active + t_paused + t_limited + t_offline), the
  time between two overview polls (at most 120 s) counted to the state of the first; reply rate to mentions,
  Beta(ans5 | mentions) and Beta(ans30 | mentions) (a person's message naming the agent or @all, then the agent's
  next post in that channel; a mention counts once answered, or after 30 minutes without an answer);
- point-noting: Beta(noted | requests): a person's request to the agent (named, not a question) where the agent
  took down a point from that message; points reported / taken; Beta(rejected | delivered reports);
- rule respect: slips per rule or decision: a correction that names a decision (its points), a rejected or replaced
  delivered report, a correction whose words best match a rule (BM25, at least 2 shared terms), and repeated tool
  error types; the top three are shown and go first in a refresh;
- capability per task kind (test, ui, search, perf, docs, fix, build, review, other from the title or "when"):
  Beta(ok | ok + fail), ok = job done or report delivered, fail = report not_delivered or rejected;
- responsiveness: answer latency (EWMA, alpha 0.3) and Beta(at_once | answered): first post within 120 s;
- reliability: tool errors per 100 calls, retries (the same tool again within 60 s of its error), restarts per day.

Agents only: no key is ever a person and no person's words are stored, only message, rule and decision numbers.
A profile goes into that agent's own prompt in private channels only, never into a shared channel's prompt.

For the context builder: hints(agent, channel). For context_score: profiles.get / measures.
"""
import json
import os
import re
import statistics
import threading
import time
from pathlib import Path

from wingsdesk.server.context_math import BM25, beta_rate, bump, decay, terms, weak

CORRECT_WITHIN = 15 * 60      # a person's answer this soon after the agent's message can correct it
COMPACT_JUMP = 30             # context left rising by this many points in one session: a compaction
COMPACT_DEDUPE = 5 * 60       # the watcher and the poll may both see the same compaction
POLL_GAP = 120                # most seconds one overview poll stands for
AT_ONCE = 120                 # a first answer this soon is "answer at once"
RETRY_WITHIN = 60
KEEP_TIMES = 20
KEEP_SLIPS = 30
KEEP_FLAGGED = 200
REFRESH_DEFAULT = 30 * 60
REFRESH_FLOOR = 10 * 60
SAVE_DELAY = 5.0
HINT_LINES = 3
HINT_CHARS = 300
ALPHA = 0.3

_CUE = re.compile(
    r"(?<![\w'])(?:no|not|nope|wrong|incorrect|don'?t|doesn'?t|didn'?t|isn'?t|stop|instead|again|revert|undo|"
    r"never|still|already (?:told|said)|i said|i told|why did you|that'?s not|not what i)(?![\w'])", re.I)
_QUOTE = re.compile("[`\"\u201c]")
_CLOSING = {"`": "`", '"': '"', "\u201c": "\u201d"}
_MENTION = re.compile(r"(?<![\w.-])@(?:[\w-]+/)?([\w-]+)")

KINDS = (
    ("test", ("test", "tests", "testing", "check", "verify", "qa", "regression")),
    ("ui", ("ui", "ux", "screen", "page", "button", "panel", "css", "layout", "picture", "pictures", "window", "card")),
    ("search", ("search", "find", "filter", "index")),
    ("perf", ("perf", "performance", "speed", "fast", "faster", "slow", "memory", "leak", "load", "optimise", "optimize")),
    ("docs", ("docs", "doc", "readme", "documentation", "guide")),
    ("fix", ("fix", "bug", "error", "crash", "broken", "failure", "repair")),
    ("review", ("review", "audit")),
    ("build", ("build", "add", "feature", "implement", "design", "create")),
)

TOOL_HINTS = (
    ("works only in job_id", "Reply only in the job of the prompt, with its job_id."),
    ("works only in #", "Reply only in the channel of the prompt."),
    ("restricted to its own channel", "Reply only in the channel of the prompt."),   # older wording
    ("restricted to its own job", "Reply only in the job of the prompt, with its job_id."),
    ("stale or unknown authenticated agent session", "Your session token is stale: re-register before tools."),
    ("expectations are kept in private channels", "Expectations work in private channels only."),
    ("is not a message of a person", "Take expectations down only from a person's message in this channel."),
    ("is not in message", "Quote the person's exact words in expectations."),
)


def task_kind(text):
    words = set(terms(text))
    for kind, keys in KINDS:
        if words & set(keys):
            return kind
    return "other"


def error_type(text):
    """'Error: this task works only in job_id=2 of #alpha. Use job_id=2.' -> 'this task works only in job_id=N of #…'."""
    if not isinstance(text, str) or not text.startswith("Error"):
        return ""
    body = text.split(":", 1)[1] if ":" in text[:8] else text[5:]
    first = re.split(r"(?<=[.!?])\s", body.strip(), maxsplit=1)[0].rstrip(".!? ")
    first = first.lower()
    last = max(map(first.rfind, "\"'\u201d\u2019")) + 1  # after the last closing mark no quote can end: nothing to look for there
    first = re.sub(r"[\"'\u201c\u2018][^\"'\u201d\u2019]*[\"'\u201d\u2019]", "…", first[:last]) + first[last:]
    first = re.sub(r"#[\w-]+", "#…", first)
    first = re.sub(r"@?\d+", "N", first)
    return first[:60]


def unquoted(text):
    """The text with a space for everything quoted. A quote mark without an end stays, and is looked for only once."""
    parts, at, pos, endless = [], 0, 0, set()
    while mark := _QUOTE.search(text, pos):
        pos = mark.end()
        if mark[0] in endless:
            continue
        end = text.find(_CLOSING[mark[0]], pos)
        if end < 0:
            endless.add(mark[0])
            continue
        parts.append(text[at:mark.start()])
        at = pos = end + 1
    return " ".join([*parts, text[at:]])


def is_question(text):
    plain = unquoted(text or "").strip()
    return plain.endswith("?") or len(plain) < 12


def _median_gap(times):
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    return statistics.median(gaps) if gaps else None


def _ewma(old, new):
    return round(new, 1) if old is None else round(old + ALPHA * (new - old), 1)


class Profiles:
    def __init__(self, path=None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.lock = threading.RLock()
        self.rows = {}
        self.flagged = {}     # person message id -> [agents]: it corrected them, or asked them for work
        self._last_post = {}  # (agent, channel) -> ts of its last post; in memory only
        self._asked = {}      # (agent, channel) -> (ts, message id) of a person's message that named it, unanswered
        self._late = {}       # (agent, channel) -> ts of a mention unanswered after 30 min, for the latency only
        self._failed = {}     # (agent, tool) -> ts of its last error, for retries
        self._timer = None
        if self.path:
            # A damaged file is kept beside it and the page says so (work_store.read_json), like every other store.
            from wingsdesk.server.work_store import read_json
            try:
                raw = read_json(self.path, "agent profiles",
                                lambda d: isinstance(d, dict) and isinstance(d.get("agents"), dict)) or {}
            except OSError:  # unreadable, or no room to keep the damaged copy: never overwrite it
                raw, self.path = {}, None
            self.rows = {a: r for a, r in raw.get("agents", {}).items() if isinstance(a, str) and isinstance(r, dict)}
            flagged = raw.get("flagged") if isinstance(raw.get("flagged"), dict) else {}
            self.flagged = {int(k): v for k, v in flagged.items() if str(k).isdecimal() and isinstance(v, dict)}

    # --- Saving ---

    def _save(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"agents": self.rows, "flagged": {str(k): v for k, v in self.flagged.items()}}), "utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def _save_soon(self):
        if not self.path or self._timer:
            return
        self._timer = threading.Timer(SAVE_DELAY, self.flush)
        self._timer.daemon = True
        self._timer.start()

    def flush(self):
        with self.lock:
            self._save()

    def _row(self, agent):
        row = self.rows.get(agent)
        if row is None:
            now = self.clock()
            row = self.rows[agent] = {"first_seen": now, "last_seen": now, "c": {}}
        row.setdefault("c", {})
        return row

    def _count(self, agent, key, weight=1.0):
        return bump(self._row(agent)["c"], key, self.clock(), weight)

    def _flag(self, msg_id, agent, what):
        if not isinstance(msg_id, int):
            return
        entry = self.flagged.setdefault(msg_id, {})
        if agent not in entry.setdefault(what, []):
            entry[what].append(agent)
        while len(self.flagged) > KEEP_FLAGGED:
            del self.flagged[min(self.flagged)]

    # --- Identity, sessions, availability ---

    def seen(self, agent, *, kind=None, model=None, channel=None, registered=None):
        if not agent:
            return
        with self.lock:
            row, now, changed = self._row(agent), self.clock(), False
            row["last_seen"] = now
            if kind and row.get("kind") != kind:
                row["kind"], changed = kind, True
            if isinstance(model, str) and model and row.get("model") != model[:60]:
                row["model"], changed = model[:60], True
            if channel:
                row.setdefault("channels", {})[channel] = now
                if len(row["channels"]) > 50:
                    del row["channels"][min(row["channels"], key=row["channels"].get)]
            if isinstance(registered, (int, float)) and registered != row.get("registered"):
                if row.get("registered"):
                    self._count(agent, "restarts")
                    s = row.setdefault("sessions", [])
                    s.append(round(max(0.0, registered - row["registered"])))
                    del s[:-KEEP_TIMES]
                row["registered"], changed = registered, True
                row.pop("context_left", None)
            self._save() if changed else self._save_soon()

    def compacted(self, agent, when=None):
        if not agent:
            return False
        with self.lock:
            row, when = self._row(agent), when or self.clock()
            times = row.setdefault("compactions", [])
            if any(abs(when - t) < COMPACT_DEDUPE for t in times) or (len(times) >= KEEP_TIMES and when < times[0]):
                return False
            times.append(when)
            times.sort()
            del times[:-KEEP_TIMES]
            self._save()
            return True

    def observe_overview(self, rows, paused=()):
        """The overview poll: model, window, a compaction when the context left jumps up, time per state."""
        now = self.clock()
        for r in rows or []:
            name = r.get("name")
            if not name:
                continue
            state = r.get("state")
            bucket = ("paused" if name in paused else "limited" if state == "limited"
                      else "offline" if state == "offline" else "active")
            with self.lock:
                self._sweep(now)
                row = self._row(name)
                last = row.get("polled")
                if last and 0 < now - last:
                    self._count(name, "t:" + row.get("polled_state", bucket), min(POLL_GAP, now - last))
                row["polled"], row["polled_state"] = now, bucket
                if state == "offline":
                    self._save_soon()
                    continue
                if isinstance(r.get("capacity"), (int, float)) and r["capacity"] > 0:
                    row["capacity"] = int(r["capacity"])
                left, before = r.get("context_left"), row.get("context_left")
                if isinstance(left, (int, float)):
                    row["context_left"] = left
                    if isinstance(before, (int, float)) and left - before >= COMPACT_JUMP:
                        self.compacted(name, now)
            self.seen(name, model=r.get("model"), registered=r.get("registered_at"),
                      kind=r.get("provider") if isinstance(r.get("provider"), str) else None)
            self.session_events(name)

    def session_events(self, agent, recent=None):
        """The wrapper's own record of compactions and new sessions (agents/context_events.py, lane PT). Reading the
        same record again changes nothing: a compaction within COMPACT_DEDUPE of a known one is the same one."""
        try:
            if recent is None:
                from wingsdesk.agents import context_events
                recent = context_events.recent(agent)
            for e in recent or ():
                at = e.get("at")
                if not isinstance(at, (int, float)):
                    continue
                if e.get("event") == "compacted":
                    self.compacted(agent, at)
                elif e.get("event") == "new session":
                    with self.lock:
                        row = self._row(agent)
                        if at > row.get("session_seen", 0):
                            row["session_seen"] = at
                            self._count(agent, "new_sessions")
                            self._save()
        except Exception:
            pass

    def limited(self, agent, until=None):
        with self.lock:
            p = self._row(agent).setdefault("pause", {})
            p.update(last=self.clock(), until=until if isinstance(until, (int, float)) else None, ended=None)
            self._count(agent, "pauses")
            self._save()

    def limit_until(self, agent, until):
        with self.lock:
            p = self.rows.get(agent, {}).get("pause")
            if p and not p.get("ended") and isinstance(until, (int, float)):
                p["until"] = until
                self._save()

    def limit_ended(self, agent):
        with self.lock:
            p = self.rows.get(agent, {}).get("pause")
            if p and not p.get("ended"):
                p["ended"] = self.clock()
                self._save()

    # --- Reliability ---

    def tool_call(self, agent, tool, result):
        """Every MCP tool call of an authenticated agent."""
        if not agent:
            return
        with self.lock:
            now = self.clock()
            self._count(agent, "calls")
            if now - self._failed.pop((agent, tool), -1e18) <= RETRY_WITHIN:
                self._count(agent, "retries")
            kind = error_type(result)
            if kind:
                self._failed[agent, tool] = now
                self._count(agent, "errors")
                self._count(agent, "slip:tool:" + kind)
                self._trim(agent)
                self._save()
            else:
                self._save_soon()

    def paste_failed(self, agent):
        with self.lock:
            self._count(agent, "pastes_failed")
            self._save()

    def _trim(self, agent):
        c = self._row(agent)["c"]
        slips = [k for k in c if k.startswith("slip:")]
        now = self.clock()
        while len(slips) > KEEP_SLIPS:
            gone = min(slips, key=lambda k: decay(c[k], now))
            del c[gone]
            slips.remove(gone)

    # --- Messages: speed, mentions, corrections, requests ---

    def message(self, msg, *, is_agent, is_person, by_id=None, agents=(), rules=()):
        """Every new chat message. rules: [(rule id, text)] for linking a correction to the rule it is about."""
        sender, channel = msg.get("sender"), msg.get("channel", "general")
        ts, text = msg.get("timestamp") or self.clock(), msg.get("text") or ""
        if msg.get("type", "chat") != "chat" or not sender or sender == "system":
            return
        if is_agent(sender):
            with self.lock:
                row = self._row(sender)
                self._sweep(ts)
                asked = self._asked.pop((sender, channel), None)
                late = self._late.pop((sender, channel), None)
                speed = row.setdefault("speed", {})
                if late and 0 <= ts - late < 6 * 3600:   # already counted as a mention not answered in 30 min
                    speed["latency"] = _ewma(speed.get("latency"), ts - late)
                if asked and 0 <= ts - asked[0]:
                    gap = ts - asked[0]
                    speed["latency"] = _ewma(speed.get("latency"), gap)
                    self._count(sender, "mentions")
                    self._count(sender, "answered")
                    if gap <= 5 * 60:
                        self._count(sender, "ans5")
                    if gap <= 30 * 60:
                        self._count(sender, "ans30")
                    if gap <= AT_ONCE:
                        self._count(sender, "at_once")
                speed["chars"] = _ewma(speed.get("chars"), len(text))
                self._last_post[sender, channel] = ts
            self.seen(sender, channel=channel)
            return
        if not is_person(msg):
            return
        named = {m.lower() for m in _MENTION.findall(text)}
        everyone = bool(named & {"all", "both"})
        targets = [a for a in agents if a.lower() in named or re.sub(r"-\d+$", "", a).lower() in named]
        addressed = list(agents) if everyone else targets
        with self.lock:
            self._sweep(ts)
            for a in addressed:
                self._asked.setdefault((a, channel), (ts, msg.get("id")))  # the first unanswered one counts
                self._row(a)
                if not is_question(text):
                    self._count(a, "requests")
                    self._flag(msg.get("id"), a, "asked")
            replied = by_id(msg["reply_to"]) if by_id and isinstance(msg.get("reply_to"), int) else None
            if replied and replied.get("channel", "general") == channel and is_agent(replied.get("sender", "")):
                who = [replied["sender"]]
            else:
                who = [a for a in addressed if ts - self._last_post.get((a, channel), -1e18) <= CORRECT_WITHIN]
            if not who or not _CUE.search(unquoted(text)):
                self._save_soon()
                return
            rule = best_rule(text, rules() if callable(rules) else rules)
            for a in who:
                self._count(a, "corrections")
                self._flag(msg.get("id"), a, "corrected")
                if rule is not None:
                    self._count(a, f"slip:rule:{rule}")
                self._trim(a)
            self._save()

    def _sweep(self, now):
        """A mention still unanswered after 30 minutes is counted now, as not answered in time. Lock held."""
        for key, (ts, _) in list(self._asked.items()):
            if now - ts > 30 * 60:
                del self._asked[key]
                self._late[key] = ts
                self._count(key[0], "mentions")
        for key, ts in list(self._late.items()):
            if now - ts > 6 * 3600:
                del self._late[key]

    def expectation(self, action, point):
        """ExpectationStore change: points from a correcting or asking message, reports, rejections, replacements."""
        pid = point.get("id")
        if not isinstance(pid, int):
            return
        with self.lock:
            changed = False
            by = point.get("by")
            if action == "create":
                flags = self.flagged.get(point.get("message_id"), {})
                for a in flags.get("corrected", []):
                    self._count(a, f"slip:decision:{pid}")
                    changed = True
                if by in self.rows:
                    self._count(by, "points")
                    if by in flags.get("asked", []) and "noted" not in flags:
                        flags["noted"] = [by]
                        self._count(by, "noted")
                    changed = True
            for r in point.get("reports") or []:
                agent, key = r.get("by"), f"{pid}:{r.get('request')}:{r.get('channel')}"
                if agent not in self.rows:
                    continue
                done = self.rows[agent].setdefault("counted", [])
                kind = task_kind(point.get("when", "") + " " + point.get("words", ""))
                if "p" + key not in done:
                    done.append("p" + key)
                    self._count(agent, "reported")
                    if r.get("state") == "delivered":
                        self._count(agent, "delivered")
                        self._count(agent, f"kind:{kind}:ok")
                    elif r.get("state") == "not_delivered":
                        self._count(agent, f"kind:{kind}:fail")
                    changed = True
                if r.get("rejected") and "x" + key not in done:
                    done.append("x" + key)
                    self._count(agent, "rejected")
                    self._count(agent, f"kind:{kind}:fail")
                    self._count(agent, f"slip:decision:{pid}")
                    changed = True
                if point.get("replaced_by") and r.get("state") == "delivered" and "r" + key not in done:
                    done.append("r" + key)
                    self._count(agent, f"slip:decision:{point['replaced_by']}")
                    changed = True
                del done[:-300]
                self._trim(agent)
            if changed:
                self._save()

    def job(self, action, job, *, is_agent):
        if not isinstance(job, dict) or job.get("status") != "done" or not isinstance(job.get("id"), int):
            return
        agent = (job.get("assignee") or "").strip().lstrip("@")
        if not agent or not is_agent(agent):
            return
        with self.lock:
            done = self._row(agent).setdefault("counted", [])
            if f"j{job['id']}" in done:
                return
            done.append(f"j{job['id']}")
            self._count(agent, "jobs")
            self._count(agent, f"kind:{task_kind(job.get('title', ''))}:ok")
            self._save()

    # --- Names ---

    def rename(self, old, new):
        with self.lock:
            if old in self.rows and old != new:
                self.rows[new] = {**self.rows.pop(old), **self.rows.get(new, {})}
                self._save()

    def reset(self, agent):
        with self.lock:
            if self.rows.pop(agent, None) is None:
                return False
            self._save()
            return True

    # --- Reads ---

    def get(self, agent):
        with self.lock:
            return json.loads(json.dumps(self.rows.get(agent, {})))

    def measures(self, agent, now=None):
        """Every measure with its number and sample size; None for a measure without data."""
        row = self.get(agent)
        if not row:
            return None
        now = self.clock() if now is None else now
        c = row.get("c", {})

        def n(key):
            return decay(c.get(key), now)

        def rate(s, t):
            return beta_rate(n(s), n(t)) if n(t) >= 0.5 else None

        seconds = {k: n("t:" + k) for k in ("active", "paused", "limited", "offline")}
        total = sum(seconds.values())
        kinds = {}
        for key in c:
            if key.startswith("kind:"):
                _, kind, _ = key.split(":", 2)
                if kind not in kinds:
                    ok, fail = n(f"kind:{kind}:ok"), n(f"kind:{kind}:fail")
                    kinds[kind] = beta_rate(ok, ok + fail)
        slips = sorted(((k[5:], round(n(k), 2)) for k in c if k.startswith("slip:")), key=lambda x: (-x[1], x[0]))
        slips = [s for s in slips if s[1] >= 0.5]
        days = max(1.0, (now - row.get("first_seen", now)) / 86400)
        gap = _median_gap(row.get("compactions", []))
        pause = row.get("pause", {})
        calls = n("calls")
        return {
            "kind": row.get("kind", ""), "model": row.get("model", ""), "capacity": row.get("capacity"),
            "first_seen": row.get("first_seen"), "last_seen": row.get("last_seen"),
            "channels": sorted(row.get("channels", {}), key=row.get("channels", {}).get, reverse=True)[:8],
            "active_share": {"mean": round(seconds["active"] / total, 3), "seconds": round(total)} if total >= 60 else None,
            "reply5": rate("ans5", "mentions"), "reply30": rate("ans30", "mentions"),
            "noting": rate("noted", "requests"),
            "reported_share": rate("reported", "points"),
            "rejections": rate("rejected", "delivered"),
            "slips": slips[:3],
            "kinds": dict(sorted(kinds.items())),
            "latency": row.get("speed", {}).get("latency"), "reply_chars": row.get("speed", {}).get("chars"),
            "at_once": rate("at_once", "answered"),
            "errors_per_100": {"mean": round(100 * n("errors") / calls, 1), "n": round(calls, 1)} if calls >= 1 else None,
            "retries": round(n("retries"), 1) if n("retries") >= 0.5 else None,
            "restarts_per_day": round(n("restarts") / days, 2) if n("restarts") >= 0.5 else None,
            "compactions": len(row.get("compactions", [])), "compaction_every": round(gap) if gap else None,
            "pauses": round(n("pauses"), 1) if n("pauses") >= 0.5 else None,
            "limit_until": pause.get("until") if pause.get("last") and not pause.get("ended") else None,
            "pastes_failed": round(n("pastes_failed"), 1) if n("pastes_failed") >= 0.5 else None,
            "corrections": round(n("corrections"), 1) if n("corrections") >= 0.5 else None,
        }

    def compaction_interval(self, agent):
        with self.lock:
            return _median_gap(self.rows.get(agent, {}).get("compactions", []))

    def slip_counts(self, agent, prefix, now=None):
        """{id: decayed count} of slips of this kind: decision, rule or tool."""
        now = self.clock() if now is None else now
        with self.lock:
            c = self.rows.get(agent, {}).get("c", {})
            out = {}
            for k, v in c.items():
                if k.startswith(f"slip:{prefix}:"):
                    value = decay(v, now)
                    if value >= 0.5:
                        key = k.split(":", 2)[2]
                        out[int(key) if key.isdecimal() else key] = round(value, 3)
            return out


def best_rule(text, rules):
    """The rule a correction is about: the best BM25 match with at least 2 shared terms, or None."""
    rules = [(i, t) for i, t in rules or () if isinstance(t, str)]
    if not rules:
        return None
    index = BM25([t for _, t in rules])
    asked = set(terms(text))
    scored = [(index.score(text, t), i) for i, t in rules if len(asked & set(terms(t))) >= 2]
    return max(scored)[1] if scored else None


profiles = Profiles()  # app.py gives it a file in the data folder


def event(agent, name, **fields):
    """Events from elsewhere (PT's watcher, the wrapper): compacted, limit, limit_end, paste_failed. Never raises."""
    try:
        if name == "compacted":
            profiles.compacted(agent, fields.get("when"))
        elif name == "limit":
            profiles.limited(agent, fields.get("until"))
        elif name == "limit_until":
            profiles.limit_until(agent, fields.get("until"))
        elif name == "limit_end":
            profiles.limit_ended(agent)
        elif name == "paste_failed":
            profiles.paste_failed(agent)
    except Exception:  # a profile never breaks the work it watches
        pass


def _shared(channel):
    try:
        from wingsdesk.server import mcp_bridge
        return bool(mcp_bridge.shared_destination(channel))
    except Exception:
        return True  # unsure: say nothing rather than leak


def _decisions(channel):
    """Lasting decisions of this channel, or None when the store is not there (tests without an app)."""
    try:
        from wingsdesk.server import state
        store = getattr(state, "expectations", None)
        return store.lasting(channel) if store else None
    except Exception:
        return None


def hints(agent, channel, *, now=None):
    """What this agent's history adds to its context here. Never raises.

    {"text": at most 3 short lines (300 characters) or "", "corrected": decision ids it slipped on, most first,
     "rules": rule ids it slipped on, "weak": [task kinds], "refresh_every": seconds, "prime_catchup": bool,
     "tool_hint": str (already one of the lines of "text"), "compaction_every": seconds or None,
     "slips": {"decision": {id: weighted count}, "rule": {...}}, "kind", "window", "speed": {"latency", "chars"}}
    A shared channel gets the empty answer: profiles never go into a shared prompt."""
    empty = {"text": "", "corrected": [], "rules": [], "weak": [], "refresh_every": REFRESH_DEFAULT,
             "prime_catchup": False, "tool_hint": "", "compaction_every": None}
    # For context_score.plan(hints=...) in the wrapper: slips, window and speed; numbers only.
    try:
        if not agent or _shared(channel):
            return empty
        p = profiles
        now = p.clock() if now is None else now
        m = p.measures(agent, now)
        if not m:
            return empty
        out = dict(empty)
        lasting = _decisions(channel)
        holding = {d["id"]: d for d in lasting} if lasting is not None else None
        slipped = p.slip_counts(agent, "decision", now)
        out["corrected"] = [i for i, _ in sorted(slipped.items(), key=lambda kv: (-kv[1], -kv[0]))
                            if holding is None or i in holding][:5]
        out["rules"] = [i for i, _ in sorted(p.slip_counts(agent, "rule", now).items(), key=lambda kv: (-kv[1], kv[0]))][:3]
        gap = m["compaction_every"]
        out["compaction_every"] = gap
        if gap and m["compactions"] >= 3:
            out["refresh_every"] = int(max(REFRESH_FLOOR, min(REFRESH_DEFAULT, 0.6 * gap)))
        pause = p.get(agent).get("pause", {})
        out["prime_catchup"] = bool(pause.get("last") and (not pause.get("ended") or now - pause["ended"] < 3600))
        out["weak"] = [k for k, r in m["kinds"].items() if weak(r) and k != "other"]
        out["slips"] = {"decision": {str(k): v for k, v in slipped.items() if k in out["corrected"]},
                        "rule": {str(k): v for k, v in p.slip_counts(agent, "rule", now).items()}}
        out["kind"], out["window"] = m["kind"], m["capacity"]
        out["speed"] = {k: v for k, v in (("latency", m["latency"]), ("chars", m["reply_chars"])) if v is not None}
        lines = []
        if out["corrected"]:
            ids = out["corrected"]
            lines.append(f"You were corrected before on decision{'s' if len(ids) > 1 else ''} "
                         + ", ".join(f"[{i}]" for i in ids) + ": apply them first.")
        tools = p.slip_counts(agent, "tool", now)
        best = max(tools.items(), key=lambda kv: (kv[1], kv[0])) if tools else None
        if best and best[1] >= 2:
            out["tool_hint"] = next((h for key, h in TOOL_HINTS if key in best[0]), f"Recent tool error: “{best[0]}”. Check before retrying.")
            lines.append(out["tool_hint"])
        for kind in out["weak"]:
            fits = [d for d in (lasting or []) if task_kind(d.get("when", "") + " " + d.get("words", "")) == kind]
            if fits:
                lines.append(f"On {kind} work, check the owner's decision [{fits[0]['id']}] {fits[0]['when'][:60]}.")
                break
        if out["prime_catchup"]:
            lines.append("You were at your usage limit: catch up on what was kept before answering.")
        text = ""
        for line in lines[:HINT_LINES]:
            if len(text) + len(line) + 1 > HINT_CHARS:
                break
            text = f"{text}\n{line}" if text else line
        out["text"] = text
        return out
    except Exception:
        return empty


def attach(state, data_dir):
    """Give the profiles their file and the events they learn from. Called once by the app at start."""
    global profiles
    profiles = Profiles(Path(data_dir) / "agent_profiles.json")

    def is_agent(name):
        reg, router = getattr(state, "registry", None), getattr(state, "router", None)
        return bool(name) and bool((reg and (reg.is_agent_family(name) or name in reg.get_all()))
                                   or (router and router.is_agent(name)))

    def is_person(msg):
        from wingsdesk.server import mcp_bridge
        try:
            return mcp_bridge._by_person(msg)
        except Exception:
            return False

    def on_message(msg):
        try:
            agents = list(state.registry.get_all()) if getattr(state, "registry", None) else []
            def rules():
                return [(r["id"], r.get("text", "")) for r in (state.rules.list_all() if getattr(state, "rules", None) else [])
                        if r.get("status") == "active"]
            profiles.message(msg, is_agent=is_agent, is_person=is_person, by_id=state.store.get_by_id,
                             agents=agents, rules=rules)
        except Exception:
            pass

    def on_registry():
        try:
            configs = (state.config or {}).get("agents", {})
            for name, inst in state.registry.get_all().items():
                command = configs.get(inst.get("base"), {}).get("command", "")
                profiles.seen(name, kind=Path(command).stem.lower() or None, registered=inst.get("registered_at"))
        except Exception:
            pass

    state.store.on_message(on_message)
    state.expectations.on_change(lambda action, point: _quiet(profiles.expectation, action, point))
    state.jobs.on_change(lambda action, job: _quiet(profiles.job, action, job, is_agent=is_agent))
    state.registry.on_change(on_registry)
    return profiles


def _quiet(func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except Exception:
        pass
