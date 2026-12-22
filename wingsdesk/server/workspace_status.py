"""What Git says changed in a workspace, for the marks in its file tree. Never blocks the list of files: Git works in the
background, and a list is sent without marks while Git is still busy (`pending`). A repository inside the workspace (a Git
submodule, or a copy cloned into it) is asked by itself, for the open folder only."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Late
from itertools import islice
import hashlib
import os
import threading
import time

from .changes import ChangesError, _git

WAIT = 0.3      # seconds a list waits for Git before it goes without marks
SECONDS = 4     # seconds Git may take, once with submodules looked into and once without
FRESH = 60      # seconds marks are used again at most, for changes in folders that nobody has open
LIMIT = 5000    # changed files in the list of changed files

_pool = ThreadPoolExecutor(2, thread_name_prefix="git-marks")


def repository(root, folder):
    """The innermost repository of its own that holds this folder, as a path below `root` ("" for the workspace itself)."""
    names = folder.split("/") if folder else []
    for depth in range(len(names), 0, -1):
        base = "/".join(names[:depth])
        if os.path.lexists(os.path.join(root, base, ".git")):
            return base
    return ""


def holder(root, folder):
    """(repo_path, repo_kind) of the repository that holds this folder: "main" for the workspace's own, "submodule" for one
    with a .git file, "repo" for one with a .git folder."""
    base = repository(root, folder)
    if not base:
        return "", "main"
    return base, "repo" if os.path.isdir(os.path.join(root, base, ".git")) and not os.path.islink(os.path.join(root, base, ".git")) else "submodule"


def kind(xy):
    x, y = xy[:1], xy[1:2]
    if xy == "??":
        return "untracked"
    if "U" in xy or xy in ("AA", "DD"):
        return "conflicted"
    if x == "A":
        return None if y == "D" else "added"
    if "D" in xy:
        return "deleted"
    return "modified"


def sides(xy):
    """(what is staged, what is not staged) of one file, each a status or ""."""
    if kind(xy) == "conflicted":
        return "", "conflicted"
    if xy == "??":
        return "", "added"
    names = {" ": "", "A": "added", "D": "deleted"}
    return tuple(names.get(c, "modified") for c in xy)


class Found(dict):
    """{path: status}, and in `sides` for each path what is staged and what is not."""

    def __init__(self):
        super().__init__()
        self.sides = {}
        self.stamps = {}
        self.index_changes = ""


def read(root, base, pathspec, expand=False):
    """{path below the workspace: status}, Only the Changes list expands untracked folders. None without Git. Raises when Git
    is there but did not answer in time."""
    cwd = os.path.join(root, base) if base else str(root)
    try:
        prefix = _git(cwd, "rev-parse", "--show-prefix", seconds=SECONDS)[0].decode().strip()
    except (ChangesError, OSError, UnicodeError):
        return None
    for mode in ("none", "all"):  # what changed inside submodules as well, if Git manages it in time
        try:
            raw, clipped = _git(cwd, "status", "--porcelain=v1", "-z", "--no-renames",
                            "--untracked-files=all" if expand else "--untracked-files=normal",
                            f"--ignore-submodules={mode}", "--", pathspec or ".", seconds=SECONDS)
            break
        except (ChangesError, OSError):
            continue
    else:
        raise ChangesError(503, "Git did not answer in time")  # asked again the next time
    lead = base + "/" if base else ""
    found = Found()
    found.clipped = clipped
    for record in raw.split(b"\0")[:-1]:  # a cut answer ends in the middle of a name: that one is left out
        try:
            name = record[3:].decode()
        except UnicodeError:
            continue
        xy = record[:2].decode(errors="replace")
        status = kind(xy)
        if name.startswith(prefix):
            path = lead + name[len(prefix):]
            found.sides[path] = sides(xy)
            if status:
                found[path] = status
    if expand:
        # A read-only status command may refresh index stat data. Compare the
        # actual staged paths, modes and object IDs, even for an initial commit.
        if any(x for x, _ in found.sides.values()):
            staged, truncated = _git(cwd, "diff", "--cached", "--raw", "--no-abbrev", "--no-renames",
                                     "--ignore-submodules=none", "-z", seconds=SECONDS)
            found.clipped |= truncated
            found.index_changes = hashlib.sha256(staged).hexdigest()
        # Capture the version shown, even when a second edit leaves XY unchanged.
        for path in islice(found.sides, LIMIT):
            try:
                st = os.lstat(os.path.join(root, path))
                found.stamps[path] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            except OSError:
                found.stamps[path] = None
    return found


class Result:
    def __init__(self, found):
        self.git = found is not None
        self.index_changes = getattr(found, "index_changes", "")
        self.stamps = getattr(found, "stamps", {})
        self.clipped = getattr(found, "clipped", False)
        self.found = found or {}
        self.sides = getattr(found, "sides", {})
        self.whole = {p[:-1] for p, s in self.found.items() if p.endswith("/")}  # new folders: everything in them is new
        self.inside = set()  # folders with a change somewhere in them
        for path in self.found:
            names = path.rstrip("/").split("/")
            self.inside.update("/".join(names[:i]) for i in range(1, len(names) + 1 if path.endswith("/") else len(names)))
        self.files = {p: s for p, s in self.found.items() if not p.endswith("/")}

    def new(self, folder):
        names = folder.split("/") if folder else []
        return any("/".join(names[:i]) in self.whole for i in range(1, len(names) + 1))


def _read_result(root, base, pathspec, expand):
    # Build the directory index off the caller thread, once per Git response.
    return Result(read(root, base, pathspec, expand))


class Marks:
    """Git's answers, kept for as long as nothing changed. One question per repository and folder at a time."""

    def __init__(self):
        self.known, self.jobs, self.lock = {}, {}, threading.Lock()

    def forget(self, root):
        """Something changed in the workspace: Git is asked again. What it said last is shown until it answered."""
        root = str(root)
        with self.lock:
            for key in [k for k in self.known if k[0] == root]:
                self.known[key] = (None, *self.known[key][1:])
            for key in [k for k in self.jobs if k[0] == root]:
                del self.jobs[key]  # begun before the change: its answer may be an old one

    def get(self, root, base, pathspec, fresh, *, expand=False):
        """(Result or None, still busy). `fresh`: anything that changes when the answer may have changed."""
        key = (str(root), base, pathspec, expand)
        with self.lock:
            known = self.known.get(key)
            if known and known[0] == fresh and time.monotonic() - known[1] < FRESH:
                return known[2], False
            job = self.jobs.get(key)
            if not job or job[1] != fresh:
                job = self.jobs[key] = (_pool.submit(_read_result, *key), fresh, time.monotonic())
        future, asked, at = job
        try:
            result = future.result(WAIT)
        except Late:
            return (known[2] if known else None), True
        except Exception:  # Git did not answer in time, or the folder went away: no marks, and asked again the next time
            result, asked = Result(None), None
        with self.lock:
            if self.jobs.get(key) is job:
                del self.jobs[key]
                self.known[key] = (asked, at, result)
                while len(self.known) > 200:
                    self.known.pop(next(iter(self.known)))
            return self.known.get(key, (None, None, result))[2], False
