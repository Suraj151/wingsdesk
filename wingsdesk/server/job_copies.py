"""A job's own copy of a project: a Git worktree on its own branch, in a folder of the app.

Two agents never overwrite each other this way. Nothing here commits, merges or pushes, and the person's branch, index
and stash are never touched: "Bring into the project" writes ordinary, uncommitted changes. It writes all or nothing.
Projects are not trusted: Git runs without their hooks and filter programs, and never uses the network.
"""
from contextlib import closing, contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import unicodedata
import uuid

from . import changes, workspaces
from .changes import ChangesError
from .work_store import write_json

SPARE = 500 * 1024 * 1024  # stays free on the disk
FILES, BYTES = 5000, 200 * 1024 * 1024  # the most that is brought over at once
LISTS = 64 * 1024 * 1024
MERGE = 4 * 1024 * 1024
NAME = re.compile(r"job-\d+-[0-9a-f]{12}")
bases = {}  # copies that were opened: folder -> the commit they started from. Their changes are shown against it.
_one = threading.Lock()  # one step at a time: a second click waits and then sees what the first one did
_new_enough = False
log = logging.getLogger(__name__)


class Clash(ChangesError):
    """Nothing was written. `files`: what does not fit, and why."""

    def __init__(self, files):
        super().__init__(409, "Nothing was written. These files don’t fit into the project as it is now.")
        self.files = files


@contextmanager
def alone():
    if not _one.acquire(timeout=20):
        raise ChangesError(503, "Another copy is being worked on. Try again in a moment.")
    try:
        yield
    finally:
        _one.release()


# --- Git, without anything the project could run ---

def guard(root):
    """Environment that switches off what the project's own settings could start: hooks, filters, the network."""
    global _new_enough
    if not _new_enough:  # older versions would ignore the settings below without a word
        raw, _ = changes._git(Path(root).anchor, "version", env={})
        found = re.search(rb"(\d+)\.(\d+)", raw)
        if not found or tuple(map(int, found.groups())) < (2, 31):
            raise ChangesError(503, "Separate copies need Git 2.31 or newer. Update Git, then try again.")
        _new_enough = True
    settings = [("core.hooksPath", os.devnull), ("core.fsmonitor", "false"), ("worktree.useRelativePaths", "false")]
    raw, clipped = changes._git(root, "config", "--null", "--get-regexp", r"^filter\.", allowed=(0, 1), env=_env(settings))
    if clipped:
        raise ChangesError(503, "This project’s Git settings are too large.")
    for name in sorted({row.partition(b"\n")[0].rpartition(b".")[0] for row in raw.split(b"\0") if row}):
        settings += [(os.fsdecode(name) + "." + key, value) for key, value in
                     (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))]
    return _env(settings)


def _env(settings):
    env = dict(GIT_CONFIG_COUNT=str(len(settings)), GIT_ALLOW_PROTOCOL="none", GIT_NO_LAZY_FETCH="1")
    for n, (key, value) in enumerate(settings):
        env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = key, value
    return env


def git(root, *args, allowed=(0,), limit=LISTS, seconds=60):
    data, clipped = changes._git(root, *args, allowed=allowed, limit=limit, seconds=seconds, env=guard(root))
    if clipped:
        raise ChangesError(409, "This project is too large for a separate copy.")
    return data


def _line(root, *args, **more):
    return os.fsdecode(git(root, *args, **more).removesuffix(b"\n"))


def _names(raw):
    return [os.fsdecode(name) for name in raw.split(b"\0") if name]


# --- What is kept about each copy ---

def home(config):
    return workspaces.directory(config).resolve() / "job-copies"


def _db(config):
    db = workspaces.database(workspaces.directory(config))
    db.execute("CREATE TABLE IF NOT EXISTS job_copies(job TEXT PRIMARY KEY, body TEXT)")
    return db


def key(job):
    """Numbers are given again after a job is deleted. This isn't."""
    return str(job.get("uid") or f"{job['id']}:{job.get('created_at', '')}")


