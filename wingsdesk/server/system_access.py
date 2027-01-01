"""Full system access: what one person of a channel may do on this computer, above Full access.

The owner of this computer gives it to one named member of one channel, for a time or until they end it. It lies over
the level stored in the Gate and never changes that one: when it ends, exactly the earlier level counts again. Every
grant has an id of its own; what was asked under one id is never done under a later one.

`live` is the one test of a stored grant (any thread, database only). Access.system_now adds who is in the channel."""
from contextvars import ContextVar
import logging
import os
import re
import secrets
import sqlite3
import time

from wingsdesk.sharing.safe_db import make_tables

log = logging.getLogger(__name__)

TABLES = """CREATE TABLE IF NOT EXISTS system_grants(id TEXT PRIMARY KEY, scope TEXT NOT NULL, room TEXT NOT NULL, me TEXT NOT NULL,
        member TEXT NOT NULL, name TEXT NOT NULL, channel TEXT NOT NULL, workspace TEXT NOT NULL, link TEXT NOT NULL,
        folder TEXT NOT NULL, made REAL NOT NULL, until REAL NOT NULL, ended REAL, why TEXT, told INTEGER NOT NULL DEFAULT 0);
    CREATE UNIQUE INDEX IF NOT EXISTS system_one ON system_grants(scope,member) WHERE ended IS NULL;
    CREATE TABLE IF NOT EXISTS system_orders(grant_id TEXT NOT NULL, channel TEXT NOT NULL, number INTEGER NOT NULL, agent TEXT NOT NULL,
        PRIMARY KEY(channel,number,agent));
    CREATE TABLE IF NOT EXISTS system_stops(grant_id TEXT NOT NULL, number INTEGER NOT NULL, agent TEXT NOT NULL, result TEXT NOT NULL,
        at REAL NOT NULL, PRIMARY KEY(grant_id,number,agent));
    CREATE TABLE IF NOT EXISTS system_log(grant_id TEXT NOT NULL, at REAL NOT NULL, what TEXT NOT NULL, detail TEXT NOT NULL);"""
MAX_MINUTES = 1440
KINDS = "(CASE WHEN what IN ('given','ended') THEN 2 WHEN what='gave' THEN 1 ELSE 0 END)"  # the higher, the longer it is kept
LOGGED, EACH = 5000, 200  # lines kept: of all, and of one kind under one grant (of `gave` five times as many)
AGENT = ContextVar("system_access_agent", default=False)  # an agent of the member asks: it inherits nothing
FULL = dict(read=True, create=True, modify=True, delete=True, review="full")
present = {}  # data folder -> (grant) -> (why not, whether that is for good): who is in the channel now. Set by Access
over = set()  # ids that ended here, before that is on the disk: a full disk must not keep an access alive
unsaved = {}  # (grant id, message, agent) -> (result, when): what became of stopped work, while the disk takes nothing
_ends = {}  # grant id -> when it ends on the clock that nobody can set back


def tables(db):
    """In a step of its own: a damaged table here gives nobody anything, and never stops the workspaces."""
    try:
        make_tables(db, TABLES)
    except sqlite3.Error as error:
        log.warning("Full system access is not available: %s", error)


def whole(rights):
    """Are these rights of the Gate those of Full system access? Such a person does in the folder what its owner may."""
    return bool(re.fullmatch("system:[0-9a-f]{32}", str(rights.get("revision"))))


def _row(cursor, row):
    return dict(zip((c[0] for c in cursor.description), row))


def _find(db, where, args):
    cursor = db.execute("SELECT * FROM system_grants WHERE ended IS NULL AND " + where, args)
    return [_row(cursor, r) for r in cursor.fetchall()]


def _folder(db):
    """Where this database lies, or None for one in memory."""
    path = db.execute("PRAGMA database_list").fetchone()[2]
    return os.path.dirname(path) if path else None


