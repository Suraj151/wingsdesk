"""Workspace owner decisions. Only authenticated transport adapters supply member IDs."""
from contextlib import closing, contextmanager
import difflib
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import time
import uuid

from . import changes, workspaces
from .changes import ChangesError
from .workspace_files import MAX, Tree, check, parts, version
from wingsdesk.sharing.safe_db import make_tables

log = logging.getLogger(__name__)
FLAGS = ("read", "create", "modify", "delete")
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


def selection(paths):
    check(isinstance(paths, list) and all(isinstance(p, str) for p in paths)
          and len(set(paths)) == len(paths))
    return set(paths)


class Gate:
    def __init__(self, data_dir):
        self.data = Path(data_dir).resolve()
        with closing(workspaces.database(self.data)) as db:
            make_tables(db, """
            CREATE TABLE IF NOT EXISTS gate_records(
                link TEXT, root TEXT, kind TEXT, member TEXT, id TEXT PRIMARY KEY, data TEXT);
            CREATE INDEX IF NOT EXISTS gate_lookup ON gate_records(link,root,kind,member);
            CREATE TRIGGER IF NOT EXISTS gate_relink AFTER UPDATE OF folder ON links
                BEGIN DELETE FROM gate_records WHERE link=OLD.token; END;
            CREATE TRIGGER IF NOT EXISTS gate_unlink AFTER DELETE ON links
                BEGIN DELETE FROM gate_records WHERE link=OLD.token; END;
            CREATE TABLE IF NOT EXISTS gate_done(id TEXT PRIMARY KEY);
            """)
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
            tx.clear(member)
            tx.save("grant", grant["revision"], grant)
        return grant

    def revoke(self, link, member):
        check(member)
        with self.session(link, member) as tx:
            tx.clear(member)
        return {"ok": True}

    def files(self, link, member, folder=""):
        with self.session(link, member) as tx:
            check(tx.rights(member)["read"], "Read access required", 403)
            return tx.tree.listing(folder)

    def read(self, link, member, path):
        with self.session(link, member) as tx:
            check(tx.rights(member)["read"], "Read access required", 403)
            parts(path)
            check(tx.tree.allowed([path]), "File unavailable", 403)
            text, _ = tx.tree.snapshot(path)
            check(text is not None, "File unavailable", 404)
            return dict(path=path, text=text, version=version(text))

    def submit(self, link, member, files, agent=""):
        check(isinstance(files, list) and 1 <= len(files) <= 20 and isinstance(agent, str) and len(agent) <= 64)
        check(all(isinstance(f, dict) for f in files))
        paths = [f.get("path") for f in files]
        selection(paths)
        for path in paths:
            parts(path)
        with self.session(link, member) as tx:
            rights = tx.rights(member)
            check(len(tx.tree.allowed(paths)) == len(paths), "Protected file", 403)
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
                check((old is None) == (op == "create") and f.get("version") == version(old),
                      "File unavailable or changed. Refresh before submitting.", 409)
                new = None if op == "delete" else text
                check(new != old, "Nothing changed")
                total += len((old or "").encode()) + len(text.encode())
                check(total <= 2 * 1024 * 1024, "Split this change into smaller requests", 413)
                items.append(dict(path=path, old=old, new=new, before=stamp))
            record = dict(id=uid(), member=member, agent=agent, at=time.time(), revision=rights["revision"], files=items)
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
            check(tx.rights(record["member"])["revision"] == record["revision"], "Permissions changed", 409)
            record["files"] = [f for f in record["files"] if f["path"] in chosen]
            check(len(record["files"]) == len(chosen))
            tx.db.execute("DELETE FROM gate_records WHERE id=?", (request_id,))
            if chosen:
                tx.apply(record)
            return dict(id=request_id, member=record["member"], applied=paths, reason=reason)

    def view(self, link):
        with self.session(link) as tx:
            requests = list(tx.rows("pending"))
            for r in requests:
                r["files"] = [display(f) for f in r["files"]]
            history = []
            for r in tx.rows("history"):
                info = {k: r[k] for k in ("id", "member", "agent", "at")}
                history.append(dict(**info, paths=[f["path"] for f in r["files"]],
                                    open=[f["path"] for f in r["files"] if not f.get("closed")],
                                    undone=all(f.get("closed") == "undo" for f in r["files"])))
            return dict(grants=list(tx.rows("grant")), requests=requests, history=history[::-1])

    def review(self, link, member):
        with self.session(link, member) as tx:
            revision, items = tx.aggregate(member)
            return dict(member=member, revision=revision, files=[
                dict(**display(f), conflict=f["conflict"], agent=f["agent"]) for f in items.values()])

    def close_review(self, link, member, keep, undo, revision):
        selected, revert = selection(keep), selection(undo)
        check(not selected & revert)
        with self.session(link, member) as tx:
            actual, items = tx.aggregate(member)
            check(revision == actual and selected | revert <= items.keys(), "Review changed. Refresh first.", 409)
            check(not any(items[path]["conflict"] for path in revert), "File changed since the edit", 409)
            tx.reverse([items[path] for path in revert])
            for record in list(tx.rows("history", member)):
                for f in record["files"]:
                    if not f.get("closed") and f["path"] in selected | revert:
                        f["closed"] = "undo" if f["path"] in revert else "keep"
                tx.save("history", record["id"], record)
        return {"ok": True}

    def undo(self, link, id):
        with self.session(link) as tx:
            record = tx.one("history", id)
            check(all(not f.get("closed") for f in record["files"]), "Change already reviewed", 409)
            tx.reverse(record["files"])
            for f in record["files"]:
                f["closed"] = "undo"
            tx.save("history", id, record)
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
                    files=[dict(path=p, old=old, new=new, mode=mode, prior=prior, tmp=".wd-" + uid())
                           for p, old, new, mode, prior in files])
        self.tree.temps = {f["path"]: f["tmp"] for f in plan["files"]}
        by_path = {f["path"]: f for f in plan["files"]}
        # Record publication before cleanup or directory sync can fail.
        self.tree.published = lambda path, stamp: self.written.append(dict(by_path[path], after=stamp))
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

    def count(self, kind, member):
        return self.db.execute("SELECT COUNT(*) FROM gate_records WHERE link=? AND root=? AND kind=? AND member=?",
                               (*self.scope, kind, member)).fetchone()[0]

    def one(self, kind, key):
        check(isinstance(key, str))
        row = self.db.execute("SELECT data FROM gate_records WHERE link=? AND root=? AND kind=? AND id=?",
                              (*self.scope, kind, key)).fetchone()
        check(row, "Request no longer available", 409)
        return json.loads(row[0])

    def clear(self, member):
        self.db.execute("DELETE FROM gate_records WHERE link=? AND member=? AND kind IN ('grant','pending')",
                        (self.scope[0], member))

    def save(self, kind, key, data):
        self.db.execute("INSERT INTO gate_records VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (*self.scope, kind, data["member"], key, json.dumps(data, ensure_ascii=False)))

    def rights(self, member):
        check(member and isinstance(member, str))
        grant = next(self.rows("grant", member), DEFAULT)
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
        self.save("history", record["id"], record)

    def reverse(self, files):
        for f in files:
            check(self.tree.snapshot(f["path"]) == (f["new"], f["after"]), "File changed since the edit", 409)
        if files:
            self.plan([(f["path"], f["new"], f["old"], f["after"][-1] if f["after"] else 0o600, f["after"]) for f in files])
        for f in files:
            self.tree.replace(f["path"], f["after"], f["old"], f["before"][-1] if f["before"] else 0o600)

    def rollback(self):
        self.tree.published = None
        for f in reversed(self.written):
            restored = self.tree.replace(f["path"], f["after"], f["old"], f["mode"])
            self.restamp(f, restored)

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
                    items[path] = dict(f, conflict=False)
                else:
                    item = items[path]
                    item["conflict"] |= item["after"] != f["before"]
                    item.update(new=f["new"], after=f["after"])
                items[path]["agent"] = record["agent"]
        for path, item in items.items():
            try:
                item["conflict"] |= self.tree.snapshot(path) != (item["new"], item["after"])
            except (OSError, UnicodeError, ChangesError):
                item["conflict"] = True
        return version(json.dumps(ids)), items
