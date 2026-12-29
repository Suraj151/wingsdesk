"""Restore points: the app's settings and data as they were after a good start.

They lie outside the app's folder, so they survive a new installation. Nothing here deletes the owner's work:
whatever is replaced is put aside first, and project folders are never touched.
Use go_back and start_fresh only while no server uses the data folder (former_name.only_server).
"""
from contextlib import closing
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time

KEEP = 3  # the newest ones, and the last one of each of DAYS earlier days: many starts in one evening leave a way back
DAYS = 4
STAMP = re.compile(r"\d{8}-\d{6}(?:-\d+)?")
# How the app is set up. Going back replaces these.
SETTINGS = ("config.toml", "config.local.toml", "data/settings.json", "data/overview-claude.json", "data/overview-codex.json",
            "data/overview-gemini.json", "data/desktop-pairing.json", "room/.claude/settings.local.json",
            "room/.codex/config.toml", "room/.codex/hooks.json")
# What people made: messages, jobs, rules and so on. Going back leaves these, unless the file can't be read any more.
CONTENT = ("data/task-ledgers/*.json", "data/*.json", "data/*.jsonl", "data/*.sqlite3")
PASSING = re.compile(r"(?:registry|renames|mcp_cursors)\.json|.*_queue\.jsonl|queue\..*")


class Place:
    """Where one window of the app keeps its things. `room` is the agents' own folder, or None for a project.
    `root` has the settings files. It is None for an extra window: the app's own settings belong to the main window."""

    def __init__(self, root, data, room=None, home=None, store=None):
        self.root, self.data = Path(root) if root else None, Path(data)
        self.room = Path(room) if room else None
        name = hashlib.sha256(os.path.normcase(str(self.data.resolve())).encode()).hexdigest()[:20]
        self.store = Path(store) if store else Path(home or Path.home()) / ".local/state/wingsdesk/restore-points" / name

    def path(self, name):
        head, _, rest = name.partition("/")
        if head == "data":
            return self.data / rest
        if head == "room":
            return self.room / rest if self.room else None
        return self.root / name if self.root else None

    def files(self, patterns):
        for pattern in patterns:
            base = self.path(pattern)
            if base is None or (pattern.startswith("data/task-ledgers/") and base.parent.is_symlink()):
                continue
            for path in (sorted(base.parent.glob(base.name)) if "*" in base.name else [base]):
                if path.is_file() and not path.is_symlink() and not PASSING.fullmatch(path.name):
                    yield pattern.rpartition("/")[0] + "/" * ("/" in pattern) + path.name, path


def readable(path):
    """Can the app read this file?"""
    try:
        if path.suffix == ".sqlite3":
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                return db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        if path.suffix == ".json":
            raw = json.loads(path.read_text("utf-8"))
            if path.parent.name == "task-ledgers" and path.name.endswith("-numbers.json"):
                return isinstance(raw, dict) and type(raw.get("next")) is int and raw["next"] > 0
            if path.name == "expectations.json" or path.parent.name == "task-ledgers":
                from wingsdesk.server.expectations import task_destination, task_rows
                task_rows(raw)
                if path.parent.name == "task-ledgers":
                    task_destination(path, raw)
        elif path.suffix == ".toml":
            import tomllib
            tomllib.loads(path.read_text("utf-8"))
        elif path.suffix == ".jsonl":
            # One damaged line is skipped when the chat is read. Only a file without any good line is broken.
            lines = [line for line in path.read_text("utf-8", "replace").splitlines() if line.strip()]
            return not lines or any(_is_json(line) for line in lines[-50:])
        return True
    except (OSError, ValueError, RecursionError, sqlite3.Error):
        return False


def _is_json(line):
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def _copy(source, target):
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if source.suffix == ".sqlite3":  # also right while the server is writing
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as a, closing(sqlite3.connect(target)) as b:
            a.backup(b)
        os.chmod(target, source.stat().st_mode & 0o700)
    else:
        shutil.copy2(source, target)


def _order(path):
    day, clock, *number = path.name.split("-")
    return day, clock, int(number[0]) if number else 0