def find(config, job):
    if not home(config).is_dir():
        return None
    with closing(_db(config)) as db:
        row = db.execute("SELECT body FROM job_copies WHERE job=?", (job if isinstance(job, str) else key(job),)).fetchone()
    return json.loads(row[0]) if row else None


def _save(config, row):
    with closing(_db(config)) as db, db:
        db.execute("INSERT OR REPLACE INTO job_copies VALUES(?,?)", (row["job"], json.dumps(row)))


def _place(config, row):
    """The copy's folder. Only ever one directly in the app's own folder, with a name the app gave."""
    if not NAME.fullmatch(row["name"]):
        raise ChangesError(409, "This copy’s record is damaged.")
    return home(config) / row["name"]


def opened(config, row):
    """The copy's folder, if it is still what the app made."""
    folder = _place(config, row)
    if folder.is_symlink() or not folder.is_dir():
        raise ChangesError(409, "The folder of this copy is gone. Somebody deleted or moved it.")
    top = Path(row["project"])
    if not top.is_dir() or top.resolve() != top or not (top / ".git").exists():
        raise ChangesError(409, "The project’s folder was moved or deleted. Put it back to use this copy. The copy’s files are still there.")
    link = folder / ".git"
    try:
        same = not link.is_symlink() and link.is_file() and os.fsdecode(link.read_bytes()) == row["link"]
        same = same and (Path(row["link"].removeprefix("gitdir: ").rstrip("\r\n")) / "gitdir").is_file()
    except OSError:
        same = False
    if not same:
        raise ChangesError(409, "Git no longer knows this copy. Its files are still in the folder.")
    bases[folder] = row["base"]
    return folder


def root(config, job):
    """For reviews: the folder of the copy with this key."""
    row = find(config, job)
    if not row or row["state"] != "ready":
        raise ChangesError(409, "This job no longer has a separate copy.")
    return opened(config, row)


# --- Make one ---

def _recorded(config, top):
    """The branches the app's copies of this project have or will have: also one whose branch Git does not show yet,
    or no longer. One folder can be a workspace in several channels; their jobs' copies all branch off the same project."""
    with closing(_db(config)) as db:
        rows = [json.loads(body) for body, in db.execute("SELECT body FROM job_copies")]
    return {str(r.get("branch", "")).casefold() for r in rows if r.get("project") == str(top) and r.get("branch")}


