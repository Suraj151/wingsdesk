"""Read-only working-folder snapshots for the local desktop."""
import base64
import hashlib
import os
import re
import stat
from pathlib import Path
import subprocess
import threading

DIFF_LIMIT = 400 * 1024
FILE_LIMIT = 1000
_slots = threading.BoundedSemaphore(2)


class ChangesError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _git(root, *args, allowed=(0,), limit=4 * 1024 * 1024, seconds=8, env=None):
    from . import job_copies
    more = env if env is not None else job_copies.guard(root) if root in job_copies.bases else {}
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1", GIT_TERMINAL_PROMPT="0", **more)
    cmd = ["git", "--no-pager", "-c", "core.fsmonitor=false", *args]
    with subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(seconds, proc.kill)
        timer.start()
        try:
            data = proc.stdout.read(limit + 1)
            if len(data) > limit:
                proc.kill()
                return data[:limit], True
            if proc.wait() not in allowed:
                raise ChangesError(503, "Git could not read changes")
            return data, False
        finally:
            timer.cancel()


def _git_summary(root):
    """Read only the selected folder. Ahead/behind use local tracking refs."""
    raw, clipped = _git(root, "status", "--porcelain=v2", "--branch", "--no-renames",
                        "--untracked-files=no", "-z", "--", ".")
    result = dict(staged=0, unstaged=0, conflicts=0, upstream=None, ahead=None, behind=None,
                  truncated=clipped, draft="")
    subjects = []
    for record in raw.split(b"\0")[:-1]:
        if record.startswith(b"# branch.upstream "):
            result["upstream"] = record[18:].decode(errors="replace")
        elif record.startswith(b"# branch.ab "):
            plus, minus = record.split()[-2:]
            result.update(ahead=int(plus), behind=-int(minus))
        elif record.startswith(b"u "):
            result["conflicts"] += 1
        elif record.startswith(b"1 "):
            xy = record[2:4]
            if xy[1:] != b".":
                result["unstaged"] += 1
            if xy[:1] != b".":
                result["staged"] += 1
                if len(subjects) < 3:
                    file = record.split(b" ", 8)[8].rsplit(b"/", 1)[-1].decode(errors="replace")
                    verb = {b"A": "Add", b"D": "Remove"}.get(xy[:1], "Update")
                    subjects.append(verb + " " + " ".join(file.split())[:65])
    if subjects and not clipped and not result["conflicts"]:
        result["draft"] = ", ".join(subjects)
        if result["staged"] > len(subjects):
            result["draft"] += f' and {result["staged"] - len(subjects)} more files'
    return result


