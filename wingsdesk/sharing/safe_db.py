"""A damaged database (power cut, full or broken disk) must not keep the app from starting. It is set aside, never
deleted, and a new one takes its place. The page says so."""
import logging
import sqlite3
import time
import threading
import uuid
from contextlib import closing
from pathlib import Path

damaged = []     # What people read: "team channels"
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
    if not path.stat().st_size:
        # A database in WAL mode has its header in the main file before anything goes to the log, and SQLite reads the
        # log only through that header. So an empty main file beside a log was cut off: the log can't bring anything
        # back. Only a rollback journal beside an empty file is a database still being made.
        if _stale_log(path):
            _set_aside(path, what)  # the log is kept, as it is the only trace of the changes
        elif path.with_name(path.name + "-wal").exists() or not path.with_name(path.name + "-journal").exists():
            tell(what)  # cut off to nothing: there is nothing to keep, but people must know
            logging.getLogger(__name__).warning("%s was empty", path.name)
        _checked.add(path)
        return path
    log = path.with_name(path.name + "-wal")
    if log.exists() and _not_a_main_file(path):
        # A log left by a program that ended without closing it (killed, power cut), beside a main file that was
        # overwritten: SQLite would replay the log into it on open and write over what is left. Both are kept as they are.
        _set_aside(path, what)
        _checked.add(path)
        return path
    try:
        with closing(sqlite3.connect(path)) as db:
            # The full check reads every page: quick for our sizes, and left out for a very large file.
            if path.stat().st_size < 50_000_000:
                bad = db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
            else:
                bad = not db.execute("SELECT count(*) FROM sqlite_master").fetchone()
            if not bad and log.exists():
                # Sound with its log: the log goes into the file now, as SQLite's own recovery does, so that the file
                # alone is whole again before the app works with it.
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.OperationalError:  # locked or not readable now: not damage
        return path
    except sqlite3.DatabaseError:
        bad = True
    if bad:
        _set_aside(path, what)
    _checked.add(path)
    return path


def _set_aside(path, what):
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex
    for part in ("", "-wal", "-shm", "-journal"):
        file = path.with_name(path.name + part)
        if file.exists():
            file.rename(path.with_name(f"{path.name}.damaged-{stamp}{part}"))
    tell(what)
    logging.getLogger(__name__).warning("Could not read %s. It was kept as %s.damaged-%s", path.name, path.name, stamp)


_WAL_MAGIC = (b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83")


def _stale_log(path):
    """An empty main file with a write-ahead log that holds frames. SQLite reads a log only through the header of its
    main file, so with the main file cut to nothing every change in the log is unreachable: a new database has its
    header in the main file before anything goes to the log. A log without frames, or not a log, is as before."""
    wal = path.with_name(path.name + "-wal")
    try:
        with wal.open("rb") as f:
            head = f.read(32)
        return wal.stat().st_size > 32 and head[:4] in _WAL_MAGIC
    except OSError:
        return False


_HEADER = b"SQLite format 3\x00"


def _not_a_main_file(path):
    """The main file on its own, before its log is read: it starts with the SQLite header and is whole pages long."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            head = f.read(100)
    except OSError:
        return False
    if size < 512 or head[:16] != _HEADER:
        return True
    page = int.from_bytes(head[16:18], "big")
    page = 65536 if page == 1 else page
    return page < 512 or bool(page & (page - 1)) or size % page != 0
