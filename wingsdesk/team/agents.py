"""In-memory, per-room consent for advertising local agent names only."""
from threading import Lock


class TeamAgents:
    """Use one picker per membership. Discard on leave or room switch.

    The local UI calls options before select. Background publication calls
    shared, which can revoke a stale selection but cannot grant a new one.
    """

    def __init__(self):
        self._lock = Lock()
        self._offered = {}
        self._selected = {}

    def _refresh(self, instances, status):
        live = {}
        for name, info in instances.items():
            identity = info.get("identity_id")
            if (info.get("state") == "active" and info.get("name", name) == name
                    and isinstance(identity, str) and identity
                    and status.get(name, {}).get("available") is True):
                live[name] = (identity, info.get("epoch"), info.get("registered_at"))
        for grants in (self._selected, self._offered):
            for name in list(grants):
                if grants[name] != live.get(name):
                    del grants[name]
        return live

    def _rows(self, instances):
        return [{"name": name, "label": instances[name].get("label") or name,
                 "shared": name in self._selected} for name in self._offered]

    def options(self, instances, status):
        with self._lock:
            self._offered = self._refresh(instances, status)
            return self._rows(instances)

    def select(self, instances, status, names):
        """Replace the full selection atomically, rejecting stale picker input."""
        with self._lock:
            live = self._refresh(instances, status)
            if not isinstance(names, (list, tuple)) or any(
                    not isinstance(n, str) or n not in self._offered for n in names):
                raise ValueError("Agent selection changed. Refresh the agent list.")
            self._selected = {name: live[name] for name in names}
            self._offered = live
            return self._rows(instances)

    def shared(self, instances, status):
        with self._lock:
            self._refresh(instances, status)
            return list(self._selected)