def _mark(folder, key):
    """An empty file beside the database, there as long as the grant may count. Removing a file works on a full disk, where
    the end can't be written: after a restart the grant still counts no more. It only ever takes away: without it a grant
    does not count, and with it only one that the database holds and calls running."""
    return os.path.join(folder, "system-live", key) if folder and re.fullmatch("[0-9a-f]{32}", str(key)) else None


def unmark(folder, key):
    """-> whether an end holds after a restart, also when the database could not be written."""
    if not (mark := _mark(folder, key)):
        return False
    try:
        os.unlink(mark)
    except FileNotFoundError:
        return True
    except OSError as error:
        log.warning("The mark of a Full system access could not be removed: %s", type(error).__name__)
        return False
    try:  # also after a power cut
        handle = os.open(os.path.dirname(mark), os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
    except OSError:
        pass  # Windows has no such call for a folder
    return True


def reason(db, grant):
    """(why this grant does not count, whether that is for good), or ("", False). The one check for the files, the
    terminal and the orders. Without an answer about the channel's members it does not count."""
    from wingsdesk.server import workspaces
    if grant["id"] in over:
        return "it was ended", True
    now = time.time()
    if not re.fullmatch("[0-9a-f]{32}", str(grant["id"])) or not all(type(grant[k]) in (int, float) and grant[k] >= 0 for k in ("made", "until")):
        return "the record is damaged", True
    if (mark := _mark(_folder(db), grant["id"])) and not os.path.exists(mark):
        return "it was ended", True
    if now < grant["made"] - 1:
        return "the clock of this computer was set back", True
    if grant["until"]:
        end = _ends.setdefault(grant["id"], time.monotonic() + max(0, grant["until"] - now))
        if now >= grant["until"] or time.monotonic() >= end:
            return "the time is over", True
    link = db.execute("SELECT folder,scope FROM links WHERE token=?", (grant["link"],)).fetchone()
    if not link or link[1] != grant["scope"] or workspaces.is_off(grant["link"], db=db):
        return "the workspace was removed from the channel", True
    if link[0] != grant["folder"]:
        return "the workspace has another folder", True
    folder = os.path.dirname(db.execute("PRAGMA database_list").fetchone()[2])
    here = present.get(os.path.realpath(folder))
    return here(grant) if here else ("the channel can't be checked now", False)


def live(db, scope, member):
    """The grant of this member in the channel of this scope, or None. Never fails: no answer is no grant."""
    try:
        rows = _find(db, "scope=? AND member=?", (scope, member)) if scope and isinstance(member, str) else []
        return next((g for g in rows if not reason(db, g)[0]), None)
    except Exception as error:
        log.warning("Full system access could not be checked: %s", type(error).__name__)
        return None


def counts(db, key):
    """Does what a co-owner gave to others under this grant still count? It ends with the grant, and goes on under the one
    that replaced it. Asked at every use, so it also holds after a restart and before anything was cleaned up. Any thread."""
    try:
        for _ in range(1000):
            cursor = db.execute("SELECT * FROM system_grants WHERE id=?", (key,))
            grant = _row(cursor, row) if (row := cursor.fetchone()) else None
            if not grant or grant["ended"] is None:
                return bool(grant) and not reason(db, grant)[0]
            after = grant["why"] == "replaced" and db.execute("SELECT id FROM system_grants WHERE scope=? AND member=? AND made=? AND id<>?",
                                                              (grant["scope"], grant["member"], grant["ended"], key)).fetchone()
            if not after:
                return False
            key = after[0]
    except Exception as error:
        log.warning("What a co-owner gave could not be checked: %s", type(error).__name__)
    return False


def gone(db, key):
    """Is it over for good? False while only nobody can say, as right after a start of the app."""
    if counts(db, key):
        return False
    cursor = db.execute("SELECT * FROM system_grants WHERE id=?", (key,))
    row = cursor.fetchone()
    return not row or _row(cursor, row)["ended"] is not None or reason(db, _row(cursor, row))[1]


def held(db, room, me, member):
    """The same by the channel's identity and this app's own in it."""
    row = db.execute("SELECT scope FROM system_grants WHERE room=? AND me=? AND member=? AND ended IS NULL", (room, me, member)).fetchone()
    return live(db, row[0], member) if row else None


def for_link(db, link, member):
    """The same for the Gate, which knows the workspace's link. None for an agent of the member."""
    if AGENT.get():
        return None
    row = db.execute("SELECT scope FROM links WHERE token=?", (link,)).fetchone()
    return live(db, row[0], member) if row else None


def _tidy(db):
    """What an ended grant left: its time, which a look that began before the end can note once more, and its mark, when
    it ended with its folder or tag or was replaced. A mark without any grant is from a stop in the middle of giving."""
    folder, marks = _folder(db), {}
    try:
        for entry in os.scandir(os.path.join(folder, "system-live")) if folder else ():
            marks[entry.name] = entry.stat(follow_symlinks=False).st_mtime
    except OSError:
        pass  # none was given yet
    for key in {*_ends, *marks}:
        row = db.execute("SELECT ended FROM system_grants WHERE id=?", (key,)).fetchone()
        if row and row[0] is not None:
            _ends.pop(key, None)
        if key in marks and (row and row[0] is not None or not row and marks[key] < time.time() - 3600):
            unmark(folder, key)


def running(db):
    try:
        _tidy(db)
        return _find(db, "1", ())
    except sqlite3.Error as error:
        log.warning("Full system access could not be read: %s", type(error).__name__)
        return []


def owed(db):
    """Ended ones whose member was not told yet."""
    try:
        cursor = db.execute("SELECT * FROM system_grants WHERE ended IS NOT NULL AND NOT told")
        return [_row(cursor, r) for r in cursor.fetchall()]
    except sqlite3.Error:
        return []


def give(db, *, link, room, me, member, name, channel, workspace, minutes):
    """A new grant with a new id. One that runs ends first."""
    scope, folder = db.execute("SELECT scope,folder FROM links WHERE token=?", (link,)).fetchone()
    now = time.time()
    grant = dict(id=secrets.token_hex(16), scope=scope, room=room, me=me, member=member, name=name, channel=channel, workspace=workspace,
                 link=link, folder=folder or "", made=now, until=now + minutes * 60 if minutes else 0, ended=None, why=None, told=0)
    _tidy(db)
    with db:
        for old in db.execute("UPDATE system_grants SET ended=?,why='replaced',told=1 WHERE scope=? AND member=? AND ended IS NULL RETURNING id",
                              (now, scope, member)).fetchall():
            _ends.pop(old[0], None)
        db.execute("DELETE FROM system_grants WHERE told AND ended<?", (now - 90 * 24 * 3600,))
        if mark := _mark(_folder(db), grant["id"]):  # before the grant is saved: without it there is none
            os.makedirs(os.path.dirname(mark), mode=0o700, exist_ok=True)
            os.close(os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        db.execute(f"INSERT INTO system_grants VALUES({','.join('?' * len(grant))})", tuple(grant.values()))
        note(db, grant["id"], "given", f"until {int(grant['until'])}" if minutes else "until ended")
    return grant


def end(db, key, why):
    """-> True only for the call that ended it. It counts no more from the first line on, whatever the disk says."""
    over.add(key)
    unmark(_folder(db), key)
    with db:
        done = db.execute("UPDATE system_grants SET ended=?,why=? WHERE id=? AND ended IS NULL", (time.time(), why, key)).rowcount
        if done:
            note(db, key, "ended", why)
    over.discard(key)
    _ends.pop(key, None)
    return bool(done)


def links_changed(db):
    """In the transaction that gives a link another folder or takes it out of its channel: what was given there ends for
    good, also if the old folder or the channel comes back a moment later. The watcher closes and tells the rest."""
    try:
        for key, in db.execute("""UPDATE system_grants SET ended=?,why='the workspace has another folder or was removed from the channel'
                WHERE ended IS NULL AND NOT EXISTS(SELECT 1 FROM links l WHERE l.token=link AND l.folder=system_grants.folder
                    AND l.token NOT IN (SELECT token FROM link_off)) RETURNING id""", (time.time(),)).fetchall():
            _ends.pop(key, None)
    except sqlite3.Error as error:  # never stops the change itself: `reason` looks at the folder and the tag as well
        log.warning("Full system access was not looked at: %s", type(error).__name__)


def told(db, key):
    with db:
        db.execute("UPDATE system_grants SET told=1 WHERE id=?", (key,))


def note(db, key, what, detail):
    """Who had it, when, and which orders and terminals. Never what was typed. The same thing again within an hour is one line with
    its number (when there are many lines: the same thing at any time). Each kind has its own limit, so that many small actions
    never push out who had the access, and what was given, taken away or deleted under it (`gave`)."""
    detail = re.sub(r"[^\x20-\x7e\u00a0-\u200a\u2010-\u2027\u202f-\u205f\u2070-\uffff]", " ", str(detail))[:180]
    now, line = time.time(), detail
    many = db.execute("SELECT count(*) FROM system_log WHERE grant_id=? AND what=?", (key, what)).fetchone()[0] >= EACH
    for row, old in db.execute("SELECT rowid,detail FROM system_log WHERE grant_id=? AND what=? AND at>? AND substr(detail,1,?)=?",
                               (key, what, 0 if many else now - 3600, len(detail), detail)).fetchall():
        if again := re.fullmatch(r"(?: \((\d{1,9}) times\))?", old[len(detail):]):
            line = f"{detail} ({int(again[1] or 1) + 1} times)"
            db.execute("DELETE FROM system_log WHERE rowid=?", (row,))
    db.execute("INSERT INTO system_log VALUES(?,?,?,?)", (key, now, what, line))
    db.execute("""DELETE FROM system_log WHERE rowid IN (SELECT rowid FROM system_log WHERE grant_id=? AND what=?
        ORDER BY rowid DESC LIMIT -1 OFFSET ?)""", (key, what, EACH * 5 if what == "gave" else EACH))
    db.execute(f"DELETE FROM system_log WHERE rowid IN (SELECT rowid FROM system_log ORDER BY {KINDS} DESC,rowid DESC LIMIT -1 OFFSET ?)", (LOGGED,))
    log.info("Full system access %s: %s (%s)", key[:8], what, detail)


def order(db, key, channel, number, agent):
    """This message was an order of the holder to this agent when it arrived."""
    with db:
        # A channel that was made again under the same name numbers its jobs anew. In the same one an old order never counts again.
        db.execute("""DELETE FROM system_orders WHERE channel=? AND number=? AND agent=? AND grant_id NOT IN
            (SELECT id FROM system_grants WHERE room=(SELECT room FROM system_grants WHERE id=?))""", (channel, number, agent, key))
        db.execute("INSERT OR IGNORE INTO system_orders VALUES(?,?,?,?)", (key, channel, number, agent))
        db.execute("DELETE FROM system_orders WHERE rowid<=(SELECT max(rowid) FROM system_orders)-?", (LOGGED,))
        note(db, key, "order", f"message {number} in #{channel} to {agent}")


def ordered(db, channel, number, agent, member):
    """Is this message such an order, and does the grant it came under still count?"""
    try:
        cursor = db.execute("""SELECT g.* FROM system_grants g JOIN system_orders o ON o.grant_id=g.id
            WHERE o.channel=? AND o.number=? AND o.agent=? AND g.member=? AND g.ended IS NULL""", (channel, number, agent, member))
        row = cursor.fetchone()
        return bool(row) and not reason(db, _row(cursor, row))[0]
    except Exception as error:
        log.warning("An order could not be checked: %s", type(error).__name__)
        return False


def stopped(db, key, channel, number, agent, result):
    """What the agent's wrapper says of its work on an order whose access ended. Only for an order that there was."""
    if result not in ("stopped", "failed", "mixed", "done") or not db.execute(
            "SELECT 1 FROM system_orders WHERE grant_id=? AND channel=? AND number=? AND agent=?", (key, channel, number, agent)).fetchone():
        return None
    before = unsaved.get((key, number, agent)) or db.execute(
        "SELECT result,at FROM system_stops WHERE grant_id=? AND number=? AND agent=?", (key, number, agent)).fetchone()
    if result == "mixed" and before:  # asked every second whether the owner wants it stopped
        if before[0] == "stopping":
            return "stop"
        if before[0] == "mixed" and before[1] >= time.time() - 60:
            return ""
        # It still runs, so the card stays, also when the agent itself, which has the same key, said something else meanwhile.
        _tell(db, key, number, agent, "mixed")
        return "" if before[0] == "mixed" else "new"
    if before and before[0] == "failed":  # the last word of the guard: the agent can't take it back
        return ""
    _tell(db, key, number, agent, result, "work " + result, f"message {number} in #{channel}, {agent}")
    return "new"


def _tell(db, key, number, agent, result, *noted):
    """Kept in memory as long as the disk takes nothing: the owner's card has to say it anyway."""
    now = time.time()
    for old in [k for k, (_, at) in unsaved.items() if at < now - 24 * 3600]:
        del unsaved[old]
    try:
        with db:
            db.execute("DELETE FROM system_stops WHERE at<?", (now - 24 * 3600,))
            db.execute("INSERT OR REPLACE INTO system_stops VALUES(?,?,?,?,?)", (key, number, agent, result, now))
            if noted:
                note(db, key, *noted)
        unsaved.pop((key, number, agent), None)
    except sqlite3.Error as error:
        unsaved[key, number, agent] = result, now
        log.warning("What became of stopped work could not be saved: %s", type(error).__name__)


def stop_anyway(db, room, me, key, number, agent):
    """The owner's button: the turn is stopped although a request of their own is in it."""
    if not any((s["grant"], s["number"], s["agent"], s["result"]) == (key, number, agent, "mixed") for s in stops(db, room, me)):
        return False
    _tell(db, key, number, agent, "stopping", "stop anyway", f"message {number}, {agent}")
    return True


def stops(db, room, me):
    """The last hour of these, for the owner's card."""
    try:
        now = time.time()
        cursor = db.execute("""SELECT s.grant_id AS grant,g.member,g.name,s.agent,s.number,s.result,s.at
            FROM system_stops s JOIN system_grants g ON g.id=s.grant_id WHERE g.room=? AND g.me=? AND s.at>?""", (room, me, now - 3600))
        rows = [r for r in (_row(cursor, r) for r in cursor.fetchall()) if (r["grant"], r["number"], r["agent"]) not in unsaved]
        for (key, number, agent), (result, at) in list(unsaved.items()):
            who = db.execute("SELECT member,name FROM system_grants WHERE id=? AND room=? AND me=?", (key, room, me)).fetchone()
            if who and at > now - 3600:
                rows.append(dict(grant=key, member=who[0], name=who[1], agent=agent, number=number, result=result, at=at))
        for row in rows:
            if row["result"] == "stopping" and row["at"] < now - 60:
                row["result"] = "failed"
        rows.sort(key=lambda r: (r["result"] == "mixed", r["at"]), reverse=True)  # what waits for the owner is never pushed out
        return rows[:max(20, sum(r["result"] == "mixed" for r in rows))]
    except sqlite3.Error:
        return []


def shown(grant):
    return {"id": grant["id"], "until": int(grant["until"])} if grant else None
