"""A damaged database (power cut, full or broken disk) must not keep the app from starting. It is set aside, never
deleted, and a new one takes its place. The page says so."""
import logging
import sqlite3
import time
import threading
import uuid
from contextlib import closing
from pathlib import Path

damaged = []     # What people read: "shared channels"
_checked = set()
_lock = threading.Lock()


def tell(what):
    if what not in damaged:
        damaged.append(what)


def make_tables(db, script):
    """Makes the missing tables in one step. One by one, each of them waits for the disk, and on a busy disk the first
    start of a new installation stood still for seconds. An error leaves none of them half made."""
    try:
        db.executescript("BEGIN;" + script + ";COMMIT;")
    except BaseException:
        if db.in_transaction:
            db.rollback()
        raise


def sound(path, what):
    """Call before a database is opened for the first time. Returns the path."""
    with _lock:
        return _sound(Path(path), what)


def _sound(path, what):
    if path in _checked or not path.exists():
        _checked.add(path)
        return path
    if not path.stat().st_size and not path.with_name(path.name + "-journal").exists():
        tell(what)  # cut off to nothing: there is nothing to keep, but people must know
        logging.getLogger(__name__).warning("%s was empty", path.name)
        _checked.add(path)
        return path
    try:
        with closing(sqlite3.connect(path)) as db:
            # The full check reads every page: quick for our sizes, and left out for a very large file.
            if path.stat().st_size < 50_000_000:
                bad = db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
            else:
                bad = not db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError:  # locked or not readable now: not damage
        return path
    except sqlite3.DatabaseError:
        bad = True
    if bad:
        stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex
        for part in ("", "-wal", "-shm", "-journal"):
            file = path.with_name(path.name + part)
            if file.exists():
                file.rename(path.with_name(f"{path.name}.damaged-{stamp}{part}"))
        tell(what)
        logging.getLogger(__name__).warning("Could not read %s. It was kept as %s.damaged-%s", path.name, path.name, stamp)
    _checked.add(path)
    return path
