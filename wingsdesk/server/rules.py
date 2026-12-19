"""Rules store — shared working style for agents. Agents propose, humans approve."""

import json
import time
from wingsdesk.server.work_store import Store
import uuid

MAX_TEXT_CHARS = 160
MAX_REASON_CHARS = 240


class RuleStore(Store):
    def __init__(self, path: str):
        super().__init__(path)
        self._rules: list[dict] = []
        self._epoch = 0
        self._agent_sync: dict[str, int] = {}  # agent_name -> last_epoch_seen
        self._load()

    def _load(self, *, recover=False):
        if recover:
            self._next_id = 1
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
            if self._rules:
                self._next_id = max(d["id"] for d in self._rules) + 1
        except FileNotFoundError:
            return
        except (ValueError, KeyError, RecursionError):
            if recover:
                raise
            self._preserve_damage()
            self._rules = []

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

    def _save(self):
        data = {
            "epoch": self._epoch,
            "rules": self._rules,
        }
        self._write(data)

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
        """Compact active rules for agents: those for all channels, and with `channel` also that channel's own."""
        with self._lock:
            rules = [r["text"] for r in self._rules if r.get("status") == "active" and r.get("channel") in (None, "", channel)]
            return {
                "epoch": self._epoch,
                "rules": rules,
            }

    @property
    def epoch(self) -> int:
        return self._epoch

    # --- Writes ---

    def propose(self, text: str, author: str, reason: str = "", *, creator_id=None, change=None, active=False, channel="") -> dict | None:
        with self._lock:
            r = {
                "id": self._next_id,
                "uid": str(uuid.uuid4()),
                "text": text.strip()[:MAX_TEXT_CHARS],
                "author": author.strip(),
                "reason": reason.strip()[:MAX_REASON_CHARS],
                "status": "pending",
                "created_at": time.time(),
            }
            if channel:  # without one it holds in every channel of this computer
                r["channel"] = channel
            if creator_id is not None:
                r["creator_id"] = creator_id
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
             reason: str | None = None) -> dict | None:
        with self._lock:
            for r in self._rules:
                if r["id"] == rule_id:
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
        with self._lock:
            r = next((r for r in self._rules if r["id"] == rule_id), None)
            if not r:
                return None
            if r.get("channel", "") != channel:
                r["channel"] = channel
                if r.get("status") == "active":
                    self._bump_epoch()
                self._save()
            result = dict(r)
        self._fire("edit", result)
        return result

    def rename_channel(self, old_name: str, new_name: str):
        with self._lock:
            moved = [r for r in self._rules if r.get("channel") == old_name]
            for r in moved:
                r["channel"] = new_name
            if moved:
                self._save()
        for r in moved:
            self._fire("edit", dict(r))

    def delete_channel(self, name: str):
        """Its rules go to the archive, where they can still be read and used again."""
        for r in [r for r in self.list_all() if r.get("channel") == name]:
            if r["status"] == "pending":  # its card went with the channel
                self.delete(r["id"])
                continue
            self.deactivate(r["id"])  # before it holds everywhere
            self.move(r["id"], "")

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

    # --- Counts ---

    def count_active(self) -> int:
        with self._lock:
            return sum(1 for r in self._rules if r.get("status") == "active")

    def count_draft(self) -> int:
        with self._lock:
            return sum(1 for r in self._rules if r.get("status") == "draft")

    # Legacy compat
    def count_proposed(self) -> int:
        return self.count_draft()
