"""Channel workspace names and machine-private links. Never send a link to a peer."""
import asyncio
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
import weakref

from fastapi import HTTPException
from wingsdesk.sharing.safe_db import make_tables, sound
from wingsdesk.server import system_access


def directory(config):
    """The app's data folder. The app's own place is looked up once (resolve() is a system call per part of the path,
    and every list of workspaces asked for it several times); data_dir is read each time, so a changed one counts."""
    data = config.get("server", {}).get("data_dir", "./data")
    known = _folders.get(data)
    if known is None:
        known = _folders[data] = _APP / data
    return known


_APP = Path(__file__).resolve().parents[2]
_folders = {}  # data_dir as configured -> its folder (an absolute data_dir stays as it is)


def database(folder):
    path = folder / "workspaces.sqlite3"
    # A file already checked and still there opens at once: the folder, the damage check and the empty file are for the
    # first opening, and they were four system calls and a lock for every look at a workspace.
    try:
        st = os.stat(path)
        fresh = path not in _opened or not st.st_size
    except OSError:
        fresh = True
    if not fresh:
        db = _reuse(path, (st.st_ino, st.st_dev))
        if db is not None:
            return db
    if fresh:
        with _idle_lock:  # first: no connection to what was there before is parked any more, nor used again
            _made_again[path] = _made_again.get(path, 0) + 1
        release(path)  # a connection to a file that was removed or emptied must not touch the new file's log
        folder.mkdir(parents=True, exist_ok=True)
        sound(path, "workspaces and their access")
        if not path.exists():
            for side in ("-wal", "-shm"):  # left from a removed file: SQLite would replay that log into the new one
                path.with_name(path.name + side).unlink(missing_ok=True)
            path.touch(mode=0o600, exist_ok=True)
    # Waits for the one writer for up to BUSY seconds, on every connection (the fast path above skips only the first-
    # opening steps). sqlite3's default of 5 s was too short under load: a move of a workspace in ten channels took
    # 5.5-6.2 s on a laptop at load 18, and a revoke behind it failed with "database is locked".
    # check_same_thread off only so that release() can close an idle connection of another thread; a connection is
    # still used by the thread that opened it (Links.close parks it for that thread only).
    db = sqlite3.connect(path, factory=Links, timeout=BUSY, check_same_thread=False)
    db._thread = threading.get_ident()
    if fresh:
        wal(db)
        hold(path)
    _opened.add(path)
    # Made once per file: while its schema stays the same (a new or replaced file, or a new table, changes it).
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    if not (version and _own_made.get(path) == version):
        try:
            make_tables(db, BASE_TABLES + ";" + OWN_TABLES)
            system_access.tables(db)
        except sqlite3.OperationalError as error:  # read-only: every link stays a group of its own until it can be written
            logging.getLogger(__name__).warning("Workspace groups unavailable: %s", error)
            make_tables(db, BASE_TABLES)
        _own_made[path] = db.execute("PRAGMA schema_version").fetchone()[0]
    db.watch()
    try:
        st = os.stat(path)
        db._pool_key = (path, st.st_ino, st.st_dev, _made_again.get(path, 0), BUSY)
    except OSError:
        pass
    return db


# Idle connections, per thread, for the next database() of the same file. Opening one cost about 150-200 us (the file,
# the schema, the two temporary triggers of Links.watch, closing again): 25-45 % of a rights check (Gate.may), which
# runs for every open window once a second. Links.close parks a connection only when it is out of any transaction and
# its turn is over: it is then the same as a new one (no lock, no pending "ended" links, the default row factory). It
# is only given again to the thread that opened it, for the same file: one whose file was removed, replaced or emptied
# (another inode, or made again in database()) is never used again, and release() closes the idle ones of every thread.
POOL, IDLE = 2, 24  # idle connections per thread, and of all threads together
_idle, _idle_lock = [], threading.Lock()  # every parked connection, newest last
_made_again = {}


def _reuse(path, node):
    if not _idle:
        return None
    want, me, db = (path, *node, _made_again.get(path, 0), BUSY), threading.get_ident(), None
    with _idle_lock:
        for i in range(len(_idle) - 1, -1, -1):
            if _idle[i]._thread == me and _idle[i]._pool_key == want:
                db = _idle.pop(i)
                break
    if db is None:
        return None
    db.ended, db._parked = [], False
    try:  # the tables of this file are made once per schema, as for a new connection
        version = db.execute("PRAGMA schema_version").fetchone()[0]
        if not (version and _own_made.get(path) == version):
            make_tables(db, BASE_TABLES + ";" + OWN_TABLES)
            system_access.tables(db)
            _own_made[path] = db.execute("PRAGMA schema_version").fetchone()[0]
        return db
    except sqlite3.Error:
        db._pool_key = None
        db.close()  # without a key it is really closed; database() opens a new one
        return None


def wal(db):
    """Write-ahead log, once per file (SQLite keeps the mode in the file): readers no longer wait behind the writer.
    With the default rollback journal a look at a workspace waited up to 2.3 s behind steady grants and revokes, and a
    PUT took up to 6.1 s. synchronous stays FULL: every commit is still on the disk when it returns. The file gets two
    side files, -wal and -shm, that belong to it: copy it with the backup API, and move or delete them along."""
    try:
        db.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError as error:  # read-only, or locked by another program: it still works as before
        logging.getLogger(__name__).warning("workspaces.sqlite3 stays without a write-ahead log: %s", error)


def hold(path):
    """One plain connection kept open for the server's life (released at shutdown), to the data folder in use. SQLite
    checkpoints the log and deletes it each time the last connection closes; the app opens a connection per request,
    so without this every request paid that: a write round 13.5-15.3 ms instead of 10.1 ms with the old journal, and
    5.5 ms with it held. It reads once, so that it shares the log's index, and then sits idle in autocommit: no
    transaction and no lock, never a writer. Only one file is held: another data folder takes its place."""
    held = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    held.execute("PRAGMA schema_version").fetchone()
    with _held_lock:
        old = _held.pop(None, None)
        _held[None] = (path, held)
    if old:
        old[1].close()


def release(path=None):
    """Close the held connection (of this file only, if given), and the idle ones of every thread. At shutdown, and
    before a removed or emptied file is made again. Restore, start fresh and undo run only while no server uses the data folder."""
    with _idle_lock:
        idle = [db for db in _idle if path is None or db._pool_key[0] == path]
        _idle[:] = [db for db in _idle if db not in idle]
    for db in idle:
        db._pool_key = db._parked = None
        db.close()
    with _held_lock:
        old = _held.get(None)
        if not old or path is not None and old[0] != path:
            return
        del _held[None]
    old[1].close()


_held, _held_lock = {}, threading.Lock()


