"""Workspace owner decisions. Only authenticated transport adapters supply member IDs."""
from contextlib import closing, contextmanager
import difflib
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
import stat
import subprocess
import time
import uuid

from . import changes, find, workspace_files, workspace_status, workspaces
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


def uid():
    return uuid.uuid4().hex


def display(item):
    old, new = item["old"], item["new"]
    path = item["path"]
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


class Gate:
    def __init__(self, data_dir):
        self.data = Path(data_dir).resolve()
        self.lists = {}  # the entries of folders, for as long as nothing changes in them
        self.marks = workspace_status.Marks()  # what Git says changed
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
                                text, stamp = tree.snapshot(f["path"])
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
    def session(self, link, member=None):
        check(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "Workspace access unavailable", 403)
        check(isinstance(link, str) and (member is None or
              isinstance(member, str) and 0 < len(member) <= 128 and member.isprintable()))
        try:
            with closing(workspaces.database(self.data)) as db, db:
                # Serializes relink, revoke, review and apply across app threads.
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT folder FROM links WHERE token=?", (link,)).fetchone()
                check(row and row[0], "Workspace unavailable", 409)
                root = Path(row[0])
                check(root.resolve(strict=True) == root and root.is_dir() and root != Path("/")
                      and root != self.data and self.data not in root.parents and root not in self.data.parents,
                      "Choose a project separate from private app data", 403)
                tree = Tree(root, [])
                scope = (link, json.dumps([str(root), tree.node]))
                db.execute("SAVEPOINT board_change")
                tx = Transaction(db, scope, tree, self.data)
                try:
                    yield tx
                    db.commit()
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK TO board_change")
                    else:
                        db.execute("BEGIN IMMEDIATE")
                    tx.rollback()
                    db.commit()
                    # Never commit pending decisions or review rows on a failed write.
                    if tx.note:
                        tx.note.unlink(missing_ok=True)
                    raise
                tx.settled()
                if tx.written:  # a file was written here: Git's marks are asked again
                    self.marks.forget(tree.root)
        except PermissionError as exc:
            raise ChangesError(409, "WingsDesk may not open or write this in the owner’s folder. The owner can check the folder’s permissions.") from exc
        except (OSError, UnicodeError, sqlite3.Error, subprocess.SubprocessError, RuntimeError) as exc:
            raise ChangesError(409, "Workspace or file unavailable. Refresh and try again.") from exc

    def grant(self, link, member, rights, ack_full=False):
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
            dropped = tx.clear(member)
            tx.save("grant", grant["revision"], grant)
        return grant | {"dropped": dropped}

    def revoke(self, link, member):
        check(member)
        with self.session(link, member) as tx:
            return {"ok": True, "dropped": tx.clear(member)}

    def allowed(self, link, member):
        with self.session(link, member) as tx:
            return tx.rights(member)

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
        with self.session(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree, exceptions = tx.tree, tuple(tx.tree.exceptions)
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
                    key = (*tx.scope, folder, exceptions)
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
        with self.session(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree = tx.tree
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
            denied = workspace_files.ignored(tree.root, folders) if folders else set()
            rows = [r for r in rows if r["path"] not in denied]
        # Git's own numbers, as `git status` gives them, for the owner only: what is hidden here (ignore rules, names that look
        # like keys, links) is counted but never named. Members get only what they may see.
        totals = None
        if result and member is None:
            totals = dict(staged=sum(1 for s, _ in result.sides.values() if s), unstaged=sum(1 for _, u in result.sides.values() if u),
                          changed=len(result.sides))
        local = member is None and bool(result and result.git and fresh and not busy)
        # git_state includes index timestamps for cache invalidation. For a
        # click only the actual staged diff and HEAD must match the list.
        state = [link, str(tree.root), tree.node, fresh[0], result.index_changes, result.stamps] if local else None
        tag = version(json.dumps([base, rows, cut, busy, state, totals]))
        if known == tag:
            return dict(tag=tag, same=True)
        return dict(tag=tag, repo_path=base, repo_kind=repo_kind, files=rows, cut=cut, **({"totals": totals} if totals else {}), **({"git": True} if local else {}), **({"pending": True} if busy else {}))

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
        with self.session(link, member) as tx:
            if not tx.rights(member, limit)["read"]:
                return set()
            good = [p for p in dict.fromkeys(paths) if isinstance(p, str) and usable(p)]
            allowed = tx.tree.allowed(good) if good else set()
            return {p for p in allowed if self.there(tx.tree, p)} if present else allowed

    def known_paths(self, link):
        """Files with earlier texts, a discussion, or a tag in the chat: those a mark in the chat can be about."""
        with closing(workspaces.database(self.data)) as db:
            return {r[0] for r in db.execute("""SELECT path FROM file_versions WHERE link=? UNION SELECT path FROM file_feedback WHERE link=?
                                                UNION SELECT path FROM file_marks WHERE link=?""", (link, link, link))}

    def tagged(self, link, path):
        """A tag of this file's discussion was made: its mark can be found again later."""
        with closing(workspaces.database(self.data)) as db, db:
            db.execute("INSERT OR IGNORE INTO file_marks VALUES(?,?)", (link, path))

    def find(self, link, member, words, limit=((), ())):
        """Files whose name or folder has these letters: {files: [{path}], cut}. Git's list of the workspace is read while it
        comes, not longer than FIND seconds, and not more than FOUND names."""
        check(isinstance(words, str) and words.strip() and len(words) <= 200 and "\n" not in words, "Type a part of the name.")
        find = words.strip().casefold()
        with self.session(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree = tx.tree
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
        check(self.may(link, member, limit)["read"], "Read access required", 403)  # it may have been taken back meanwhile
        return dict(files=[self.hit(tree, p) for p in files[:self.FOUND]], cut=cut or len(files) > self.FOUND)

    @staticmethod
    def hit(tree, path, **more):
        repo_path, repo_kind = workspace_status.holder(str(tree.root), path.rpartition("/")[0])
        return dict(path=path, repo_path=repo_path, repo_kind=repo_kind, **more)

    def names(self, link, member, limit=((), ())):
        """The names of all files for the # list: {files: [{path}], cut}. The first NAMES, read for not longer than FIND seconds."""
        with self.session(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            tree = tx.tree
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
        check(self.may(link, member, limit)["read"], "Read access required", 403)
        return dict(files=[dict(path=p) for p in kept], cut=cut)

    @staticmethod
    def there(tree, path):
        """A regular file that is there now (Git also lists files that were deleted since)."""
        try:
            return stat.S_ISREG(os.lstat(os.path.join(tree.root, path)).st_mode)
        except OSError:
            return False

    def compare(self, link, member, path):
        """One file as red and green lines: the last commit against the owner's folder."""
        with self.session(link, member) as tx:
            check(tx.rights(member)["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.allowed([path]), "This file is not shared.", 403)
            tx.tree.snapshot(path)  # a small regular text file without a key in it, or none any more
            # A file in a submodule: its own repository knows its changes.
            base = workspace_status.repository(str(tx.tree.root), path.rpartition("/")[0])
            root, inner = (tx.tree.root / base, path[len(base) + 1:]) if base else (tx.tree.root, path)
            try:
                got = changes._snapshot(root, "", False, inner, "all", full=True)
                if len(got["diff"].encode()) > MAX:
                    got = changes._snapshot(root, "", False, inner, "all")
            except ChangesError as error:
                raise ChangesError(409, "Nothing is changed in this file since the last commit." if error.status == 404 else
                                   "Changes can only be shown for a folder with Git.") from error
            check(not got["binary"], "This is not a text file, so its changes can’t be shown.", 409)
            check(path in tx.tree.exceptions or not PRIVATE.search(got["diff"]), "This file is not shared.", 403)
            return dict(path=path, text="", version="", diff=got["diff"], cut=got["truncated"])

    def read(self, link, member, path, limit=((), ())):
        with self.session(link, member) as tx:
            check(tx.rights(member, limit)["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.allowed([path]), "File unavailable", 403)
            text, _ = tx.tree.snapshot(path)
            check(text is not None, "File unavailable", 404)
            return dict(path=path, text=text, version=version(text))

    SEARCH, HITS = 4, 500  # seconds and lines of one search

    def search(self, link, member, words, case=False, word=False, regex=False, include="", exclude=""):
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
        with self.session(link, member) as tx:
            check(tx.rights(member)["read"], "Read access required", 403)
            tree = tx.tree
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
                    rows = []
                    for n, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
                        span = locate(line)
                        if span and span[1] > span[0]:
                            at, size = span[0], span[1] - span[0]
                            start = max(0, at - 60)
                            rows.append(dict(line=n, text=line[start:start + 200], at=at - start, size=min(size, 200 - (at - start))))
                            if len(rows) >= 50:
                                break
                    hits += len(rows)
                    if rows:
                        found.append(self.hit(tree, path, lines=rows))
                if cut:
                    break
        finally:
            names.close()
        cut |= time.monotonic() > end
        check(self.may(link, member)["read"], "Read access required", 403)  # it may have been taken back meanwhile
        return dict(files=found, cut=cut, regex=find.re2 is not None)

    # --- A file that several people edit together (server/workspace_live.py). `member` None: the owner of the folder. ---

    def may(self, link, member, limit=((), ())):
        with self.session(link, member) as tx:
            return tx.rights(member, limit)

    def live_still(self, link, member, path):
        """(rights, whether this file may still be shared with this member)"""
        with self.session(link, member) as tx:
            return tx.rights(member), tx.tree.allowed([path])

    @staticmethod
    def secret(text):
        return bool(PRIVATE.search(text))

    def live_open(self, link, member, path):
        with self.session(link, member) as tx:
            rights = tx.rights(member)
            check(rights["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.allowed([path]), "This file is not shared.", 403)
            text, _ = tx.tree.snapshot(path)
            check(text is not None, "This file is gone.", 404)
            return text, rights

    def live_text(self, link, path):
        """What is in the file now, None if it is gone, and its stamp for `untouched`. Only for a file that was opened with permission."""
        with self.session(link) as tx:
            tx.tree.exceptions = [path]
            text, stamp = tx.tree.snapshot(path)
            return text, (tx.tree.root / path, stamp)

    @staticmethod
    def untouched(stamp):
        try:
            return stamp is not None and identity(os.stat(stamp[0], follow_symlinks=False)) == stamp[1]
        except OSError:
            return False

    def live_save(self, link, path, old, new, who):
        """Writes the common text if the file still has the text `old`. Returns False if another program was quicker."""
        with self.session(link) as tx:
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
        with self.session(link) as tx:
            return [dict(id=i, at=at, who=json.loads(who), size=size) for i, at, who, size in tx.db.execute(
                "SELECT id,at,who,length(text) FROM file_versions WHERE link=? AND root=? AND path=? ORDER BY at DESC", (*tx.scope, path))]

    def version_text(self, link, path, key, secrets=False):
        check(isinstance(key, str))
        with self.session(link) as tx:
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
        with self.session(link) as tx:
            found = {}
            for path, data in tx.db.execute("SELECT path,data FROM file_feedback WHERE link=? AND root=? ORDER BY at", tx.scope):
                found.setdefault(path, []).append(json.loads(data))
            return found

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

    def decide(self, link, request_id, paths, reason=""):
        chosen = selection(paths)
        with self.session(link) as tx:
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
        with self.session(link) as tx:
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
            return dict(grants=[dict(g, open=counts.get(g["member"], 0)) for g in tx.rows("grant")], requests=requests, history=history, moved=tx.moved())

    def moved(self, link):
        """The people whose permission belongs to a folder that this workspace no longer uses."""
        with self.session(link) as tx:
            return tx.moved()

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
        self.written, self.note = [], None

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
        old = self.db.execute("""SELECT member FROM gate_left WHERE link=? UNION
            SELECT member FROM gate_records WHERE link=? AND root<>? AND kind IN ('grant','pending')""", (self.scope[0], *self.scope))
        return [dict(member=r[0], still=r[0] in now) for r in old.fetchall()]

    def leave(self, member):
        rows = self.db.execute("DELETE FROM gate_left WHERE link=? AND member=? RETURNING id,kind", (self.scope[0], member)).fetchall()
        rows += self.db.execute("DELETE FROM gate_records WHERE link=? AND root<>? AND member=? AND kind IN ('grant','pending') RETURNING id,kind",
                                (*self.scope, member)).fetchall()
        return [key for key, kind in rows if kind == "pending"]

    def clear(self, member):
        """Takes the permission back, and the suggestions that waited under it: their ids."""
        return self.leave(member) + [key for key, kind in self.db.execute("DELETE FROM gate_records WHERE link=? AND member=? AND kind IN ('grant','pending') RETURNING id,kind",
                                                 (self.scope[0], member)).fetchall() if kind == "pending"]

    def save(self, kind, key, data):
        self.db.execute("INSERT INTO gate_records VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,kind=excluded.kind",
                        (*self.scope, kind, data["member"], key, json.dumps(data, ensure_ascii=False)))

    def rights(self, member, limit=((), ())):
        """`limit`: (people whose rights count as well, people who read along), when this member's agent works for somebody."""
        if member is None:  # the folder's own person
            return dict.fromkeys(FLAGS, True) | dict(review="full", exceptions=[], revision=0)
        check(member and isinstance(member, str))
        get = lambda who: next(self.rows("grant", who), DEFAULT)
        grant, also, along = get(member), [get(m) for m in limit[0]], [get(m) for m in limit[1]]
        if also or along:
            each, order = [grant, *also], ("before", "end", "full")
            grant = dict(grant, **{k: all(g[k] for g in each) for k in FLAGS}, review=min((g["review"] for g in each), key=order.index),
                         revision="+".join(g["revision"] for g in each))
            grant["read"] = all(g["read"] for g in each + along)
            grant["exceptions"] = [p for p in grant["exceptions"] if all(p in g["exceptions"] for g in also + along)]
        self.tree.exceptions = grant["exceptions"]
        return grant

    def apply(self, record):
        files = record["files"]
        check(len(self.tree.allowed([f["path"] for f in files])) == len(files), "File no longer available", 403)
        for f in files:
            check(self.tree.snapshot(f["path"]) == (f["old"], f["before"]), "File changed. Refresh first.", 409)
        self.plan([(f["path"], f["old"], f["new"], f["before"][-1] if f["before"] else 0o600, f["before"]) for f in files])
        for f in files:
            stamp = f["before"]
            f["after"] = self.tree.replace(f["path"], stamp, f["new"], stamp[-1] if stamp else 0o600)
        for f in files:
            f["made"] = {p: node for p, node in self.tree.made.items() if f["path"].startswith(p + "/")}
        self.renamed([(f["path"], f["old"], f["new"]) for f in files])
        for f in files:
            if f["new"] is not None:
                self.keep_version(f["path"], f["old"], f["new"], sorted(set(record.get("people") or ())))
        if record["member"] is not None:  # the owner's own work is nothing to look through
            self.save("history", record["id"], record)

    def reverse(self, files):
        for f in files:
            check(self.tree.snapshot(f["path"]) == (f["new"], f["after"]), "File changed since the edit", 409)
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
                item["conflict"] |= self.tree.snapshot(path) != (item["new"], item["after"])
            except (OSError, UnicodeError, ChangesError):
                item["conflict"] = True
        return version(json.dumps(ids)), items
