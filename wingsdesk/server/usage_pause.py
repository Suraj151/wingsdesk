"""An agent at its usage limit: "Usage limit reached · Paused until …" (Slack's "Do not disturb until …").

The one place every start of an agent meets (AgentTrigger) asks this first:
- a message for everyone (@all, @both, untagged) skips the paused agent; the others work normally;
- a message, job or request that names it is kept, and all kept ones are handed over once, as one summary
  prompt, when the pause ends: at the reset time, on the agent's first reply, or (reset unknown) after RETRY seconds.
Kept in one small file, so a restart keeps the pause and the kept messages.
"""
import re
import threading
import time
from pathlib import Path

from wingsdesk.agents.live_model import claude_family
from wingsdesk.server.work_store import read_json, write_json

RETRY = 3600   # reset time unknown: try the agent again with the next message after one hour
GRACE = 120    # after a hand-over, an old "limited" reading must not pause the agent again at once
KEEP = 200     # kept messages per agent; older ones are counted, not listed


class UsagePause:
    def __init__(self, data_dir, clock=time.time):
        self.path = Path(data_dir) / "usage_pause.json"
        self.clock = clock
        self.login_seen = {}
        self.previous_limits = {}
        self.lock = threading.RLock()
        self.on_change = None
        self.polled = 0.0  # time.monotonic() of the page's last /api/overview: then the server need not look itself
        try:
            self.agents = read_json(self.path, "messages kept for agents at their usage limit", lambda rows: isinstance(rows, dict)
                                    and all(isinstance(row, dict) for row in rows.values())) or {}
            for name, row in self.agents.items():
                self.login_seen[name] = row.pop("login_seen", 0)
                for key, until in row.pop("previous_limits", {}).items():
                    if isinstance(until, (int, float)) and until > self.clock():
                        self.previous_limits[name, key] = until
        except (OSError, ValueError, AttributeError):
            self.agents = {}

    def _save(self):
        saved = {name: dict(row) for name, row in self.agents.items()}
        for name, at in self.login_seen.items():
            if at and name in saved:
                saved[name]["login_seen"] = at
        for (name, key), until in self.previous_limits.items():
            if until > self.clock():
                saved.setdefault(name, {}).setdefault("previous_limits", {})[key] = until
        write_json(self.path, saved)
        if self.on_change:
            self.on_change()

    def paused(self, name):
        row = self.agents.get(name)
        return row if row and row.get("since") else None

    def limit(self, name, until=None, *, family=None):
        """The agent reported its usage limit. `until`: the reset time in Unix seconds, if known."""
        with self.lock:
            row = self.agents.setdefault(name, {})
            now = self.clock()
            until = until if isinstance(until, (int, float)) and until > now else None
            if not row.get("since"):
                if not family and now - row.get("released", 0) < GRACE:
                    return False
                limits = row.get("model_limits", {})
                row.clear()
                if limits:
                    row["model_limits"] = limits
                row.update(since=now, until=until, held=[], dropped=0)
                from wingsdesk.server import agent_profile
                agent_profile.event(name, "limit", until=until)
            elif (until and row.get("until") != until) or row.get("family") != family:
                row["until"] = until
                from wingsdesk.server import agent_profile
                agent_profile.event(name, "limit_until", until=until)
            else:
                return False
            if family:
                row["family"] = family
                row.setdefault("model_limits", {})[family] = until
            else:
                row.pop("family", None)
            self._save()
            return True

    def hold(self, name, entry):
        with self.lock:
            row = self.agents[name]
            row.setdefault("held", []).append(entry)
            if len(row["held"]) > KEEP:
                row["held"].pop(0)
                row["dropped"] = row.get("dropped", 0) + 1
            self._save()

    def release(self, name):
        """End the pause. Returns the kept messages (and how many older ones were not listed)."""
        with self.lock:
            row = self.agents.get(name)
            if not row or not row.get("since"):
                return [], 0
            held, dropped = row.get("held", []), row.get("dropped", 0)
            from wingsdesk.server import agent_profile
            agent_profile.event(name, "limit_end")
            self.agents[name] = {"released": self.clock()}
            if row.get("model_limits"):
                self.agents[name]["model_limits"] = row["model_limits"]
            self._save()
            return held, dropped

    def due(self):
        """Agents whose reset time has passed. Reset unknown: after an hour, when something waits for the agent."""
        now = self.clock()
        return [n for n, r in list(self.agents.items()) if r.get("since") and (
            r["until"] <= now if r.get("until") else r.get("held") and now - r["since"] >= RETRY)]

    def retry_now(self, name):
        """Reset unknown and an hour has passed: the next message tries the agent again."""
        row = self.paused(name)
        return bool(row and not row.get("until") and self.clock() - row["since"] >= RETRY)

    def view(self):
        return {n: {"since": r["since"], "until": r.get("until"), "held": len(r.get("held", [])) + r.get("dropped", 0)}
                for n, r in self.agents.items() if r.get("since")}

    def mark(self, rows):
        """Put the pause of each agent into its overview row."""
        paused = self.view()
        for row in rows:
            if row["name"] in paused:
                row["paused"] = paused[row["name"]]

    def _switch(self, name, login):
        # Keep held messages in the normal queue. release_due hands them over once.
        with self.lock:
            at = login["at"]
            if at <= self.login_seen.get(name, 0):
                return False
            self.login_seen[name] = at
            row = self.agents.get(name, {})
            row.pop("model_limits", None)
            row.pop("family", None)
            if row.get("since", 0) >= at:
                return False
            if row.get("since"):
                self.previous_limits[name, login["previous"]] = row.get("until")
            self.previous_limits = {k:v for k,v in self.previous_limits.items() if v and v > self.clock()}
            until = self.previous_limits.pop((name, login["current"]), None)
            if until:
                row.pop("released", None)
                return self.limit(name, until)
            if row.get("since"):
                row["until"] = self.clock()
                self._save()
                return True
            return False

    def _observe_model(self, name, row):
        """Use a verified model change, never a Next launch preference, to drain held work."""
        with self.lock:
            current = self.agents.get(name, {})
            family = row.get("limit_model")
            until = row.get("limit_reset")
            if row.get("state") == "limited":
                return self.limit(name, until, family=family if until else None)
            if row.get("state") != "idle" or row.get("busy") or row.get("approval") or row.get("asks"):
                return False
            active = claude_family(row.get("model"))
            if not active or row.get("weekly_left") == 0 or row.get("session_left") == 0:
                return False
            if current.get("since") and not current.get("family") and not family:
                return False
            if family and until and until > self.clock():
                current = self.agents.setdefault(name, {})
                current.setdefault("model_limits", {})[family] = until
            reset = current.get("model_limits", {}).get(active)
            if reset and reset > self.clock():
                row.update(state="limited", limit_reset=reset, limit_model=active)
                return self.limit(name, reset, family=active)
            if current.get("since") and active != (current.get("family") or family):
                current["until"] = self.clock()
                self._save()
                return True
            return False

    def observe(self, rows):
        """Overview readings: a "limited" state pauses the agent."""
        from wingsdesk.agents.account_change import latest
        login = latest(self.path.parent)
        changed = False
        for row in rows:
            name = row.get("name")
            if name and row.get("provider") == "claude" and login.get("at"):
                if row.get("account_choice") or row.get("state") == "offline":
                    continue
                if self._switch(name, login):
                    changed = True
                    continue
            if name and row.get("provider") == "claude":
                changed |= self._observe_model(name, row)
            elif name and row.get("state") == "limited":
                changed |= self.limit(name, row.get("limit_reset") or None)
        return changed


