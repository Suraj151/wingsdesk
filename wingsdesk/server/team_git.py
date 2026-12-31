"""Local Git comparisons. Only explicit fetch updates remote-tracking refs."""
import hmac
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

from .changes import _git, ChangesError
from .workspace_files import SECRET, Tree


def _run(root, *args, allowed=(0,)):
    data, clipped = _git(root, *args, allowed=allowed, limit=32 << 20)
    if clipped:
        raise ChangesError(413, "Git result too large to compare safely")
    return data


def _line(root, *args, **kw):
    return _run(root, *args, **kw).removesuffix(b"\n").decode()


def _head(root):
    return _line(root, "rev-parse", "--verify", "-q", "HEAD", allowed=(0, 1))


def _resolve(root, oid):
    if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", oid):
        return ""
    return _line(root, "rev-parse", "--verify", "-q", "--end-of-options",
                 oid + "^{commit}", allowed=(0, 1, 128))


def _base(root, a, b):
    return _line(root, "merge-base", a, b, allowed=(0, 1)) if a and b else ""


def _visible(name, tree):
    parts = name.split("/")
    if any(p.startswith(".") for p in parts):
        if tree.hidden(name):
            return False
    elif any(SECRET.search(p) for p in parts):
        return False
    return (not any(p.lower() in {"dist", "node_modules"} for p in parts)
            and not parts[-1].lower().endswith((".lock", ".lockb", "-lock.json", "-lock.yaml", "shrinkwrap.json")))


def _diff(root, *revs):
    raw = _run(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
               "--no-relative", "--raw", "--no-abbrev", "-z", *revs, "--", ".")
    fields = iter(raw.split(b"\0")[:-1])
    for header, path in zip(fields, fields):
        old, new, a, b, _ = header[1:].decode().split()
        yield os.fsdecode(path), (old, a), (new, b)


def _blob(root, entry):
    mode, oid = entry
    if mode == "000000":
        return None
    if mode == "160000":
        return mode, oid.encode()
    return mode, _run(root, "cat-file", "blob", oid)


def _current(top, name):
    path = top
    try:
        for part in name.split("/")[:-1]:
            path /= part
            if not stat.S_ISDIR(path.lstat().st_mode):
                return "blocked", b""
        path /= name.split("/")[-1]
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            return "120000", os.fsencode(os.readlink(path))
        if not stat.S_ISREG(info.st_mode):
            return "blocked", b""
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)
                               | getattr(os, "O_NOFOLLOW", 0)), "rb") as f:
            data = f.read((32 << 20) + 1)
        if len(data) > 32 << 20:
            raise ChangesError(413, "File too large to compare safely")
        return ("100755" if info.st_mode & stat.S_IXUSR else "100644"), data
    except FileNotFoundError:
        return None


def _copies(folder, *values):
    names = []
    for i, value in enumerate(values):
        path = Path(folder) / str(i)
        path.write_bytes(value)
        names.append(str(path))
    return names


def _ranges(before, after):
    if before is None:
        return [[0, 0]]
    old = before[1]
    if (after is None or before[0] != after[0] or before[0] == "120000"
            or b"\0" in old or b"\0" in after[1]):
        return [[0, old.count(b"\n") + int(bool(old) and not old.endswith(b"\n"))]]
    with tempfile.TemporaryDirectory() as tmp:
        patch = _run(tmp, "diff", "--no-index", "--no-color", "--no-ext-diff",
                     "--no-textconv", "-U0", "--", *_copies(tmp, old, after[1]), allowed=(0, 1))
    ranges = []
    for start, count in re.findall(rb"^@@ -(\d+)(?:,(\d+))? \+", patch, re.M):
        size = int(count or 1)
        lo = int(start) - int(size > 0)
        ranges.append([lo, lo + size])
    return ranges or [[0, 0]]


def _files(root, base, key, wanted=None):
    top = Path(_line(root, "rev-parse", "--show-toplevel"))
    rev = base or _line(root, "hash-object", "-t", "tree", "--stdin")
    paths = {name: old for name, old, _ in _diff(root, rev)}
    for name in _run(root, "ls-files", "--full-name", "-z", "--others",
                     "--exclude-standard", "--", ".").split(b"\0")[:-1]:
        paths.setdefault(os.fsdecode(name), ("000000", ""))
    files, more = [], 0
    tree = Tree(top, ())
    for name in sorted(paths):
        if not _visible(name, tree) or (wanted is not None and name not in wanted):
            continue
        if name.encode(errors="replace") != os.fsencode(name):  # not UTF-8, so it can't be told to anyone
            more += 1
            continue
        if wanted is None and len(files) >= 300:
            more += 1
            continue
        current = _current(top, name)
        if current and current[0] == "blocked":
            continue
        old = _blob(root, paths[name])
        if current == old:
            continue
        ranges = _ranges(old, current)
        if wanted is None:
            more += max(0, len(ranges) - 200)
            ranges = ranges[:200]
        payload = b"deleted" if current is None else current[0].encode() + b"\0" + current[1]
        files.append(dict(path=name, ranges=ranges, new=old is None,
                          hash=hmac.digest(key.encode() if isinstance(key, str) else key,
                                           payload, "sha256").hex()))
    return files, more