def _snapshot(root, agent, shared, path, scope, *, full=False):
    inside, _ = _git(root, "rev-parse", "--is-inside-work-tree", allowed=(0, 128))
    if inside.strip() != b"true":
        raise ChangesError(409, "No Git working tree")
    from . import job_copies
    if started := job_copies.bases.get(root):  # a job's own copy: also what the agent committed there
        head = started.encode() + b"\n"
    else:
        head, _ = _git(root, "rev-parse", "--verify", "--quiet", "HEAD", allowed=(0, 1))
    # The empty tree also works for repositories using SHA-256.
    base = head or _git(root, "hash-object", "-t", "tree", "--stdin")[0]
    opts = ["--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "--relative"]
    revision = base.strip().decode("ascii")
    if scope == "staged":
        opts.append("--cached")
    revisions = [] if scope == "unstaged" else [revision]
    if path is not None:
        return _preview(root, agent, path, opts, revisions, full=full)
    branch, _ = _git(root, "symbolic-ref", "--short", "-q", "HEAD", allowed=(0, 1))
    raw, truncated = _git(root, "diff", *opts, "--raw", "--numstat", "-z", *revisions, "--", ".")
    others, clipped = (b"", False) if scope == "staged" else _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", ".")
    conflicts, partial = _git(root, "ls-files", "-z", "--unmerged", "--", ".")
    truncated |= clipped or partial
    rows = {}

    def add(name, status):
        nonlocal truncated
        if len(rows) >= FILE_LIMIT and name not in rows:
            truncated = True
            return
        try:
            label = name.decode("utf-8")
        except UnicodeError:
            truncated = True
            return
        rows[name] = dict(path=label, status=status, additions=None, deletions=None, binary=False)

    fields = iter(raw.split(b"\0")[:-1])
    for field in fields:
        if field.startswith(b":"):
            name = next(fields, None)
            if name is not None:
                add(name, {b"A": "added", b"D": "deleted", b"U": "conflicted"}.get(
                    field.split()[-1], "modified"))
        else:
            plus, minus, name = field.split(b"\t", 2)
            if name in rows:
                if plus == b"-":
                    rows[name]["binary"] = True
                else:
                    rows[name].update(additions=int(plus), deletions=int(minus))
    for entry in conflicts.split(b"\0")[:-1]:
        add(entry.split(b"\t", 1)[1], "conflicted")
    for name in others.split(b"\0")[:-1]:
        if name not in rows and not name.endswith(b"/"):
            add(name, "untracked")

    return dict(agent=agent, folder=root.name, shared=shared, files=list(rows.values()),
                head=head.decode().strip()[:10] or None, truncated=truncated,
                branch=branch.decode(errors="replace").rstrip() or None)


_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(?: (.*))?$")


def _review(diff):
    """Index contiguous edits by 1-based patch row and source lines on each side."""
    edits = []
    section = None
    active = None
    for row, line in enumerate(diff.split("\n"), 1):
        header = _HEADER.match(line)
        if header:
            old, new = map(int, header.group(1, 2))
            section = (header[3] or "")[:160]
            active = None
        elif section is None or line.startswith("\\"):
            continue
        elif line.startswith(" "):
            old += 1
            new += 1
            active = None
        elif line.startswith(("+", "-")):
            if active is None:
                if len(edits) >= 1000:
                    return edits, True
                active = dict(row=row, section=section, old=None, new=None, added=0, removed=0)
                edits.append(active)
            if line.startswith("+"):
                active["new"] = active["new"] or new
                active["added"] += 1
                new += 1
            else:
                active["old"] = active["old"] or old
                active["removed"] += 1
                old += 1
    return edits, False


FULL_LIMIT = 2 * 1024 * 1024
IMAGE_LIMIT = 2 * 1024 * 1024


def _image_url(data):
    # Only passive raster formats. Never serve markup from the working folder.
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        kind = "gif"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        kind = "webp"
    else:
        return None
    return f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")


def _images(root, path, revision):
    images = {"old": None, "new": None}
    entry, _ = _git(root, "ls-tree", "-z", revision, "--", path)
    info, _, name = entry.partition(b"\t")
    if name == path.encode() + b"\0" and info.startswith(b"100"):
        data, clipped = _git(root, "cat-file", "blob", info.split()[2].decode(), limit=IMAGE_LIMIT)
        if not clipped:
            images["old"] = _image_url(data)
    file = root / path
    if file.is_file() and not file.is_symlink() and file.parent.resolve() == file.parent:
        def opener(name, flags):
            return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with open(file, "rb", opener=opener) as stream:
            info = os.fstat(stream.fileno())
            if stat.S_ISREG(info.st_mode) and info.st_size <= IMAGE_LIMIT:
                data = stream.read(IMAGE_LIMIT + 1)
                if len(data) <= IMAGE_LIMIT:
                    images["new"] = _image_url(data)
    return images


def _preview(root, agent, path, opts, revisions, *, full=False):
    # Literal Git pathspecs still match entire directories. Reject directories,
    # non-canonical paths and symlinked parents before asking Git for a patch.
    file = root / path
    if (not path or "\x00" in path or Path(path).anchor or ".." in Path(path).parts
            or Path(path).as_posix() != path or path == "."
            or file.parent.resolve() != file.parent
            or (not file.is_symlink() and file.exists() and not file.is_file())):
        raise ChangesError(404, "Changed file not found")
    if not file.is_symlink() and not file.exists():
        # A deleted directory also matches all descendants in Git.
        if revisions and "--cached" not in opts:
            entry, _ = _git(root, "ls-tree", "-z", *revisions, "--", path)
        else:
            entry, _ = _git(root, "ls-files", "--stage", "-z", "--", path)
            if not entry and revisions:
                entry, _ = _git(root, "ls-tree", "-z", *revisions, "--", path)
        if not entry or entry.startswith(b"040000 ") or entry.partition(b"\t")[2] != path.encode() + b"\0":
            raise ChangesError(404, "Changed file not found")
    opts = [*opts, "--full-index"]
    patch, clipped = _git(root, "diff", *opts, *revisions, "--", path, limit=DIFF_LIMIT)
    tracked = bool(patch)
    if not tracked:
        if "--cached" in opts:
            raise ChangesError(404, "Changed file not found")
        # An empty tracked diff can also mean an ignored or unchanged file.
        other, _ = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", path)
        if other != path.encode() + b"\0" or not (file.is_symlink() or file.is_file()):
            raise ChangesError(404, "Changed file not found")
        patch, clipped = _git(root, "diff", "--no-index", *opts, "--", os.devnull, path,
                              allowed=(0, 1), limit=DIFF_LIMIT)
    binary = b"\nBinary files " in patch
    diff = "" if binary else patch.decode("utf-8", errors="replace")
    edits, limited = _review(diff)
    # A partial or binary preview cannot establish that a report is current.
    version = hashlib.sha256(patch).hexdigest() if not clipped else None
    fingerprint = version if edits else None
    extra = {}
    if full:
        extra["full"] = False
        if binary and revisions:
            extra["images"] = _images(root, path, revisions[0])
        elif not binary:
            # Keep the compact fingerprint for report matching. Git's full
            # index header identifies both blobs across the two reads.
            expanded, cut = patch, clipped
            if tracked:
                expanded, cut = _git(root, "diff", *opts, f"--unified={FULL_LIMIT}",
                                     *revisions, "--", path, limit=FULL_LIMIT)
            elif clipped:
                expanded, cut = _git(root, "diff", "--no-index", *opts, "--", os.devnull,
                                     path, allowed=(0, 1), limit=FULL_LIMIT)
            if not cut:
                if expanded.partition(b"\n@@ ")[0] != patch.partition(b"\n@@ ")[0]:
                    raise ChangesError(409, "File changed during review. Refresh and retry.")
            if not cut and expanded.count(b"\n") <= 30000 and b"\n@@ " in expanded:
                diff = expanded.decode("utf-8", errors="replace")
                edits, limited = _review(diff)
                clipped = False
                extra["full"] = True
    return dict(agent=agent, path=path, binary=binary, truncated=clipped, **extra,
                diff=diff, edits=edits, _version=version, edits_truncated=limited or clipped, fingerprint=fingerprint)


CHOSEN = "."  # in place of an agent's name: the folder the owner chose for the Changes panel


def chosen_file(directory):
    return Path(directory) / "changes-folder"


def choose(directory, folder):
    """Only the app's own folder dialog calls this. The page can't name a folder."""
    file = chosen_file(directory)
    temp = file.with_name(file.name + ".new")
    temp.write_text(str(Path(folder).resolve(strict=True)), "utf-8")
    temp.replace(file)


def _chosen(config):
    home = Path(__file__).resolve().parents[2]
    try:
        return Path(chosen_file(home / config.get("server", {}).get("data_dir", "./data")).read_text("utf-8"))
    except (OSError, UnicodeError) as exc:
        raise ChangesError(404, "No folder chosen") from exc


def collect(config, instances, agent, path=None, *, status=False, scope="all", link_token=None):
    if scope not in ("all", "staged", "unstaged"):
        raise ChangesError(400, "Invalid change scope")
    if not _slots.acquire(blocking=False):
        raise ChangesError(503, "Changes busy, retry shortly")
    try:
        configs = config.get("agents", {})
        roots = {name: (Path(__file__).resolve().parents[2] / configs[item["base"]].get("cwd", ".")).resolve()
                 for name, item in instances.items() if item["base"] in configs}
        if link_token:
            from . import workspaces
            roots[agent] = workspaces.root(config, link_token)
        elif agent == CHOSEN:
            roots[agent] = _chosen(config)
        if agent not in roots:
            raise ChangesError(404, "Unknown agent")
        root = roots[agent]
        if not root.is_dir():
            raise ChangesError(409, "Working folder unavailable")
        if status:
            return _git_summary(root)
        result = _snapshot(root, agent, list(roots.values()).count(root) > 1, path, scope)
        result.pop("_version", None)
        return result
    except (OSError, RuntimeError) as exc:
        raise ChangesError(503, "Git unavailable") from exc
    finally:
        _slots.release()
