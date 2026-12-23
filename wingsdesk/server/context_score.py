"""The math box: which context items an agent gets on this turn, and why. Deterministic, no model.

PT's builder gathers the candidates (rules, each decision, open expectations, jobs, catch-up range, members,
workspace state) and calls plan(agent, channel, candidates, event, request=...). The answer names the items to
include, each with a one-line reason ("why this context"). Formulas (docs/features/context-builder.md has a
worked example):

  value(i)   = relevance(i) * risk(i) * importance(i)
  relevance  = 1 + min(3, BM25(request, text_i)) + 1 [its id or #tag is in the request] + 0.5 [the agent's own]
               BM25: k1 = 1.2, b = 0.75, document frequencies from the channel's recent messages and the candidates
  risk       = 1 after a refresh event, when never sent, changed since sent, or sent before the event;
               otherwise 1 - exp(-dt / T_c), dt = time since it was last sent to this agent,
               T_c = the agent's median compaction interval (45 min until known);
               plus 0.5 per slip on this decision or rule (exponentially weighted, half-life 3 days), at most +1.5
  importance = security, rules: mandatory; decision 3, expectation 2.5, catchup 2, job 2, members 1.5,
               workspace 1, other 1
  budget     = power * event * speed (characters)
               power = clamp(context window tokens * 4 chars * 0.5 %, 2000, 12000)
               event = 1.0 for a refresh (compacted, new_session, restart, channel_switch, rules_changed,
                       decision_changed, first_here, back_after_break, limit_reset), else 0.25
               speed = 0.8 when the agent answers slowly (EWMA > 5 min) or writes long turns (> 2000 chars), else 1

Fresh: an optional item sent recently enough that risk < 0.25 (Δt < 0.29 T_c, 13 minutes at T_c = 45 min), not
slipped on and not named in the request, is not sent again: the agent most likely still has it.

Selection: mandatory items always, on top of the budget; then decisions the agent slipped on (always, also over the budget: the owner's
rule is that they are never left out); then a 0/1 knapsack on the rest of the budget (exact DP in 100-character
units for at most 60 items and 120 units, else greedy by value per character). Ties keep the candidates' order.
"""
import time

from wingsdesk.server import agent_profile
from wingsdesk.server.context_math import BM25, forgetting, terms

REFRESH = frozenset({"compacted", "new_session", "restart", "channel_switch", "rules_changed", "decision_changed",
                     "first_here", "back_after_break", "limit_reset", "scheduled_refresh"})
IMPORTANCE = {"decision": 3.0, "expectation": 2.5, "catchup": 2.0, "job": 2.0, "members": 1.5, "workspace": 1.0}
MANDATORY = frozenset({"security", "rules"})
WINDOWS = {"claude": 200_000, "codex": 272_000, "gemini": 1_000_000, "qwen": 128_000}
DEFAULT_WINDOW = 128_000
DEFAULT_PERIOD = 45 * 60
DELTA = 0.25
FRESH = 0.25   # risk below this (sent less than 0.29 T_c ago: 13 min at 45 min) and not named: the agent still has it


def window(agent, kind=None, capacity=None):
    """The context window in tokens: what the agent reports, else the owner's table in config [context.windows]."""
    if isinstance(capacity, (int, float)) and capacity > 0:
        return int(capacity)
    table = dict(WINDOWS)
    try:
        from wingsdesk.server import state
        table.update({k: int(v) for k, v in (state.config or {}).get("context", {}).get("windows", {}).items()})
    except Exception:
        pass
    return table.get(kind or "", table.get(agent.split("-")[0] if agent else "", DEFAULT_WINDOW))


def budget(agent, event=None, profile=None):
    """(characters, explanation)."""
    profile = profile if profile is not None else {}
    tokens = window(agent, profile.get("kind"), profile.get("capacity"))
    power = max(2000, min(12000, int(tokens * 4 * 0.005)))
    name = _event_name(event)
    factor = 1.0 if name in REFRESH else DELTA
    speed = profile.get("speed", {})
    slow = (speed.get("latency") or 0) > 300 or (speed.get("chars") or 0) > 2000
    total = int(power * factor * (0.8 if slow else 1.0))
    why = f"window {tokens // 1000}k → {power}, {'refresh after ' + name if factor == 1 else 'delta'} ×{factor}" + (", slow/long turns ×0.8" if slow else "")
    return total, why


_EVENT_WORDS = {"first_time_here": "first_here", "back_after_a_break": "back_after_break", "rules_change": "rules_changed",
                "decision_change": "decision_changed"}


def _event_name(event):
    """'new session', 'first time here', {'name': 'compacted'} -> new_session, first_here, compacted."""
    if isinstance(event, dict):
        event = event.get("name") or event.get("event") or ""
    word = "_".join(str(event or "").lower().replace("-", " ").split())
    return _EVENT_WORDS.get(word, word)


def _event_at(event):
    return event.get("at") if isinstance(event, dict) and isinstance(event.get("at"), (int, float)) else None


class _FromHints:
    """The same reads as Profiles, from the server's hints() answer: for a builder in another process (the wrapper)."""

    def __init__(self, hints):
        self.h = hints if isinstance(hints, dict) else {}

    def get(self, agent):
        return {"kind": self.h.get("kind"), "capacity": self.h.get("window"), "speed": self.h.get("speed") or {}}

    def compaction_interval(self, agent):
        return self.h.get("compaction_every")

    def slip_counts(self, agent, prefix, now=None):
        slips = (self.h.get("slips") or {}).get(prefix) or {}
        out = {}
        for k, v in slips.items():
            if isinstance(v, (int, float)):
                out[int(k) if str(k).isdecimal() else k] = v
        for i in self.h.get("corrected") or () if prefix == "decision" else ():
            out.setdefault(i, 1.0)
        return out