class Links(sqlite3.Connection):
    """Every connection to workspaces.sqlite3. Whatever deletes a link, or takes its folder away, ends the access
    through it: the open terminals and live windows of that link close. One place for every path (Remove, a deleted
    channel, untagged links left without a channel, No folder, a joined channel its host deleted, ...): temporary
    triggers note each such link during the transaction, and on_access_removed runs for each of them after the
    commit. A rollback forgets them. (Another folder is not this: see on_folder_moved.)"""

    def watch(self):
        self.ended = []
        if getattr(self, "_watched", False):
            return
        self._watched = True
        me = weakref.ref(self)  # not self._ended: SQLite keeps the function, and with it the connection, alive forever
        self.create_function("wd_link_ended", 2, lambda token, scope: (lambda c: c and c._ended(token, scope))(me()))
        self.executescript("""
            CREATE TEMP TRIGGER IF NOT EXISTS wd_link_gone AFTER DELETE ON main.links
                BEGIN SELECT wd_link_ended(OLD.token, OLD.scope); END;
            CREATE TEMP TRIGGER IF NOT EXISTS wd_link_unlinked AFTER UPDATE OF folder ON main.links
                WHEN OLD.folder IS NOT NULL AND NEW.folder IS NULL
                BEGIN SELECT wd_link_ended(OLD.token, OLD.scope); END""")

    def _ended(self, token, scope):
        self.ended.append((token, scope))

    # Writers of this process take turns (_turns): SQLite's own wait (busy timeout) polls with growing sleeps, and a
    # writer that polls keeps missing a lock others hold only briefly but nearly all the time (measured: holds under
    # 70 ms, waits up to 3.6 s, then "database is locked"). A thread waiting for its turn sleeps until it is free.
    # SQLite still does the locking itself (other processes, a transaction that reads first and writes later).

    def _turn(self, sql):
        if not self.in_transaction and not getattr(self, "_my_turn", False) and _WRITES.match(sql):
            self._my_turn = _turns.acquire()

    def _turn_over(self, done=False):
        if getattr(self, "_my_turn", False) and (done or not self.in_transaction):
            self._my_turn = False
            _turns.release()

    def execute(self, sql, *args):
        self._turn(sql)
        try:
            return super().execute(sql, *args)
        finally:
            self._turn_over()

    def executemany(self, sql, *args):
        self._turn(sql)
        try:
            return super().executemany(sql, *args)
        finally:
            self._turn_over()

    def commit(self):
        try:
            super().commit()
        finally:
            self._turn_over()
        self._tell()

    def rollback(self):
        try:
            super().rollback()
        finally:
            self._turn_over()
        self.ended = []

    def __exit__(self, kind, value, trace):
        try:
            result = super().__exit__(kind, value, trace)
        finally:
            self._turn_over()
        if kind is None:
            self._tell()
        else:
            self.ended = []
        return result

    def close(self):
        self.ended = []  # closed without a commit: nothing was written
        if getattr(self, "_parked", False):
            return  # closed twice: it waits once
        key, self._pool_key = getattr(self, "_pool_key", None), None
        me, gone = threading.get_ident(), None
        if key and not self.in_transaction and not getattr(self, "_my_turn", False) and self.row_factory is None \
                and getattr(self, "_thread", None) == me and key[4] == BUSY:
            with _idle_lock:
                if key[3] == _made_again.get(key[0], 0):  # not when its file was made again meanwhile
                    self._pool_key, self._parked = key, True
                    _idle.append(self)
                    mine = [db for db in _idle if db._thread == me]
                    gone = [mine[0]] if len(mine) > POOL else []
                    if len(_idle) - len(gone) > IDLE:  # threads that ended keep none for long
                        gone.append(next(db for db in _idle if db not in gone))
                    for old in gone:
                        _idle.remove(old)
        if gone is not None:
            for old in gone:
                old._pool_key = old._parked = None
                old.close()
            return
        try:
            super().close()
        finally:
            self._turn_over(done=True)

    def __del__(self):  # never closed (a leak): its turn ends with it
        self._turn_over(done=True)

    def _tell(self):
        if self.in_transaction or not getattr(self, "ended", None):
            return
        ended, self.ended = list(dict.fromkeys(self.ended)), []
        for token, scope in ended:
            on_access_removed(scope_channel(scope), token)


class Turns:
    """One writer of workspaces.sqlite3 at a time in this process, in turn (Links). Re-entrant per thread: a second
    connection that the same thread opens while it has the turn goes on (SQLite decides then, as before). Released by
    any thread (Links.__del__ of a leaked connection). After `wait` seconds a writer goes on to SQLite's own wait, so
    nothing ever hangs here; a turn held longer than `long` seconds is logged."""

    def __init__(self, wait=30.0, long=5.0):
        self.free, self.owner, self.count, self.since = threading.Condition(), None, 0, 0.0
        self.wait, self.long = wait, long

    def acquire(self):
        me = threading.get_ident()
        with self.free:
            if self.owner == me:
                self.count += 1
                return True
            if not self.free.wait_for(lambda: self.owner is None, self.wait):
                logging.getLogger(__name__).warning("workspaces.sqlite3: a write turn held for over %ss", self.wait)
                return False
            self.owner, self.count, self.since = me, 1, time.monotonic()
            return True

    def release(self):
        with self.free:
            self.count -= 1
            if self.count > 0:
                return
            held = time.monotonic() - self.since
            if held > self.long:
                logging.getLogger(__name__).warning("workspaces.sqlite3: a write turn was held %.1fs", held)
            self.owner, self.count = None, 0
            self.free.notify()


_turns = Turns()
_WRITES = re.compile(r"\s*(INSERT|UPDATE|DELETE|REPLACE|BEGIN\s+(IMMEDIATE|EXCLUSIVE))\b", re.I)


def scope_channel(scope):
    """The channel's name in a link's scope, also of a channel that is gone (for the message that access ended)."""
    from . import state
    kind, _, rest = (scope or "").partition(":")
    if kind == "host":
        rooms = state.sharing.rooms if state.sharing else {}
        return next((c for c, room in rooms.items() if room == rest), rest)
    if kind == "guest":
        return rest.rsplit(":", 2)[0]
    return rest


# link_names is a table of its own: an older version of the app can still write to links.
# picks: folders chosen in the app's own window and not used yet. The page knows only the token.
BASE_TABLES = """CREATE TABLE IF NOT EXISTS links(
    token TEXT PRIMARY KEY, scope TEXT, workspace TEXT, folder TEXT,
    UNIQUE(scope,workspace));
    CREATE TABLE IF NOT EXISTS link_names(token TEXT PRIMARY KEY, name TEXT);
    CREATE TABLE IF NOT EXISTS picks(id INTEGER PRIMARY KEY, token TEXT UNIQUE, folder TEXT)"""


# own_links: the group of a link. link_off: the links taken out of their channel. It is apart, so that no grouping or
# cleanup can ever bring a link back: only untag writes it, only tag clears it, and deleting the link removes it.
# own_links.off copies it for older readers; link_off is what counts.
OWN_TABLES = """CREATE TABLE IF NOT EXISTS own_links(token TEXT PRIMARY KEY, own TEXT NOT NULL, off INTEGER NOT NULL DEFAULT 0);
    CREATE INDEX IF NOT EXISTS own_links_own ON own_links(own, off);
    CREATE TRIGGER IF NOT EXISTS own_unlink AFTER DELETE ON links BEGIN DELETE FROM own_links WHERE token=OLD.token; END;
    CREATE TABLE IF NOT EXISTS link_off(token TEXT PRIMARY KEY);
    CREATE TRIGGER IF NOT EXISTS off_unlink AFTER DELETE ON links BEGIN DELETE FROM link_off WHERE token=OLD.token; END;
    CREATE TABLE IF NOT EXISTS link_epochs(token TEXT PRIMARY KEY, n INTEGER NOT NULL);
    CREATE TRIGGER IF NOT EXISTS epoch_unlink AFTER DELETE ON links BEGIN DELETE FROM link_epochs WHERE token=OLD.token; END;
    CREATE INDEX IF NOT EXISTS links_folder ON links(folder) WHERE folder IS NOT NULL;
    CREATE INDEX IF NOT EXISTS link_names_name ON link_names(name COLLATE NOCASE)"""
_own_made = {}  # path: schema version of a database whose tables are all made
_opened = set()  # paths opened once in this process (see database)
BUSY = 30  # seconds a connection waits for another one's write (sqlite busy_timeout)


def has_own(db):
    """Asked several times in every access check. Tables are never dropped, so a connection that saw both keeps the answer."""
    if getattr(db, "_has_own", False):
        return True
    found = db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('own_links','link_off')").fetchone()[0] == 2
    if found and isinstance(db, Links):
        db._has_own = True
    return found


def migrate(config):
    """Once at startup: the own folders of an earlier version, and those an older app wrote, get their groups. A
    database that can't be written is left as it is: each of its links counts as a group of its own."""
    try:
        with closing(database(directory(config))) as db:
            if has_own(db):
                with db:
                    leave(db)
                    adopt(db)
    except sqlite3.Error as error:
        logging.getLogger(__name__).warning("Workspace groups not made: %s", error)