def summary(root, team="", key=""):
    branch = _line(root, "symbolic-ref", "--short", "-q", "HEAD", allowed=(0, 1))
    head = _head(root)
    refs = _line(root, "for-each-ref", "--format=%(refname:strip=2) %(symref)", "refs/remotes")
    teams = [row.split(" ")[0] for row in refs.splitlines() if row.endswith(" ")]
    if not team:
        upstream = _line(root, "rev-parse", "--symbolic-full-name", "@{upstream}",
                         allowed=(0, 128)).removeprefix("refs/remotes/")
        default = _line(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD",
                        allowed=(0, 1)).removeprefix("refs/remotes/")
        candidates = [default, "origin/main", "origin/master"]
        if upstream.partition("/")[2] != branch:
            candidates.insert(0, upstream)
        team = next((t for t in candidates if t in teams), "")
    if team and team not in teams:
        raise ChangesError(422, "Unknown team branch")
    base = _base(root, head, "refs/remotes/" + team) if team else head
    files, more = _files(root, base, key)
    return dict(branch=branch, team=team, base=base, teams=teams, files=files, more=more)


def clashes(root, mine, theirs, key=""):
    other = {item["path"]: item for item in theirs["files"]}
    files = mine["files"]
    if mine["base"] != theirs["base"]:
        base = _resolve(root, theirs["base"])
        if not base:
            return None
        files, _ = _files(root, base, key, other)
    result = []
    for item in files:
        peer = other.get(item["path"])
        if not peer or item["hash"] == peer["hash"]:
            continue
        for a, b in item["ranges"]:
            for c, d in peer["ranges"]:
                if max(a, c) <= min(b, d):
                    result.append(dict(path=item["path"], lines=[max(a, c), min(b, d)]))
    return result


def commits(root, limit=20):
    if not _head(root):
        return []
    log = _run(root, "log", "-z", "--no-show-signature", "--format=%H%x00%s%x00%an%x00%aI",
               "-n", str(max(0, min(int(limit), 100))), "HEAD", "--", ".")
    fields = iter(log.decode(errors="replace").split("\0")[:-1])
    result = []
    for oid, subject, author, when in zip(fields, fields, fields, fields):
        pushed = bool(_run(root, "for-each-ref", "--count=1", "--contains=" + oid,
                           "--format=%(objectname)", "refs/remotes"))
        names = _run(root, "diff-tree", "--root", "--no-commit-id", "--name-only",
                     "--no-renames", "--first-parent", "-m", "-r", "-z", oid, "--", ".")
        result.append(dict(id=oid, subject=subject, author=author, when=when,
                           files=len(set(names.split(b"\0")[:-1])), pushed=pushed))
    return result


def fetch(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="false", SSH_ASKPASS="false",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes", GCM_INTERACTIVE="Never")
    deadline = time.monotonic() + 60
    for remote in _line(root, "remote").splitlines():
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", remote):
            raise ChangesError(422, "Invalid remote name")
        cmd = ["git", "-c", "credential.interactive=false", "fetch", "--no-tags",
               "--no-write-fetch-head", "--no-recurse-submodules", "--no-auto-maintenance",
               "--refmap=", remote, "+refs/heads/*:refs/remotes/" + remote + "/*"]
        try:
            subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=max(0, deadline - time.monotonic()), check=True)
        except subprocess.SubprocessError as exc:
            raise ChangesError(503, "Could not fetch remote branches") from exc


def _conflict(old, local, incoming):
    if local and local[0] == "blocked":
        return True
    if local in (old, incoming) or incoming == old:
        return False
    if not all((old, local, incoming)):
        return True
    if any(not mode.startswith("100") or b"\0" in data for mode, data in (old, local, incoming)):
        return True
    with tempfile.TemporaryDirectory() as tmp:
        paths = _copies(tmp, local[1], old[1], incoming[1])
        try:
            _run(tmp, "merge-file", "--quiet", "--", *paths)
            return False
        except ChangesError:
            return True


def try_merge(root, commit):
    oid = _resolve(root, commit)
    head = _head(root)
    if not oid:
        return dict(state="missing", files=0, conflicts=[])
    base = _base(root, head, oid)
    if base == oid:
        return dict(state="included", files=0, conflicts=[])
    rev = base or _line(root, "hash-object", "-t", "tree", "--stdin")
    top = Path(_line(root, "rev-parse", "--show-toplevel"))
    count, conflicts = 0, []
    for name, old, new in _diff(root, rev, oid):
        count += 1
        if _conflict(_blob(root, old), _current(top, name), _blob(root, new)):
            conflicts.append(os.fsencode(name).decode(errors="replace"))
    return dict(state="conflict" if conflicts else "clean", files=count, conflicts=conflicts)