def addressed(name, message, *, prompt="", job_id=None, named=None):
    """Was this agent named (kept while paused), or only part of everyone (skipped while paused)?"""
    if named is not None:
        return named
    text = message.split(":", 1)[1] if ":" in message else message
    base = re.sub(r"-\d+$", "", name)
    if re.search(rf"(?<![\w.-])@(?:[\w-]+/)?(?:{re.escape(name)}|{re.escape(base)})(?![\w-])", text, re.IGNORECASE):
        return True
    # A request with its own prompt (session turn, guest request) or without chat text is meant for this agent.
    return bool(prompt) or not text.strip()


def handover(entries, dropped=0):
    """The kept messages as few queue entries: one summary for private work, one per shared destination.

    A team channel's prompt must never carry private text, so shared destinations stay apart."""
    groups = {}
    deferred = []
    for e in entries:
        if e.get("deadline_events") or e.get("system_grant"):
            # Must pass the wrapper's live task and room checks after the pause. An order under Full system access keeps
            # its own grant, author and message: it is never one line among those of others.
            deferred.append(e)
            continue
        key = (e.get("selection_version"), e.get("member_ticket"), e.get("asked_by"),
               e.get("channel") if e.get("selection_version") or e.get("member_ticket") else None)
        groups.setdefault(key, []).append(e)
    out = []
    for (version, ticket, guest, _), group in groups.items():
        lines = []
        for e in group:
            where = f"#{e.get('channel', 'general')}" + (f" job_id={e['job_id']}" if e.get("job_id") is not None else "")
            what = (e.get("text") or e.get("prompt") or "").replace("\n", " ")
            lines.append(f"- {e.get('time', '')} {where}: {what[:300]}")
        more = f" ({dropped} older ones are not listed.)" if dropped and not (version or ticket) else ""
        prompt = ("Your usage limit has ended. While you were paused, these requests for you were kept"
                  f"{more}. Read each place via MCP, answer what is still open there, and reply in the same place. "
                  "Where others wrote while you were paused, first post a plain catch-up there, max 5 lines:"
                  " decided, open, your next step. Kept requests:\n"
                  + "\n".join(lines))
        first = group[0]
        entry = {"sender": "system", "text": "Usage limit ended: kept requests",
                 "time": time.strftime("%H:%M:%S"), "channel": first.get("channel", "general"), "prompt": prompt,
                 "handover": len(group)}
        if all(e.get("others") for e in group):
            entry["others"] = True
        if version:
            entry["selection_version"] = version
        if ticket:
            entry["member_ticket"] = ticket
        if guest:
            entry["asked_by"] = guest
        out.append(entry)
    return out + deferred
