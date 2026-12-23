"""Conservative, read-only activity checks for app-managed registrations."""
import json
import time
from pathlib import Path

from wingsdesk.desktop.agents import live_instances


def room_snapshot(client):
    started = time.monotonic()
    try:
        if not client._token:
            client._refresh_token()
        if not client._token:
            return None
        data = json.loads(client._get("/api/overview?quit=1", {"X-Session-Token": client._token}))
        if not isinstance(data.get("agents"), list) or not isinstance(data.get("quit_reasons"), dict):
            return None
        data["checked"] = started
        return data
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def check_activity(directory, name, expected, snapshot):
    try:
        return _check(Path(directory), name, expected, snapshot)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return "unknown", "Could not verify activity"


def _check(directory, name, expected, snapshot):
    if not snapshot or not 0 <= time.monotonic() - snapshot["checked"] <= 5:
        return "unknown", "Room status unavailable or outdated"
    live = live_instances(directory).get(name)
    if not live or live["token"] != expected or live["state"] != "active":
        return "unknown", "Session changed"
    rows = [r for r in snapshot["agents"] if r["name"] == name]
    if len(rows) != 1 or rows[0]["registered_at"] != live["registered_at"]:
        return "unknown", "Cannot match the current session"
    row = rows[0]
    if row.get("approval") or row["state"] in ("approval", "question") or row.get("model_choice") or row.get("account_choice"):
        return "busy", "Waiting for your answer"
    if row["state"] in ("active", "working", "tool"):
        return "busy", "Working"
    if row["state"] != "idle":
        return "unknown", "Agent status uncertain"
    reason = snapshot["quit_reasons"].get(name)
    if reason:
        return "busy", reason
    for suffix in (".pending", ""):
        try:
            if (directory / (name + "_queue.jsonl" + suffix)).stat().st_size:
                return "busy", "Request queued"
        except FileNotFoundError:
            pass
    if row.get("provider") not in ("codex", "claude"):
        return "unknown", "Unsupported activity report"
    children = row.get("children", [])
    if any(c["state"] in ("working", "tool", "active", "waiting") for c in children):
        return "busy", "Background worker active"
    # Direct child logs cannot establish that nested workers have finished.
    if children != []:
        return "unknown", "Background worker may be running"
    now = time.time()
    stamp = row["updated"]
    if not live["registered_at"] <= stamp <= now or now - stamp > 300:
        return "unknown", "Agent status outdated"
    if now - stamp < 10:
        return "busy", "Recently active"
    return "idle", "Idle"