# --- one own workspace in many channels ---------------------------------------------------------------------------
# Each channel keeps its own row in links (own token, own rights). own_links puts the tokens of the same folder of this
# person into one group: `own`. Untagged from a channel: off=1, hidden there, its history kept. links gets no new column:
# an older version of the app still writes it with positional VALUES.

def own_scope(scope):
    """The person's own workspaces: private channels and the team channels they host. A member's copy is not."""
    return isinstance(scope, str) and scope.startswith(("local:", "host:"))


def adopt(db):
    """Own folders without a group get one: the group of the same real folder, unless that group is already in this
    channel. The migration of an earlier version, and the rows an older app wrote meanwhile. Nothing else changes."""
    rows = [r for r in db.execute("""SELECT token,scope,folder FROM links WHERE folder IS NOT NULL
        AND token NOT IN (SELECT token FROM own_links) ORDER BY rowid""") if own_scope(r[1])]
    if not rows:
        return
    groups = {}
    for own, scope, where in db.execute("SELECT own,scope,folder FROM own_links JOIN links USING(token) WHERE folder IS NOT NULL ORDER BY own_links.rowid"):
        found = next((g for g in groups.setdefault(os.path.realpath(where), []) if g[0] == own), None)
        if found:
            found[1].add(scope)
        else:
            groups[os.path.realpath(where)].append((own, {scope}))
    for token, scope, where in rows:
        same = groups.setdefault(os.path.realpath(where), [])
        group = next((g for g in same if scope not in g[1]), None)
        if group is None:
            group = (uuid.uuid4().hex, set())
            same.append(group)
        group[1].add(scope)
        db.execute("INSERT OR IGNORE INTO own_links(token,own,off) VALUES(?,?,EXISTS(SELECT 1 FROM link_off WHERE token=?))",
                   (token, group[0], token))


def leave(db):
    """(From MC8.) An older app knows no groups: it may have moved the folder of one channel's link meanwhile. That
    link leaves its group, so that moving the group's folder later does not move it too; adopt() then gives it the
    group of its new folder. The real folder most links of a group have stays the group's (the oldest on a tie). A link
    without a folder stays in its group (no folder in one channel is that channel's own choice). At startup only."""
    groups = {}
    for token, own, where in db.execute("""SELECT token,own,folder FROM own_links JOIN links USING(token)
            ORDER BY own_links.rowid"""):
        groups.setdefault(own, []).append((token, os.path.realpath(where) if where else None))
    for members in groups.values():
        folders = [f for _, f in members if f]
        keep = max(folders, key=folders.count) if folders else None  # max keeps the first of equals: the oldest
        # A group of its own, never a deleted row: whether the link was taken out of its channel stays (link_off).
        db.executemany("UPDATE own_links SET own=? WHERE token=?",
                       [(uuid.uuid4().hex, t) for t, where in members if where and where != keep])


def group_of(db, token):
    row = db.execute("SELECT own FROM own_links WHERE token=?", (token,)).fetchone()
    return row[0] if row else None


def is_off(token, *, db=None):
    """True when this link was untagged from its channel: it gives no access there. The one check for that.
    `db`: an open workspaces database, else the app's own is opened."""
    if db is None:
        from . import state
        with closing(database(directory(state.config))) as own:
            return is_off(token, db=own)
    return has_own(db) and bool(db.execute("SELECT 1 FROM link_off WHERE token=?", (token,)).fetchone())


def place(scope, where=None):
    """(channel, kind) of a link's scope, or None when that channel is gone. Without waiting for anybody.
    `where`: from places(), for many scopes at once."""
    kind, _, rest = scope.partition(":")
    local, hosted = where or places()
    if kind == "local":
        return (rest, "private") if rest in local else None
    if kind == "host":
        return (hosted[rest], "hosted") if rest in hosted else None
    if kind == "guest":
        channel = rest.rsplit(":", 2)[0]
        return (channel, "joined") if joined_alive(channel) else None
    return None


def joined_alive(channel):
    """A joined channel this person is still in: listed, and its host has not deleted it or removed them. (A channel
    the host deleted stays listed until the person leaves it.)"""
    from .routes import shared
    member = shared.guest.all.get(channel) if shared.guest else None
    return member is not None and not getattr(member, "ended", None)


def channel_alive(channel):
    """The one check whether a channel still exists for this person: private, hosted or joined."""
    from . import state
    if state.sharing and channel in state.sharing.rooms:
        return True
    if joined_alive(channel):
        return True
    from .store import reserved_channel
    return channel in state.room_settings["channels"] and not reserved_channel(channel)


def places():
    """(private channels, {room: hosted channel}) as a set and a dict (from MC11): a group in 2000 channels looked each
    of them up in the list of all channels, 2000 x 2000 times for one list of workspaces."""
    from . import state
    rooms = state.sharing.rooms if state.sharing else {}
    hosted = {}
    for channel, room in rooms.items():
        hosted.setdefault(room, channel)  # the first one, as before
    return set(state.room_settings.get("channels", ())) - set(rooms), hosted


def members_of(db, own):
    """[(token, scope, workspace, folder, off, name)] of one group, oldest first."""
    return db.execute("""SELECT token,scope,workspace,folder,EXISTS(SELECT 1 FROM link_off f WHERE f.token=own_links.token),name FROM own_links JOIN links USING(token)
        LEFT JOIN link_names USING(token) WHERE own=? ORDER BY own_links.rowid""", (own,)).fetchall()


def channels_of(group, at=None):
    """The channels of a group as the page shows them. Channels that are gone are left out."""
    out, seen, at = [], set(), at or places()
    for _token, scope, key, where, off, _name in group:
        found = place(scope, at)
        if found and found[0] not in seen:
            seen.add(found[0])
            out.append(dict(channel=found[0], kind=found[1], id=key, linked=bool(where), off=bool(off)))
    return out


def active(group, at=None):
    return _active_scopes(((row[1], row[4]) for row in group), at)


def _active_scopes(rows, at=None):
    """As in channels_of, the oldest link wins even when it is off."""
    at = at or places()
    first = {}
    for scope, off in rows:
        if found := place(scope, at):
            first.setdefault(found[0], off)
    return [channel for channel, off in first.items() if not off]


def _write_off(db, token, off):
    """link_off, the copy in own_links.off and the link's epoch, in the caller's transaction. Off: its rights end."""
    if off:
        db.execute("INSERT OR IGNORE INTO link_off VALUES(?)", (token,))
    else:
        db.execute("DELETE FROM link_off WHERE token=?", (token,))
    db.execute("UPDATE own_links SET off=? WHERE token=?", (int(off), token))
    db.execute("INSERT INTO link_epochs VALUES(?,1) ON CONFLICT(token) DO UPDATE SET n=n+1", (token,))
    system_access.links_changed(db)
    if off:
        end_grants(db, token)


def set_off(token, off, *, db=None):
    """THE one way to take a link out of its channel (off=True) or put it back (off=False). Writes link_off and the
    own_links.off copy, bumps the link's epoch (see epoch) and, when off, ends its rights (history stays) - all in one
    transaction. Without `db` it commits and then calls the access_removed_hooks. With `db` it writes in the caller's
    transaction; the caller calls on_access_removed after its commit."""
    if db is not None:
        _write_off(db, token, bool(off))
        return
    from . import state
    with closing(database(directory(state.config))) as own:
        with own:
            _write_off(own, token, bool(off))
            row = own.execute("SELECT scope FROM links WHERE token=?", (token,)).fetchone()
    found = place(row[0]) if row else None
    if off and found:
        on_access_removed(found[0], token)


def epoch(token, *, db=None):
    """A number that changes every time the link is taken out or put back: a request begun before is stale."""
    if db is None:
        from . import state
        with closing(database(directory(state.config))) as own:
            return epoch(token, db=own)
    if not has_own(db):
        return 0
    row = db.execute("SELECT n FROM link_epochs WHERE token=?", (token,)).fetchone()
    return row[0] if row else 0