class _Nothing(_FromHints):
    def __init__(self):
        super().__init__({})


def _source(agent, channel, profiles, hints):
    """Where the profile comes from: given hints (another process), the server's profiles, or nothing.

    A process without the server's profiles (no file) never guesses: plain scores, no import of the server."""
    if hints is not None:
        return _FromHints(hints)
    p = profiles or agent_profile.profiles
    if profiles is None and p.path is None:
        return _Nothing()
    return _Nothing() if agent_profile._shared(channel) else p


def plan(agent, channel, candidates, event=None, *, request="", corpus=(), now=None, profiles=None, hints=None):
    """{"budget", "used", "mandatory", "items": [{"id", "chars", "score", "reason"}], "dropped": [{"id", "score", "reason"}],
    "why_budget"}. used = all chosen characters; the budget bounds used - mandatory.

    candidates: [{"id": str, "kind": str, "chars": int, "text": str?, "mandatory": bool?, "last_sent": ts?,
                  "changed": bool?, "decision_id": int?, "rule_id": int?, "own": bool?, "tag": str?}], in the
                  builder's order. last_sent is when this agent last got the item; changed: its text is new since.
    event: the last event's name, or {"name", "at"}; "new session" and new_session are the same.
    hints: the server's agent_profile.hints() answer, for a builder in another process (the wrapper). Without it, the
    server's own profiles are used; a process without them scores plainly. In a shared channel no profile is used."""
    p = _source(agent, channel, profiles, hints)
    now = time.time() if now is None else now
    profile = p.get(agent) or {}
    total, why_budget = budget(agent, event, profile)
    name, at = _event_name(event), _event_at(event)
    refresh = name in REFRESH
    period = p.compaction_interval(agent) or DEFAULT_PERIOD
    decisions = p.slip_counts(agent, "decision", now)
    rules = p.slip_counts(agent, "rule", now)
    rows = [c for c in candidates if isinstance(c, dict) and c.get("id") is not None]
    index = BM25([*(corpus or ()), *(c.get("text", "") for c in rows)])
    asked = request.lower()
    asked_terms = set(terms(request))

    picked, pinned, scored, fresh = [], [], [], []
    for c in rows:
        cid, kind, size = str(c["id"]), c.get("kind", "other"), max(1, int(c.get("chars") or len(c.get("text", "")) or 1))
        if c.get("mandatory") or kind in MANDATORY:
            picked.append({"id": cid, "chars": size, "score": None, "reason": f"{cid}: mandatory ({kind})"})
            continue
        bm = index.score(request, c.get("text", "")) if asked_terms else 0.0
        named = bool((c.get("decision_id") is not None and f"[{c['decision_id']}]" in asked)
                     or (c.get("tag") and c["tag"].lower() in asked))
        relevance = 1 + min(3.0, bm) + (1 if named else 0) + (0.5 if c.get("own") else 0)
        sent = c.get("last_sent")
        if refresh or c.get("changed") or not isinstance(sent, (int, float)) or (at is not None and sent < at):
            risk, risk_why = 1.0, ("after " + name if refresh else "changed since sent" if c.get("changed")
                                   else "never sent" if sent is None else "sent before " + name)
        else:
            risk = forgetting(now - sent, period)
            risk_why = f"sent {int((now - sent) // 60)}m ago, T_c {int(period // 60)}m"
        slips = decisions.get(c.get("decision_id"), 0) if c.get("decision_id") is not None else rules.get(c.get("rule_id"), 0)
        risk += min(1.5, 0.5 * slips)
        value = round(relevance * max(0.05, risk) * IMPORTANCE.get(kind, 1.0), 4)
        reason = (f"{cid}: rel {relevance:.2f} (bm25 {bm:.2f}{', named' if named else ''}{', own' if c.get('own') else ''})"
                  f" × risk {risk:.2f} ({risk_why}{f', slipped {slips:g}×' if slips else ''}) × {IMPORTANCE.get(kind, 1.0):g}")
        entry = {"id": cid, "chars": size, "score": value, "reason": reason}
        if c.get("decision_id") is not None and slips:
            pinned.append(entry)
        elif risk < FRESH and not named:
            fresh.append({"id": cid, "score": value, "reason": reason + " — still fresh, not sent again"})
        else:
            scored.append(entry)
    mandatory = used = sum(e["chars"] for e in picked)
    for e in pinned:
        e["reason"] += " — corrected before, always in"
        picked.append(e)
        used += e["chars"]
    from wingsdesk.server.context_math import knapsack
    room = max(0, total - (used - mandatory))  # mandatory items come on top of the budget
    chosen = set(knapsack([(e["id"], e["chars"], e["score"]) for e in scored], room))
    dropped = []
    for e in scored:
        if e["id"] in chosen:
            picked.append(e)
            used += e["chars"]
        else:
            dropped.append({"id": e["id"], "score": e["score"], "reason": e["reason"] + " — no room"})
    dropped += fresh
    order = {str(c["id"]): n for n, c in enumerate(rows)}
    picked.sort(key=lambda e: (0 if e["score"] is None else 1 if "always in" in e["reason"] else 2, order[e["id"]]))
    return {"budget": total, "used": used, "mandatory": mandatory, "items": picked, "dropped": dropped,
            "why_budget": why_budget}
