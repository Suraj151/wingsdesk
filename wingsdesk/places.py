"""Profile switch for a verified, staged WingsDesk copy. No migration at import or startup."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from uuid import uuid4

PARTS = ("config", "uploads", "backups", "data")
ID = ".migration-id"
USED = ".in-use"


class RecoveryRequired(RuntimeError):
    """Keep both copies intact until the owner resolves the ambiguity."""


def _exists(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or
            not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise RecoveryRequired(f"Unexpected file type at {path}")
    return True


def _read(path):
    if not _exists(path):
        return None
    try:
        value = json.loads(path.read_bytes())
    except (ValueError, RecursionError) as error:
        raise RecoveryRequired(f"Unreadable record at {path}") from error
    if (not isinstance(value, dict) or value.get("version") != 1 or
            not re.fullmatch("[0-9a-f]{32}", str(value.get("id"))) or
            not isinstance(value.get("source"), str) or not Path(value["source"]).is_absolute()):
        raise RecoveryRequired(f"Invalid record at {path}")
    return value


def _sync(folder):
    if os.name != "nt":
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(record).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)
    _sync(path.parent)


def inspect_profile(home):
    """Read only. The caller must hold the migration lock across inspection and any repair."""
    if not _exists(home, True):
        return "legacy", None
    marker = home / "installed.json"
    present = _exists(marker)
    records = {}
    unknown = False
    for part in PARTS:
        folder = home / part
        if _exists(folder, True):
            records[part] = _read(folder / ID)
            unknown |= records[part] is None
    used = _read(home / "data" / USED) if "data" in records else None
    if not present and not used:
        if not records or (unknown and not any(records.values())):
            return ("occupied" if records else "legacy"), None
        pending = _read(home / ".pending")
        if pending and all(item == pending for item in records.values()):
            return "interrupted", pending
        raise RecoveryRequired("Cannot establish whether this profile was used")
    if unknown or len(records) != len(PARTS) or any(r != records["data"] for r in records.values()):
        raise RecoveryRequired("Incomplete or mixed profile")
    record = records["data"]
    if used and used != record:
        raise RecoveryRequired("Conflicting first-use record")
    try:
        installed = _read(marker)
    except RecoveryRequired:
        if not used:
            raise
        installed = None
    if installed and installed != record:
        raise RecoveryRequired("Conflicting installed profile")
    if not _exists(home / "config/config.toml"):
        raise RecoveryRequired("Missing configuration")
    return ("active" if installed else "repair"), record


def activate(home):
    """Under lock, before allowing any writes. Return whether the owner needs a recovery notice."""
    state, record = inspect_profile(home)
    if state not in ("active", "repair"):
        raise RecoveryRequired("No verified installation")
    if state == "repair":
        _write(home / "installed.json", record)
    used = home / "data" / USED
    if not _exists(used):
        _write(used, record)
    return state == "repair"


def publish(home, source, stage):
    """Only for an already verified copy under both locks. Never overwrite an existing profile."""
    state, _ = inspect_profile(home)
    if stage.parent != home or not _exists(stage, True) or state not in ("legacy", "interrupted"):
        raise RecoveryRequired("Destination is unavailable")
    record = dict(version=1, id=uuid4().hex, source=str(source.resolve()))
    for part in PARTS:
        if not _exists(stage / part, True) or _exists(stage / part / ID):
            raise RecoveryRequired(f"Invalid staged {part}")
    if _exists(stage / "data" / USED) or not _exists(stage / "config/config.toml"):
        raise RecoveryRequired("Invalid staged profile")
    if state == "interrupted":
        # Only matching, never-activated parts qualify. Retain them even on a fresh retry.
        saved = Path(tempfile.mkdtemp(prefix=".interrupted-", dir=home))
        for name in (*PARTS, ".pending"):
            if _exists(home / name, name in PARTS):
                (home / name).rename(saved / name)
                _sync(saved)
                _sync(home)
    _write(home / ".pending", record)
    for part in PARTS:
        _write(stage / part / ID, record)
        (stage / part).rename(home / part)
        _sync(home)
        _sync(stage)
    _write(home / "installed.json", record)
    (home / ".pending").unlink()
    _sync(home)