def end_grants(db, token):
    """The rights given in this channel end, as when its folder changes (see gate_folder). History stays."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gate_records'").fetchone():
        return
    db.execute("""INSERT OR IGNORE INTO gate_left SELECT id,link,kind,member FROM gate_records
        WHERE link=? AND kind IN ('grant','pending')""", (token,))
    db.execute("DELETE FROM gate_records WHERE link=? AND kind IN ('grant','under','pending')", (token,))


def _own_dict(own, group, at=None):
    where, at = next((g[3] for g in group if g[3]), None), at or places()
    return dict(own_id=own, name=label_of(group, at), folder=Path(where).name if where else None,
                git=bool(where) and uses_git(Path(where)), channels=channels_of(group, at))


def label_of(group, at=None):
    at = at or places()
    return next((g[5] for g in group if g[5] and not g[4] and place(g[1], at)), None) or next((g[5] for g in group if g[5]), None)


def active_channels(own):
    """The active channels of one group, or None: no disk checks (for a quick look inside a lock)."""
    from . import state
    with closing(database(directory(state.config))) as db:
        if not has_own(db):
            return None
        rows = db.execute("""SELECT scope, EXISTS(SELECT 1 FROM link_off f WHERE f.token=own_links.token)
            FROM own_links JOIN links USING(token) WHERE own=? ORDER BY own_links.rowid""", (own,)).fetchall()
    return _active_scopes(rows) if rows else None


def own_row(folder, own):
    """{own_id, name, folder, git, channels} of one group with all its channels, or None. Reads only."""
    with closing(database(folder)) as db:
        group = members_of(db, own) if has_own(db) else []
    return _own_dict(own, group) if group else None


def own_rows(folder):
    """Every group, in one read."""
    groups = {}
    with closing(database(folder)) as db:
        if has_own(db):
            for row in db.execute("""SELECT own,token,scope,workspace,folder,EXISTS(SELECT 1 FROM link_off f WHERE f.token=own_links.token),name FROM own_links JOIN links USING(token)
                    LEFT JOIN link_names USING(token) ORDER BY own_links.rowid"""):
                groups.setdefault(row[0], []).append(row[1:])
    at = places()
    return [r for r in (_own_dict(o, g, at) for o, g in groups.items()) if r["channels"]]


SHOWN = 20  # channels a card gets; the workspace's own page (GET /api/workspaces/own/{id}) has them all


def summary(db, own, at=None):
    """(channels, active count) for a card, without reading every channel of a group that is in thousands. Active first."""
    rows = db.execute("""SELECT token,scope,workspace,folder,EXISTS(SELECT 1 FROM link_off f WHERE f.token=own_links.token) AS gone,name FROM own_links JOIN links USING(token)
        LEFT JOIN link_names USING(token) WHERE own=? ORDER BY gone, own_links.rowid LIMIT ?""", (own, SHOWN + 10)).fetchall()
    count = db.execute("SELECT count(*) FROM own_links WHERE own=? AND NOT EXISTS(SELECT 1 FROM link_off f WHERE f.token=own_links.token)", (own,)).fetchone()[0]
    return channels_of(rows, at)[:SHOWN], count


def change_private(own, add=(), remove=(), standing=()):
    """Adds and takes out private channels of one group in ONE transaction: the same checks as a new workspace (one
    name and one folder per person, 200 per channel), done once for all. A link taken out before comes back with its
    history, without its rights. Taken out: hidden there, its rights end, versions, feedback and discussions stay.
    The last active channel stays; `standing`: team channels just added, which count as well.
    -> (added channels, [(channel, workspace id, token)] taken out, problems)"""
    from . import state
    added, removed, problems = [], [], []
    with closing(database(directory(state.config))) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            adopt(db)
            group = members_of(db, own)
            if not group:
                raise HTTPException(404, "This workspace no longer exists. Open Workspaces again.")
            scopes = {g[1]: g for g in group}
            at = places()
            where, label = next((g[3] for g in group if g[3]), None), label_of(group, at)
            fresh = [c for c in add if "local:" + c not in scopes]
            blocked = None
            if fresh and not where:
                blocked = "Choose a folder for this workspace first."
            elif fresh and (os.path.realpath(where) != where or not os.path.isdir(where)):
                blocked = "The folder of this workspace moved. Choose it again."  # never follow a link put in its place
            elif fresh:
                real = os.path.realpath(where)
                for scope, used, there in db.execute("""SELECT scope,name,folder FROM links LEFT JOIN link_names USING(token)
                        WHERE folder IS NOT NULL AND token NOT IN (SELECT token FROM own_links WHERE own=?)""", (own,)):
                    same_name = label and used and used.casefold() == label.casefold()
                    if (same_name or os.path.realpath(there) == real) and place(scope, at):
                        blocked = (f"You already have a workspace named {used}. Choose another name." if same_name else
                                   f"This folder already belongs to your workspace {used or 'in another channel'}.")
                        break
                catalog(db, "")
            tokens = []
            for channel in add:
                again = scopes.get("local:" + channel)
                if again:
                    if again[4]:
                        _write_off(db, again[0], False)
                        added.append(channel)
                    continue
                if blocked:
                    problems.append(dict(channel=channel, error=blocked))
                    continue
                token, error = _new_link(db, channel, label, where)
                if error:
                    problems.append(dict(channel=channel, error=error))
                else:
                    added.append(channel)
                    tokens.append(token)
            if tokens:
                db.executemany("INSERT OR REPLACE INTO link_names VALUES(?,?)", ((t, label) for t in tokens))
                db.executemany("INSERT INTO own_links(token,own) VALUES(?,?) "
                               "ON CONFLICT(token) DO UPDATE SET own=excluded.own,off=0", ((t, own) for t in tokens))
            standing = set(active(group, at)) | set(added) | set(standing)
            for channel in remove:
                link = scopes.get("local:" + channel)
                if not link or link[4]:
                    continue
                if len(standing) <= 1:
                    problems.append(dict(channel=channel, error="This is its last channel. Use Remove instead."))
                    continue
                standing.discard(channel)
                removed.append((channel, link[2], link[0]))
            for _c, _k, token in removed:
                _write_off(db, token, True)
            db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
    return added, removed, problems


def _new_link(db, channel, label, where):
    """Create or reuse a link. The caller records names and ownership in order in this transaction."""
    scope = "local:" + channel
    existing = db.execute("SELECT id FROM workspace_names WHERE scope=? AND name=?", (channel, label)).fetchone()
    if existing:  # a teammate's name, or one made without a folder: the same name is the same workspace
        key = existing[0]
        old = db.execute("SELECT token,folder FROM links WHERE scope=? AND workspace=?", (scope, key)).fetchone()
        if old and old[1]:
            if is_off(old[0], db=db):
                return None, "A workspace with this name was removed from this channel. Add it back from its card, or choose another name."
            return None, "This channel already has a workspace with this name."
        token = old[0] if old else uuid.uuid4().hex
        if old:
            db.execute("UPDATE links SET folder=? WHERE token=?", (where, token))
            if is_off(token, db=db):  # Only a reused link can have been untagged.
                _write_off(db, token, False)
        else:
            db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, scope, key, where))
    else:
        if db.execute("SELECT count(*) FROM workspace_names WHERE scope=?", (channel,)).fetchone()[0] >= 200:
            return None, "Workspace limit reached"
        key, token = uuid.uuid4().hex, uuid.uuid4().hex
        db.execute("INSERT INTO workspace_names VALUES(?,?,?)", (key, channel, label))
        db.execute("INSERT INTO links VALUES(?,?,?,?)", (token, scope, key, where))
    return token, None


async def tag(own, channel):
    """Shows the group's workspace in one more private channel (see change_private)."""
    import asyncio
    _added, _removed, problems = await asyncio.to_thread(change_private, own, [channel], [])
    if problems:
        raise HTTPException(409, problems[0]["error"])


def untag(own, channel):
    """Out of one private channel (see change_private). -> its token, or None when it was out already."""
    _added, removed, problems = change_private(own, [], [channel])
    if problems:
        raise HTTPException(409, problems[0]["error"])
    if removed:
        on_access_removed(channel, removed[0][2])
    return removed[0][2] if removed else None


