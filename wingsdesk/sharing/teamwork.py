"""Who is working on what in a shared channel, and the commits members showed there.

The host keeps the newest word of every member and nothing else: a task in words, a branch, file names and line
numbers. Never code. A member's own app finds where its lines meet those of the others, because only there are the
files. The host joins what both sides say, tells the channel once, and forgets it when the overlap is gone.
"""
import json
import re
import secrets
import time

from fastapi import HTTPException

from wingsdesk.sharing.safe_db import make_tables

ID, COMMIT = re.compile(r"[a-f0-9]{32}"), re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
FILES, RANGES, SIZE, SHOWN, AGE = 300, 200, 300_000, 50, 30 * 24 * 3600


def need(good, what="work"):
    if not good:
        raise HTTPException(422, f"Invalid {what}")


def words(value, size, what, empty=False):
    need(isinstance(value, str) and len(value) <= size, what)
    value = " ".join(value.split())
    need(value or empty, what)
    return value


def number(value, most=10_000_000):
    need(type(value) is int and 0 <= value <= most)
    return value


def path(value):
    need(isinstance(value, str) and 0 < len(value) <= 1024 and "\0" not in value, "file name")
    return value


def line_range(value):
    need(isinstance(value, list) and len(value) == 2 and number(value[0]) <= number(value[1]), "lines")
    return value