def _new(folder, kind=""):
    """A new folder named after the time. Within one second they are numbered upwards."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    taken = [_order(Path(p.name.removeprefix(kind)))[2] for p in folder.glob(f"{kind}{stamp}*") if STAMP.fullmatch(p.name.removeprefix(kind))]
    path = folder / (kind + stamp + (f"-{max(taken) + 1}" if taken else ""))
    path.mkdir(mode=0o700)
    return path


def points(place):
    """Finished restore points, the newest first."""
    with contextlib.suppress(OSError):
        return sorted((p for p in place.store.iterdir() if STAMP.fullmatch(p.name) and (p / "complete").is_file()),
                      key=_order, reverse=True)
    return []


def save(place):
    """Keep the present state. Returns the new point, or None if something can't be read: a broken state is no way back."""
    found = [*place.files(SETTINGS), *place.files(CONTENT)]
    found = list({name: path for name, path in found}.items())
    if not found or not all(readable(path) for _, path in found):
        return None
    target = _new(place.store)
    try:
        for name, path in found:
            _copy(path, target / name)
        (target / "complete").touch()
    except (OSError, sqlite3.Error):
        shutil.rmtree(target, ignore_errors=True)  # our own unfinished copy
        raise
    ready, days = points(place), []
    for old in ready[KEEP:]:
        day = _order(old)[0]
        if day in days or len(days) == DAYS or day == _order(ready[0])[0]:
            shutil.rmtree(old, ignore_errors=True)
        else:
            days.append(day)
    return target


def _aside(place, names):
    """Move these files away, with the database's own side files, and say where they are."""
    kept = None
    for name in names:
        path = place.path(name)
        for extra in ("", "-wal", "-shm"):
            part = path.with_name(path.name + extra)
            if os.path.lexists(part):
                kept = kept or _new(place.store, "before-")
                target = kept / (name + extra)
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.move(part, target)
    return kept


def go_back(place, point):
    """The settings of a restore point. A content file that can't be read comes from the newest point that has it,
    or is put aside if none has. Returns (changed names, names without a copy, kept folder)."""
    if point not in points(place):
        raise ValueError("This restore point is not complete.")
    now = dict(place.files(SETTINGS))
    saved = [name for name in SETTINGS if (point / name).is_file() and place.path(name)]
    change = [name for name in saved if name not in now or now[name].read_bytes() != (point / name).read_bytes()]
    extra = [name for name in now if name not in saved]  # came later and may be what went wrong
    sources = {name: point / name for name in change}
    lost = []
    for name, path in place.files(CONTENT):
        if name not in SETTINGS and not readable(path):
            copy = next((p / name for p in points(place) if not (p / name).parent.is_symlink()
                         and not (p / name).is_symlink() and (p / name).is_file() and readable(p / name)), None)
            if copy:
                sources[name] = copy
            else:
                lost.append(name)
    kept = _aside(place, [*sources, *extra, *lost])
    for name, source in sources.items():
        _copy(source, place.path(name))
    return [*sources, *extra], lost, kept


def start_fresh(place):
    """Empty data and no agent settings. config.toml stays if it can be read. Returns the folder with everything from before."""
    names = [name for name, path in place.files(SETTINGS) if name.startswith(("data/", "room/")) or not readable(path)]
    names += [name for name, _ in place.files(CONTENT) if name not in names]
    return _aside(place, names)


def undo_fresh(place, kept):
    """Bring back what start_fresh put aside. What was made since then is put aside in turn."""
    kept = Path(kept)
    if kept.parent != place.store or not kept.name.startswith("before-") or not kept.is_dir():
        raise ValueError("These files were not put aside by WingsDesk.")
    if (kept / "data/task-ledgers").exists() and (place.data / "task-ledgers").is_symlink():
        raise ValueError("Cannot restore task records through a linked folder.")
    again = start_fresh(place)
    for path in sorted(p for p in kept.rglob("*") if p.is_file()):
        target = place.path(path.relative_to(kept).as_posix())
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    return again


def set_aside(place):
    """What start_fresh or go_back put aside, the newest first."""
    with contextlib.suppress(OSError):
        return sorted((p for p in place.store.glob("before-*") if STAMP.fullmatch(p.name.removeprefix("before-")) and p.is_dir()),
                      key=lambda p: _order(Path(p.name.removeprefix("before-"))), reverse=True)
    return []


def broken(place):
    """Names of the files the app can't read."""
    return [name for name, path in dict([*place.files(SETTINGS), *place.files(CONTENT)]).items() if not readable(path)]
