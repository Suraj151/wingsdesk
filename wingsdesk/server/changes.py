"""Read-only working-folder snapshots for the local desktop."""
import base64
import hashlib
import os
import re
import stat
from pathlib import Path
import subprocess
import threading
import time

DIFF_LIMIT = 400 * 1024
FILE_LIMIT = 1000
_slots = threading.BoundedSemaphore(2)


class ChangesError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _git(root, *args, allowed=(0,), limit=4 * 1024 * 1024, seconds=8, env=None, consume=None, cancel=None):
    if cancel and cancel.is_set():
        raise ChangesError(499, "Change request cancelled")
    from . import job_copies
    more = env if env is not None else job_copies.guard(root) if root in job_copies.bases else {}
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1", GIT_TERMINAL_PROMPT="0", **more)
    cmd = ["git", "--no-pager", "-c", "core.fsmonitor=false", *args]
    with subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        if consume is not None:
            # Large Git lists can take minutes on cold storage. Only stop a stalled
            # reader or a request whose window has left.
            finished = threading.Event()
            last = time.monotonic()

            def watch():
                while not finished.wait(.25):
                    if (cancel and cancel.is_set()) or time.monotonic() - last > 120:
                        proc.kill()
                        return

            timer = threading.Thread(target=watch, daemon=True)
        else:
            timer = threading.Timer(seconds, proc.kill)
        timer.start()
        try:
            if consume is not None:
                # A record may straddle chunks. Only the current path and page stay in memory.
                pending = b""
                while chunk := proc.stdout.read1(65536):
                    last = time.monotonic()
                    fields = (pending + chunk).split(b"\0")
                    pending = fields.pop()
                    for field in fields:
                        if consume(field) is False:
                            proc.kill()
                            return b"", True
                data = b""
            else:
                data = proc.stdout.read(limit + 1)
            if len(data) > limit:
                proc.kill()
                return data[:limit], True
            if proc.wait() not in allowed:
                raise ChangesError(503, "Git could not read changes")
            return data, False
        finally:
            if consume is not None:
                finished.set()
            else:
                timer.cancel()
            if proc.poll() is None:
                proc.kill()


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