def _branch(top, job, config=None):
    words = unicodedata.normalize("NFKD", str(job.get("title", ""))).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", "-", words)[:40].strip("-")
    taken = {name.casefold() for name in os.fsdecode(git(top, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/")).splitlines()}
    if config is not None:
        taken |= _recorded(config, top)
    start = "wingsdesk-" if "wingsdesk" in taken else "wingsdesk/"  # Git can't have both x and x/y
    wish = f"{start}job-{job['id']}" + (f"-{words}" if words else "")
    return next(name for name in (wish, *(f"{wish}-{n}" for n in range(2, 10000)))
                if name.casefold() not in taken and not any(t.startswith(name.casefold() + "/") for t in taken))


def examine(config, workspace):
    """Can this project be copied? Its folder, the part of it, its last commit and the size. Writes nothing."""
    source = workspaces.root(config, workspace["link_id"])
    if not workspaces.uses_git(source):
        raise ChangesError(409, "This project has no change tracking yet. Start it under Workspaces first.")
    if git(source, "rev-parse", "--is-inside-work-tree", allowed=(0, 128)).strip() != b"true":
        raise ChangesError(409, "Git can’t read this project.")
    base = _line(source, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", allowed=(0, 1, 128))
    if not base:
        raise ChangesError(409, "This project has no commit yet. Make your first commit, then try again.")
    top, sub = Path(_line(source, "rev-parse", "--show-toplevel")).resolve(), _line(source, "rev-parse", "--show-prefix")
    if source != top and top not in source.parents:
        raise ChangesError(409, "Git can’t read this project.")
    folder = home(config)
    if folder == top or top in folder.parents:
        raise ChangesError(409, "WingsDesk keeps its own files inside this project, so a copy would lie in it too. Choose another project.")
    if folder in top.parents:
        raise ChangesError(409, "This is already the separate copy of a job. Choose the project itself.")
    size = known = 0
    for record in git(top, "ls-tree", "-r", "-l", "-z", base).split(b"\0")[:-1]:
        info, _, name = record.partition(b"\t")
        mode, *_, length = info.split()
        if mode == b"160000":
            raise ChangesError(409, "This project contains other Git projects (submodules). A separate copy can’t be made for it yet.")
        size += int(length) if length.isdigit() else 0
        known += name.startswith(os.fsencode(sub))
    if not known:
        raise ChangesError(409, "The last commit has no files of this folder. Commit them first.")
    free = shutil.disk_usage(workspaces.directory(config)).free
    if free < size * 1.2 + SPARE:
        raise ChangesError(409, f"Not enough free disk space. The copy needs about {_mb(size)}, and {_mb(SPARE)} must stay free. "
                                f"There is {_mb(free)}. Delete something you no longer need, then try again.")
    return top, sub, base, size


def _mb(size):
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(1, round(size / 1e6))} MB"


def create(config, job, workspace):
    """`workspace`: a row of the job's channel. The page can't name a folder."""
    with alone():
        if found := find(config, job):
            return found
        top, sub, base, _ = examine(config, workspace)
        home(config).mkdir(mode=0o700, parents=True, exist_ok=True)
        row = dict(job=key(job), number=job["id"], name=f"job-{job['id']}-{uuid.uuid4().hex[:12]}", state="making",
                   workspace=workspace["name"], project=str(top), sub=sub, base=base, branch=_branch(top, job, config), link="", brought={})
        _save(config, row)
        path = _place(config, row)
        try:
            git(top, "worktree", "add", "--no-checkout", "--no-track", "-b", row["branch"], str(path), base)
            row["link"] = os.fsdecode((path / ".git").read_bytes())
            git(opened(config, row), "reset", "--hard", "--quiet", "--no-recurse-submodules", base, seconds=300)
            row["state"] = "ready"
            _save(config, row)
        except BaseException as exc:
            row["state"] = "making"
            _discard(config, row)
            if isinstance(exc, (ChangesError, OSError)):
                log.warning("No copy for job %s: %s", job["id"], exc)
                raise ChangesError(503, "The copy could not be made, and nothing of it was left behind.") from exc
            raise
        return row


# --- What changed ---

def _real(root, path):
    """Are all folders above it real ones, not links? A link could lead out of the project."""
    place = root
    for part in Path(path).parts[:-1]:
        place = place / part
        if place.is_symlink() or not place.is_dir():
            return False
    return True


def _read(root, path, data=False):
    """(kind, hash), its bytes and its rights; None for no file there. A folder or a device has no hash."""
    file = root / path
    if not _real(root, path):
        return None, b"", 0
    try:
        info = file.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None, b"", 0
    if stat.S_ISLNK(info.st_mode):
        raw = os.fsencode(os.readlink(file))
        return ("link", hashlib.sha256(raw).hexdigest()), raw, 0
    if not stat.S_ISREG(info.st_mode):
        return ("folder" if stat.S_ISDIR(info.st_mode) else "other", ""), b"", 0
    kind = "program" if info.st_mode & 0o100 else "file"
    with open(file, "rb", opener=lambda name, flags: os.open(name, flags | getattr(os, "O_NOFOLLOW", 0))) as stream:
        if data:
            raw = stream.read(BYTES + 1)
            return (kind, hashlib.sha256(raw).hexdigest()), raw, stat.S_IMODE(info.st_mode)
        return (kind, hashlib.file_digest(stream, "sha256").hexdigest()), b"", stat.S_IMODE(info.st_mode)


def _started(folder, row, path, known):
    """The file as it was when the copy was made, the way Git writes it into a folder."""
    if path not in known:
        return None, b""
    mode = known[path]
    how = ("blob",) if mode == b"120000" else ("--filters",)
    raw = git(folder, "cat-file", *how, f"{row['base']}:{path}", limit=BYTES)
    return ({b"120000": "link", b"100755": "program"}.get(mode, "file"), hashlib.sha256(raw).hexdigest()), raw


def _tree(folder, row):
    return {os.fsdecode(name): info.split()[0] for info, _, name in
            (r.partition(b"\t") for r in git(folder, "ls-tree", "-r", "-z", row["base"]).split(b"\0")[:-1])}


def _entry(saved):
    return tuple(saved) if saved else None


def pending(config, row):
    """What is in the copy and was not brought over yet: [(path, what it is now, problem)]"""
    folder = opened(config, row)
    changed = set(_names(git(folder, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--ignore-submodules=all", row["base"], "--")))
    others = set(_names(git(folder, "ls-files", "-z", "--others", "--exclude-standard")))
    nested = {p.rstrip("/") for p in others if p.endswith("/")}
    nested |= {os.fsdecode(r.partition(b"\t")[2]) for r in git(folder, "ls-files", "--stage", "-z").split(b"\0") if r.startswith(b"160000 ")}
    rows, known = [], None
    for path in sorted((changed | others | set(row["brought"])) - nested - {p + "/" for p in nested}):
        now = _read(folder, path)[0]
        if now and now[0] == "folder":
            now = None  # its files are in the list themselves
        if path in row["brought"]:
            if now == _entry(row["brought"][path]):
                continue
        elif path in others and path in changed:  # only taken off Git's list: it may be the same file
            known = _tree(folder, row) if known is None else known
            if now == _started(folder, row, path, known)[0]:
                continue
        rows.append((path, now, "It is not an ordinary file." if now and now[0] == "other" else ""))
    return rows + [(p, None, "It is a Git project of its own.") for p in sorted(nested)]


def _size(folder):
    """Its files on the disk. The history is in the project and is not stored twice."""
    total, todo = 0, [folder]
    while todo:
        try:
            with os.scandir(todo.pop()) as found:
                for item in found:
                    if item.is_dir(follow_symlinks=False):
                        todo.append(item.path)
                    else:
                        total += item.stat(follow_symlinks=False).st_size
        except OSError:
            pass
    return total


def status(config, row, *, removing=False):
    """For the page, and only when it asks."""
    result = dict(workspace=row["workspace"], branch=row["branch"], folder=str(_place(config, row) / row["sub"]).rstrip("/"),
                  size=_mb(_size(_place(config, row))), changes=None, commits=0, problem="", state=row["state"])
    if removing:
        result["seen"] = removal_key(config, row)
    if row["state"] != "ready":
        return result
    try:
        rows = pending(config, row)
        result["changes"] = len(rows)
        if removing:
            # Multiple edits can share the same timestamps. Reuse the content hashes already
            # computed by pending(), without reading large ignored build outputs.
            result["seen"] = hashlib.sha256(json.dumps([result["seen"], rows]).encode()).hexdigest()
        result["commits"] = int(_line(_place(config, row), "rev-list", "--count", f"{row['base']}..HEAD"))
    except ChangesError as exc:
        result["problem"] = str(exc)
    except OSError:
        result["problem"] = "This copy can’t be read now."
    return result


# --- Bring into the project ---

def _store(config, row, part):
    return _place(config, row).with_name(f"{row['name']}.{part}")


def _merged(was, ours, theirs):
    """Both changed the file. Git puts them together if they are in different places; None if not."""
    if any(b"\0" in x or len(x) > MERGE for x in (was, ours, theirs)):
        return None
    with tempfile.TemporaryDirectory() as folder:
        for name, data in (("ours", ours), ("was", was), ("theirs", theirs)):
            (Path(folder) / name).write_bytes(data)
        try:
            data, clipped = changes._git(folder, "merge-file", "-p", "-q", "ours", "was", "theirs", limit=3 * MERGE)
        except ChangesError:
            return None
        return None if clipped else data


def _leaves(path, target):
    """Does a link in the copy point out of the project?"""
    target = os.fsdecode(target)
    end = os.path.normpath(os.path.join(os.path.dirname(path), target))
    return os.path.isabs(target) or bool(Path(target).anchor) or end == ".." or end.startswith(".." + os.sep)


def _plan(config, row):
    """Every step, with what is in the project now. Writes nothing."""
    folder, top = opened(config, row), Path(row["project"])
    rows = pending(config, row)
    if len(rows) > FILES:
        raise ChangesError(409, f"These are more than {FILES} files. That is too much to bring over at once.")
    known, gone = _tree(folder, row), {path for path, now, problem in rows if now is None and not problem}
    steps, clashes, total = [], [], 0
    for path, now, problem in rows:
        def clash(why):
            clashes.append(dict(path=path, why=why))
        if problem:
            clash(problem)
            continue
        if any(part.casefold() == ".git" for part in Path(path).parts):
            clash("It belongs to Git itself.")
            continue
        found, new, rights = _read(folder, path, True)
        if found and found[0] == "folder":
            found = None
        if path in row["brought"]:
            was = _entry(row["brought"][path])
            old = (_store(config, row, "brought") / was[1]).read_bytes() if was else b""
        else:
            was, old = _started(folder, row, path, known)
        have, mine, mode = _read(top, path, True)
        total += len(new) + len(mine)
        if total > BYTES:
            raise ChangesError(409, "The changed files are too large to bring over at once.")
        if found != now:
            raise ChangesError(409, "Somebody is changing files in the copy right now. Wait until the agent has finished, then try again.")
        step = dict(path=path, now=now, new=now, data=new, have=have, mine=mine, mode=mode, rights=rights, merged=False, same=False)
        above = next((p.as_posix() for p in reversed(Path(path).parents[:-1]) if (top / p).is_symlink() or (top / p).exists() and not (top / p).is_dir()), None)
        if above and now is None:
            steps.append({**step, "same": True})  # it is no longer there
        elif above and above not in gone:
            clash("In the project one of its folders is a link or a file.")
        elif now and now[0] == "link" and _leaves(path, new):
            clash("It is a link that leads out of the project.")
        elif have == now:
            steps.append({**step, "same": True})
        elif have and have[0] == "folder":
            inside = {(Path(b) / f).relative_to(top).as_posix() for b, dirs, files in os.walk(top / path)
                      for f in files + [d for d in dirs if (Path(b) / d).is_symlink()]}
            if now is None:
                steps.append({**step, "same": True})
            elif inside <= gone:
                steps.append({**step, "have": None})
            else:
                clash("The project has a folder with this name.")
        elif have == was:
            steps.append(step)
        elif was is None:
            clash("The project has another file with this name.")
        elif have is None:
            clash("It was deleted in the project and changed in the copy.")
        elif now is None:
            clash("It was changed in the project and deleted in the copy.")
        else:
            both = None if {"link", "other"} & {was[0], have[0], now[0]} else _merged(old, mine, new)
            if both is None:
                clash("It was changed in the project and in the copy, in the same place.")
            else:
                kind = now[0] if now[0] != was[0] else have[0]
                steps.append({**step, "new": (kind, hashlib.sha256(both).hexdigest()), "copied": new, "data": both, "merged": True})
    seen = hashlib.sha256(json.dumps([[s["path"], s["now"], s["have"], s["new"]] for s in steps]).encode()).hexdigest()
    return steps, clashes, seen


def _label(path):
    return os.fsencode(path).decode("utf-8", "replace")


def _row(config, job):
    row = find(config, job)
    if not row or row["state"] != "ready":
        raise ChangesError(404, "This job has no separate copy.")
    return row


def preview(config, job):
    """What would come over, for the question before it does."""
    with alone():
        row = _row(config, job)
        steps, clashes, seen = _plan(config, row)
    what = lambda s: "deleted" if s["now"] is None else "new" if s["have"] is None else "merged" if s["merged"] else "changed"
    return dict(seen=seen, project=row["project"], workspace=row["workspace"],
                files=[dict(path=_label(s["path"]), what=what(s)) for s in steps if not s["same"]],
                same=sum(s["same"] for s in steps), clashes=[{**c, "path": _label(c["path"])} for c in clashes])


def bring(config, job, seen):
    """All or nothing. `seen` names what the person was shown: anything else is refused."""
    with alone():
        row = _row(config, job)
        top, step = Path(row["project"]), _store(config, row, "step")
        opened(config, row)
        if left := _settle(row, step):
            raise ChangesError(409, _stuck(left, step))
        steps, clashes, now = _plan(config, row)
        if clashes:
            raise Clash([{**c, "path": _label(c["path"])} for c in clashes])
        if now != seen:
            raise ChangesError(409, "Nothing was written: files changed since you looked. Look at the list again.")
        work, mark = [s for s in steps if not s["same"]], uuid.uuid4().hex
        if shutil.disk_usage(top).free < sum(len(s["data"]) for s in work) + 50 * 1024 * 1024:
            raise ChangesError(409, "Not enough free disk space. Nothing was written.")
        for s in steps:  # what the next time is compared with
            _keep(_store(config, row, "brought"), s["now"], s.get("copied", s["data"]))
        for s in work:
            _keep(step, s["have"], s["mine"])
        made = {p.as_posix() for s in work if s["new"] for p in Path(s["path"]).parents[:-1] if not (top / p).is_dir()}
        write_json(step / "steps.json", dict(id=mark, dirs=sorted(made, key=len, reverse=True), files=[
            {k: s[k] for k in ("path", "have", "new", "mode")} for s in work]))
        try:
            for s in sorted(work, key=lambda s: s["new"] is not None):  # first what goes: a file may become a folder
                there = _read(top, s["path"])[0]
                if there != s["have"] and not (s["have"] is None and there == ("folder", "")):
                    raise ChangesError(409, "a file changed while it was brought over")
                if s["new"] is None:
                    (top / s["path"]).unlink()
                    _prune(top, s["path"], top / row["sub"])
                else:
                    _write(top, s["path"], s["new"][0], s["data"], s["mode"] or s["rights"], mark)
            row["brought"].update({s["path"]: s["now"] for s in steps})
            row["done"] = mark
            _save(config, row)
        except BaseException as exc:
            left = _undo(top, step)
            log.warning("Nothing was brought over for %s: %s", row["name"], exc)
            if not isinstance(exc, Exception):
                raise
            raise ChangesError(409, _stuck(left, step) if left else "It did not work, and everything was put back as it was. Try again.") from exc
        shutil.rmtree(step, ignore_errors=True)
        return dict(files=len(work))


def _stuck(left, step):
    return ("It did not work. These files could not be put back: " + ", ".join(map(_label, left[:10]))
            + f". Their earlier versions are kept in {step}.")


def _keep(folder, entry, data):
    if entry:
        folder.mkdir(mode=0o700, exist_ok=True)
        if not (folder / entry[1]).exists():
            part = folder / (entry[1] + ".part")
            part.write_bytes(data)
            part.replace(folder / entry[1])


def _prune(top, path, stay):
    """Git has no empty folders: the last file takes its folder with it."""
    for parent in Path(path).parents[:-1]:
        if stay.is_relative_to(top / parent):
            return
        try:
            (top / parent).rmdir()
        except OSError:
            return


def _write(top, path, kind, data, mode, mark):
    file = top / path
    file.parent.mkdir(parents=True, exist_ok=True)
    if not _real(top, path):
        raise ChangesError(409, "a folder became a link")
    if file.is_dir() and not file.is_symlink():
        file.rmdir()  # its files went before
    part = file.parent / f".wingsdesk-{mark}.part"
    try:
        if kind == "link":
            os.symlink(os.fsdecode(data), part)
        else:
            with open(part, "xb") as stream:
                stream.write(data)
            mode = mode or 0o644
            os.chmod(part, mode | (mode & 0o444) >> 2 if kind == "program" else mode & ~0o111)
        os.replace(part, file)
    finally:
        part.unlink(missing_ok=True)


def _undo(top, step):
    """Put the project's files back. Returns those that could not be. A file that somebody edited since stays as it is."""
    plan, left = json.loads((step / "steps.json").read_text("utf-8")), []

    def restore(s):
        have, new = _entry(s["have"]), _entry(s["new"])
        try:
            if _real(top, s["path"]):
                (top / s["path"]).with_name(f".wingsdesk-{plan['id']}.part").unlink(missing_ok=True)
            now = _read(top, s["path"])[0]
            if now == have:
                return
            if now != new:
                # A new file may keep the replacement directory open. Keep the original for a later retry.
                if have and new is None and s["path"] in plan["dirs"]:
                    left.append(s["path"])
                return
            if have is None:
                (top / s["path"]).unlink()
            else:
                _write(top, s["path"], have[0], (step / have[1]).read_bytes(), s["mode"], plan["id"])
        except (OSError, ChangesError):
            left.append(s["path"])

    # First undo writes, then remove empty directories even if the first write failed
    # after mkdir. Only then can a deleted file take the place of its directory.
    for s in plan["files"]:
        if s["new"] is not None:
            restore(s)
    for folder in plan["dirs"]:
        if _real(top, folder) and (top / folder).is_dir() and not (top / folder).is_symlink():
            try:
                (top / folder).rmdir()
            except OSError:
                pass
    for s in plan["files"]:
        if s["new"] is None:
            restore(s)
    if not left:
        shutil.rmtree(step, ignore_errors=True)
    return left


def _settle(row, step):
    """An earlier step that was cut off is put back, unless it was finished."""
    if not (step / "steps.json").is_file():
        shutil.rmtree(step, ignore_errors=True)
        return []
    if json.loads((step / "steps.json").read_text("utf-8"))["id"] == row.get("done"):
        shutil.rmtree(step, ignore_errors=True)
        return []
    return _undo(Path(row["project"]), step)


# --- Remove ---

def removal_key(config, row):
    """What the copy is at this moment, for the question before it is removed. Ignored files count too; links are not followed.
    Metadata only. status() combines this with hashes of pending changes."""
    folder = _place(config, row)
    digest = hashlib.sha256(json.dumps([row["name"], row["base"], row.get("done")]).encode())
    todo = [folder] if folder.is_dir() and not folder.is_symlink() else []
    while todo:
        path = todo.pop()
        try:
            with os.scandir(path) as found:
                items = sorted(found, key=lambda item: item.name)
        except PermissionError:
            digest.update(b"closed")  # its own line below is in the key; removing it opens it
            continue
        for item in items:
            info = item.stat(follow_symlinks=False)
            digest.update(json.dumps([item.path, info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]).encode())
            if item.is_dir(follow_symlinks=False):
                todo.append(item.path)
    return digest.hexdigest()


def remove(config, job, seen, fingerprint=None):
    """`seen`: the number of changes the person was told would be lost; None if it can't be known."""
    with alone():
        row = find(config, job)
        if not row:
            return dict(kept=None)
        current = status(config, row, removing=fingerprint is not None)
        if current["changes"] != seen or (fingerprint is not None and current["seen"] != fingerprint):
            raise ChangesError(409, "The copy changed since you looked. Nothing was removed. Review the copy and try again.")
        if left := _settle(row, _store(config, row, "step")) if Path(row["project"]).is_dir() else []:
            raise ChangesError(409, _stuck(left, _store(config, row, "step")))
        return dict(kept=_discard(config, row))


def _clear(folder):
    def again(act, path, _):
        os.chmod(os.path.dirname(path), 0o700)
        act(path)
    shutil.rmtree(folder, onerror=again)


def _discard(config, row):
    """Removes the folder the app made, and the branch unless it has commits that are nowhere else. Returns a kept branch."""
    folder, top, kept, head = _place(config, row), Path(row["project"]), None, ""
    try:
        head = _line(opened(config, row), "rev-parse", "--verify", "--quiet", "HEAD", allowed=(0, 1, 128))
    except (ChangesError, OSError):
        pass
    bases.pop(folder, None)
    if folder.is_symlink():
        folder.unlink()
    elif folder.exists():
        away = folder.with_name(".gone-" + uuid.uuid4().hex)
        folder.rename(away)  # in one step: a copy is there or not
        try:
            _clear(away)
        except OSError:
            log.warning("%s is cleared at the next start", away)
    for part in ("brought", "step"):
        shutil.rmtree(_store(config, row, part), ignore_errors=True)
    if top.is_dir() and (top / ".git").exists():
        branch, elsewhere = row["branch"], ("--branches", "--tags", "--remotes", "HEAD")
        try:
            git(top, "worktree", "remove", "--force", "--force", str(folder), allowed=(0, 128))  # only Git's note of it is left
            tip = _line(top, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, allowed=(0, 1, 128))
            if head and head != tip and int(_line(top, "rev-list", "--count", head, "--not", *elsewhere)):
                kept = branch + "-" + head[:8]  # commits the agent made beside its branch
                git(top, "update-ref", "refs/heads/" + kept, head, "0" * len(head))
            if tip and (row["state"] != "making" or tip == row["base"]):
                if int(_line(top, "rev-list", "--count", "refs/heads/" + branch, "--not", "--exclude=" + branch, *elsewhere)):
                    kept = branch
                else:
                    git(top, "branch", "-D", "--quiet", "--", branch)
        except ChangesError as exc:
            log.warning("The branch %s was left: %s", branch, exc)
            kept = kept or (branch if row["state"] == "ready" else None)
    with closing(_db(config)) as db, db:
        db.execute("DELETE FROM job_copies WHERE job=?", (row["job"],))
    return kept


def recover(config):
    """At the start: nothing half-made stays, if the app or the computer stopped in the middle."""
    if not home(config).is_dir():
        return
    with alone():
        with closing(_db(config)) as db:
            rows = [json.loads(body) for body, in db.execute("SELECT body FROM job_copies")]
        for row in rows:
            try:
                if row["state"] == "making":
                    _discard(config, row)
                elif Path(row["project"]).is_dir():
                    _settle(row, _store(config, row, "step"))
            except (OSError, ValueError, KeyError, ChangesError):
                log.exception("The copy %s could not be put in order", row.get("name"))
        for gone in home(config).glob(".gone-*"):
            shutil.rmtree(gone, ignore_errors=True)


# --- For agents ---

def told(config, job):
    """What an agent in this job is told: where to work. None without a copy."""
    try:
        row = find(config, job)
    except (OSError, ValueError, sqlite3.Error):
        return dict(folder=None, rule="The app can't read whether this job has its own copy of a project. Ask the person before you change files.")
    if not row or row["state"] != "ready":
        return None
    try:
        opened(config, row)
    except ChangesError as exc:
        return dict(folder=None, rule=f"This job had its own copy of #{row['workspace']}, but it can't be used: {exc} Ask the person before you change files.")
    return dict(folder=str(_place(config, row) / row["sub"]).rstrip("/"), branch=row["branch"],
                rule=f"Change files for this job only in this folder: it is the job's own copy of #{row['workspace']}. Leave the project's own folder alone. "
                     f"Don't commit, switch the branch, merge or push. A person brings the changes over. "
                     f"To show them, call chat_show_changes(workspace='job-{row['number']}').")


def as_workspace(config, jobs, channel, name):
    """The row for chat_show_changes(workspace='job-12'), only for a job of this channel."""
    found = re.fullmatch(r"#?job-(\d{1,9})", name or "", re.A)
    job = jobs.get(int(found[1])) if found and jobs else None
    if not job or job.get("channel", "general") != channel or not find(config, job):
        return None
    return dict(id=hashlib.sha256(key(job).encode()).hexdigest()[:32], name=f"job-{job['id']}", link_id="copy:" + key(job))