def token_in(own, channel):
    """The link of the group in that channel, or None."""
    from . import state
    with closing(database(directory(state.config))) as db:
        at = places()
        return next((g[0] for g in members_of(db, own) if (place(g[1], at) or ("",))[0] == channel), None)


def drop_orphans(db, owns, gone=()):
    """A group without an active channel left keeps no untagged links nobody could see: they go, as with Remove, in
    every kind of channel (private, hosted, joined). A private one takes its name and history along; in a team channel
    the name and its history stay with the host, already hidden there by the untag. Open windows of each close
    (Links, after the commit)."""
    at = places()
    if gone:  # channels being deleted right now count as gone, also while the channel list still names them
        at = (at[0] - set(gone), {room: c for room, c in at[1].items() if c not in gone})
    for own in dict.fromkeys(o for o in owns if o and has_own(db)):
        group = members_of(db, own)
        if any(not g[4] and place(g[1], at) for g in group):
            continue
        for token, scope, key, _where, off, _name in group:
            if off:
                if scope.startswith("local:"):
                    db.execute("DELETE FROM workspace_names WHERE id=? AND scope=?", (key, scope[6:]))
                db.execute("DELETE FROM link_names WHERE token=?", (token,))
                db.execute("DELETE FROM links WHERE token=?", (token,))


async def tag_team(own_id, channel):
    """A hosted or joined channel (workspace_teams). The caller checks the last active channel."""
    try:
        from . import workspace_teams
    except ImportError:  # a copy without the team-channel work
        raise HTTPException(409, "Team channels come next") from None
    return await workspace_teams.tag_team(own_id, channel)


async def untag_team(own_id, channel):
    """-> None, or {"warning": text} when the host could not be told yet."""
    try:
        from . import workspace_teams
    except ImportError:
        raise HTTPException(409, "Team channels come next") from None
    return await workspace_teams.untag_team(own_id, channel)


access_removed_hooks: list = []  # callables (channel, token): live views and terminals of that link close


def on_access_removed(channel, token):
    """The link `token` of `channel` lost its access: untagged, removed, its channel deleted, or no folder any more.
    Subscribers (append to access_removed_hooks) close what is still open of it. Called after the commit."""
    import logging
    for subscriber in list(access_removed_hooks):
        try:
            subscriber(channel, token)
        except Exception:  # one subscriber must not keep the others from closing theirs
            logging.getLogger(__name__).exception("access_removed subscriber failed")


before_folder_move_hooks: list = []  # callables (channel, token, old): save what is open of that link into `old`, now


def on_before_folder_move(channel, token, old):
    """Called synchronously by link() before it writes the new folder, with no transaction open."""
    import logging
    for subscriber in list(before_folder_move_hooks):
        try:
            subscriber(channel, token, old)
        except Exception:
            logging.getLogger(__name__).exception("before_folder_move subscriber failed")


folder_moved_hooks: list = []  # callables (channel, token, old, new): open files of that link stay with the old folder


def on_folder_moved(channel, token, old, new):
    """A link was given another folder (link(): Choose folder…, relink, relink_own). Called synchronously, after the commit."""
    import logging
    for subscriber in list(folder_moved_hooks):
        try:
            subscriber(channel, token, old, new)
        except Exception:  # one subscriber must not keep the others from closing theirs
            logging.getLogger(__name__).exception("folder_moved subscriber failed")


async def relink_own(own, token, answer=True):
    """The folder of every channel of the group moves, in one transaction (see link). The rights of each channel end
    there, as for any other move."""
    from . import state
    import asyncio
    folder = directory(state.config)

    def read():  # everything that reads the disk, off the loop, in one go
        with closing(database(folder)) as db:
            group = members_of(db, own)
            if not group:
                raise HTTPException(404, "Unknown workspace")
            path = picked(folder, token)
            taken = db.execute("""SELECT scope,name FROM links LEFT JOIN link_names USING(token) WHERE folder=?
                AND token NOT IN (SELECT token FROM own_links WHERE own IS ?)""", (str(path), own)).fetchall()
        return group, path, taken
    group, path, taken = await asyncio.to_thread(read)
    for scope, used in taken:  # as unique(): each folder once among this person's own workspaces
        if await alive(scope):
            raise HTTPException(409, f"This folder already belongs to your workspace {used or 'in another channel'}. Choose another folder.")
    await asyncio.to_thread(link, folder, group[0][0], path, group=True)  # sqlite off the loop
    return await asyncio.to_thread(own_row, folder, own) if answer else None


def name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", value):
        raise HTTPException(422, "Start with a letter. Use up to 40 letters, digits, - or _.")
    return value