def _snapshot(root, agent, shared, path, scope, *, full=False, offset=0, cancel=None):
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
    rows = {}
    skipped = 0
    more = truncated = False

    def add(name, status):
        nonlocal skipped, more, truncated
        try:
            label = name.decode("utf-8")
        except UnicodeError:
            truncated = True
            return
        if skipped < offset:
            skipped += 1
        elif len(rows) < FILE_LIMIT:
            rows[name] = dict(path=label, status=status, additions=None, deletions=None, binary=False)
        else:
            more = True

    status = None
    module = False

    def tracked(field):
        nonlocal status, module
        if status:
            add(field, status)
            if module and field in rows:
                rows[field]["gitlink"] = True
            status = None
        elif field.startswith(b":"):
            module = b"160000" in field[1:].split()[:2]
            status = {b"A": "added", b"D": "deleted", b"U": "conflicted"}.get(field.split()[-1], "modified")
        else:
            plus, minus, name = field.split(b"\t", 2)
            if name in rows:
                if plus == b"-":
                    rows[name]["binary"] = True
                else:
                    rows[name].update(additions=int(plus), deletions=int(minus))

    def conflict(entry):
        name = entry.split(b"\t", 1)[1]
        if name in rows:
            rows[name]["status"] = "conflicted"

    def untracked(name):
        if not name.endswith(b"/"):
            add(name, "untracked")
        return not more

    _git(root, "diff", *opts, "--raw", "--numstat", "-z", *revisions, "--", ".", consume=tracked, cancel=cancel)
    _git(root, "ls-files", "-z", "--unmerged", "--", ".", consume=conflict, cancel=cancel)
    if scope != "staged" and not more:
        _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", ".", consume=untracked, cancel=cancel)

    return dict(agent=agent, folder=root.name, shared=shared, files=list(rows.values()),
                offset=offset, page_size=FILE_LIMIT, next_offset=offset + len(rows) if more else None,
                head=head.decode().strip()[:10] or None, truncated=truncated or more,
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


def repository(root, selected):
    """Only descend into initialized, registered Git links. Never follow a folder alias."""
    from .workspace_files import parts
    if not selected:
        return root
    current = folder = root
    for item in parts(selected):
        folder /= item
        if folder.is_symlink() or not folder.is_dir():
            break
        marker = folder / ".git"
        if not marker.exists():
            continue
        config = current / ".gitmodules"
        if (marker.is_symlink() or not marker.is_file() or config.is_symlink()
                or not config.is_file() or marker.stat().st_size > 4096):
            break
        rel = folder.relative_to(current).as_posix().encode()
        entry, clipped = _git(current, "ls-files", "--stage", "-z", "--", os.fsdecode(rel))
        if clipped or not entry.startswith(b"160000 ") or entry.partition(b"\t")[2] != rel + b"\0":
            break
        paths, clipped = _git(current, "config", "-z", "--no-includes", "--file", ".gitmodules",
                              "--get-regexp", r"^submodule\..*\.path$", allowed=(0, 1))
        if clipped or not any(line.partition(b"\n")[2] == rel for line in paths.split(b"\0")):
            break
        # A checkout's .git file must point at its parent's module storage.
        base = _git(current, "rev-parse", "--absolute-git-dir")[0].rstrip(b"\n")
        modules = Path(os.fsdecode(base)) / "modules"
        prefix, _, pointer = marker.read_bytes().rstrip(b"\r\n").partition(b": ")
        if prefix != b"gitdir" or not pointer or b"\0" in pointer:
            break
        target = (folder / os.fsdecode(pointer)).resolve()
        if not target.is_relative_to(modules) or not target.is_dir():
            break
        current = folder
    return current


def _history(root, offset):
    if not _git(root, "rev-parse", "--verify", "--quiet", "HEAD", allowed=(0, 1))[0]:
        return {"commits": []}
    raw, cut = _git(root, "log", "-z", "--no-show-signature", "--format=%H%x00%s%x00%aI",
                    "--skip=" + str(offset), "-n", "26", "HEAD", "--", ".")
    if cut:
        raise ChangesError(413, "Commit history page too large")
    fields = iter(raw.decode(errors="replace").split("\0")[:-1])
    rows = [dict(id=oid, subject=title, when=at) for oid, title, at in zip(fields, fields, fields)]
    return dict(commits=rows[:25], next_offset=offset + 25 if len(rows) > 25 else None)


def collect(config, instances, agent, path=None, *, status=False, scope="all", link_token=None, offset=0, selected="", history=False, cancel=None):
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
        if selected and (not link_token or link_token.startswith("copy:")):
            raise ChangesError(400, "Select a workspace first")
        workspace = root
        root = repository(workspace, selected)
        prefix = root.relative_to(workspace).as_posix() + "/" if root != workspace else ""
        if path is not None and not path.startswith(prefix):
            raise ChangesError(404, "File outside selected repository")
        if history:
            result = _history(root, offset)
        elif status:
            result = _git_summary(root)
        else:
            result = _snapshot(root, agent, list(roots.values()).count(workspace) > 1,
                               path[len(prefix):] if path is not None else None, scope, offset=offset, cancel=cancel)
            if path is not None:
                result["path"] = path
            for row in result.get("files", []):
                row["path"] = prefix + row["path"]
                if row.pop("gitlink", False) and link_token and not link_token.startswith("copy:"):
                    if repository(workspace, row["path"]) != root:
                        row["repo"] = "submodule"
        result.update(repo_path=prefix.rstrip("/"), repo_kind="submodule" if prefix else "main")
        result.pop("_version", None)
        return result
    except (OSError, RuntimeError) as exc:
        raise ChangesError(503, "Git unavailable") from exc
    finally:
        _slots.release()