def clean(data):
    """What a member shares, field by field. Anything else it sent is dropped."""
    files, clashes = data.get("files"), data.get("clashes", {})
    need(isinstance(files, list) and len(files) <= FILES and isinstance(clashes, dict) and len(clashes) <= 500)
    rows = []
    for f in files:
        need(isinstance(f, dict) and isinstance(f.get("ranges"), list) and len(f["ranges"]) <= RANGES, "file")
        digest = f.get("hash") or ""
        need(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{0,64}", digest), "file")
        rows.append(dict(path=path(f.get("path")), ranges=[line_range(r) for r in f["ranges"]], hash=digest, new=f.get("new") is True))
    met = {}
    for member, found in clashes.items():
        need(isinstance(found, list) and len(found) <= FILES, "overlap")
        met[member] = [dict(path=path(c.get("path") if isinstance(c, dict) else None), lines=line_range(c.get("lines"))) for c in found]
    base = data.get("base") or ""
    need(isinstance(base, str) and (not base or COMMIT.fullmatch(base)), "base")
    return dict(task=words(data.get("task"), 160, "task"), branch=words(data.get("branch", ""), 200, "branch", True), base=base,
                files=rows, more=number(data.get("more", 0)), paused=data.get("paused") is True, clashes=met)


class TeamWork:
    def __init__(self, db):
        self.db = db
        make_tables(db, """
            CREATE TABLE IF NOT EXISTS team_work(room TEXT REFERENCES rooms(id) ON DELETE CASCADE, member TEXT, workspace TEXT,
                data TEXT, at REAL, PRIMARY KEY(room,member,workspace));
            CREATE TABLE IF NOT EXISTS team_commits(id TEXT PRIMARY KEY, room TEXT REFERENCES rooms(id) ON DELETE CASCADE,
                member TEXT, name TEXT, workspace TEXT, data TEXT, at REAL);
            CREATE TABLE IF NOT EXISTS team_met(room TEXT REFERENCES rooms(id) ON DELETE CASCADE, workspace TEXT, a TEXT, b TEXT,
                path TEXT, quiet INTEGER DEFAULT 0, PRIMARY KEY(room,workspace,a,b,path));
            CREATE TABLE IF NOT EXISTS team_versions(room TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE, version INTEGER);
            CREATE TRIGGER IF NOT EXISTS team_leave AFTER DELETE ON members BEGIN
                DELETE FROM team_work WHERE member=OLD.id;
                DELETE FROM team_met WHERE a=OLD.id OR b=OLD.id;
                UPDATE team_versions SET version=version+1 WHERE room=OLD.room;
            END;
        """)

    def version(self, room):
        row = self.db.execute("SELECT version FROM team_versions WHERE room=?", (room,)).fetchone()
        return row[0] if row else 0

    def moved(self, room):
        self.db.execute("INSERT INTO team_versions VALUES(?,1) ON CONFLICT(room) DO UPDATE SET version=version+1", (room,))

    def workspace(self, room, value):
        need(isinstance(value, str) and ID.fullmatch(value), "workspace")
        row = self.db.execute("SELECT name FROM workspace_names WHERE id=? AND scope=?", (value, room)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown workspace")
        return row[0]

    def view(self, room):
        work = [dict(json.loads(d), member=m, workspace=w, at=at) for m, w, d, at in
                self.db.execute("SELECT member,workspace,data,at FROM team_work WHERE room=? ORDER BY at", (room,))]
        for row in work:
            row.pop("clashes")  # joined below, so that both members read the same
        return dict(version=self.version(room), work=work, met=self.met(room),
                    commits=[dict(json.loads(d), id=i, member=m, name=n, workspace=w, at=at) for i, m, n, w, d, at in self.db.execute(
                        "SELECT id,member,name,workspace,data,at FROM team_commits WHERE room=? ORDER BY at DESC,rowid DESC LIMIT ?", (room, SHOWN))])

    def met(self, room):
        """Where two members change the same lines, as either of their apps found it."""
        quiet = {tuple(r) for r in self.db.execute("SELECT workspace,a,b,path FROM team_met WHERE room=? AND quiet=1", (room,))}
        found = {}
        for (w, a, b), files in self.found(room).items():
            found[w, a, b] = dict(workspace=w, members=[a, b], files=[dict(f, quiet=(w, a, b, f["path"]) in quiet) for f in files.values()])
        return list(found.values())

    def found(self, room):
        rows = {(m, w): json.loads(d) for m, w, d in self.db.execute("SELECT member,workspace,data FROM team_work WHERE room=?", (room,))}
        found = {}
        for (member, w), data in rows.items():
            for other, files in data["clashes"].items():
                there = rows.get((other, w))
                if other == member or not there or data["paused"] or there["paused"]:
                    continue
                theirs = {f["path"] for f in there["files"]}
                for f in files:
                    if f["path"] in theirs:  # an old word about a file the other no longer changes
                        found.setdefault((w, *sorted((member, other))), {}).setdefault(f["path"], f)
        return found

    def put(self, room, member, data):
        """-> what the channel should hear: ("started"|"stopped"|"met"|"parted", workspace name, other members, files)."""
        w = data.get("workspace")
        name, said = self.workspace(room, w), []
        before = self.db.execute("SELECT data FROM team_work WHERE room=? AND member=? AND workspace=?", (room, member, w)).fetchone()
        with self.db:
            if data.get("work") is None:
                if not before:
                    return []
                self.db.execute("DELETE FROM team_work WHERE room=? AND member=? AND workspace=?", (room, member, w))
                said.append(("stopped", name, None, []))
            else:
                need(isinstance(data["work"], dict))
                raw = json.dumps(clean(data["work"]), ensure_ascii=False)
                need(len(raw) <= SIZE, "work: too large")
                if before and before[0] == raw:
                    self.db.execute("UPDATE team_work SET at=? WHERE room=? AND member=? AND workspace=?", (time.time(), room, member, w))
                    return None
                self.db.execute("INSERT OR REPLACE INTO team_work VALUES(?,?,?,?,?)", (room, member, w, raw, time.time()))
                new = json.loads(raw)
                if not before or json.loads(before[0])["task"] != new["task"]:
                    said.append(("started", name, None, [new["task"], new["branch"]]))
            said += self.meet(room, name, w)
            self.moved(room)
        return said

    def meet(self, room, name, workspace):
        said, now = [], {k[1:]: set(v) for k, v in self.found(room).items() if k[0] == workspace}
        was = {}
        for a, b, p in self.db.execute("SELECT a,b,path FROM team_met WHERE room=? AND workspace=?", (room, workspace)):
            was.setdefault((a, b), set()).add(p)
        for pair in {*now, *was}:
            new, old = now.get(pair, set()), was.get(pair, set())
            self.db.executemany("INSERT INTO team_met(room,workspace,a,b,path) VALUES(?,?,?,?,?)", [(room, workspace, *pair, p) for p in new - old])
            self.db.executemany("DELETE FROM team_met WHERE room=? AND workspace=? AND a=? AND b=? AND path=?", [(room, workspace, *pair, p) for p in old - new])
            if new - old:
                said.append(("met", name, pair, sorted(new - old)))
            elif old and not new and self.both(room, workspace, pair):  # not when one of them only stopped showing it
                said.append(("parted", name, pair, []))
        return said

    def both(self, room, workspace, pair):
        rows = self.db.execute("SELECT data FROM team_work WHERE room=? AND workspace=? AND member IN (?,?)", (room, workspace, *pair)).fetchall()
        return len(rows) == 2 and not any(json.loads(r[0])["paused"] for r in rows)

    def quiet(self, room, member, data):
        """One of the two says that it is not a problem. It speaks again when another file is met."""
        w, other = data.get("workspace"), data.get("member")
        name = self.workspace(room, w)
        need(isinstance(other, str), "member")
        with self.db:
            count = self.db.execute("UPDATE team_met SET quiet=1 WHERE room=? AND workspace=? AND a=? AND b=? AND quiet=0",
                                    (room, w, *sorted((member, other)))).rowcount
            if not count:
                raise HTTPException(409, "This overlap is gone already")
            self.moved(room)
        return [("quiet", name, (member, other), [])]

    def commit(self, room, member, person, data):
        w, commit = data.get("workspace"), data.get("commit")
        name = self.workspace(room, w)
        need(isinstance(commit, str) and COMMIT.fullmatch(commit), "commit")
        row = dict(commit=commit, branch=words(data.get("branch", ""), 200, "branch", True), subject=words(data.get("subject"), 200, "commit"),
                   note=words(data.get("note", ""), 500, "note", True), files=number(data.get("files", 0)), pushed=data.get("pushed") is True)
        with self.db:
            self.db.execute("DELETE FROM team_commits WHERE room=? AND (at<? OR member=? AND workspace=? AND json_extract(data,'$.commit')=?)",
                            (room, time.time() - AGE, member, w, commit))
            self.db.execute("INSERT INTO team_commits VALUES(?,?,?,?,?,?,?)", (secrets.token_hex(16), room, member, person, w, json.dumps(row), time.time()))
            self.db.execute("""DELETE FROM team_commits WHERE room=? AND id NOT IN
                (SELECT id FROM team_commits WHERE room=? ORDER BY at DESC,rowid DESC LIMIT ?)""", (room, room, SHOWN))
            self.moved(room)
        return [("commit", name, None, [commit[:7], row["subject"], row["files"]])]


def sentence(event, me, person):
    """The grey line. `person(member ID)` gives a name."""
    kind, workspace, pair, extra = event
    if kind == "started":
        return f"{me} is working on “{extra[0]}” in {workspace}" + (f" · branch {extra[1]}" if extra[1] else "")
    if kind == "stopped":
        return f"{me} no longer shows their work in {workspace}."
    if kind == "commit":
        return f"{me} shared commit {extra[0]} in {workspace}: “{extra[1]}” · {extra[2]} {'file' if extra[2] == 1 else 'files'}"
    a, b = (person(m) for m in pair)
    if kind == "met":
        more = f" and {len(extra) - 3} more" if len(extra) > 3 else ""
        return f"{a} and {b} are changing the same lines in {workspace}: {', '.join(extra[:3])}{more}. Talk before you push."
    if kind == "quiet":
        return f"{a} says the overlap with {b} in {workspace} is not a problem."
    return f"{a} and {b} no longer change the same lines in {workspace}."