def prompt_names(db, scope):
    """Read only a few public labels. No folder lookups or changes to links."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_names'").fetchone():
        return []
    if not has_own(db):
        return [r[0] for r in db.execute(
            "SELECT name FROM workspace_names WHERE scope=? ORDER BY name LIMIT 4", (scope,))]
    # Not those taken out of this channel.
    return [r[0] for r in db.execute("""SELECT name FROM workspace_names w WHERE scope=? AND NOT EXISTS
        (SELECT 1 FROM links JOIN link_off USING(token) WHERE links.scope='local:'||w.scope AND links.workspace=w.id)
        ORDER BY name LIMIT 4""", (scope,))]


def local_prompt_names(config, channel):
    path = directory(config) / "workspaces.sqlite3"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
        return prompt_names(db, channel)


def catalog(db, scope, new=None):
    """Only these two fields cross the LAN. Host and private catalogs use separate databases."""
    db.execute("""CREATE TABLE IF NOT EXISTS workspace_names(
        id TEXT PRIMARY KEY, scope TEXT, name TEXT COLLATE NOCASE, UNIQUE(scope,name))""")
    if new is not None:
        label = name(new)
        key = uuid.uuid4().hex
        if db.execute("SELECT count(*) FROM workspace_names WHERE scope=?", (scope,)).fetchone()[0] >= 200:
            raise HTTPException(409, "Workspace limit reached")
        try:
            db.execute("INSERT INTO workspace_names VALUES(?,?,?)", (key, scope, label))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "This channel already has a workspace with this name.") from None
        return dict(id=key, name=label)
    return [dict(id=k, name=n) for k, n in db.execute(
        "SELECT id,name FROM workspace_names WHERE scope=? ORDER BY name", (scope,))]


def members(value):
    """Who has a copy of it, as the host lists them."""
    if not isinstance(value, list):
        return []
    return [m for m in value[:500] if isinstance(m, str) and len(m) <= 128]


def decorate(folder, scope, rows):
    if not isinstance(rows, list) or len(rows) > 200:
        raise HTTPException(502, "Invalid workspace list")
    if not rows:
        return []
    with closing(database(folder)) as db, db:
        return _decorate(db, scope, rows)


def _decorate(db, scope, rows):
    """The rows of one channel (see _decorate_many)."""
    return _decorate_many(db, {scope: rows})[scope]


def _decorate_many(db, asked):
    """{scope: catalog rows} -> {scope: rows with link, folder and group}. One read of each table for all of them."""
    scopes = json.dumps(list(asked))
    links = {(scope, key): (token, linked) for scope, key, token, linked in db.execute(
        "SELECT scope,workspace,token,folder FROM links WHERE scope IN (SELECT value FROM json_each(?))", (scopes,))}
    tokens = "SELECT token FROM links WHERE scope IN (SELECT value FROM json_each(?))"
    names = dict(db.execute(f"SELECT token,name FROM link_names WHERE token IN ({tokens})", (scopes,)))
    owns, offs = {}, set()
    if has_own(db):
        owns = dict(db.execute(f"SELECT token,own FROM own_links WHERE token IN ({tokens})", (scopes,)))
        offs = {t for t, in db.execute(f"SELECT token FROM link_off WHERE token IN ({tokens})", (scopes,))}
    groups, out, at = {}, {}, places()
    # A folder can be linked in thousands of channels. Read its metadata once
    # for this listing, without caching any channel's access or link state.
    folders = {}
    for scope, rows in asked.items():
        result = out[scope] = []
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
                raise HTTPException(502, "Invalid workspace ID")
            label = name(row.get("name"))
            if (scope, key) not in links:
                db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?,NULL)", (uuid.uuid4().hex, scope, key))
                links[scope, key] = db.execute("SELECT token,folder FROM links WHERE scope=? AND workspace=?",
                                               (scope, key)).fetchone()
            token, linked = links[scope, key]
            if names.get(token) != label:
                db.execute("INSERT OR REPLACE INTO link_names VALUES(?,?)", (token, label))
            own, off = owns.get(token), token in offs
            if own and own not in groups:
                listed, count = summary(db, own, at)
                groups[own] = listed, count, count > sum(not c["off"] for c in listed)
            listed, count, more = groups[own] if own else ([], 0, False)
            if linked and linked not in folders:
                path = Path(linked)
                folders[linked] = uses_git(path), path.name
            git, folder = folders[linked] if linked else (False, None)
            result.append(dict(id=key, name=label, linked=bool(linked), git=git,
                               folder=folder, link_id=token, copies=members(row.get("copies")),
                               own_id=own, can_tag=bool(own), channels=listed, channel_count=count,
                               channels_more=more, off=bool(off)))
    return out


def local_all(config, channels):
    """{channel: its workspaces} of many private channels with one connection and one read of each table (for "All
    workspaces"). Like local(), without the untagged ones."""
    folder = directory(config)
    with closing(database(folder)) as db, db:
        catalog(db, "")
        asked = {}
        for key, scope, label in db.execute("""SELECT id,scope,name FROM workspace_names
                WHERE scope IN (SELECT value FROM json_each(?)) ORDER BY name""", (json.dumps(list(channels)),)):
            asked.setdefault("local:" + scope, []).append(dict(id=key, name=label))
        found = _decorate_many(db, asked) if asked else {}
    return {c: shown(found.get("local:" + c, [])) for c in channels}


local_many = local_all


def untag_many(own, channels):
    """Takes a workspace out of many private channels in one transaction (see change_private); live views and
    terminals of every link close after it. -> [(channel, token or None, error or None)] in the order asked."""
    _added, removed, problems = change_private(own, [], channels)
    for channel, _key, token in removed:
        on_access_removed(channel, token)
    tokens = {c: t for c, _k, t in removed}
    errors = {p["channel"]: p["error"] for p in problems}
    return [(c, tokens.get(c), errors.get(c)) for c in channels]


def tag_many(own, channels):
    """Adds a workspace to many private channels in one transaction (see change_private).
    -> [(channel, error or None)] in the order asked."""
    _added, _removed, problems = change_private(own, channels, [])
    errors = {p["channel"]: p["error"] for p in problems}
    return [(c, errors.get(c)) for c in channels]


def own_fields(token):
    """own_id, can_tag and channels of one link, for an answer made before the link had its group."""
    from . import state
    with closing(database(directory(state.config))) as db:
        own = group_of(db, token) if has_own(db) else None
        listed, count = summary(db, own) if own else ([], 0)
    return dict(own_id=own, can_tag=bool(own), channels=listed, channel_count=count,
                channels_more=count > sum(not c["off"] for c in listed))


def shown(rows):
    """Without the links untagged from this channel. `off` is not part of what the page gets."""
    return [{k: v for k, v in r.items() if k != "off"} for r in rows if not r.get("off")]


def uses_git(path):
    """Looked up on disk, without starting Git: the panel asks for every workspace each time it opens. Kept per folder
    while the folder's own time stamp stays (a new .git in it changes that)."""
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return False
    known = _git_seen.get(path)
    if known and known[0] == stamp:
        return known[1]
    try:
        found = any((place / ".git").exists() for place in (path, *path.parents))
    except OSError:
        return False
    if len(_git_seen) > 4096:
        _git_seen.clear()
    _git_seen[path] = (stamp, found)
    return found


_git_seen = {}


def has_commit(path):
    """False only for a folder whose Git has no commit yet. Read from disk, like uses_git."""
    try:
        root = next((p / ".git" for p in (path, *path.parents) if (p / ".git").exists()), None)
        if root is None or not root.is_dir():  # another worktree keeps its branches elsewhere: it has commits
            return root is not None
        head = (root / "HEAD").read_text("utf-8").strip()
        if not head.startswith("ref: "):
            return True
        return (root / head[5:]).exists() or (root / "packed-refs").exists() or (root / "reftable").exists()
    except (OSError, UnicodeError):
        return True


def link(folder, token, selected, own=None, group=False):
    """The folder of one link: one channel's access layer. `own`: the link joins that group. `group`: every channel of
    its group moves, in one transaction (only from the workspace's own page). A link given another folder than its group
    has leaves the group; without a folder it stays in it."""
    path = Path(selected).resolve(strict=True) if selected else None
    if path and not path.is_dir():
        raise OSError("Folder required")
    before = {}
    if folder_moved_hooks or before_folder_move_hooks:  # read first, without writing: the hooks below may save files
        with closing(database(folder)) as db:
            near = ("SELECT token,scope,folder FROM links WHERE token=?1 OR token IN (SELECT token FROM own_links WHERE own="
                    "(SELECT own FROM own_links WHERE token=?1))") if has_own(db) else "SELECT token,scope,folder FROM links WHERE token=?1"
            before = {t: (scope, f) for t, scope, f in db.execute(near, (token,))}
            db.rollback()
        leaving = [(t, scope, old) for t, (scope, old) in before.items()
                   if (group or t == token) and old and old != (str(path) if path else None)]
        for t, scope, old in leaving:  # what was typed goes into the folder it was typed in, before the folder changes
            on_before_folder_move(_channel_of(scope), t, old)
    with closing(database(folder)) as db, db:
        if not db.execute("SELECT 1 FROM links WHERE token=?", (token,)).fetchone():
            raise OSError("Unknown workspace")
        if own:
            db.execute("""INSERT INTO own_links(token,own,off) VALUES(?,?,EXISTS(SELECT 1 FROM link_off WHERE token=?))
                ON CONFLICT(token) DO UPDATE SET own=excluded.own""", (token, own, token))
        mine = group_of(db, token) if has_own(db) else None
        if mine and group:
            db.execute("UPDATE links SET folder=? WHERE token IN (SELECT token FROM own_links WHERE own=?)",
                       (str(path) if path else None, mine))
        else:
            db.execute("UPDATE links SET folder=? WHERE token=?", (str(path) if path else None, token))
            others = {os.path.realpath(f) for t, _s, _k, f, _o, _n in members_of(db, mine) if f and t != token} if mine else set()
            if path and others and os.path.realpath(path) not in others:
                db.execute("UPDATE own_links SET own=? WHERE token=?", (uuid.uuid4().hex, token))  # off stays
                drop_orphans(db, [mine])  # the group it left has no active channel: no invisible links stay behind
        system_access.links_changed(db)
        if has_own(db):
            adopt(db)
        moved = [(t, scope, old, f) for t, (scope, old) in before.items()  # a link drop_orphans deleted: moved to None
                 for f, in [db.execute("SELECT folder FROM links WHERE token=?", (t,)).fetchone() or (None,)] if old and old != f]
    for t, scope, old, new in moved:
        on_folder_moved(_channel_of(scope), t, old, new)


def _channel_of(scope):
    try:
        return place(scope)[0]
    except Exception:  # no channel list here (tests, a channel that is gone): the scope's name
        return scope.partition(":")[2]


def pick(folder, selected):
    """Keeps a folder the owner chose, and gives the page a token for it."""
    path = Path(selected).resolve(strict=True)
    if not path.is_dir():
        raise OSError("Folder required")
    token = uuid.uuid4().hex
    with closing(database(folder)) as db, db:
        db.execute("INSERT INTO picks(token,folder) VALUES(?,?)", (token, str(path)))
        db.execute("DELETE FROM picks WHERE id <= (SELECT max(id) FROM picks) - 20")
    return dict(pick=token, name=path.name or str(path))


def picked(folder, token):
    with closing(database(folder)) as db:
        row = db.execute("SELECT folder FROM picks WHERE token=?", (token,)).fetchone() if isinstance(token, str) else None
    if not row or not Path(row[0]).is_dir():
        raise HTTPException(409, "Choose the folder again.")
    return row[0]


async def alive(scope):
    """The channel a link belongs to, or None when that channel is gone: its folder is free again."""
    from . import state
    kind, _, rest = scope.partition(":")
    if kind == "local":
        return rest if rest in state.room_settings["channels"] else None
    if kind == "host":
        return next((c for c, room in (state.sharing.rooms if state.sharing else {}).items() if room == rest), None)
    from .routes import shared
    from wingsdesk.sharing.guest import SharedError
    channel, room, _member = rest.rsplit(":", 2)
    try:
        return channel if (await shared._guest()).current(channel).channel_id == room else None
    except SharedError:
        return None


async def unique(folder, path, label=None, but=None, own=None):
    """Among this person's own workspaces each name and each folder is used once. The channels of one group (`own`)
    share theirs."""
    with closing(database(folder)) as db:
        rows = db.execute("""SELECT scope,name,folder FROM links LEFT JOIN link_names USING(token) WHERE folder IS NOT NULL
            AND token IS NOT ? AND token NOT IN (SELECT token FROM own_links WHERE own IS ?)""", (but, own)).fetchall()
    for scope, used, where in rows:
        same_name = label and used and used.casefold() == label.casefold()
        if (where == path or same_name) and await alive(scope):
            raise HTTPException(409, f"This folder already belongs to your workspace {used or 'in another channel'}. Choose another folder."
                                if where == path else f"You already have a workspace named {used}. Choose another name.")


async def create(channel, label, token=None, own=None):
    """`own`: the new link is one more channel of that group (see tag)."""
    from . import state
    folder, label = directory(state.config), name(label)
    path = picked(folder, token) if token is not None else None
    if channel in state.room_settings["channels"] and not (state.sharing and channel in state.sharing.rooms):
        hidden = next((r for r in local(state.config, channel, hidden=True)
                       if r["off"] and r["name"].casefold() == label.casefold()), None)
        if hidden:  # taken out of this channel before: the same folder brings it back, another one is refused
            with closing(database(folder)) as db:
                was = db.execute("SELECT folder FROM links WHERE token=?", (hidden["link_id"],)).fetchone()[0]
            if not (path and was and os.path.realpath(path) == os.path.realpath(was)):
                raise HTTPException(409, "A workspace with this name was removed from this channel. Add it back from its card, or choose another name.")
            await tag(hidden["own_id"], channel)
            return next(r for r in local(state.config, channel) if r["link_id"] == hidden["link_id"])
    await unique(folder, path, label, own=own)
    if path:
        # A teammate has this project already: the same name is the same workspace, and this is the person's own copy of it.
        same = next((r for r in await entries(channel) if r["name"].casefold() == label.casefold() and not r["linked"]), None)
        if same:
            return await relink(channel, same["id"], token, own=own)
    row = (await entries(channel, label))[0]
    if path:
        link(folder, row["link_id"], path, own=own)
        row.update(linked=True, git=uses_git(Path(path)), commits=has_commit(Path(path)), folder=Path(path).name,
                   **own_fields(row["link_id"]))
    return row


async def relink(channel, key, token, own=None):
    """Another folder for this channel's link. To move a workspace in all its channels, see relink_own."""
    from . import state
    folder = directory(state.config)
    row = next((r for r in await entries(channel) if r["id"] == key), None)
    if not row:
        raise HTTPException(404, "Unknown workspace")
    path = picked(folder, token)
    own = own or row.get("own_id")
    await unique(folder, path, but=row["link_id"], own=own)
    link(folder, row["link_id"], path, own=own)
    return {**row, "linked": True, "git": uses_git(Path(path)), "commits": has_commit(Path(path)), "folder": Path(path).name,
            **own_fields(row["link_id"])}


def track(config, token):
    """Turns Git on in the owner's own folder. Files stay as they are and nothing is committed."""
    from .changes import ChangesError, _git
    path = root(config, token)
    if uses_git(path):
        return
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise ChangesError(409, "This is your whole home folder. Choose the project’s own folder first.")
    try:
        _git(path, "init", "-q")
    except FileNotFoundError:
        raise ChangesError(503, "Git is not installed on this computer. Install Git, then try again.") from None
    except ChangesError:
        raise ChangesError(503, "Change tracking could not be started. Check that you may write in this folder.") from None


def folder_channels(config, token):
    """The channels with a link to the same folder as this one: a change on the disk (Git turned on) shows in all."""
    with closing(database(directory(config))) as db:
        row = db.execute("SELECT folder FROM links WHERE token=?", (token,)).fetchone()
        if not row or not row[0]:
            return []
        scopes = [scope for scope, in db.execute("SELECT scope FROM links WHERE folder=?", (row[0],))]
    at = places()
    return list(dict.fromkeys(found[0] for found in (place(scope, at) for scope in scopes) if found))


def root(config, token):
    from .changes import ChangesError
    if token.startswith("copy:"):
        from . import job_copies
        return job_copies.root(config, token[5:])
    with closing(database(directory(config))) as db:
        row = db.execute("SELECT folder FROM links WHERE token=?", (token,)).fetchone()
        if row and is_off(token, db=db):
            raise ChangesError(409, "This workspace was taken out of this channel. Its owner can add the channel again.")
    if not row or not row[0]:
        raise ChangesError(409, "This workspace has no folder on this computer yet. Open Workspaces and click Choose folder… on its card")
    path = Path(row[0])
    if not path.is_dir() or path.resolve() != path:
        raise ChangesError(409, "Workspace folder unavailable")
    return path


def local(config, channel, new=None, hidden=False):
    """`hidden`: also those untagged from this channel, marked off."""
    folder = directory(config)
    with closing(database(folder)) as db, db:  # one connection for the names and the links
        rows = catalog(db, channel, new)
        rows = [rows] if new is not None else rows
        if not isinstance(rows, list) or len(rows) > 200:
            raise HTTPException(502, "Invalid workspace list")
        rows = _decorate(db, "local:" + channel, rows) if rows else []
    return rows if hidden else shown(rows)


def used(config):
    """The private channels that have a workspace."""
    with closing(database(directory(config))) as db, db:
        catalog(db, "")  # makes the table in a new installation
        return {scope for scope, in db.execute("SELECT DISTINCT scope FROM workspace_names")}


def first(config, project):
    """A window opened for a project folder has that folder as its first workspace. Once only: removed stays removed."""
    folder = directory(config)
    with closing(database(folder)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS started(folder TEXT PRIMARY KEY)")
        new = db.execute("INSERT OR IGNORE INTO started VALUES(?)", (str(project),)).rowcount
        if not new or db.execute("SELECT 1 FROM links WHERE folder IS NOT NULL").fetchone():
            return
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(project).name).strip("-_")[:40]
    if not label[:1].isalpha():
        label = ("project-" + label)[:40].strip("-_")
    if any(r["name"].casefold() == label.casefold() for r in local(config, "general")):
        return
    link(folder, local(config, "general", label)[0]["link_id"], project)


def resolve(rows, value):
    from .changes import ChangesError
    if not rows and not value:
        return None
    key = value.removeprefix("#").casefold()
    matches = [r for r in rows if r["id"] == key or r["name"].casefold() == key] if key else rows
    if len(matches) != 1:
        choices = ", ".join("#" + r["name"] for r in rows[:12])
        raise ChangesError(409, "Choose an exact workspace in this channel: " + (choices or "none available"))
    return matches[0]


async def entries(channel, new=None):
    from . import state
    from .routes import channel_work, shared
    from .store import reserved_channel
    if reserved_channel(channel):
        from wingsdesk.sharing.guest import SharedError
        try:
            member = (await shared._guest()).current(channel)
        except SharedError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        room = member.channel_id
        scope = f"guest:{channel}:{room}:{member.member_id}"
    elif state.sharing and channel in state.sharing.rooms:
        room = state.sharing.rooms[channel]
        scope = "host:" + room
    else:
        if channel not in state.room_settings["channels"]:
            raise HTTPException(404, "Unknown channel")
        return await asyncio.to_thread(local, state.config, channel, new)  # without the untagged ones; sqlite and Git off the loop
    if not room:
        raise HTTPException(409, "Channel unavailable")
    result = await channel_work.execute(channel, "POST" if new is not None else "GET", "workspaces",
                                        {"name": name(new)} if new is not None else {}, expected=room)
    rows = _team_rows(directory(state.config), scope, [result] if new is not None else result, new is None)
    me = scope.rsplit(":", 1)[1] if scope.startswith("guest:") else None  # the host may always remove one
    for row in rows:
        row["kept"] = bool(me and set(row["copies"]) - {me})
    return shown(rows)


def _team_rows(folder, scope, rows, tidy):
    """decorate and forget of a team channel in one connection, away from the event loop: in it they held up every
    other request of the app (the members' live editing too) for 20-50 ms per list."""
    if not isinstance(rows, list) or len(rows) > 200:
        raise HTTPException(502, "Invalid workspace list")
    with closing(database(folder)) as db:
        with db:
            out = _decorate(db, scope, rows) if rows else []
        if tidy:
            forget(folder, scope, [r["id"] for r in out], db)
    return out


def forget(folder, scope, ids, db=None):
    """Somebody removed the others from the channel: their folders are free again. Files stay. Writes only when one is
    gone: a list that did not change (nearly every list) takes no write lock. `db`: an open connection of the caller."""
    if db is None:
        with closing(database(folder)) as db:
            return forget(folder, scope, ids, db)
    ids = set(ids)
    gone = [token for token, key in db.execute("SELECT token,workspace FROM links WHERE scope=?", (scope,)) if key not in ids]
    if gone:
        with db:
            for token in gone:
                db.execute("DELETE FROM links WHERE token=?", (token,))
                db.execute("DELETE FROM link_names WHERE token=?", (token,))


def rename_channel(config, old, new):
    """A private channel keeps its workspaces and their folders under its new name. Shared ones have the room's ID."""
    with closing(database(directory(config))) as db, db:
        used = {r["name"].casefold() for r in catalog(db, new)}
        for row in catalog(db, old):
            label, number = row["name"], 2
            while label.casefold() in used:  # made again under the new name before this one arrived: both stay, as in to_shared
                label, number = f"{row['name'][:36]}-{number}", number + 1
            used.add(label.casefold())
            db.execute("UPDATE workspace_names SET scope=?,name=? WHERE id=?", (new, label, row["id"]))
        db.execute("UPDATE OR IGNORE links SET scope=? WHERE scope=?", ("local:" + new, "local:" + old))


def to_shared(config, shared, channel, room):
    """A private channel became a shared one: its workspaces go along, with their IDs, folders and permissions. Members
    see the names only. `shared`: the database of the shared channels. The private entries go last, so after an
    interruption the next start does the rest."""
    with closing(database(directory(config))) as db:
        rows = catalog(db, channel)
        if not rows:
            return False
        with shared:
            for row in rows:
                if shared.execute("SELECT 1 FROM workspace_names WHERE id=?", (row["id"],)).fetchone():
                    continue
                used = {n.casefold() for n, in shared.execute("SELECT name FROM workspace_names WHERE scope=?", (room,))}
                label, number = row["name"], 2
                while label.casefold() in used:  # a member has made one with this name already: both stay
                    label, number = f"{row['name'][:36]}-{number}", number + 1
                shared.execute("INSERT INTO workspace_names VALUES(?,?,?)", (row["id"], room, label))
            # Untagged from this channel before it became shared: it stays untagged there, hidden from the members
            # as an untag in a team channel hides it (the link keeps its token, so link_off goes along by itself).
            off = [r["id"] for r in rows if (t := db.execute("SELECT token FROM links WHERE scope=? AND workspace=?",
                                                              ("local:" + channel, r["id"])).fetchone()) and is_off(t[0], db=db)]
            if off and shared.execute("SELECT 1 FROM sqlite_master WHERE name='workspace_off'").fetchone():
                shared.executemany("INSERT OR IGNORE INTO workspace_off VALUES(?,?,'owner',1)", [(room, k) for k in off])
        with db:
            for row in rows:
                old = db.execute("SELECT token FROM links WHERE scope=? AND workspace=?", ("local:" + channel, row["id"])).fetchone()
                if old:
                    # The list was opened between the two steps: that link has no folder yet.
                    db.execute("DELETE FROM links WHERE scope=? AND workspace=? AND folder IS NULL", ("host:" + room, row["id"]))
                    db.execute("UPDATE OR IGNORE links SET scope=? WHERE token=?", ("host:" + room, old[0]))
                db.execute("DELETE FROM workspace_names WHERE id=? AND scope=?", (row["id"], channel))
    return True


def local_channels(config):
    """The private channels that still have names or links here (channels.tidy: one that is gone is finished)."""
    with closing(database(directory(config))) as db:
        catalog(db, "")
        return ({scope for scope, in db.execute("SELECT DISTINCT scope FROM workspace_names")}
                | {scope[6:] for scope, in db.execute("SELECT DISTINCT scope FROM links WHERE scope LIKE 'local:%'")})


def delete_channel(config, name):
    """The names go with the channel, the folders and files stay. One transaction: nobody sees the channel's links gone
    and the untagged links of its groups still there (#c10b: a group whose last active link was here left them)."""
    folder = directory(config)
    with closing(database(folder)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            catalog(db, name)
            db.execute("DELETE FROM workspace_names WHERE scope=?", (name,))
            owns = [o for o, in db.execute("SELECT own FROM own_links JOIN links USING(token) WHERE scope=?",
                                           ("local:" + name,))] if has_own(db) else []
            for token, in db.execute("SELECT token FROM links WHERE scope=?", ("local:" + name,)).fetchall():
                db.execute("DELETE FROM links WHERE token=?", (token,))
                db.execute("DELETE FROM link_names WHERE token=?", (token,))
            drop_orphans(db, owns, gone={name})
            db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise


def rename(db, scope, key, new):
    try:
        db.execute("UPDATE workspace_names SET name=? WHERE id=? AND scope=?", (name(new), key, scope))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "This channel already has a workspace with this name.") from None


async def edit(channel, key, new=None):
    """Another name for a workspace, or without one: out of the list. The folder and its files stay as they are."""
    from . import state
    from .routes import channel_work
    from .store import reserved_channel
    row = next((r for r in await entries(channel) if r["id"] == key), None)
    if not row:
        raise HTTPException(404, "Unknown workspace")
    if row.get("kept"):
        raise HTTPException(409, "Someone else still uses this workspace. Ask the channel’s host to change it.")
    if new is not None:
        await unique(directory(state.config), None, name(new), but=row["link_id"], own=row.get("own_id"))
    if reserved_channel(channel) or state.sharing and channel in state.sharing.rooms:
        if new is None:
            await channel_work.execute(channel, "DELETE", "workspaces/" + key)
        else:
            await channel_work.execute(channel, "PATCH", "workspaces/" + key, {"name": new})
        await entries(channel)
        if new is None:
            with closing(database(directory(state.config))) as db, db:
                drop_orphans(db, [row.get("own_id")])
        return
    folder = directory(state.config)
    with closing(database(folder)) as db, db:
        if new is None:
            db.execute("DELETE FROM workspace_names WHERE id=? AND scope=?", (key, channel))
        else:
            rename(db, channel, key, new)
    forget(folder, "local:" + channel, [r["id"] for r in local(state.config, channel, hidden=True)])
    if new is None:
        with closing(database(folder)) as db, db:
            drop_orphans(db, [row.get("own_id")])
