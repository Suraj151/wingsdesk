"""Rules store — shared working style for agents. Agents propose, humans approve."""

import json
import time
from wingsdesk.server import once
from wingsdesk.server.work_store import EditConflict, Store
import uuid

MAX_TEXT_CHARS = 1000  # the owner chose a larger number (2026-12-21); longer text is refused with words, never cut
MAX_REASON_CHARS = 240


def applies(rule, channel):
    """Whether a rule holds in this private channel. Without a list it holds in all; an empty list is nowhere."""
    return rule.get("channels") is None or channel in rule["channels"]


def places(rule):
    """In how many channels a rule holds: one for a few channels counts more than one for many."""
    return float("inf") if rule.get("channels") is None else len(rule["channels"]) + len(rule.get("teams", {}))


class RuleStore(Store):
    def __init__(self, path: str):
        super().__init__(path)
        self._rules: list[dict] = []
        self._epoch = 0
        self._agent_sync: dict[str, int] = {}  # agent_name -> last_epoch_seen
        self._load()

    def _load(self, *, recover=False):
        if recover:
            self._next_id = self._kept_next or 1
            self._rules = []
            self._epoch = 0
        try:
            raw = json.loads(self._path.read_text("utf-8"))
            # Support both legacy list format and new dict format
            self._check_rows(raw.get("rules") if isinstance(raw, dict) else raw)
            if isinstance(raw, dict) and type(raw.get("epoch", 0)) is not int:
                raise ValueError("Invalid rule epoch")
            if isinstance(raw, dict):
                self._rules = raw.get("rules", [])
                self._epoch = raw.get("epoch", 0)
            elif isinstance(raw, list):
                # Migration from decisions.json
                self._rules = raw
                self._migrate_legacy()
                self._epoch = 1
            for r in self._rules:
                self._read_places(r)
            self._number_rows(self._rules)
        except FileNotFoundError:
            return
        except (ValueError, KeyError, RecursionError):
            if recover:
                raise
            self._preserve_damage()
            self._rules = []

    @staticmethod
    def _read_places(r):
        """`channels`: private channels, missing is all. `teams`: team channel -> number of its copy there.
        Until 2026-12 there was one `channel`, and "" or none meant all."""
        old = r.pop("channel", "")
        if "channels" not in r and old:
            r["channels"] = [old]
        if r.get("channels") is None:
            r.pop("channels", None)
        elif not isinstance(r["channels"], list) or any(not isinstance(c, str) for c in r["channels"]):
            r["channels"] = []  # damaged: nowhere, never everywhere
        if not isinstance(r.get("teams", {}), dict) or any(type(n) is not int for n in r.get("teams", {}).values()):
            r.pop("teams")

    def _migrate_legacy(self):
        """Migrate legacy decision format to rules format."""
        for r in self._rules:
            # Rename 'decision' field to 'text'
            if "decision" in r and "text" not in r:
                r["text"] = r.pop("decision")
            # Map statuses
            if r.get("status") == "approved":
                r["status"] = "active"
            elif r.get("status") == "proposed":
                r["status"] = "draft"
            # Ensure author field
            if "owner" in r and "author" not in r:
                r["author"] = r.pop("owner")
            elif "author" not in r:
                r["author"] = r.get("owner", "user")

    def _rows(self):
        return self._rules

    def _save(self):
        data = {
            "epoch": self._epoch,
            # WingsDesk can go back to an older version, which reads only `channel` and takes none for all. It then applies a
            # rule in the first of its channels, or nowhere, instead of everywhere. _read_places takes it out again.
            "rules": [r if r.get("channels") is None else {**r, "channel": next(iter(r["channels"]), "(none)")} for r in self._rules],
        }
        self._write(data, self._rules)

    def _bump_epoch(self):
        """Bump epoch when the active rule set changes."""
        self._epoch += 1

    # --- Reads ---

    def list_all(self) -> list[dict]:
        with self._lock:
            return list(self._rules)

    def get(self, rule_id: int) -> dict | None:
        with self._lock:
            for r in self._rules:
                if r["id"] == rule_id:
                    return dict(r)
            return None

    def active_list(self, channel: str | None = None) -> dict:
        """Compact active rules for agents: those for all channels, and with `channel` also that channel's own.
        The closest come first. If two disagree, the first counts."""
        with self._lock:
            rows = [r for r in self._rules if r.get("status") == "active" and applies(r, channel)]
            rules = [r["text"] for r in sorted(rows, key=places)]
            return {
                "epoch": self._epoch,
                "rules": rules,
            }

    @property
    def epoch(self) -> int:
        return self._epoch

    # --- Writes ---

    def propose(self, text: str, author: str, reason: str = "", *, creator_id=None, change=None, active=False, channel="", channels=None, status="pending", request=None) -> dict | None:
        """`request`: once.mark(). The same one again makes nothing: the rule that is there comes back, `repeated`. Until
        finishing() is through, it is `unfinished`."""
        with self._lock:
            if before := self._made(request):
                return before
            r = {
                "id": self._next_id,
                "uid": str(uuid.uuid4()),
                "text": text.strip()[:MAX_TEXT_CHARS],
                "author": author.strip(),
                "reason": reason.strip()[:MAX_REASON_CHARS],
                "status": status,
                "created_at": time.time(),
            }
            if channel or channels is not None:  # without any it holds in every channel of this computer
                r["channels"] = [channel] if channels is None else list(channels)
            if creator_id is not None:
                r["creator_id"] = creator_id
            if request:
                r.update(request=request, unfinished=True)
            self._next_id += 1
            if change:
                r["change"] = change
            if active:
                r["status"] = "active"
                self._bump_epoch()
            self._rules.append(r)
            self._save()
        self._fire("activate" if active else "propose", r)
        return r

    def _made(self, request):
        """An archived rule is not found: the person wants it again."""
        if row := once.find(self._rules, request, lambda r: r["status"] == "archived"):
            return dict(row, repeated=True)

    def made(self, request):
        with self._lock:
            return self._made(request)

    def bring_in(self, records):
        """Rules from an archive, in one save. They get their numbers here."""
        with self._lock:
            for record in records:
                self._rules.append({"id": self._next_id, **record, "text": record["text"].strip()[:MAX_TEXT_CHARS],
                                    "reason": record["reason"].strip()[:MAX_REASON_CHARS]})
                self._next_id += 1
            if any(r["status"] == "active" for r in records):
                self._bump_epoch()
            if records:
                self._save()

    def shared_transition(self, rid, action):
        """Archive, undo or approve a pending change in one store write."""
        with self._lock:
            rows = {r["id"]: r for r in self._rules}
            row = rows.get(rid)
            if not row:
                return None
            if action == "approve":
                change = row["change"]
                target = rows.get(change["before"]["id"])
                if row["status"] != "pending" or target != change["before"]:
                    return None
                row["status"] = "archived"
                row["applied"] = True
                action = change["action"]
                if action == "edit":
                    target["text"] = row["text"]
                row = target
            old = row["status"]
            if action == "restore":
                if old != "archived" or row.get("applied"):
                    return None
                row["status"] = row.pop("previous_status", "draft")
                row.pop("archived_at", None)
            elif action == "delete":
                if old == "archived":
                    return None
                row.update(previous_status=old, status="archived", archived_at=time.time())
            if "active" in (old, row["status"]):
                self._bump_epoch()
            self._save()
            result = dict(row)
        self._fire(action, result)
        return result

    def activate(self, rule_id: int) -> dict | None:
        with self._lock:
            for r in self._rules:
                if r["id"] == rule_id:
                    r["status"] = "active"
                    self._bump_epoch()
                    self._save()
                    result = dict(r)
                    break
            else:
                return None
        self._fire("activate", result)
        return result

    def make_draft(self, rule_id: int) -> dict | None:
        with self._lock:
            for r in self._rules:
                if r["id"] == rule_id:
                    was_active = r.get("status") == "active"
                    r["status"] = "draft"
                    r.pop("archived_at", None)
                    if was_active:
                        self._bump_epoch()
                    self._save()
                    result = dict(r)
                    break
            else:
                return None
        self._fire("edit", result)
        return result

    def deactivate(self, rule_id: int) -> dict | None:
        with self._lock:
            for r in self._rules:
                if r["id"] == rule_id and r.get("status") in ("active", "proposed", "draft"):
                    was_active = r.get("status") == "active"
                    r["status"] = "archived"
                    r["archived_at"] = time.time()
                    if was_active:
                        self._bump_epoch()
                    self._save()
                    result = dict(r)
                    break
            else:
                return None
        self._fire("deactivate", result)
        return result

    def edit(self, rule_id: int, text: str | None = None,
             reason: str | None = None, *, expected_text: str | None = None) -> dict | None:
        with self._lock:
            for r in self._rules:
                if r["id"] == rule_id:
                    if expected_text is not None and (r["text"] != expected_text or r["status"] == "archived"):
                        raise EditConflict
                    was_active = r.get("status") == "active"
                    if text is not None:
                        r["text"] = text.strip()[:MAX_TEXT_CHARS]
                    if reason is not None:
                        r["reason"] = reason.strip()[:MAX_REASON_CHARS]
                    if was_active:
                        self._bump_epoch()
                    self._save()
                    result = dict(r)
                    break
            else:
                return None
        self._fire("edit", result)
        return result

    def move(self, rule_id: int, channel: str) -> dict | None:
        """The rule holds in this channel only, or with "" in every channel."""
        return self.place(rule_id, [channel] if channel else None)

    def place(self, rule_id: int, channels, teams=None) -> dict | None:
        """Where the rule holds: these private channels, or None for all. `teams` is kept if it isn't given."""
        with self._lock:
            r = next((r for r in self._rules if r["id"] == rule_id), None)
            if not r:
                return None
            before = r.get("channels"), r.get("teams", {})
            after = None if channels is None else list(dict.fromkeys(channels)), before[1] if teams is None else dict(teams)
            if before != after:
                for key, value in zip(("channels", "teams"), after):
                    r.pop(key, None)
                    if value is not None and (value or key == "channels"):
                        r[key] = value
                if r.get("status") == "active":
                    self._bump_epoch()
                self._save()
            result = dict(r)
        self._fire("edit", result)
        return result

    def rename_channel(self, old_name: str, new_name: str):
        with self._lock:
            moved = [r for r in self._rules if old_name in (r.get("channels") or ()) or old_name in r.get("teams", {})]
            for r in moved:
                if r.get("channels"):
                    r["channels"] = [new_name if c == old_name else c for c in r["channels"]]
                if "teams" in r:
                    r["teams"] = {new_name if c == old_name else c: n for c, n in r["teams"].items()}
            if moved:
                self._save()
        for r in moved:
            self._fire("edit", dict(r))

    def delete_channel(self, name: str):
        """Rules that held only there go to the archive, where they can still be read and used again."""
        for r in [dict(r) for r in self.list_all() if name in (r.get("channels") or ()) or name in r.get("teams", {})]:
            channels = r.get("channels") and [c for c in r["channels"] if c != name]
            teams = {c: n for c, n in r.get("teams", {}).items() if c != name}
            if channels == [] and not teams:
                if r["status"] == "pending":  # its card went with the channel
                    self.delete(r["id"])
                    continue
                self.deactivate(r["id"])
            self.place(r["id"], channels, teams)

    def delete(self, rule_id: int) -> dict | None:
        with self._lock:
            for i, r in enumerate(self._rules):
                if r["id"] == rule_id:
                    was_active = r.get("status") == "active"
                    removed = self._rules.pop(i)
                    if was_active:
                        self._bump_epoch()
                    self._save()
                    result = dict(removed)
                    break
            else:
                return None
        self._fire("delete", result)
        return result

    # --- Remind ---

    def set_remind(self):
        """Bump epoch so all agents re-inject rules on next trigger."""
        with self._lock:
            self._bump_epoch()

    def clear_remind(self):
        """No-op — remind is now epoch-based, not flag-based."""
        pass

    # --- Agent sync tracking ---

    def report_agent_sync(self, agent_name: str, epoch: int):
        """Record that an agent has seen rules at this epoch."""
        with self._lock:
            self._agent_sync[agent_name] = epoch

    def agent_freshness(self) -> dict:
        """Return per-agent sync status."""
        with self._lock:
            current = self._epoch
            result = {}
            for name, last_epoch in self._agent_sync.items():
                if last_epoch >= current:
                    result[name] = {"last_epoch": last_epoch, "status": "fresh"}
                else:
                    result[name] = {"last_epoch": last_epoch, "status": "stale"}
            return {"epoch": current, "agents": result}
