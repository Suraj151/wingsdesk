"""Workspace owner decisions. Only authenticated transport adapters supply member IDs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import functools
import contextvars
import copy
import asyncio
import bisect
import difflib
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
import stat
import subprocess
import threading
import time
import uuid

from . import changes, find, search_rg, system_access, workspace_files, workspace_status, workspaces
from .changes import ChangesError
from .workspace_files import MAX, PRIVATE, Tree, check, git_state, identity, parts, version
from wingsdesk.sharing.safe_db import make_tables


def _glob(pattern):
    """One glob as a regex, as in VS Code: ** for any folders, * and ? inside one name, [abc], {a,b}; a name without /
    matches anywhere, and a folder matches everything in it."""
    pattern = pattern.strip().replace("\\", "/").removeprefix("./").strip("/")
    if "/" not in pattern and pattern != "**":
        pattern = "**/" + pattern
    segs, out = pattern.split("/"), []
    for i, seg in enumerate(segs):
        last = i == len(segs) - 1
        if seg == "**":
            out.append(".*" if last else "(?:[^/]*/)*")
            continue
        rx, j = "", 0
        while j < len(seg):
            ch = seg[j]
            if ch == "*":
                rx += "[^/]*"
            elif ch == "?":
                rx += "[^/]"
            elif ch == "[" and "]" in seg[j + 2:]:
                k = seg.index("]", j + 2)
                body = seg[j + 1:k].replace("\\", "\\\\")
                rx += "[" + ("^" + body[1:] if body[0] in "!^" else body) + "]"
                j = k
            elif ch == "{" and "}" in seg[j:]:
                k = seg.index("}", j)
                rx += "(?:" + "|".join(re.escape(a).replace(r"\*", "[^/]*").replace(r"\?", "[^/]") for a in seg[j + 1:k].split(",")) + ")"
                j = k
            else:
                rx += re.escape(ch)
            j += 1
        out.append(rx + ("" if last else "/"))
    return "".join(out) + "(?:/.*)?"


def globs(text):
    """A test for a path from comma-separated globs (see _glob), or None when there are none."""
    check(isinstance(text, str) and len(text) <= 1000, "Files to include or exclude: too long.")
    items = [g.strip() for g in re.split(r",(?![^{]*\})", text) if g.strip()]  # not the commas inside {a,b}
    check(len(items) <= 50, "Files to include or exclude: at most 50 patterns.")
    if not items:
        return None
    matcher = re.compile("|".join("(?:" + _glob(g) + ")" for g in items))
    return lambda path: matcher.fullmatch(path) is not None

log = logging.getLogger(__name__)
FLAGS = ("read", "create", "modify", "delete")
VERSIONS, SAME = 60, 300  # earlier texts kept for a file; seconds in which one writer's work is one version
RECENT, KEPT = 10, 200  # changes shown, and decided ones remembered
DEFAULT = dict.fromkeys(FLAGS, False) | dict(review="before", exceptions=[], revision="")
REMOVED = "Access removed from #"  # the one wording for an untagged link, everywhere: + the channel's name


def removed_text(channel):
    return REMOVED + (channel or "this channel")


def scope_channel(scope):
    """The channel of a link's scope, for the sentence. Without waiting for anybody."""
    kind, _, rest = (scope or "").partition(":")
    if kind == "local":
        return rest
    if kind == "guest":
        return rest.rsplit(":", 2)[0]
    if kind == "host":
        from . import state
        return next((c for c, room in (state.sharing.rooms if state.sharing else {}).items() if room == rest), "")
    return ""


def off_link(data_dir, token):
    """Whether this link was untagged from its channel (workspaces.is_off): it gives nobody anything."""
    if not isinstance(token, str):
        return False
    with closing(workspaces.database(Path(data_dir))) as db:
        return workspaces.is_off(token, db=db)


def off_workspace(data_dir, workspace):
    """The same for the link of a channel's workspace ID, which the channel's list no longer shows."""
    with closing(workspaces.database(Path(data_dir))) as db:
        return any(workspaces.is_off(t, db=db) for t, in db.execute("SELECT token FROM links WHERE workspace=?", (workspace,)))


def uid():
    return uuid.uuid4().hex


def display(item):
    old, new = item["old"], item["new"]
    path = item["path"]
    if isinstance(old, dict) or isinstance(new, dict):
        from .workspace_files import payload
        import hashlib
        def summary(value):
            if value is None:
                return "missing"
            raw = payload(value)
            return f"{len(raw)} bytes, SHA-256 {hashlib.sha256(raw).hexdigest()}"
        return dict(path=path, status="added" if old is None else "modified", binary=True, edits=[],
                    diff=f"Before: {summary(old)}\nAfter: {summary(new)}", additions=0, deletions=0)
    # Full context. Avoid quadratic matching for repeated lines in generated files.
    a, b = [(text or "").splitlines(True) for text in (old, new)]
    lines = difflib.unified_diff(a, b, "a/" + path, "b/" + path, n=max(len(a), len(b)))
    diff = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
    edits, _ = changes._review(diff)
    op = "added" if old is None else "deleted" if new is None else "modified"
    return dict(path=path, status=op, binary=False, edits=edits, diff=diff,
                additions=sum(e["added"] for e in edits), deletions=sum(e["removed"] for e in edits))


def usable(path):
    try:
        return bool(parts(path))
    except ChangesError:
        return False


def selection(paths):
    check(isinstance(paths, list) and all(isinstance(p, str) for p in paths)
          and len(set(paths)) == len(paths))
    return set(paths)


def search_lines(text, locate, most=50):
    """The lines of one file with their matches, as VS Code lists them: every match of a line is marked (`ranges`, in
    UTF-16 units as the page counts; `at`/`size` is the first one). A regex with \\n (locate.crosses) is matched against
    the whole file, as ripgrep's multiline mode, and shows on the line where it starts, marked to that line's end; one
    that starts with a line break is marked from the start of the next line, as VS Code shows it."""
    lines = text.replace("\r\n", "\n").split("\n")
    spans = {}
    if locate.crosses:
        starts, at = [], 0
        for line in lines:
            starts.append(at)
            at += len(line) + 1
        for begin, end in locate.every("\n".join(lines)):
            n = bisect.bisect_right(starts, begin) - 1
            if begin - starts[n] == len(lines[n]) and n + 1 < len(lines) and end > begin + 1:
                n += 1  # it starts with a line break: marked from the start of the next line, as VS Code shows it
            col = max(0, begin - starts[n])
            spans.setdefault(n, []).append((col, max(col, min(end - starts[n], len(lines[n])))))
            if len(spans) > most:
                break
    units = lambda part: len(part.encode("utf-16-le")) // 2  # the page counts as JavaScript does (find._hit)
    rows = []
    for n, line in enumerate(lines):
        found = spans.get(n, []) if locate.crosses else locate.every(line)
        if not found:
            continue
        start = max(0, found[0][0] - 60)
        shown = line[start:start + 200]
        ranges = [[units(line[start:a]), units(line[start:min(b, start + 200)])] for a, b in found if a < start + 200][:200]
        rows.append(dict(line=n + 1, text=shown, at=ranges[0][0], size=ranges[0][1] - ranges[0][0], ranges=ranges))
        if len(rows) >= most:
            break
    return rows


def covers(grant, other):
    """Does `grant` allow everything that `other` does?"""
    order = ("before", "end", "full")
    return (all(grant[k] or not other[k] for k in FLAGS) and order.index(grant["review"]) >= order.index(other["review"])
            and set(other["exceptions"]) <= set(grant["exceptions"]))


