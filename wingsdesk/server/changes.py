"""Read-only working-folder snapshots for the local desktop."""
import os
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


def _git(root, *args, allowed=(0,), limit=4 * 1024 * 1024):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1", GIT_TERMINAL_PROMPT="0")
    cmd = ["git", "--no-pager", "-c", "core.fsmonitor=false", *args]
    with subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(8, proc.kill)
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


def _snapshot(root, agent, shared, path, scope):
    inside, _ = _git(root, "rev-parse", "--is-inside-work-tree", allowed=(0, 128))
    if inside.strip() != b"true":
        raise ChangesError(409, "No Git working tree")
    head, _ = _git(root, "rev-parse", "--verify", "--quiet", "HEAD", allowed=(0, 1))
    # The empty tree also works for repositories using SHA-256.
    base = head or _git(root, "hash-object", "-t", "tree", "--stdin")[0]
    opts = ["--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "--relative"]
    revision = base.strip().decode("ascii")
    if scope == "staged":
        opts.append("--cached")
    revisions = [] if scope == "unstaged" else [revision]
    if path is not None:
        return _preview(root, agent, path, opts, revisions)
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


def _preview(root, agent, path, opts, revisions):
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
    patch, clipped = _git(root, "diff", *opts, *revisions, "--", path, limit=DIFF_LIMIT)
    if not patch:
        if "--cached" in opts:
            raise ChangesError(404, "Changed file not found")
        # An empty tracked diff can also mean an ignored or unchanged file.
        other, _ = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", path)
        if other != path.encode() + b"\0" or not (file.is_symlink() or file.is_file()):
            raise ChangesError(404, "Changed file not found")
        patch, clipped = _git(root, "diff", "--no-index", *opts, "--", os.devnull, path,
                              allowed=(0, 1), limit=DIFF_LIMIT)
    binary = b"\nBinary files " in patch
    return dict(agent=agent, path=path, binary=binary, truncated=clipped,
                diff="" if binary else patch.decode("utf-8", errors="replace"))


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


def collect(config, instances, agent, path=None, *, status=False, scope="all"):
    if scope not in ("all", "staged", "unstaged"):
        raise ChangesError(400, "Invalid change scope")
    if not _slots.acquire(blocking=False):
        raise ChangesError(503, "Changes busy, retry shortly")
    try:
        configs = config.get("agents", {})
        roots = {name: (Path(__file__).resolve().parents[2] / configs[item["base"]].get("cwd", ".")).resolve()
                 for name, item in instances.items() if item["base"] in configs}
        if agent == CHOSEN:
            roots[agent] = _chosen(config)
        if agent not in roots:
            raise ChangesError(404, "Unknown agent")
        root = roots[agent]
        if not root.is_dir():
            raise ChangesError(409, "Working folder unavailable")
        if status:
            return _git_summary(root)
        return _snapshot(root, agent, list(roots.values()).count(root) > 1, path, scope)
    except (OSError, RuntimeError) as exc:
        raise ChangesError(503, "Git unavailable") from exc
    finally:
        _slots.release()
