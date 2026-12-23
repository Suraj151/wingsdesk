"""Private change reports. Store notes and fingerprints, never patches."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import uuid

from . import changes, workspaces
from .changes import ChangesError
from wingsdesk.sharing.safe_db import sound

CARD_PAGE = 50


def _database(config):
    directory = Path(__file__).resolve().parents[2] / config.get("server", {}).get("data_dir", "./data")
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / "reviews.sqlite3"
    sound(file, "change reviews")
    file.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(file)
    db.execute("CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, channel TEXT, body TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS reviews_channel ON reviews(channel)")
    return db


def _card(report):
    return {k: report[k] for k in ("id", "kind", "channel", "agent", "created", "title", "workspace") if k in report}


def card_page(config, channel, before=""):
    with closing(_database(config)) as db:
        query = "SELECT body FROM reviews WHERE channel=?"
        args = [channel]
        if before:
            query += " AND rowid < (SELECT rowid FROM reviews WHERE id=? AND channel=?)"
            args.extend([before, channel])
        rows = [_card(json.loads(row[0])) for row in db.execute(
            query + " ORDER BY rowid DESC LIMIT ?", (*args, CARD_PAGE + 1))]
    return dict(reviews=rows[:CARD_PAGE], next=rows[CARD_PAGE - 1]["id"] if len(rows) > CARD_PAGE else None)


def cards(config, channel):
    return card_page(config, channel)["reviews"]


def keep(db, report):
    db.execute("INSERT INTO reviews VALUES (?,?,?)", (report["id"], report["channel"], json.dumps(report)))


def rename_channel(config, old, new):
    with closing(_database(config)) as db, db:
        for key, body in db.execute("SELECT id,body FROM reviews WHERE channel=?", (old,)).fetchall():
            db.execute("UPDATE reviews SET channel=?,body=? WHERE id=?", (new, json.dumps({**json.loads(body), "channel": new}), key))


def delete_channel(config, name):
    with closing(_database(config)) as db, db:
        db.execute("DELETE FROM reviews WHERE channel=?", (name,))


def _text(value, limit=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ChangesError(400, "Missing or oversized review field")
    return value


def _root(config, instances, source):
    if source == changes.CHOSEN:
        root = changes._chosen(config)
    else:
        base = instances.get(source, {}).get("base")
        if base not in config.get("agents", {}):
            raise ChangesError(409, "Agent folder unavailable")
        root = Path(__file__).resolve().parents[2] / config["agents"][base].get("cwd", ".")
    if not root.is_dir() or (source == changes.CHOSEN and root.resolve() != root):
        raise ChangesError(409, "Review folder unavailable")
    return root.resolve()


def _known(config, saved):
    """The saved folder, if it still is the owner's choice or an agent's folder. The agent may have stopped."""
    roots = [Path(__file__).resolve().parents[2] / a.get("cwd", ".") for a in config.get("agents", {}).values()]
    try:
        roots.append(changes._chosen(config))
    except ChangesError:
        pass
    root = Path(saved)
    if root not in [r.resolve() for r in roots] or not root.is_dir():
        raise ChangesError(409, "The folder of this review isn't open in WingsDesk now")
    return root


def _read(root, source, path=None, *, full=False):
    if not changes._slots.acquire(blocking=False):
        raise ChangesError(503, "Changes busy, retry shortly")
    try:
        return changes._snapshot(root, source, False, path, "all", full=full)
    finally:
        changes._slots.release()


def _scan(root, source, priority):
    view = _read(root, source)
    files = sorted(view["files"], key=lambda f: f["path"] not in priority)
    partial = view["truncated"]
    for file in files:
        try:
            preview = _read(root, source, file["path"])
        except ChangesError as exc:
            if exc.status != 404:
                raise
            partial = True
            continue
        file.update(edits=preview["edits"], fingerprint=preview["_version"],
                    truncated=preview["edits_truncated"], binary=preview["binary"])
        partial |= file["truncated"]
    return files, view["head"], partial, view["branch"]


def create(config, instances, agent, channel, title, problem, fix, steps, tests, questions, chosen=False, include_reviews=(), workspace=None):
    source = changes.CHOSEN if chosen else agent
    report = dict(id=uuid.uuid4().hex, channel=_text(channel, 128), agent=agent, source=source,
                  created=int(time.time()), title=_text(title, 160),
                  problem=_text(problem, 3000), fix=_text(fix, 3000), steps=[])
    for name, values in (("tests", tests), ("questions", questions), ("steps", steps)):
        if not isinstance(values, list) or len(values) > 50:
            raise ChangesError(400, "Use at most 50 entries per list")
        if name != "steps":
            report[name] = [_text(v) for v in values]
    for item in steps:
        if not isinstance(item, dict):
            raise ChangesError(400, "Invalid step")
        side = item.get("side", "new")
        start = item.get("start")
        end = item.get("end", start)
        if (side not in ("old", "new") or type(start) is not int or type(end) is not int
                or not 1 <= start <= end <= 2**31 - 1):
            raise ChangesError(400, "Invalid line range")
        report["steps"].append(dict(agent=agent, title=_text(item.get("title"), 160),
                                    path=_text(item.get("path"), 1024), note=_text(item.get("note")),
                                    start=start, end=end, side=side))
    if (not isinstance(include_reviews, (list, tuple)) or len(include_reviews) > 5
            or any(not isinstance(k, str) or len(k) != 32 for k in include_reviews)):
        raise ChangesError(400, "Use up to five local review IDs")
    if workspace:
        report["workspace"] = {k: workspace[k] for k in ("id", "name")}
        report["link_token"] = workspace["link_id"]
        root = workspaces.root(config, report["link_token"])
    else:
        root = _root(config, instances, source)
    files, head, partial, branch = _scan(root, source, {s["path"] for s in report["steps"]})
    if not files:
        raise ChangesError(409, "No changes to review")
    report.update(root=str(root), branch=branch, head=head, truncated=partial,
                  versions={f["path"]: f.get("fingerprint") for f in files})
    with closing(_database(config)) as db, db:
        # Combine only explicit references to the same snapshot. Do not merge
        # other authors' test claims under the current reporter's identity.
        for key in dict.fromkeys(include_reviews):
            row = db.execute("SELECT body FROM reviews WHERE id=? AND channel=?", (key, channel)).fetchone()
            previous = json.loads(row[0]) if row else {}
            if (not previous or previous.get("kind") or partial or previous["truncated"]
                    or any(previous[k] != report[k] for k in ("root", "head", "versions"))):
                raise ChangesError(409, "Referenced review unavailable or snapshot changed")
            for step in previous["steps"]:
                if step not in report["steps"]:
                    report["steps"].append(step)
            if len(report["steps"]) > 100:
                raise ChangesError(400, "Too many combined review steps")
        keep(db, report)
    return report["id"]


def _match(file, steps, versions, scope):
    path = file["path"]
    fingerprint = file.pop("_version", None) or file.pop("fingerprint", None)
    if fingerprint and not file.get("binary"):
        # The browser remembers only opaque version keys, never folder names or code.
        file["review_key"] = hashlib.sha256(json.dumps([scope, path, fingerprint]).encode()).hexdigest()
    file["outdated"] = path not in versions or versions.get(path) != fingerprint
    edits = file.setdefault("edits", [])
    file.setdefault("truncated", True)
    for edit in edits:
        edit["explained"] = False
    for step in steps:
        if step["path"] != path:
            continue
        step.update(state="outdated" if file["outdated"] else "unmatched", rows=[])
        if file["outdated"] or not fingerprint:
            continue
        side = step["side"]
        for edit in edits:
            first = edit[side]
            count = edit["added" if side == "new" else "removed"]
            if first and first <= step["end"] and first + count > step["start"]:
                step["rows"].append(edit["row"])
                step["state"] = "matched"
                if step["start"] <= first and step["end"] >= first + count - 1:
                    edit["explained"] = True


def still_open(config, report):
    """A review belongs to its channel and to the workspace's link there. The one check for every way to open one
    (window, file view, export, explanations): the channel must still be there, and the workspace still tagged in it."""
    from . import state
    from .workspace_gate import removed_text
    channel = report.get("channel") or ""
    if state.room_settings is not None and channel not in state.room_settings.get("channels", []):
        from .routes import shared
        joined = shared.guest.all.get(channel) if shared.guest else None
        # A joined channel the host deleted, or that removed this person, stays listed until it is left.
        if joined is None or getattr(joined, "ended", None) == "deleted":
            raise ChangesError(404, f"Channel deleted: #{channel}")
        if getattr(joined, "ended", None):
            raise ChangesError(403, removed_text(channel))
    token = report.get("link_token")
    if token:
        with closing(workspaces.database(workspaces.directory(config))) as db:
            off = workspaces.is_off(token, db=db)
        if off:
            raise ChangesError(403, removed_text(channel))


def get(config, instances, key, path=None, *, full=False):
    with closing(_database(config)) as db:
        row = db.execute("SELECT body FROM reviews WHERE id=?", (key,)).fetchone()
    if not row:
        raise ChangesError(404, "Review not found")
    report = json.loads(row[0])
    still_open(config, report)
    if report.get("kind") == "file":
        from . import explain
        return explain.get(config, key, path)
    source = report.pop("source")
    saved = report.pop("root")
    token = report.pop("link_token", None)
    root = workspaces.root(config, token) if token else _known(config, saved)
    if str(root) != saved:
        raise ChangesError(409, "Workspace folder changed. Create a fresh review.")
    scope = (saved, token, report["channel"])
    versions = report.pop("versions")
    steps = report["steps"]
    if path is not None:
        preview = _read(root, source, path, full=full)
        steps = [s for s in steps if s["path"] == path]
        _match(preview, steps, versions, scope)
        if full:
            preview["steps"] = steps
        return preview
    files, head, partial, branch = _scan(root, source, versions)
    for step in steps:
        step.update(rows=[], state="outdated" if step["path"] in versions else "unmatched")
    for file in files:
        _match(file, steps, versions, scope)
    report.update(files=files, folder=root.name, truncated=partial or report["truncated"],
                  outdated=branch != report.get("branch", branch) or head != report["head"] or set(versions) != {f["path"] for f in files}
                  or any(f["outdated"] for f in files))
    return report