class Gate:
    def __init__(self, data_dir):
        self.data = Path(data_dir).resolve()
        self.lists = {}  # the entries of folders, for as long as nothing changes in them
        self.marks = workspace_status.Marks()  # what Git says changed
        self.flight_lock, self.flights, self.generation = threading.Lock(), {}, {}
        self.slots = threading.BoundedSemaphore(self.RUNS)
        self.files_seen, self.file_lock = {}, threading.Lock()  # shared_file: (when, allowed) per file and its .gitignore
        # Bulkhead: searches, Go to file and the # list run in their own few threads (made when first needed), so a crowd
        # asking the same search (waiting for one shared run, see once) never takes the threads every other call needs.
        self.reads = ThreadPoolExecutor(max_workers=self.READERS, thread_name_prefix="wd-read")
        with closing(workspaces.database(self.data)) as db:
            make_tables(db, """
            CREATE TABLE IF NOT EXISTS gate_records(
                link TEXT, root TEXT, kind TEXT, member TEXT, id TEXT PRIMARY KEY, data TEXT);
            CREATE INDEX IF NOT EXISTS gate_lookup ON gate_records(link,root,kind,member);
            CREATE TABLE IF NOT EXISTS gate_left(id TEXT PRIMARY KEY, link TEXT, kind TEXT, member TEXT);
            DROP TRIGGER IF EXISTS gate_relink;
            CREATE TRIGGER IF NOT EXISTS gate_folder AFTER UPDATE OF folder ON links WHEN NEW.folder IS NOT OLD.folder BEGIN
                INSERT OR IGNORE INTO gate_left SELECT id,link,kind,member FROM gate_records WHERE link=OLD.token AND kind IN ('grant','pending');
                DELETE FROM gate_records WHERE link=OLD.token; END;
            CREATE TRIGGER IF NOT EXISTS gate_unlink AFTER DELETE ON links
                BEGIN DELETE FROM gate_records WHERE link=OLD.token; END;
            CREATE TRIGGER IF NOT EXISTS gate_unlink_left AFTER DELETE ON links BEGIN DELETE FROM gate_left WHERE link=OLD.token; END;
            -- Why a permission in gate_left ended: a row here = the link was untagged from its channel (link_off, written by
            -- workspaces.set_off before end_grants), not a folder move. Kept as history; `told` once the member knows.
            CREATE TABLE IF NOT EXISTS link_off(token TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS gate_untagged(id TEXT PRIMARY KEY, link TEXT, member TEXT, told INTEGER NOT NULL DEFAULT 0);
            CREATE TRIGGER IF NOT EXISTS gate_untag_reason AFTER INSERT ON link_off BEGIN
                INSERT OR IGNORE INTO gate_untagged(id,link,member) SELECT id,link,member FROM gate_records
                WHERE link=NEW.token AND kind IN ('grant','pending'); END;
            CREATE TRIGGER IF NOT EXISTS gate_unlink_untagged AFTER DELETE ON links BEGIN DELETE FROM gate_untagged WHERE link=OLD.token; END;
            CREATE TABLE IF NOT EXISTS gate_done(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS file_versions(id TEXT PRIMARY KEY, link TEXT, root TEXT, path TEXT, at REAL, who TEXT, text TEXT);
            CREATE INDEX IF NOT EXISTS file_versions_path ON file_versions(link,root,path,at);
            CREATE TABLE IF NOT EXISTS file_feedback(id TEXT PRIMARY KEY, link TEXT, root TEXT, path TEXT, at REAL, data TEXT);
            CREATE INDEX IF NOT EXISTS file_feedback_path ON file_feedback(link,root,path,at);
            CREATE TRIGGER IF NOT EXISTS gate_unlink_files AFTER DELETE ON links BEGIN
                DELETE FROM file_versions WHERE link=OLD.token;
                DELETE FROM file_feedback WHERE link=OLD.token; END;
            CREATE TABLE IF NOT EXISTS file_marks(link TEXT, path TEXT, PRIMARY KEY(link, path));
            CREATE TRIGGER IF NOT EXISTS gate_unlink_marks AFTER DELETE ON links BEGIN DELETE FROM file_marks WHERE link=OLD.token; END;
            """)
            with db:  # changes decided in an older version
                db.execute("""UPDATE gate_records SET kind='closed' WHERE kind='history' AND NOT EXISTS
                    (SELECT 1 FROM json_each(gate_records.data,'$.files') WHERE json_extract(value,'$.closed') IS NULL)""")
        self.recover()

    def recover(self):
        """A change the app was killed in is taken back: all of its files are the old ones again."""
        for note in self.data.glob("gate-*.json"):
            try:
                with closing(workspaces.database(self.data)) as db, db:
                    db.execute("BEGIN IMMEDIATE")  # whoever is still writing holds this
                    if not note.exists():
                        continue
                    if not db.execute("DELETE FROM gate_done WHERE id=?", (note.stem[5:],)).rowcount:
                        plan = json.loads(note.read_text())
                        tree = Tree(Path(plan["root"]), [f["path"] for f in plan["files"]])
                        if tree.node == plan["node"]:
                            for f in plan["files"]:
                                tree.tidy(f["path"], f.get("tmp"), (f["old"], f["new"]))
                                text, stamp = tree.snapshot(f["path"], transfer=True)
                                if text == f["new"] != f["old"]:
                                    restored = tree.replace(f["path"], stamp, f["old"], f["mode"])
                                    if plan.get("scope"):
                                        Transaction(db, plan["scope"], tree, self.data).restamp(f, restored)
                            for f in plan["files"]:
                                tree.remove_empty(dict.fromkeys(f.get("made", [])))
                    note.unlink()
            except json.JSONDecodeError:
                note.unlink()  # killed while noting it down: nothing was written yet
            except (OSError, KeyError, ValueError, ChangesError) as error:
                log.warning("An interrupted change could not be taken back: %s", type(error).__name__)

    @contextmanager
    def session(self, link, member=None, write=True):
        """One look at a link with the rights of `member` (None: the folder's own person). `write`: the session may change
        records or files; such sessions run one at a time (BEGIN IMMEDIATE). A read (`write=False`) takes no write lock, so a
        slow Git or a large folder never holds up a grant, a save or a tag in any channel: its lock ends right after the
        link and the folder are looked up (the rights inside it are read in short queries), and before its answer leaves,
        `_recheck` makes sure the access it started with is still the same (folder, tag, every grant that counted)."""
        check(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "Workspace access unavailable", 403)
        check(isinstance(link, str) and (member is None or
              isinstance(member, str) and 0 < len(member) <= 128 and member.isprintable()))
        begin = "BEGIN IMMEDIATE" if write else "BEGIN"
        try:
            with closing(workspaces.database(self.data)) as db, db:
                # Serializes relink, revoke, review and apply across app threads.
                db.execute(begin)
                row = db.execute("SELECT folder,scope FROM links WHERE token=?", (link,)).fetchone()
                check(row and row[0], "Workspace unavailable", 409)
                # Untagged from its channel: its history stays, but nobody gets in through this link, the owner and the
                # owner's agents neither (#4047: their rights hold where the workspace is tagged). The one check for all.
                check(not workspaces.is_off(link, db=db), removed_text(scope_channel(row[1])), 403)
                root = Path(row[0])
                check(root.resolve(strict=True) == root and root.is_dir() and root != Path("/")
                      and root != self.data and self.data not in root.parents and root not in self.data.parents,
                      "Choose a project separate from private app data", 403)
                tree = Tree(root, [])
                scope = (link, json.dumps([str(root), tree.node]))
                tx = Transaction(db, scope, tree, self.data)
                tx.ticket = (row[0], self.epoch(db, link), None)
                if write:
                    db.execute("SAVEPOINT board_change")
                else:  # no lock while Git and the disk are read; each later query is short, and recheck ends it
                    db.commit()
                try:
                    yield tx
                    db.commit()
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK TO board_change")
                    else:
                        db.execute(begin)
                    tx.rollback()
                    db.commit()
                    # Never commit pending decisions or review rows on a failed write.
                    if tx.note:
                        tx.note.unlink(missing_ok=True)
                    raise
                tx.settled()
                if tx.written:  # a file was written here: Git's marks are asked again, and searches run again
                    self.changed_folder(tree.root)
                    self.marks.forget(tree.root)
                if not write:  # what was read leaves only if the access it was read with still holds
                    self._recheck(db, link, tx.ticket)
        except PermissionError as exc:
            raise ChangesError(409, "WingsDesk may not open or write this in the owner’s folder. The owner can check the folder’s permissions.") from exc
        except (OSError, UnicodeError, sqlite3.Error, subprocess.SubprocessError, RuntimeError) as exc:
            raise ChangesError(409, "Workspace or file unavailable. Refresh and try again.") from exc

    def reading(self, link, member=None):
        return self.session(link, member, write=False)

    @staticmethod
    def epoch(db, link):
        """workspaces.epoch: changes at every untag and tag (workspaces.set_off, the one writer)."""
        return workspaces.epoch(link, db=db)

    CHANGED = "Access changed while this was read. Refresh and try again."

    def _recheck(self, db, link, ticket):
        """Refuses when the folder, the tag (workspaces.epoch: every untag and tag counts, so untag + tag again is a change too)
        or a grant that counted (each grant has its own revision: revoke + the same grant again is a change too) is not
        the one the read started with."""
        db.execute("BEGIN")
        try:
            same, row = self._same(db, link, ticket)
        finally:
            db.commit()
        self._refuse(db, link, same, row)

    def _same(self, db, link, ticket):
        """(whether the access of `ticket` still holds, the link's row). Queries only: the caller holds the transaction."""
        folder, epoch, seen = ticket
        row = db.execute("SELECT folder,scope FROM links WHERE token=?", (link,)).fetchone()
        same = bool(row) and row[0] == folder and not workspaces.is_off(link, db=db) and self.epoch(db, link) == epoch
        if same and seen is not None:
            tx = Transaction(db, (link, json.dumps([str(Path(folder)), seen[3]])), None, self.data)
            same = tx.generations(seen[0], seen[1]) == seen[2]
        return same, row

    def _refuse(self, db, link, same, row):
        if not same:
            if row and workspaces.is_off(link, db=db):
                raise ChangesError(403, removed_text(scope_channel(row[1])))
            raise ChangesError(403, self.CHANGED)

    def recheck(self, link, ticket):
        """For a read that goes on after its session (find, names, search, changes): call it before the answer leaves."""
        try:
            with closing(workspaces.database(self.data)) as db:
                self._recheck(db, link, ticket)
        except sqlite3.Error as exc:
            raise ChangesError(409, "Workspace or file unavailable. Refresh and try again.") from exc

    def grant(self, link, member, rights, ack_full=False, by=None):
        """`by`: the Full system access of the co-owner who gives it. It counts as long as that one does (Transaction.given).
        What the owner gave stays underneath (kind `under`), or stays in force when it allows all of this already."""
        check(member and isinstance(rights, dict) and set(rights) <= set(FLAGS) | {"review", "exceptions"})
        check(all(type(rights.get(k, False)) is bool for k in FLAGS))
        grant = DEFAULT | rights | dict(member=member, revision=uid())
        mode = grant["review"]
        check(mode in ("before", "end", "full"))
        if mode == "full":
            check(ack_full is True, "Confirm the Full access warning first", 403)
            grant.update(dict.fromkeys(FLAGS, True))
        check(mode != "end" or not all(grant[k] for k in FLAGS), "Choose Full access and confirm the warning", 403)
        check(len(selection(grant["exceptions"])) <= 50)
        for path in grant["exceptions"]:
            parts(path)
            check(not any(c in path for c in "*?[]"), "Use exact file names")
        with self.session(link, member) as tx:
            under = None
            if by:
                check(system_access.counts(tx.db, by), "The access to decide this ended meanwhile.", 403)
                grant["by"] = by
                under = tx.owners(member)
                if under and covers(under, grant):
                    return under | {"dropped": tx.unlend(member)}
            dropped = tx.clear(member)
            if under:
                tx.save("under", under["revision"], under)
            tx.save("grant", grant["revision"], grant)
        return grant | {"dropped": dropped}

    def unlend(self, link, member):
        """A co-owner takes back what a co-owner gave. -> what the owner gave, if there is something"""
        check(member)
        with self.session(link, member) as tx:
            return (tx.owners(member) or {}) | {"dropped": tx.unlend(member)}

    def lent(self, key):
        """The Full system access `key` ended, and with it every permission its holder gave. Without a look at the folders:
        one may be gone. -> [dict(scope, workspace, link, member, rights: what the owner gave or None, dropped)]"""
        ended = []
        with closing(workspaces.database(self.data)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for link, root, member, by in db.execute("SELECT link,root,member,json_extract(data,'$.by') FROM gate_records WHERE kind='grant' "
                                                     "AND json_extract(data,'$.by') IS NOT NULL").fetchall():
                if by != key and not system_access.gone(db, by) or system_access.counts(db, by):
                    continue
                tx = Transaction(db, (link, root), None, self.data)
                rights, dropped = tx.owners(member), tx.unlend(member)
                row = db.execute("SELECT scope,workspace FROM links WHERE token=?", (link,)).fetchone()
                if row:
                    ended.append(dict(scope=row[0], workspace=row[1], link=link, member=member, rights=rights, dropped=dropped))
        return ended

    def revoke(self, link, member):
        check(member)
        with self.session(link, member) as tx:
            return {"ok": True, "dropped": tx.clear(member)}

    def allowed(self, link, member):
        with self.untagged_none():
            with self.reading(link, member) as tx:
                return tx.rights(member)
        return dict(DEFAULT)

    @contextmanager
    def untagged_none(self):
        """For lookups that say what is allowed: an untagged link allows nothing, for anybody, instead of failing.
        Use as `with self.untagged_none(): ... return`, then return the empty answer after the block."""
        try:
            yield
        except ChangesError as error:
            if not str(error).startswith(REMOVED):
                raise

    PAGE, PAGE_BYTES = 5000, 1_500_000  # entries and characters of names in one answer: it has to fit into one message
    FIND, FOUND, NAMES = 6, 200, 20000  # seconds and names of one search for a file name; names for the # list

    def files(self, link, member, folder="", limit=((), ()), after=""):
        """The entries of one folder (not of the folders in it), as rows. For more than one page see `folders`."""
        got = self.folders(link, member, [dict(folder=folder, after=after)], limit)[0]
        if "error" in got:
            raise ChangesError(got["status"], got["error"])
        return got["rows"]

    def folders(self, link, member, asked, limit=((), ())):
        """For each {folder, after, known}: {folder, tag, rows, more} or {folder, tag, same: True} or {folder, error, status}.
        `rows`: [{path, size, status?}] for files and [{path, folder: True, changed?}] for folders, folders first; a deleted file
        (still in Git) as {path, size: 0, status: "deleted"}. `more`: give it as `after` for the next page. `pending`: Git is
        still reading what changed; ask again soon for the marks. Only folders that may be shared are listed."""
        check(isinstance(asked, list) and 0 < len(asked) <= 200 and all(isinstance(a, dict) for a in asked))
        out = []
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree, exceptions, ticket = tx.tree.browse(member), tuple(tx.tree.exceptions), tx.ticket
            try:
                top = git_state(tree.root)
                rules = json.dumps(top)  # Git's own notes: what it ignores can change with them
            except (OSError, subprocess.SubprocessError):
                top, rules = None, ""
            plain = bool(top and not top[0])
            repositories = {}
            shared = set()
            if len(asked) > 1:
                names = [a.get("folder") or "" for a in asked]
                try:
                    shared = tree.shared_folders(
                        [name for name in names if isinstance(name, str) and len(name) <= 1024], plain=plain)
                except (ChangesError, OSError):
                    pass  # one bad name makes Git refuse all of them: each is asked alone below
            for a in asked:
                folder = a.get("folder") or ""
                try:
                    check(isinstance(folder, str) and len(folder) <= 1024)
                    # Asked alone when the answer was no: then the reason is said too.
                    check(folder in shared or tree.shared_folder(folder, plain=plain), "This folder is not shared.", 403)
                    scanned = tree.scan(folder)
                    key = (*tx.scope, folder, exceptions, tree.owner_view)
                    known = self.lists.get(key)
                    mark = scanned[2], rules, tree.ignore_files(folder, repositories)
                    if not known or known[0] != mark:
                        if known and known[0][0] != mark[0]:
                            self.marks.forget(tree.root)  # something changed here: Git is asked again
                        known = mark, tree.rows(scanned, plain=plain)
                        self.lists.pop(key, None)
                        self.lists[key] = known
                        while len(self.lists) > 400:
                            self.lists.pop(next(iter(self.lists)))
                    out.append((a, folder, known))
                except ChangesError as error:
                    out.append(dict(folder=folder, error=str(error), status=error.status))
                except FileNotFoundError:  # NoFolder as well: it is not there (any more)
                    out.append(dict(folder=folder, error="This folder is not there any more.", status=404))
                except NotADirectoryError:
                    out.append(dict(folder=folder, error="This is not a folder.", status=409))
                except OSError:  # no permission for this folder on the owner's computer: the others still come
                    out.append(dict(folder=folder, error="WingsDesk may not read this folder on the owner’s computer.", status=409))
        state = None
        result = []
        for item in out:
            if isinstance(item, dict):
                result.append(item)
                continue
            a, folder, ((mark, *_), rows) = item
            if state is None:
                state = self.git_marks(tree, top)
            result.append(self.page(tree, folder, mark, rows, state(folder), a))
        if result and state is not None:
            self.recheck(link, ticket)  # Git's marks came after the session: the access must still be the same
        return result

    def git_marks(self, tree, top):
        """folder -> (Result or None, busy). The workspace's own repository is asked once for all of its folders."""
        root = str(tree.root)

        def marks(folder):
            base = workspace_status.repository(root, folder)
            if not base:
                return self.marks.get(root, "", ".", top)
            inner = folder[len(base) + 1:] if folder != base else "."
            try:
                fresh = tree.scan(folder)[2] if folder else None
            except (OSError, ChangesError):
                fresh = None
            return self.marks.get(root, base, inner, fresh)
        return marks

    def page(self, tree, folder, mark, rows, marks, asked):
        result, busy = marks
        prefix = folder + "/" if folder else ""
        seen = {r["path"] for r in rows}
        gone = []
        if result:
            new = result.new(folder)
            got = []
            for r in rows:
                r = dict(r)
                if r.get("folder"):
                    if new or r["path"] in result.inside or r["path"] in result.files:  # a submodule with changes is one entry for Git
                        r["changed"] = True
                elif status := "added" if new else result.files.get(r["path"]):
                    r["status"] = "added" if status == "untracked" else status
                got.append(r)
            rows = got
            gone = sorted(p for p, s in result.files.items() if s == "deleted" and p.startswith(prefix)
                          and "/" not in p[len(prefix):] and p not in seen and usable(p))
            gone = [dict(path=p, size=0, status="deleted") for p in gone if p in tree.allowed(gone)] if gone else []
        tag = version(json.dumps([mark.hex(), rows, gone, busy]))
        repo_path, repo_kind = workspace_status.holder(str(tree.root), folder)
        base = dict(folder=folder, tag=tag, repo_path=repo_path, repo_kind=repo_kind, **({"pending": True} if busy else {}))
        if asked.get("known") == tag:
            return dict(base, same=True)
        after = asked.get("after") or ""
        check(isinstance(after, str) and len(after) <= 1100)
        start = 0
        if after:
            kind, _, name = after.partition(":")
            order = lambda r: (not r.get("folder"), r["path"])
            here = (kind == "f", name)
            start = next((i for i, r in enumerate(rows) if order(r) > here), len(rows))
        rows = rows + gone if not after else rows
        shown, size = [], 0
        for r in rows[start:]:
            size += len(r["path"]) + 40
            if len(shown) >= self.PAGE or size > self.PAGE_BYTES:
                break
            shown.append(r)
        more = ""
        if start + len(shown) < len(rows):
            last = shown[-1]
            more = ("f:" if not last.get("folder") else "d:") + last["path"]
        return dict(base, rows=shown, more=more)

    def changed(self, link, member, known="", limit=((), ()), repo="", *, force=False, verify=False):
        """Every changed file Git knows of in one repository, for the list under the tree: {tag, repo_path, repo_kind, files, cut,
        pending} or {tag, same}. `repo`: any folder; the repository that holds it answers (a submodule for itself), the workspace's
        own one if that folder is gone or not shared. Rows are {path, status, staged?, unstaged?}, with a status for what is staged
        and for what is not. Only Git repository boundaries remain folder rows."""
        check(isinstance(repo, str) and len(repo) <= 1024)
        with self.reading(link, member) as tx:
            rights = tx.rights(member, limit)
            check(rights["read"], "Read access required", 403)
            tree, ticket = tx.tree.browse(member), tx.ticket
        base, repo_kind = self.repository(tree, repo)
        try:
            fresh = git_state(tree.root / base)
        except (OSError, subprocess.SubprocessError):
            fresh = None
        if force:
            self.marks.forget(tree.root)
        if verify:
            result = workspace_status.Result(workspace_status.read(str(tree.root), base, ".", True))
            busy = False
        else:
            result, busy = self.marks.get(str(tree.root), base, ".", fresh, expand=True)
        rows, cut = [], False
        if result:
            cut = result.clipped
            for path, (staged, unstaged) in sorted(result.sides.items()):
                # Staged as new and deleted since: Git has nothing to compare, but it is still staged.
                status = result.found.get(path, "deleted")
                if len(rows) >= workspace_status.LIMIT:
                    cut = True
                    break
                where = os.path.join(tree.root, path.rstrip("/"))
                if status != "deleted" and os.path.islink(where):
                    continue  # a link is never followed, nor listed
                folder = path.endswith("/") or status != "deleted" and os.path.isdir(where)
                row = dict(path=path.rstrip("/"), status="added" if status == "untracked" else status)
                if staged:
                    row["staged"] = staged
                if unstaged:
                    row["unstaged"] = unstaged
                if folder:
                    row["folder"] = True
                    if workspace_status.repository(str(tree.root), row["path"]) == row["path"]:
                        row["repo"] = workspace_status.holder(str(tree.root), row["path"])[1]
                rows.append(row)
            files = [r["path"] for r in rows if not r.get("folder") and usable(r["path"])]
            allowed = tree.allowed(files) if files else set()
            rows = [r for r in rows if (r["path"] in allowed if not r.get("folder") else usable(r["path"]) and not tree.hidden(r["path"], True))]
            folders = [r["path"] for r in rows if r.get("folder")]
            if tree.owner_view:
                self._mark_ignored(tree, rows)
            else:
                denied = workspace_files.ignored(tree.root, folders) if folders else set()
                rows = [r for r in rows if r["path"] not in denied]
        # Git's own numbers, as `git status` gives them, for the owner only: what is hidden here (ignore rules, names that look
        # like keys, links) is counted but never named. Members get only what they may see.
        totals = None
        if result and member is None:
            totals = dict(staged=sum(1 for s, _ in result.sides.values() if s), unstaged=sum(1 for _, u in result.sides.values() if u),
                          changed=len(result.sides))
        ready = bool(result and result.git and fresh and not busy)
        local = member is None and ready
        index = member is not None and ready and rights["modify"] and rights["review"] in ("end", "full")
        # git_state includes index timestamps for cache invalidation. For a
        # click only the actual staged diff and HEAD must match the list.
        state = [link, str(tree.root), tree.node, fresh[0], result.index_changes, result.stamps, rights["revision"]] if local or index else None
        tag = version(json.dumps([base, rows, cut, busy, state, totals]))
        self.recheck(link, ticket)  # access taken back (or taken and given again) meanwhile: nothing leaves
        if known == tag:
            return dict(tag=tag, same=True)
        return dict(tag=tag, repo_path=base, repo_kind=repo_kind, files=rows, cut=cut, **({"totals": totals} if totals else {}), **({"git": True} if local else {"index": True} if index else {}), **({"pending": True} if busy else {}))

    def changed_files(self, link, member, folder="", limit=((), ())):
        """Every changed file of the copy that this member may see, for an agent: {changes: [{path, status, staged?, unstaged?}],
        cut, git}. Git is asked now, not the marks of the tree. A repository inside (a submodule) is listed with its own
        files. `folder` narrows it to the files in that folder."""
        check(isinstance(folder, str) and len(folder) <= 1024)
        folder = folder.strip().strip("/")
        if folder:
            parts(folder)
        with self.reading(link, member) as tx:  # the access every repository below is read with
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            ticket = tx.ticket
        rows, cut, git, seen, todo = [], False, False, set(), [(folder, None)]
        while todo and len(seen) < 50:
            repo, outer = todo.pop(0)
            got = self.changed(link, member, limit=limit, repo=repo, verify=True)
            inner = [r for r in got["files"] if not r.get("repo")] if got["repo_path"] not in seen else []
            if outer and (got["repo_path"] != outer["path"] or not inner):
                rows.append(outer)  # only its commit moved, or its insides may not be shown: the folder itself
            if got["repo_path"] in seen:
                continue
            seen.add(got["repo_path"])
            git = git or bool(got["files"]) or self.has_git(link, member, got["repo_path"], limit)
            cut |= got["cut"]
            for row in got["files"]:
                if row.get("repo"):
                    todo.append((row["path"], row))  # a repository inside: its own files are listed instead
                else:
                    rows.append(row)
        cut |= bool(todo)
        inside = lambda p: not folder or p == folder or p.startswith(folder + "/")
        out = {}
        for row in rows:
            if inside(row["path"]):
                out[row["path"]] = {k: row[k] for k in ("path", "status", "staged", "unstaged", "folder") if k in row}
        self.recheck(link, ticket)  # access taken back (or taken and given again) meanwhile: nothing leaves
        return dict(changes=sorted(out.values(), key=lambda r: r["path"]), cut=cut, git=git)

    def has_git(self, link, member, base, limit=((), ())):
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            return os.path.lexists(os.path.join(tx.tree.root, base, ".git"))

    @staticmethod
    def repository(tree, folder):
        """(repo_path, repo_kind) of the repository that holds this folder, if it may be shown. Links are never followed."""
        try:
            base = workspace_status.repository(str(tree.root), folder) if folder and usable(folder) else ""
            if base and (tree.root / base).resolve() == tree.root / base and tree.shared_folder(base):
                return workspace_status.holder(str(tree.root), base)
        except (OSError, ChangesError, subprocess.SubprocessError):
            pass
        return "", "main"

    def shared(self, link, member, paths, limit=((), ()), present=False):
        """Which of these files this member may see now. `present`: only files that are there."""
        with self.untagged_none():
            with self.reading(link, member) as tx:
                if not tx.rights(member, limit)["read"]:
                    return set()
                good = [p for p in dict.fromkeys(paths) if isinstance(p, str) and usable(p)]
                allowed = tx.tree.browse(member).allowed(good) if good else set()
                return {p for p in allowed if self.there(tx.tree, p)} if present else allowed
        return set()

    def known_paths(self, link):
        """Files with earlier texts, a discussion, or a tag in the chat: those a mark in the chat can be about."""
        with closing(workspaces.database(self.data)) as db:
            return {r[0] for r in db.execute("""SELECT path FROM file_versions WHERE link=? UNION SELECT path FROM file_feedback WHERE link=?
                                                UNION SELECT path FROM file_marks WHERE link=?""", (link, link, link))}

    def tagged(self, link, path):
        """A tag of this file's discussion was made: its mark can be found again later."""
        with closing(workspaces.database(self.data)) as db, db:
            db.execute("INSERT OR IGNORE INTO file_marks VALUES(?,?)", (link, path))

    RUNS = 2  # reads of whole folders at once

    READERS = 12  # threads for whole-folder reads (made when needed): RUNS of them run, the others wait for a shared run

    async def offload(self, fn, *args):
        """Like asyncio.to_thread, for search, find and names: in the read threads (self.reads), not the loop's own."""
        return await asyncio.get_running_loop().run_in_executor(self.reads, contextvars.copy_context().run, functools.partial(fn, *args))

    def once(self, tree, key, work):
        """One run of the same search, find or name list of the same folder, shared by everybody who asks for it while it
        runs (single flight); at most RUNS run at once, so the owner's own window keeps its turn. Only people who see
        exactly the same files share a run: the key has the folder, its node, the files opened for them by name
        (tree.exceptions, the only part of tree.allowed that differs per person) and every option, so a shared answer is
        the one each would get alone, with the same counts and cut. Nothing is kept after the run: a file written by
        another program counts at once. A change written through the gate starts a new generation of the folder, so
        a run begun before it is not joined. Each caller checks its own rights again afterwards."""
        root = str(tree.root)
        with self.flight_lock:
            key = (root, tree.owner_view, repr(tree.node), tuple(sorted(tree.exceptions or ())), self.generation.get(root, 0), *key)
            flight, first = self.flights.get(key), False
            if flight is None:
                flight, first = self.flights.setdefault(key, [threading.Event(), None, None]), True
        if not first:
            flight[0].wait()
            if flight[2] is not None:
                raise flight[2]
            return copy.deepcopy(flight[1])
        try:
            with self.slots:
                flight[1] = work()
            return copy.deepcopy(flight[1])
        except BaseException as error:
            flight[2] = error
            raise
        finally:
            with self.flight_lock:
                self.flights.pop(key, None)
            flight[0].set()

    def changed_folder(self, root):
        """Something was written in this folder: searches run again."""
        with self.flight_lock:
            self.generation[str(root)] = self.generation.get(str(root), 0) + 1

    def find(self, link, member, words, limit=((), ())):
        """Files whose name or folder has these letters: {files: [{path}], cut}. Git's list of the workspace is read while it
        comes, not longer than FIND seconds, and not more than FOUND names."""
        check(isinstance(words, str) and words.strip() and len(words) <= 200 and "\n" not in words, "Type a part of the name.")
        find = words.strip().casefold()
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree, ticket = tx.tree.browse(member), tx.ticket
        result = self.once(tree, ("find", find), lambda: self._find(tree, find))
        self.recheck(link, ticket)  # access taken back (or taken and given again) meanwhile: nothing leaves
        return result

    @staticmethod
    def _mark_ignored(tree, rows):
        if tree.owner_view and rows:
            muted = workspace_files.ignored(tree.root, [r["path"] for r in rows])
            for row in rows:
                if row["path"] in muted:
                    row["ignored"] = True

    def _find(self, tree, find):
        end, found, cut = time.monotonic() + self.FIND, [], False
        names = tree.everything(end, find)
        try:
            for path in names:
                found.append(path)
                if len(found) >= 2 * self.FOUND:
                    cut = True
                    break
        finally:
            names.close()
        cut |= time.monotonic() >= end
        allowed = tree.allowed(found) if found else set()
        files = [p for p in found if p in allowed and self.there(tree, p)]
        files.sort(key=lambda p: (p.casefold().find(find), p.count("/"), p))
        page = files[:self.FOUND]
        muted = workspace_files.ignored(tree.root, page) if tree.owner_view else set()
        return dict(files=[self.hit(tree, p, **({"ignored": True} if p in muted else {})) for p in page],
                    cut=cut or len(files) > self.FOUND)

    @staticmethod
    def hit(tree, path, **more):
        repo_path, repo_kind = workspace_status.holder(str(tree.root), path.rpartition("/")[0])
        return dict(path=path, repo_path=repo_path, repo_kind=repo_kind, **more)

    def names(self, link, member, limit=((), ())):
        """The names of all files for the # list: {files: [{path}], cut}. The first NAMES, read for not longer than FIND seconds."""
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree, ticket = tx.tree.browse(member), tx.ticket
        result = self.once(tree, ("names",), lambda: self._names(tree))
        self.recheck(link, ticket)  # access taken back (or taken and given again) meanwhile: nothing leaves
        return result

    def _names(self, tree):
        end, found, cut = time.monotonic() + self.FIND, [], False
        names = tree.everything(end)
        try:
            for path in names:
                found.append(path)
                if len(found) >= self.NAMES:
                    cut = True
                    break
        finally:
            names.close()
        cut |= time.monotonic() >= end
        kept = []
        for start in range(0, len(found), 2000):
            batch = found[start:start + 2000]
            allowed = tree.allowed(batch)
            kept += [p for p in batch if p in allowed and self.there(tree, p)]
        rows = [dict(path=p) for p in kept]
        self._mark_ignored(tree, rows)
        return dict(files=rows, cut=cut)

    @staticmethod
    def there(tree, path):
        """A regular file that is there now (Git also lists files that were deleted since)."""
        try:
            return stat.S_ISREG(os.lstat(os.path.join(tree.root, path)).st_mode)
        except OSError:
            return False

    SIDES = {"all": "since the last commit", "staged": "staged", "unstaged": "not staged"}

    def compare(self, link, member, path, side="all", limit=((), ())):
        """One file as red and green lines, as in VS Code's Source Control: `side` "all" is the last commit against the owner's
        folder, "staged" the last commit against what is staged, "unstaged" what is staged against the folder. Every side is
        checked alike: a file that may not be read, and a diff with a private key in it, are never shown."""
        check(side in self.SIDES, "side is staged, unstaged or all.")
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.browse(member).allowed([path]), "This file is not shared.", 403)
            try:
                tx.tree.snapshot(path)  # a small regular text file without a key in it, or none any more
            except ChangesError as error:
                if str(error) == "Unsupported file":  # a zero byte: a picture, a program, an archive
                    raise ChangesError(409, "This is not a text file, so its changes can’t be shown.") from error
                raise
            # A file in a submodule: its own repository knows its changes.
            base = workspace_status.repository(str(tx.tree.root), path.rpartition("/")[0])
            root, inner = (tx.tree.root / base, path[len(base) + 1:]) if base else (tx.tree.root, path)
            hidden = member is not None and path not in tx.tree.exceptions
            try:
                if hidden:  # a diff shows only parts of the texts: each whole text it compares is looked at for a key
                    check(not self.keyed(root, inner, side), "This file is not shared.", 403)
                got = changes._snapshot(root, "", False, inner, side, full=True)
                if len(got["diff"].encode()) > MAX:
                    # A shorter diff can begin inside a key, without its first line: members get none.
                    check(not hidden, "The changes of this file are too large to show.", 409)
                    got = changes._snapshot(root, "", False, inner, side)
            except ChangesError as error:
                if error.status in (403, 409) and str(error) in ("This file is not shared.", "The changes of this file are too large to show."):
                    raise
                nothing = {"all": "Nothing is changed in this file since the last commit.", "staged": "Nothing is staged in this file.",
                           "unstaged": "Nothing in this file is changed beside what is staged."}[side]
                raise ChangesError(409, nothing if error.status == 404 else "Changes can only be shown for a folder with Git.") from error
            check(not got["binary"], "This is not a text file, so its changes can’t be shown.", 409)
            check(path in tx.tree.exceptions or not PRIVATE.search(got["diff"]), "This file is not shared.", 403)
            return dict(path=path, text="", version="", diff=got["diff"], cut=got["truncated"], side=side)

    BLOB = 8 * 1024 * 1024  # bytes of one committed or staged text that are looked at for a key

    @staticmethod
    def keyed(root, inner, side):
        """Whether the last commit's or the staged text of this file, the ones `side` compares, has a private key in it. The
        folder's own text is looked at by Tree.snapshot. Too large to look at counts as a key: nothing is shown then."""
        from . import job_copies
        head = job_copies.bases.get(root) or "HEAD"
        literal = inner  # _git sets GIT_LITERAL_PATHSPECS: no pattern in a name counts
        ids = []
        if side in ("all", "staged"):
            entry, _ = changes._git(root, "ls-tree", "-z", head, "--", literal, allowed=(0, 128))
            ids += [entry.split(b"\t", 1)[0].split()[2]] if entry.count(b" ") >= 2 and entry.split()[1] == b"blob" else []
        if side in ("staged", "unstaged"):
            staged, _ = changes._git(root, "ls-files", "-s", "-z", "--", literal)
            ids += [e.split(b" ")[1] for e in staged.split(b"\0") if e.count(b" ") >= 2 and not e.startswith(b"160000 ")]
        for oid in ids:
            text, clipped = changes._git(root, "cat-file", "blob", oid.decode("ascii"), limit=Gate.BLOB)
            if clipped or PRIVATE.search(text.decode("utf-8", errors="replace")):
                return True
        return False

    def read(self, link, member, path, limit=((), ())):
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.browse(member).allowed([path]), "File unavailable", 403)
            text, _ = tx.tree.snapshot(path)
            check(text is not None, "File unavailable", 404)
            return dict(path=path, text=text, version=version(text))

    SEARCH, HITS = 4, 500  # seconds and lines of one search

    def search(self, link, member, words, case=False, word=False, regex=False, include="", exclude="", limit=((), ())):
        """Lines with these words, in every file this person may read. The first ones only, and not longer than SEARCH seconds.
        The names come from Git while it reads them (see Tree.everything), so a large workspace does not wait for a list.
        case, word and regex work as in VS Code (regex with google-re2, see find.matcher); include and exclude are
        comma-separated globs relative to the workspace (`src/**, *.c`), and exclude wins."""
        check(isinstance(words, str) and 1 < len(words.strip()) and len(words) <= 200 and "\n" not in words, "Type at least two letters.")
        try:
            locate = find.matcher(dict(text=words, case=case is True, word=word is True, regex=regex is True))
        except find.Invalid as err:
            check(False, str(err))
        wanted, unwanted = globs(include), globs(exclude)
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree, ticket = tx.tree.browse(member), tx.ticket
        key = ("search", words, case is True, word is True, regex is True, include, exclude)
        result = self.once(tree, key, lambda: self._search(tree, locate, regex, wanted, unwanted))
        self.recheck(link, ticket)  # access taken back (or taken and given again) meanwhile: nothing leaves
        return result

    def _search(self, tree, locate, regex, wanted, unwanted):
        # Read without the lock: somebody else's change must not wait for a search.
        end, found, hits, cut = time.monotonic() + self.SEARCH, [], 0, False
        names = tree.everything(end)

        def batches(size=200):
            batch = []
            for path in names:
                if (wanted and not wanted(path)) or (unwanted and unwanted(path)):
                    continue
                batch.append(path)
                if len(batch) >= size:
                    yield batch
                    batch = []
            if batch:
                yield batch
        try:
            for batch in batches():
                maybe = search_rg.maybe(tree.root, batch, locate, end)  # the files rg found the words in; None: read all
                try:
                    allowed = tree.allowed(batch if maybe is None else [p for p in batch if p in maybe])
                except ChangesError as err:  # Git could not check a name: refuse only when the whole batch would refuse
                    if maybe is None or err.status != 403:
                        raise
                    allowed = tree.allowed(batch)
                for path in batch:
                    if hits >= self.HITS or time.monotonic() > end:
                        cut = True
                        break
                    if path not in allowed:
                        continue
                    try:
                        size = os.lstat(os.path.join(tree.root, path)).st_size
                        if not 0 < size <= MAX:
                            continue  # empty or too large: nothing to read
                        text, _ = tree.snapshot(path)
                    except (ChangesError, OSError, UnicodeError):
                        continue  # not a text, or a key in it
                    if not text or (not regex and not locate(text)):
                        continue  # a quick look at the whole file first; a regex may use ^ and $, so it goes line by line
                    rows = search_lines(text, locate)
                    hits += len(rows)
                    if rows:
                        found.append(self.hit(tree, path, lines=rows))
                if cut:
                    break
        finally:
            names.close()
        cut |= time.monotonic() > end
        self._mark_ignored(tree, found)
        return dict(files=found, cut=cut, regex=find.re2 is not None)

    # --- A file that several people edit together (server/workspace_live.py). `member` None: the owner of the folder. ---

    def may(self, link, member, limit=((), ())):
        with self.untagged_none():
            with self.reading(link, member) as tx:
                return tx.rights(member, limit)
        return dict(DEFAULT)

    def live_still(self, link, member, path):
        """(rights, whether this file may still be shared with this member). Asked for every open window again and again:
        the rights (grant, tag, folder) per window and at once; whether Git ignores the file once per file (shared_file)."""
        with self.untagged_none():
            with self.reading(link, member) as tx:
                rights = tx.rights(member)
                return rights, ({path} if path in tx.tree.exceptions else self.shared_file(tx.tree.browse(member), path))
        return dict(DEFAULT), set()

    SHARED_FOR = 5.0  # seconds one look at "does Git ignore this file" serves every window of it

    def shared_file(self, tree, path):
        """tree.allowed([path]) without the files opened by name, shared by all windows of that file for SHARED_FOR
        seconds: 300 windows on one file cost one `git check-ignore`, not 300. Any change where the rules come from
        (workspace_files.ignore_marks: every .gitignore up to /, also one put back with its old time, info/exclude and the
        settings of the repositories on the way, the global settings and core.excludesFile), another folder, or a change
        written through the gate asks again at once. Runs in a thread (live_still), never on the event loop."""
        root = str(tree.root)
        key = (root, tree.browsing, tree.owner_view, tuple(tree.node), path, workspace_files.ignore_marks(root, path), self.generation.get(root, 0))
        with self.flight_lock:
            seen = self.files_seen.get(key)
            if seen and time.monotonic() - seen[0] < self.SHARED_FOR:
                return set(seen[1])
        with self.file_lock:  # the first of many windows asks; the others find its answer
            with self.flight_lock:
                seen = self.files_seen.get(key)
                if seen and time.monotonic() - seen[0] < self.SHARED_FOR:
                    return set(seen[1])
            saved, tree.exceptions = tree.exceptions, []
            try:
                allowed = frozenset(tree.allowed([path]))
            finally:
                tree.exceptions = saved
            with self.flight_lock:
                self.files_seen[key] = (time.monotonic(), allowed)
                while len(self.files_seen) > 4096:
                    self.files_seen.pop(next(iter(self.files_seen)))
        return set(allowed)

    @staticmethod
    def secret(text):
        return bool(PRIVATE.search(text))

    def live_open(self, link, member, path, ticket=False):
        """(text, rights); with `ticket=True` (text, rights, ticket): the access this window was opened with, for still()
        and live_save(ticket=)."""
        with self.reading(link, member) as tx:
            rights = tx.rights(member)
            check(rights["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.browse(member).allowed([path]), "This file is not shared.", 403)
            text, _ = tx.tree.snapshot(path)
            check(text is not None, "This file is gone.", 404)
            return (text, rights, (link, tx.ticket)) if ticket else (text, rights)

    def ticket(self, link, member=None):
        """(ticket, rights) of `member` now: the folder, the tag (epoch) and this member's own grant revisions (with an
        agent's limit, its owner's and requester's too). Another member's change leaves it equal; a revoke, a revoke
        plus the same grant again, an untag plus a quick re-tag or another folder make it stale. For still() and
        live_save(ticket=)."""
        with self.reading(link, member) as tx:
            rights = tx.rights(member)
            return (link, tx.ticket), rights

    def still(self, ticket):
        """Whether the access of a ticket (from ticket() or live_open(ticket=True)) still holds. Read-only and cheap (a
        few indexed queries, no Git, no disk): for a live window to call after it takes the file lock and before it
        changes its buffer. False on any doubt (database unavailable)."""
        try:
            link, inner = ticket
            with closing(workspaces.database(self.data)) as db:
                db.execute("BEGIN")
                try:
                    return self._same(db, link, inner)[0]
                finally:
                    db.commit()
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return False

    def live_text(self, link, path):
        """What is in the file now, None if it is gone, and its stamp for `untouched`. Only for a file that was opened with permission."""
        with self.reading(link) as tx:
            tx.tree.exceptions = [path]
            text, stamp = tx.tree.snapshot(path)
            return text, (tx.tree.root / path, stamp)

    @staticmethod
    def untouched(stamp):
        try:
            return stamp is not None and identity(os.stat(stamp[0], follow_symlinks=False)) == stamp[1]
        except OSError:
            return False

    MOVED = "Not saved: this workspace now uses another folder. Open the file again."

    def live_save(self, link, path, old, new, who, root=None, ticket=None):
        """Writes the common text if the file still has the text `old`. Returns False if another program was quicker.
        `root`: the folder the shared text belongs to (workspace_live File.where). Checked inside the write lock, which a
        folder change needs as well: the text never lands in another folder than the one it was read from. `ticket`
        (ticket() / live_open(ticket=True) of the member whose edit this is): refused with CHANGED (or the untag text)
        when that member's access changed since, checked inside the same write lock."""
        with self.session(link) as tx:
            check(root is None or os.path.realpath(tx.tree.root) == os.path.realpath(root), self.MOVED, 409)
            if ticket is not None:
                check(isinstance(ticket, tuple) and len(ticket) == 2 and ticket[0] == link, self.CHANGED, 403)
                self._refuse(tx.db, link, *self._same(tx.db, link, ticket[1]))
            tx.tree.exceptions = [path]
            text, stamp = tx.tree.snapshot(path)
            if text != old:
                return False
            check(not PRIVATE.search(new) or PRIVATE.search(old), "Not saved: the text looks as if it has a password or key in it.", 409)
            tx.plan([(path, old, new, stamp[-1], stamp)])
            tx.tree.replace(path, stamp, new, stamp[-1])
            tx.keep_version(path, old, new, who)
            return True

    def versions(self, link, path):
        with self.reading(link) as tx:
            return [dict(id=i, at=at, who=json.loads(who), size=size) for i, at, who, size in tx.db.execute(
                "SELECT id,at,who,length(text) FROM file_versions WHERE link=? AND root=? AND path=? ORDER BY at DESC", (*tx.scope, path))]

    def kept(self, link, member, path, key="", limit=((), ())):
        """Versions of one file for somebody who may read it, as the file window shows them: {path, kept, versions: [{id, at,
        who, size}]}, or with `key` {path, kept, id, text} of that version. A version with a key in it is shown only when the
        owner allowed that file by name."""
        check(isinstance(key, str) and len(key) <= 64)
        with self.reading(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.browse(member).allowed([path]), "This file is not shared.", 403)
            secrets, ticket = member is None or path in tx.tree.exceptions, tx.ticket
        got = (dict(path=path, kept=True, id=key, text=self.version_text(link, path, key, secrets)) if key
               else dict(path=path, kept=True, versions=self.versions(link, path)))
        self.recheck(link, ticket)  # read in a second session: this member's access must still be the one checked above
        return got

    def version_text(self, link, path, key, secrets=False):
        check(isinstance(key, str))
        with self.reading(link) as tx:
            row = tx.db.execute("SELECT text FROM file_versions WHERE link=? AND root=? AND path=? AND id=?", (*tx.scope, path, key)).fetchone()
            check(row, "This version is no longer kept.", 404)
            check(secrets or not PRIVATE.search(row[0]), "This version is not shared: it looks as if it has a password or key in it.", 403)
            return row[0]

    def feedback(self, link, path, change=None):
        """What was said about this file. `change(items)` may add to it or alter it: {id: item or None}."""
        with self.session(link) as tx:
            items = {i: json.loads(data) for i, data in tx.db.execute(
                "SELECT id,data FROM file_feedback WHERE link=? AND root=? AND path=? ORDER BY at", (*tx.scope, path))}
            for key, item in (change(items) if change else {}).items():
                if item is None:
                    tx.db.execute("DELETE FROM file_feedback WHERE id=?", (key,))
                    items.pop(key, None)
                else:
                    items[key] = item
                    tx.db.execute("INSERT INTO file_feedback VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                                  (key, *tx.scope, path, item["at"], json.dumps(item, ensure_ascii=False)))
            return list(items.values())

    def discussions(self, link):
        with self.reading(link) as tx:
            found = {}
            for path, data in tx.db.execute("SELECT path,data FROM file_feedback WHERE link=? AND root=? ORDER BY at", tx.scope):
                found.setdefault(path, []).append(json.loads(data))
            return found

    def receive_copy(self, link, member, file, upload, agent, people, limit):
        from .workspace_files import pack, payload
        from .workspace_transfer import digest, rebuild
        path = file.get("path")
        parts(path)
        ticket, literals = upload
        with self.session(link, member) as tx:
            rights = tx.rights(member, limit)
            check(tx.ticket == ticket, "Access changed during transfer", 409)
            check(rights["read"] and rights["review"] == "full" and tx.tree.allowed([path]),
                  "Full access to this file required", 403)
            old, stamp = tx.tree.snapshot(path, transfer=True)
            check(rights["create" if old is None else "modify"], "Permission required", 403)
            previous = None if old is None else payload(old)
            check(digest(previous) == file.get("version"), "Destination changed", 409)
            raw = rebuild(previous, file, literals)
            check(path in tx.tree.exceptions or not PRIVATE.search(raw.decode("latin1")), "Protected file", 403)
            new = pack(raw)
            check(old != new, "Nothing changed")
            record = dict(id=uid(), member=member, agent=agent, at=time.time(), revision=rights["revision"],
                          files=[dict(path=path, old=old, new=new, before=stamp)], people=people, also=list(limit[0]))
            tx.apply(record)
            return dict(id=record["id"], status="applied", paths=[path])

    def submit(self, link, member, files, agent="", people=(), limit=((), ())):
        """`people`: the names that stand at this version of the files. `limit`: see rights()."""
        check(isinstance(files, list) and 1 <= len(files) <= 20 and isinstance(agent, str) and len(agent) <= 64)
        check(all(isinstance(f, dict) for f in files))
        paths = [f.get("path") for f in files]
        selection(paths)
        for path in paths:
            parts(path)
        with self.session(link, member) as tx:
            rights = tx.rights(member, limit)
            check(len(tx.tree.allowed(paths)) == len(paths), "This name is not shared: Git ignores it, or it looks like a password, a key or a hidden file. Choose another name.", 403)
            check(any(rights[op] for op in ("create", "modify", "delete")), "You may only read here. Ask the owner if you need to change files.", 403)
            # A queued suggestion must not become a direct write if the owner changes access in transit.
            check(all(f.get("expected_review", rights["review"]) == rights["review"] for f in files),
                  "Permissions changed. Reopen files and check access before sending.", 409)
            direct = rights["review"] in ("end", "full")
            items = []
            total = 0
            for f in files:
                path, op = f["path"], f.get("op")
                check(op in ("create", "modify", "delete"))
                direct &= rights[op]
                text = f.get("text", "")
                check(isinstance(text, str) and "\0" not in text and len(text.encode()) <= MAX)
                check(op != "delete" or not text)
                old, stamp = tx.tree.snapshot(path)
                check(op != "create" or old is None, f"{path} exists already. Open it, or choose another name.", 409)
                check((old is None) == (op == "create") and f.get("version") == version(old),
                      f"{path} was changed or removed meanwhile. Copy your text, open the file again and repeat your change.", 409)
                new = None if op == "delete" else text
                check(new != old, "Nothing changed")
                total += len((old or "").encode()) + len(text.encode())
                check(total <= 2 * 1024 * 1024, "Split this change into smaller requests", 413)
                items.append(dict(path=path, old=old, new=new, before=stamp))
            record = dict(id=uid(), member=member, agent=agent, at=time.time(), revision=rights["revision"], files=items, people=list(people), also=list(limit[0]))
            if direct:
                tx.apply(record)
            else:
                check(tx.count("pending", member) < 10, "Too many pending requests", 429)
                tx.save("pending", record["id"], record)
            return dict(id=record["id"], status="applied" if direct else "pending", paths=paths)

    def pending(self, scope):
        """Which suggestions wait in this channel: [(workspace, id)]. Cheap, for whoever only wants to know if it changed."""
        with closing(workspaces.database(self.data)) as db:
            return db.execute("""SELECT l.workspace,r.id FROM gate_records r JOIN links l ON l.token=r.link
                WHERE l.scope=? AND l.folder IS NOT NULL AND r.kind='pending' ORDER BY r.rowid""", (scope,)).fetchall()

    def decide(self, link, request_id, paths, reason="", by=None):
        """`by`: the Full system access of the co-owner who decides. Looked at again in the same step that writes."""
        chosen = selection(paths)
        with self.session(link) as tx:
            check(not by or system_access.counts(tx.db, by), "The access to decide this ended meanwhile.", 403)
            record = tx.one("pending", request_id)
            rights = tx.rights(record["member"], (record.get("also", ()), ()))
            check(rights["revision"] == record["revision"], "Permissions changed", 409)
            declined = [f["path"] for f in record["files"] if f["path"] not in chosen]
            record["files"] = [f for f in record["files"] if f["path"] in chosen]
            check(len(record["files"]) == len(chosen))
            tx.db.execute("DELETE FROM gate_records WHERE id=?", (request_id,))
            if chosen:
                tx.apply(record)
            return dict(id=request_id, member=record["member"], applied=paths, declined=declined, reason=reason, rights=rights)

    def view(self, link):
        """What the card needs. However many changes there are, only the last ones are read; the rest is counted."""
        with self.reading(link) as tx:
            counts = tx.open_changes()
            requests = list(tx.rows("pending"))
            for r in requests:
                r["files"] = [display(f) for f in r["files"]]
            history = []
            for r in tx.last(RECENT):
                info = {k: r[k] for k in ("id", "member", "agent", "at")}
                history.append(dict(**info, paths=[f["path"] for f in r["files"]],
                                    open=[f["path"] for f in r["files"] if not f.get("closed")],
                                    undone=all(f.get("closed") == "undo" for f in r["files"])))
            return dict(grants=[dict(g, open=counts.get(g["member"], 0)) for g in map(tx.stored, dict.fromkeys(r["member"] for r in tx.rows("grant"))) if g], requests=requests, history=history, moved=tx.moved())

    def waiting(self, scopes):
        """For many channels at once, read only: {scope: [dict(id, name, link, linked, requests)]}, `requests` the pending
        suggestions of view() without their texts. One read of the database, one look at each folder however many channels
        share it. Links untagged from a channel (workspaces.is_off) are left out, like entries() does."""
        scopes = set(scopes)
        found = {scope: [] for scope in scopes}
        with closing(workspaces.database(self.data)) as db:
            db.execute("BEGIN")  # one snapshot for all channels, and no write lock (like reading())
            is_off = getattr(workspaces, "is_off", None)  # the one check for untagged links; an older base has none
            rows = [r for r in db.execute("SELECT l.scope,l.workspace,l.token,l.folder,n.name FROM links l LEFT JOIN link_names n USING(token) "
                                          "ORDER BY l.rowid") if r[0] in scopes and not (is_off and is_off(r[2], db=db))]
            roots, tokens = {}, {}
            for _, _, token, folder, _ in rows:
                if folder and folder not in roots:
                    roots[folder] = self._root(folder)
                if folder and roots[folder]:
                    tokens[token] = roots[folder]
            pending = {}
            if tokens:
                # `at` comes as its own column, as JSON text that Python reads: on SQLite 3.45.1, json_object() round-trips a
                # REAL with 15 digits and json_extract() read 15 of 220,000 random times one bit off (test_workspace_summary).
                for link, root, at, data in db.execute(
                        """SELECT link,root,data -> '$.at',json_object('id',json_extract(data,'$.id'),'member',json_extract(data,'$.member'),
                        'agent',json_extract(data,'$.agent'),'files',json(
                        (SELECT json_group_array(json_object('path',json_extract(value,'$.path'),'status',
                            CASE WHEN json_type(value,'$.old') IS NULL OR json_type(value,'$.old')='null' THEN 'added'
                                 WHEN json_type(value,'$.new') IS NULL OR json_type(value,'$.new')='null' THEN 'deleted' ELSE 'modified' END))
                         FROM json_each(gate_records.data,'$.files'))))
                        FROM gate_records WHERE kind='pending' ORDER BY rowid"""):
                    if tokens.get(link) == root:
                        item = json.loads(data)
                        pending.setdefault(link, []).append(dict(id=item["id"], member=item["member"], agent=item["agent"], at=at if at is None else json.loads(at),
                                                                 files=item["files"]))
            db.commit()
        for scope, key, token, folder, label in rows:
            found[scope].append(dict(id=key, name=label or "", link=token, linked=bool(folder), requests=pending.get(token, []) if folder else []))
        return found

    def _root(self, folder):
        """The `root` that session()/reading() records for this folder now (the same path checks and Tree node), or None where
        they would refuse it."""
        try:
            root = Path(folder)
            if not (root.resolve(strict=True) == root and root.is_dir() and root != Path("/") and root != self.data
                    and self.data not in root.parents and root not in self.data.parents):
                return None
            return json.dumps([str(root), identity(root.stat())[:2]])
        except (OSError, ValueError):
            return None

    def moved(self, link):
        """The people whose permission belongs to a folder that this workspace no longer uses."""
        with self.untagged_none():  # an untagged link: nobody's permission there to tell about, and the letter still gets its answer
            with self.reading(link) as tx:
                return tx.moved()
        return []

    def leave(self, link, member):
        """Ends what this member had for earlier folders: the suggestions that still waited there, their ids."""
        with self.session(link, member) as tx:
            return tx.leave(member)

    def review(self, link, member):
        with self.session(link, member) as tx:
            revision, items = tx.aggregate(member)
            return dict(member=member, revision=revision, files=[
                dict(**display(f), conflict=f["conflict"], agent=f["agent"], records=f["records"]) for f in items.values()])

    def close_review(self, link, member, keep, undo, revision):
        selected, revert = selection(keep), selection(undo)
        check(not selected & revert)
        with self.session(link, member) as tx:
            actual, items = tx.aggregate(member)
            check(revision == actual and selected | revert <= items.keys(), "Review changed. Refresh first.", 409)
            check(not any(items[path]["conflict"] for path in revert), "File changed since the edit", 409)
            tx.reverse([items[path] for path in revert])
            for record in list(tx.rows("history", member)):
                seen = [f for f in record["files"] if not f.get("closed") and f["path"] in selected | revert]
                for f in seen:
                    f["closed"] = "undo" if f["path"] in revert else "keep"
                if seen:
                    tx.reviewed(record)
            tx.prune()
        return {"ok": True}

    def undo(self, link, id):
        with self.session(link) as tx:
            record = tx.one("history", id)
            check(all(not f.get("closed") for f in record["files"]), "Change already reviewed", 409)
            tx.reverse(record["files"])
            for f in record["files"]:
                f["closed"] = "undo"
            tx.reviewed(record)
            tx.prune()
        return {"ok": True}


class Transaction:
    def __init__(self, db, scope, tree, data):
        self.db, self.scope, self.tree, self.data = db, scope, tree, data
        self.written, self.note, self.ticket = [], None, None

    def plan(self, files):
        """Notes down (path, old text, new text, old mode) before the first file is touched, for Gate.recover."""
        key = uid()
        self.note = self.data / f"gate-{key}.json"
        plan = dict(root=str(self.tree.root), node=self.tree.node, scope=self.scope,
                    files=[dict(path=p, old=old, new=new, mode=mode, prior=prior, tmp=".wd-" + uid(),
                                made=self.tree.missing(p) if new is not None else [])
                           for p, old, new, mode, prior in files])
        self.tree.temps = {f["path"]: f["tmp"] for f in plan["files"]}
        by_path = {f["path"]: f for f in plan["files"]}
        # Record publication before cleanup or directory sync can fail.
        def published(path, stamp):
            if self.written and self.written[-1]["path"] == path:
                self.written[-1]["after"] = stamp
            else:
                self.written.append(dict(by_path[path], after=stamp))
        self.tree.published = published
        with os.fdopen(os.open(self.note, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            json.dump(plan, stream)
            stream.flush()
            os.fsync(stream.fileno())
        self.db.execute("INSERT INTO gate_done VALUES(?)", (key,))  # counts only when everything is committed

    def settled(self):
        if self.note:
            self.note.unlink(missing_ok=True)
            with self.db:
                self.db.execute("DELETE FROM gate_done WHERE id=?", (self.note.stem[5:],))

    def rows(self, kind, member=None):
        sql = "SELECT data FROM gate_records WHERE link=? AND root=? AND kind=?"
        args = (*self.scope, kind)
        if member is not None:
            sql += " AND member=?"
            args += (member,)
        for row in self.db.execute(sql + " ORDER BY rowid", args):
            yield json.loads(row[0])

    def keep_version(self, path, old, new, who):
        """Earlier texts of a file, to look at and to bring back. One writer's work of a few minutes is one version."""
        where, who, now = (*self.scope, path), json.dumps(who, ensure_ascii=False), time.time()
        last = self.db.execute("SELECT id,at,who,text FROM file_versions WHERE link=? AND root=? AND path=? ORDER BY at DESC LIMIT 1", where).fetchone()
        if old is not None and (not last or last[3] != old):  # what was there before, or what another program wrote
            self.db.execute("INSERT INTO file_versions VALUES(?,?,?,?,?,?,?)", (uid(), *where, now - .001, "[]", old))
            last = None
        if last and last[2] == who and now - last[1] < SAME:
            self.db.execute("UPDATE file_versions SET text=? WHERE id=?", (new, last[0]))
        elif new is not None:
            self.db.execute("INSERT INTO file_versions VALUES(?,?,?,?,?,?,?)", (uid(), *where, now, who, new))
        self.db.execute("""DELETE FROM file_versions WHERE link=? AND root=? AND path=? AND id NOT IN
            (SELECT id FROM file_versions WHERE link=? AND root=? AND path=? ORDER BY at DESC LIMIT ?)""", (*where, *where, VERSIONS))

    def last(self, count):
        """The newest records, newest first."""
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT data FROM gate_records WHERE link=? AND root=? AND kind IN ('history','closed') ORDER BY rowid DESC LIMIT ?", (*self.scope, count))]

    def open_changes(self):
        return dict(self.db.execute("SELECT member,COUNT(*) FROM gate_records WHERE link=? AND root=? AND kind='history' GROUP BY member", self.scope))

    def reviewed(self, record):
        """Once every file of a change is decided, its texts are no longer needed: only that it happened."""
        done = all(f.get("closed") for f in record["files"])
        if done:
            record["files"] = [dict(path=f["path"], closed=f["closed"]) for f in record["files"]]
        self.save("closed" if done else "history", record["id"], record)

    def prune(self):
        self.db.execute("""DELETE FROM gate_records WHERE link=? AND root=? AND kind='closed' AND rowid NOT IN
            (SELECT rowid FROM gate_records WHERE link=? AND root=? AND kind='closed' ORDER BY rowid DESC LIMIT ?)""", (*self.scope, *self.scope, KEPT))

    def count(self, kind, member):
        return self.db.execute("SELECT COUNT(*) FROM gate_records WHERE link=? AND root=? AND kind=? AND member=?",
                               (*self.scope, kind, member)).fetchone()[0]

    def one(self, kind, key):
        check(isinstance(key, str))
        row = self.db.execute("SELECT data FROM gate_records WHERE link=? AND root=? AND kind=? AND id=?",
                              (*self.scope, kind, key)).fetchone()
        check(row, "Request no longer available", 409)
        return json.loads(row[0])

    def moved(self):
        """A permission counts for the folder it was given for, never for the next one. Who had something for an earlier one."""
        now = {g["member"] for g in self.rows("grant")}
        old = self.db.execute("""SELECT member FROM gate_left WHERE link=? AND id NOT IN (SELECT id FROM gate_untagged) UNION
            SELECT member FROM gate_records WHERE link=? AND root<>? AND kind IN ('grant','pending')""", (self.scope[0], *self.scope))
        moved = [dict(member=r[0], still=r[0] in now) for r in old.fetchall()]
        # Ended because the link was untagged (and maybe tagged again since): said as such, never as a folder move
        known = {m["member"] for m in moved}
        removed = self.db.execute("SELECT DISTINCT member FROM gate_untagged WHERE link=? AND NOT told", (self.scope[0],))
        return moved + [dict(member=r[0], still=r[0] in now, why="removed") for r in removed.fetchall() if r[0] not in known]

    def leave(self, member):
        # Untag history stays: gate_untagged marks it told (its pending suggestions are said once); what ended with a
        # folder move goes.
        rows = self.db.execute("""SELECT g.id,g.kind FROM gate_left g JOIN gate_untagged u USING(id)
            WHERE g.link=? AND g.member=? AND NOT u.told""", (self.scope[0], member)).fetchall()
        self.db.execute("UPDATE gate_untagged SET told=1 WHERE link=? AND member=?", (self.scope[0], member))
        rows += self.db.execute("""DELETE FROM gate_left WHERE link=? AND member=? AND id NOT IN (SELECT id FROM gate_untagged)
            RETURNING id,kind""", (self.scope[0], member)).fetchall()
        rows += self.db.execute("DELETE FROM gate_records WHERE link=? AND root<>? AND member=? AND kind IN ('grant','under','pending') RETURNING id,kind",
                                (*self.scope, member)).fetchall()
        return [key for key, kind in rows if kind == "pending"]

    def clear(self, member):
        """Takes the permission back, and the suggestions that waited under it: their ids."""
        return self.leave(member) + [key for key, kind in self.db.execute("DELETE FROM gate_records WHERE link=? AND member=? AND kind IN ('grant','under','pending') RETURNING id,kind",
                                                 (self.scope[0], member)).fetchall() if kind == "pending"]

    def owners(self, member):
        """What the owner of this folder gave, whatever a co-owner gave over it. None: nothing."""
        return next((g for kind in ("grant", "under") for g in self.rows(kind, member) if not g.get("by")), None)

    def stored(self, member):
        """The stored level that counts now: a co-owner's only as long as the access it was given under."""
        grant = next(self.rows("grant", member), None)
        return grant if not grant or not grant.get("by") or system_access.counts(self.db, grant["by"]) else self.owners(member)

    def unlend(self, member):
        """What a co-owner gave goes, and the owner's is the one in force again. -> the suggestions that waited under it"""
        if not any(g.get("by") for g in self.rows("grant", member)):
            return []
        where = (*self.scope, member)
        self.db.execute("DELETE FROM gate_records WHERE link=? AND root=? AND member=? AND kind='grant'", where)
        self.db.execute("UPDATE gate_records SET kind='grant' WHERE link=? AND root=? AND member=? AND kind='under'", where)
        return [r[0] for r in self.db.execute("DELETE FROM gate_records WHERE link=? AND root=? AND member=? AND kind='pending' RETURNING id", where).fetchall()]

    def save(self, kind, key, data):
        self.db.execute("INSERT INTO gate_records VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,kind=excluded.kind",
                        (*self.scope, kind, data["member"], key, json.dumps(data, ensure_ascii=False)))

    def given(self, member):
        """The level that counts for this member now: the stored one, or all of it while Full system access lasts. That one
        lies over the stored level and has a revision of its own, so work that began under it does not go on after it."""
        grant = self.stored(member) or DEFAULT
        if system := system_access.for_link(self.db, self.scope[0], member):
            grant = dict(grant, **system_access.FULL, member=member, revision="system:" + system["id"])
        return grant

    def rights(self, member, limit=((), ())):
        """`limit`: (people whose rights count as well, people who read along), when this member's agent works for somebody.
        Gate.session has refused an untagged link already, for every caller."""
        if member is None:  # the folder's own person, in a channel the workspace is tagged in
            return dict.fromkeys(FLAGS, True) | dict(review="full", exceptions=[], revision=0)
        check(member and isinstance(member, str))
        get = self.given
        grant, also, along = get(member), [get(m) for m in limit[0]], [get(m) for m in limit[1]]
        if self.ticket and self.tree is not None:
            self.ticket = (*self.ticket[:2], (member, limit, [g["revision"] for g in (grant, *also, *along)], self.tree.node))
        if also or along:
            each, order = [grant, *also], ("before", "end", "full")
            grant = dict(grant, **{k: all(g[k] for g in each) for k in FLAGS}, review=min((g["review"] for g in each), key=order.index),
                         revision="+".join(g["revision"] for g in each))
            grant["read"] = all(g["read"] for g in each + along)
            grant["exceptions"] = [p for p in grant["exceptions"] if all(p in g["exceptions"] for g in also + along)]
        self.tree.exceptions = grant["exceptions"]
        return grant

    def generations(self, member, limit):
        """The revisions of the grants that count for `member` with `limit` (see rights). A new grant gets a new one."""
        get = lambda who: self.given(who)["revision"]
        return [get(m) for m in (member, *limit[0], *limit[1])]

    def apply(self, record):
        files = record["files"]
        check(len(self.tree.allowed([f["path"] for f in files])) == len(files), "File no longer available", 403)
        for f in files:
            check(self.tree.snapshot(f["path"], transfer=True) == (f["old"], f["before"]), "File changed. Refresh first.", 409)
        self.plan([(f["path"], f["old"], f["new"], f["before"][-1] if f["before"] else 0o600, f["before"]) for f in files])
        for f in files:
            stamp = f["before"]
            f["after"] = self.tree.replace(f["path"], stamp, f["new"], stamp[-1] if stamp else 0o600)
        for f in files:
            f["made"] = {p: node for p, node in self.tree.made.items() if f["path"].startswith(p + "/")}
        self.renamed([(f["path"], f["old"], f["new"]) for f in files])
        for f in files:
            if isinstance(f["new"], str) and not isinstance(f["old"], dict):
                self.keep_version(f["path"], f["old"], f["new"], sorted(set(record.get("people") or ())))
        if record["member"] is not None:  # the owner's own work is nothing to look through
            self.save("history", record["id"], record)

    def reverse(self, files):
        for f in files:
            check(self.tree.snapshot(f["path"], transfer=True) == (f["new"], f["after"]), "File changed since the edit", 409)
        if files:
            self.plan([(f["path"], f["new"], f["old"], f["after"][-1] if f["after"] else 0o600, f["after"]) for f in files])
        for f in files:
            self.tree.replace(f["path"], f["after"], f["old"], f["before"][-1] if f["before"] else 0o600)
        for f in files:
            self.tree.remove_empty(f.get("made", {}) if f["old"] is None else {})
        self.renamed([(f["path"], f["new"], f["old"]) for f in files])

    def renamed(self, files):
        """A file that goes while another one comes with the same text has a new name: its discussion and its earlier texts go
        along. Not for a hidden file that was opened by name for one member: others may read the new one."""
        for path, old, new in files:
            if new is not None or not old or path in self.tree.exceptions:
                continue
            to = [p for p, before, text in files if before is None and text == old]
            if len(to) == 1 and sum(o == old and n is None for _, o, n in files) == 1:
                for table in ("file_versions", "file_feedback"):
                    self.db.execute(f"UPDATE {table} SET path=? WHERE link=? AND root=? AND path=?", (to[0], *self.scope, path))

    def rollback(self):
        self.tree.published = None
        for f in reversed(self.written):
            restored = self.tree.replace(f["path"], f["after"], f["old"], f["mode"])
            self.restamp(f, restored)
        self.tree.remove_empty(self.tree.made)

    def restamp(self, f, restored):
        """Rollback creates a new inode. Only rebind records matching the exact replaced revision."""
        if not restored or not f.get("prior"):
            return
        for kind, field, text in (("pending", "before", "old"), ("history", "after", "new")):
            for row in self.rows(kind):
                for item in row["files"]:
                    if (item["path"] == f["path"] and item[field] == f["prior"]
                            and item[text] == f["old"] and not item.get("closed")):
                        item[field] = restored
                        self.save(kind, row["id"], row)

    def aggregate(self, member):
        check(member and isinstance(member, str))
        items, ids = {}, []
        for record in self.rows("history", member):
            for f in record["files"]:
                if f.get("closed"):
                    continue
                path = f["path"]
                ids.append((record["id"], path))
                if path not in items:
                    items[path] = dict(f, conflict=False, records=[])
                else:
                    item = items[path]
                    item["conflict"] |= item["after"] != f["before"]
                    item.update(new=f["new"], after=f["after"])
                items[path]["agent"] = record["agent"]
                items[path]["records"].append(record["id"])
        for path, item in items.items():
            try:
                item["conflict"] |= self.tree.snapshot(path, transfer=True) != (item["new"], item["after"])
            except (OSError, UnicodeError, ChangesError):
                item["conflict"] = True
        return version(json.dumps(ids)), items
