"""Owner-local text files. The transport never supplies a root or a command."""
import atexit
import base64
import collections
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import uuid

from .changes import ChangesError

MAX = 512 * 1024
TRANSFER = 32 * 1024 * 1024


def payload(value):
    return base64.b64decode(value["base64"], validate=True) if isinstance(value, dict) else value.encode()


def pack(raw):
    if len(raw) <= MAX and b"\0" not in raw:
        try:
            return raw.decode()
        except UnicodeDecodeError:
            pass
    return {"base64": base64.b64encode(raw).decode("ascii")}



SECRET = re.compile(r"(^\.|credential|password|secret|token(?!i[sz])|id_(rsa|dsa|ed25519|ecdsa)|"
                    r"(^|[._-])keys?([._-]|$)|\.(env|key|pem|p12|pfx|jks|kdbx|keystore)$)", re.I)


PRIVATE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")


def check(condition, message="Invalid file request", status=422):
    if not condition:
        raise ChangesError(status, message)


def parts(path):
    check(isinstance(path, str) and 0 < len(path) <= 1024 and path.isprintable())
    check("\\" not in path and ":" not in path, "A name can’t contain \\ or :. Folders are separated with /, for example src/cart.py.")
    items = path.split("/")
    check(len(items) <= 64 and all(x not in ("", ".", "..") and x.casefold() not in
          (".git", ".hg", ".svn", "commondir") and len(x.encode()) <= 255 for x in items),
          "This name can’t be used. Write it like src/cart.py, without / at the start or end.")
    return items


def no_repository(folder, name):
    """Refuses a folder that is, or with a file of this name would be, Git's own: its settings can run commands here."""
    for part in ("HEAD", "objects", "refs"):
        if name.casefold() != part.casefold():
            try:
                os.stat(part, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                return
    check(False, "Protected folder", 403)


def version(text):
    return hashlib.sha256(text.encode()).hexdigest() if text is not None else ""


def identity(s):
    return [s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_mode]


def _check_ignore(root, paths, *git):
    """What Git's ignore rules hide, or None when Git can't tell."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(["git", *git, "-c", "core.fsmonitor=false", "check-ignore",
                                 "--no-index", "-z", "--stdin"], cwd=root, env=env,
                                input=b"".join(p.encode() + b"\0" for p in paths),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):  # no Git here, or it took too long
        return None
    return {s.decode() for s in result.stdout.split(b"\0") if s} if result.returncode in (0, 1) else None


_empty = {"path": None}
_empty_lock = threading.Lock()


def _empty_repository():
    """One empty repository of this process, made when first needed and used for every check: Git only reads from it.
    Made again when something took it away; removed when the process ends, and one left by a process that is gone is
    removed by the next one."""
    with _empty_lock:
        path = _empty["path"]
        if path and all(os.path.isdir(os.path.join(path, n)) for n in ("objects", "refs")) and \
                os.path.isfile(os.path.join(path, "HEAD")):
            return path
        if not path:
            _tidy_empty()
            atexit.register(_remove_empty)
        path = tempfile.mkdtemp(prefix=f"wingsdesk-git-{os.getpid()}-")
        for name in ("objects", "refs"):
            os.mkdir(os.path.join(path, name))
        Path(path, "HEAD").write_text("ref: refs/heads/none\n")
        _empty["path"] = path
        return path


def _remove_empty():
    path, _empty["path"] = _empty["path"], None
    if path:
        shutil.rmtree(path, ignore_errors=True)


def _forked():
    """A child process makes its own, so the parent's is never removed under it, nor the child's left behind."""
    global _empty_lock
    _empty_lock = threading.Lock()
    _empty["path"] = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_forked)


def _tidy_empty():
    """Empty repositories that processes which are gone left behind (killed before they could remove theirs)."""
    base = tempfile.gettempdir()
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        found = re.fullmatch(r"wingsdesk-git-(\d+)-[A-Za-z0-9_]+", name)
        if not found or int(found[1]) == os.getpid():
            continue
        try:
            os.kill(int(found[1]), 0)
            continue  # still running
        except ProcessLookupError:
            pass
        except (PermissionError, OverflowError, ValueError):
            continue
        folder = os.path.join(base, name)
        try:
            s = os.stat(folder, follow_symlinks=False)
            if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or \
                    not set(os.listdir(folder)) <= {"HEAD", "objects", "refs"}:
                continue  # only what this code makes
        except OSError:
            continue
        shutil.rmtree(folder, ignore_errors=True)


def _outside_repository(root, paths):
    """The same rules in a folder that belongs to no repository, such as an unpacked project or a folder full of projects.
    Git reads the .gitignore files there too, when it gets an empty repository of its own to work from."""
    top = next((p for p in reversed([root, *root.parents]) if (p / ".gitignore").exists()), root)
    return _check_ignore(root, paths, f"--git-dir={_empty_repository()}", f"--work-tree={top}")


def _repository(folder):
    """Has Git's own folder here. A .git file that leads nowhere is left over from a copy or a removed one."""
    note = folder / ".git"
    try:
        text = note.read_text("utf-8", "replace") if note.is_file() else ""
    except OSError:
        text = ""
    return (folder / text[7:].strip()).exists() if text.startswith("gitdir:") else os.path.lexists(note)


class _Unsure:
    """A mark that equals no other: a source of ignore rules that can't be looked at, so no earlier answer is reused."""


def _mark(path):
    """What changes when a file is changed, replaced or removed, also one put back with its old time:
    (device, inode, size, mtime, ctime). None: not there."""
    try:
        s = os.stat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return _Unsure()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


_excludes = {}  # (folder, settings files) -> (their marks, core.excludesFile)
_excludes_lock = threading.Lock()


def _excludes_file(folder, configs):
    """core.excludesFile as Git reads it for this folder (system, global and the repository's settings), or Git's default
    ($XDG_CONFIG_HOME/git/ignore, else ~/.config/git/ignore). Git is asked again only when a settings file changed."""
    key, marks = (str(folder), tuple(configs)), tuple(_mark(c) for c in configs)
    with _excludes_lock:
        seen = _excludes.get(key)
        if seen and seen[0] == marks:
            return seen[1] if seen[1] is not None else _Unsure()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        # Includes can change independently of the top-level config, including when HEAD changes.
        included = subprocess.run(["git", "config", "--no-includes", "--get-regexp", r"^include(if\..*)?\.path$"],
                                  cwd=folder, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        if included.returncode != 1:
            if included.returncode == 0:
                with _excludes_lock:
                    _excludes[key] = marks, None
                    while len(_excludes) > 1024:
                        _excludes.pop(next(iter(_excludes)))
            return _Unsure()
        result = subprocess.run(["git", "config", "--path", "--get", "core.excludesFile"], cwd=folder, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return _Unsure()  # can't tell which file: nothing is reused
    if result.returncode not in (0, 1):
        return _Unsure()
    said = result.stdout.decode("utf-8", "replace").strip()
    if not said:
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        said = os.path.join(xdg, "git", "ignore")
    elif not os.path.isabs(said):
        said = os.path.join(folder, said)
    with _excludes_lock:
        _excludes[key] = marks, said
        while len(_excludes) > 1024:
            _excludes.pop(next(iter(_excludes)))
    return said


def ignore_marks(root, path):
    """Everything Git's ignore rules for this file come from, as marks (see _mark): every .gitignore from the file's folder
    up to / (the repository that holds the workspace may begin above it; without Git the rules above count too, see
    _outside_repository), info/exclude and the settings of every repository on the way, the system and global settings
    and core.excludesFile. Another value: the answer may be another one. A .git file (a submodule, a worktree, a
    repository kept elsewhere) can't be followed safely here: such a file is never answered from before. Disk only, for a
    thread: never on the event loop."""
    folder = Path(root).joinpath(*parts(path)[:-1])
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    configs = ["/etc/gitconfig", os.path.join(os.path.expanduser("~"), ".gitconfig"), os.path.join(xdg, "git", "config")]
    marks = []
    for place in (folder, *folder.parents):
        marks.append(_mark(place / ".gitignore"))
        git = place / ".git"
        found = _mark(git)
        if found is None:
            continue
        marks.append(found)
        if git.is_dir() and not git.is_symlink():
            marks.append(_mark(git / "info" / "exclude"))
            marks.append(_mark(git / "index"))
            configs.append(str(git / "config"))
        else:
            marks.append(_Unsure())
    excludes = _excludes_file(folder, configs)
    marks += [_mark(c) for c in configs]
    marks.append(excludes if isinstance(excludes, _Unsure) else _mark(excludes))
    return tuple(marks)


def ignored(root, paths, *, plain=False):
    """What Git's ignore rules hide: those around the root, and those of every repository inside it."""
    if not paths:
        return set()
    paths = list(paths)
    unsure = "Git could not check this name, so it is not shared."  # never guess about ignore rules
    denied = None if plain else _check_ignore(root, paths)
    if denied is None:
        check(not any(_repository(p) for p in [root, *root.parents]), unsure, 403)
        denied = _outside_repository(root, paths)
        check(denied is not None, unsure, 403)
    found, inside = {}, {}
    for path in paths:
        names = path.split("/")
        for depth in range(1, len(names)):
            folder = "/".join(names[:depth])
            if folder not in found:
                found[folder] = _repository(root / folder)
            if found[folder]:
                inside.setdefault(folder, []).append("/".join(names[depth:]))
    for folder, names in inside.items():
        own = _check_ignore(root / folder, names)
        check(own is not None or len(names) < len(paths), unsure, 403)  # the folder that was asked for: say why
        denied.update(f"{folder}/{name}" for name in (names if own is None else own))
    return denied


def git_state(root):
    """Changes with a commit, with what is staged, and with the rules for ignored files outside of this folder."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    notes = ("index", "config", "info/exclude")
    said = os.fsdecode(subprocess.run(["git", "rev-parse", *(x for n in notes for x in ("--git-path", n)), "HEAD"], cwd=root, env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout)
    state = [said]
    for path in [*(root / p for p in said.split("\n")[:len(notes)]), *(p / ".gitignore" for p in root.parents)]:
        try:
            state.append(identity(os.stat(path)))
        except OSError:
            state.append(None)
    return state


def inside_repository(fd, name):
    """Whether this folder is a repository's insides (a bare one, or a .git folder under another name)."""
    try:
        return all(_there(fd, f"{name}/{n}") for n in ("HEAD", "objects", "refs"))
    except OSError:
        return False


def own_repository(fd, name):
    """"submodule" for a folder with a .git file (as Git makes them for submodules), "repo" for one with a .git folder."""
    try:
        s = os.stat(f"{name}/.git", dir_fd=fd, follow_symlinks=False)
    except OSError:
        return ""
    return "repo" if stat.S_ISDIR(s.st_mode) else "submodule" if stat.S_ISREG(s.st_mode) else ""


_modules = {}  # .gitmodules -> (its identity, the submodules' paths below the workspace)


def submodules(root, folder):
    """The submodules of the repository that holds this folder, from its .gitmodules. Read again only when it changed."""
    from .workspace_status import repository
    base = repository(str(root), folder)
    file = os.path.join(root, base, ".gitmodules")
    try:
        s = os.stat(file, follow_symlinks=False)
    except OSError:
        return set()
    if not stat.S_ISREG(s.st_mode):
        return set()
    known = _modules.get(file)
    if known and known[0] == identity(s):
        return known[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        raw = subprocess.run(["git", "config", "--file", file, "--null", "--get-regexp", r"^submodule\..*\.path$"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    lead = base + "/" if base else ""
    paths = {lead + item.partition(b"\n")[2].decode(errors="replace").strip("/") for item in raw.split(b"\0") if b"\n" in item}
    _modules[file] = identity(s), paths
    while len(_modules) > 100:
        _modules.pop(next(iter(_modules)))
    return paths


def _there(fd, path):
    try:
        os.stat(path, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def inside_git(folder):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        return subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=folder, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=5).stdout.strip() == b"true"
    except (OSError, subprocess.SubprocessError):
        return False


def names_in(folder, args, deadline):
    """Git's -z output, name by name, while it comes. Stopped at `deadline`, or when the caller has enough."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    left = deadline - time.monotonic()
    if left <= 0:
        return
    with subprocess.Popen(["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.quotepath=off", *args], cwd=folder,
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(left, proc.kill)
        timer.start()
        try:
            rest = b""
            while chunk := proc.stdout.read1(1 << 16):
                *items, rest = (rest + chunk).split(b"\0")
                for item in items:
                    try:
                        yield item.decode()
                    except UnicodeError:
                        continue
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


class NoFolder(FileNotFoundError):
    """A folder on the way to a file is not there (yet)."""


class Tree:
    def __init__(self, root, exceptions):
        self.root = root
        self.temps = {}
        self.made = {}  # folder made here -> its identity
        self.published = None
        self.exceptions = exceptions
        self.node = identity(root.stat())[:2]
        self._dot_index = {}  # one Tree per gate request
        self._dot_roots = {(): self.root}

    # Per-request read policy. Never set on a transfer or mutation transaction.
    browsing = False
    owner_view = False

    def browse(self, member):
        self.browsing = True
        self.owner_view = member is None
        return self

    def protected(self, name):
        if name.startswith("."):
            # Project dotfiles are readable. Keep credentials and private user settings protected.
            return bool(SECRET.search(name[1:]) or name.casefold().startswith(
                (".pgpass", ".s3cfg", ".boto", ".terraformrc", ".htpasswd", ".env", ".ssh", ".aws", ".gnupg", ".netrc", ".npmrc", ".pypirc", ".docker",
                 ".kube", ".gitconfig", ".bash", ".zsh", ".profile", ".config", ".local", ".history")))
        return bool(SECRET.search(name))

    def _tracked_dot(self, names, folder):
        """Only the index can open a dot path. A dot folder needs a shareable tracked descendant."""
        dot = next(i for i, n in enumerate(names) if n.startswith("."))
        # A nested repo may own the path, but cannot make an untracked dot parent visible.
        prefix = tuple(names[:dot])
        if prefix not in self._dot_roots:
            parent = self.root.joinpath(*prefix)
            try:
                if parent.resolve() != parent:
                    return False
            except (OSError, RuntimeError):
                return False
            while parent != self.root and not _repository(parent):
                parent = parent.parent
            self._dot_roots[prefix] = parent
        base = self._dot_roots[prefix]
        if base not in self._dot_index:
            files, folders = set(), set()
            self._dot_index[base] = files, folders
            try:
                for entry in names_in(base, ["ls-files", "-z", "--cached", "--stage", "--", ".*", "*/.*"],
                                      time.monotonic() + 5):
                    meta, _, path = entry.partition("\t")
                    if not meta.startswith(("100644 ", "100755 ")):
                        continue
                    try:
                        items = parts(path)
                    except ChangesError:
                        continue
                    if any(self.protected(x) for x in items):
                        continue
                    files.add(path)
                if files:
                    files.difference_update(ignored(base, files))
                for path in files:
                    parent = path.rpartition("/")[0]
                    while parent and parent not in folders:
                        folders.add(parent)
                        parent = parent.rpartition("/")[0]
            except (ChangesError, OSError, subprocess.SubprocessError):
                files.clear()
                folders.clear()
        files, folders = self._dot_index[base]
        relative = "/".join(names[len(base.relative_to(self.root).parts):])
        return relative in (folders if folder else files)

    def allowed(self, paths):
        candidates = {p for p in paths if not self.hidden(p)}
        if self.owner_view:
            return candidates
        return candidates - ignored(self.root, candidates.difference(self.exceptions))

    @contextmanager
    def parent(self, path, make=False):
        """The folder of a file, opened step by step without following links. `make` creates what is missing on the way."""
        names = parts(path)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.root, flags)
        try:
            check(identity(os.fstat(fd))[:2] == self.node, "Folder changed", 409)
            for depth, item in enumerate(names[:-1], 1):
                no_repository(fd, item)
                child = self.step(fd, item, flags, "/".join(names[:depth]) if make else "")
                os.close(fd)
                fd = child
                check(os.fstat(fd).st_dev == self.node[0], "Different filesystem", 403)
            no_repository(fd, names[-1])
            yield fd, names[-1]
        finally:
            os.close(fd)

    def step(self, fd, item, flags, make):
        try:
            return os.open(item, flags, dir_fd=fd)
        except FileNotFoundError as error:
            if not make:
                raise NoFolder(item) from error
        except NotADirectoryError as error:
            raise ChangesError(409, f"“{item}” is not a folder here. Choose another name.") from error
        try:
            os.mkdir(item, dir_fd=fd)
            self.made[make] = identity(os.stat(item, dir_fd=fd, follow_symlinks=False))[:2]
            os.fsync(fd)
        except FileExistsError:
            pass  # somebody else just made it
        return os.open(item, flags, dir_fd=fd)

    def snapshot(self, path, transfer=False):
        try:
            with self.parent(path) as (fd, name):
                return self.load(fd, name, path in self.exceptions, transfer)
        except NoFolder:
            return None, None

    def missing(self, path):
        """The folders that have to be made for this file, outermost first."""
        names = parts(path)[:-1]
        folders = ["/".join(names[:i + 1]) for i in range(len(names))]
        return [f for f in folders if not os.path.lexists(self.root / f)]

    def remove_empty(self, made):
        """Takes back folders that were made for a file: {folder: identity}. One with anything in it, and one that somebody
        else made, stays. After a crash the identity is not known (None): then only its being empty counts."""
        for folder in sorted(made, key=len, reverse=True):
            try:
                with self.parent(folder) as (fd, name):
                    if made[folder] in (None, identity(os.stat(name, dir_fd=fd, follow_symlinks=False))[:2]):
                        os.rmdir(name, dir_fd=fd)
                        os.fsync(fd)
            except (OSError, ChangesError):
                continue  # not there, or not empty; the one above may still be ours

    @staticmethod
    def load(fd, name, allow_secret=False, transfer=False):
        try:
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return None, None
        check(not stat.S_ISDIR(before.st_mode), f"“{name}” is a folder. Add a file name behind it, for example {name}/notes.txt.", 409)
        check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_size <= (TRANSFER if transfer else MAX),
              "Only single-link regular files up to 32 MiB can be copied." if transfer else "Only text files up to 512 KB can be used here.", 403)
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as stream:
            s = os.fstat(stream.fileno())
            check(identity(before) == identity(s), "File changed", 409)
            raw = stream.read(s.st_size + 1)
            check(len(raw) == s.st_size and (transfer or b"\0" not in raw), "Unsupported file", 403)
            check(identity(os.fstat(stream.fileno())) == identity(s), "File changed", 409)
        if transfer:
            check(allow_secret or not PRIVATE.search(raw.decode("latin1")), "Protected file", 403)
            return pack(raw), identity(s)
        text = raw.decode()
        check(allow_secret or not PRIVATE.search(text),
              "Protected file", 403)
        return text, identity(s)

    def hidden(self, path, folder=False):
        """A name that is not shown: Git's own, or one that looks like a key or a password. A folder stays when a hidden file
        that the owner opened by name is in it."""
        try:
            names = parts(path)
        except ChangesError:
            return True
        if path in self.exceptions or folder and any(x.startswith(path + "/") for x in self.exceptions):
            return False
        if any(self.protected(x) for x in names):
            return True
        return not self.owner_view and any(x.startswith(".") for x in names) and not self._tracked_dot(names, folder)

    def scan(self, folder, *, transfer=False):
        """The direct entries of one folder: ({file: size}, [folder], a mark that changes with any of them). Links are not
        followed, and what is on another file system, Git's own folders and other repositories' insides are left out."""
        if folder:
            parts(folder)
        prefix = folder + "/" if folder else ""
        files, folders, mark = {}, {}, hashlib.sha256()
        modules = submodules(self.root, folder)
        with self.parent(prefix + "placeholder") as (fd, _):
            names = sorted(os.listdir(fd))
            here = set(names)
            if {"HEAD", "objects", "refs"} <= here and all(stat.S_ISDIR(os.stat(n, dir_fd=fd, follow_symlinks=False).st_mode)
                                                           for n in ("objects", "refs")):
                return files, folders, mark.digest()  # a repository's insides: its settings can run commands
            for name in names:
                path = prefix + name
                try:
                    if name.casefold() in (".git", ".hg", ".svn") or self.hidden(path, True) and self.hidden(path):
                        continue
                    s = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except (OSError, UnicodeError):
                    continue
                mark.update(f"{name}\0{s.st_ino} {s.st_mode} {s.st_size} {s.st_mtime_ns} {s.st_ctime_ns}\0".encode(errors="surrogateescape"))
                if stat.S_ISDIR(s.st_mode):
                    if s.st_dev == self.node[0] and not self.hidden(path, True) and not inside_repository(fd, name):
                        folders[path] = own_repository(fd, name) or ("submodule" if path in modules else "")
                elif stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_size <= (TRANSFER if transfer else MAX) and not self.hidden(path):
                    files[path] = s.st_size
        mark.update(json.dumps(folders).encode())  # a submodule that was added to .gitmodules
        return files, folders, mark.digest()

    def ignore_files(self, folder, repositories=None):
        """The .gitignore files that decide about this folder's entries, as they are now."""
        names = folder.split("/") if folder else []
        found = []
        if repositories is None:
            repositories = {}
        for depth in range(len(names) + 1):
            if depth:
                base = self.root.joinpath(*names[:depth])
                if base not in repositories:
                    try:
                        repositories[base] = git_state(base) if _repository(base) else None
                    except (OSError, subprocess.SubprocessError):
                        # Unknown rules must never reuse an earlier listing or seed a later cache hit.
                        repositories[base] = uuid.uuid4().hex
                found.append(repositories[base])
            try:
                found.append(identity(os.stat(os.path.join(self.root, *names[:depth], ".gitignore"), follow_symlinks=False)))
            except OSError:
                found.append(None)
        return json.dumps(found)

    def rows(self, scanned, *, plain=False):
        """What of a scanned folder may be shared, folders first: [{path, size}] and [{path, folder: True, repo?}]. `repo`:
        "submodule" (in .gitmodules, or with a .git file) or "repo" (a repository of its own, with a .git folder)."""
        files, folders, _ = scanned
        denied = ignored(self.root, self._candidates(scanned), plain=plain)
        return self._visible(scanned, denied)

    def _visible(self, scanned, denied):
        if self.owner_view:
            return [dict(r, ignored=True) if r["path"] in denied else r for r in self._shown(scanned, set())]
        return self._shown(scanned, denied)

    def _candidates(self, scanned):
        files, folders, _ = scanned
        exceptional = {f for f in folders if any(x.startswith(f + "/") for x in self.exceptions)}
        return [p for p in [*files, *folders] if p not in self.exceptions and p not in exceptional]

    @staticmethod
    def _shown(scanned, denied):
        files, folders, _ = scanned
        return ([dict(path=p, folder=True, **({"repo": folders[p]} if folders[p] else {})) for p in folders if p not in denied] +
                [dict(path=p, size=files[p]) for p in files if p not in denied])

    def rows_many(self, scans):
        """rows() of several scanned folders with one question to Git. Each name is decided by itself, so the answer is the
        same; when Git can't answer for all of them together, each folder is asked by itself, as rows() does."""
        if len(scans) == 1:
            return [self.rows(scans[0])]
        lists = [self._candidates(s) for s in scans]
        try:
            denied = ignored(self.root, [p for names in lists for p in names])
        except ChangesError:
            out = []
            for scanned in scans:
                try:
                    out.append(self.rows(scanned))
                except ChangesError:
                    out.append(None)
            return out
        return [self._visible(s, denied) for s in scans]

    def shared_folders(self, folders, *, plain=False):
        """Check the requested folders together before scanning any of them."""
        allowed = set()
        candidates = []
        for folder in dict.fromkeys(folders):
            if folder and self.hidden(folder, True):
                continue
            if self.owner_view or not folder or any(x.startswith(folder + "/") for x in self.exceptions):
                allowed.add(folder)
            else:
                candidates.append(folder)
        denied = ignored(self.root, candidates, plain=plain)
        allowed.update(folder for folder in candidates if folder not in denied)
        return allowed

    def shared_folder(self, folder, *, plain=False):
        return folder in self.shared_folders([folder], plain=plain)

    def everything(self, deadline, query=""):
        """Every file below the root that may be shown, until `deadline` (time.monotonic). First the files Git keeps, in all
        repositories (a submodule is asked by itself), then the new ones that Git does not ignore: what a project is made of
        comes before what was just put into it. Without Git, the folders are read one by one. Names come before `allowed`
        is asked: callers ask it for what they keep."""
        repositories, queue = [], [""]
        while queue and time.monotonic() < deadline:
            base = queue.pop(0)
            cwd = self.root / base if base else self.root
            try:
                if base and (cwd.resolve() != cwd or not cwd.is_dir()):
                    continue
                if not base and not inside_git(cwd):
                    yield from (p for p in self.walk_names(deadline) if query in p.casefold())
                    return
            except OSError:
                continue
            repositories.append(base)
            lead = base + "/" if base else ""
            for name in names_in(cwd, ["ls-files", "-z", "-s", "--cached"], deadline):
                info, _, path = name.partition("\t")
                path = lead + path
                if info.startswith("160000 "):  # a submodule
                    if not self.hidden(path, True):
                        queue.append(path)
                elif (not query or query in path.casefold()) and not self.hidden(path):
                    yield path
        for args in self._untracked():
            for base in repositories:
                lead = base + "/" if base else ""
                for path in names_in(self.root / base if base else self.root, args, deadline):
                    path = lead + path
                    if path.endswith("/"):  # a repository of its own that Git does not manage here
                        if not self.hidden(path[:-1], True):
                            yield from self.inner(path[:-1], deadline, query)
                    elif (not query or query in path.casefold()) and not self.hidden(path):
                        yield path

    def _untracked(self):
        # Spend the result budget on ordinary source files before ignored build trees.
        yield ["ls-files", "-z", "--others", "--exclude-standard"]
        if self.owner_view:
            yield ["ls-files", "-z", "--others", "--ignored", "--exclude-standard"]

    def inner(self, base, deadline, query):
        """The files of a repository inside that its parent does not manage (one that was cloned into the workspace)."""
        cwd = self.root / base
        try:
            if cwd.resolve() != cwd or not cwd.is_dir():
                return
        except OSError:
            return
        for args in (["ls-files", "-z", "--cached"], *self._untracked()):
            for path in names_in(cwd, args, deadline):
                path = base + "/" + path
                if not path.endswith("/") and (not query or query in path.casefold()) and not self.hidden(path):
                    yield path

    WALK_FOLDERS, WALK_NAMES = 256, 4096  # folders read before Git is asked about all their names at once

    def walk_names(self, deadline, *, transfer=False):
        """The same for a folder without Git: the folders in the same order as one by one, with the rules of the tree. Git
        is asked once for a group of folders instead of once for each."""
        queue = collections.deque([""])
        while queue and time.monotonic() < deadline:
            scans, count = [], 0
            while queue and len(scans) < self.WALK_FOLDERS and count < self.WALK_NAMES and time.monotonic() < deadline:
                folder = queue.popleft()
                try:
                    scanned = self.scan(folder, transfer=True) if transfer else self.scan(folder)
                except (ChangesError, OSError, subprocess.SubprocessError):
                    continue
                scans.append(scanned)
                count += len(scanned[0]) + len(scanned[1])
            if not scans:
                continue
            try:
                answers = self.rows_many(scans)
            except (OSError, subprocess.SubprocessError):
                answers = []
                for scanned in scans:
                    try:
                        answers.append(self.rows(scanned))
                    except (ChangesError, OSError, subprocess.SubprocessError):
                        answers.append(None)
            for rows in answers:
                for row in rows or ():
                    if row.get("folder"):
                        queue.append(row["path"])
                    else:
                        yield row["path"]

    def replace(self, path, expected, text, mode):
        """Writes one file in a single step: whoever reads it sees the old or the new text, never none or half. A save
        by somebody else in between is put back and reported."""
        with self.parent(path, make=text is not None) as (fd, name):
            check(self.load(fd, name, True, True)[1] == expected, "File changed. Refresh first.", 409)
            tmp = self.temps.get(path) or ".wd-" + uuid.uuid4().hex
            ours = linked = False
            try:
                if text is not None:
                    out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
                    ours = True
                    with os.fdopen(out, "wb") as stream:
                        stream.write(payload(text))
                        stream.flush()
                        os.fchmod(out, mode & 0o777)
                        os.fsync(out)
                if not expected:
                    os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)  # refuses an existing file
                    linked = True
                else:
                    if text is None:
                        os.rename(name, tmp, src_dir_fd=fd, dst_dir_fd=fd)
                        ours = True
                    else:
                        swap(fd, tmp, name)
                    saved = os.stat(tmp, dir_fd=fd, follow_symlinks=False)
                    if identity(saved)[:3] != expected[:3] or saved.st_nlink != 1:
                        ours = False  # somebody's work: from here on it is never deleted
                        if text is None:
                            os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                        else:
                            swap(fd, tmp, name)
                        ours = True
                        raise ChangesError(409, "File changed during save")
                if self.published:
                    stamp = identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) if text is not None else None
                    self.published(path, stamp)
            finally:
                if ours:
                    os.unlink(tmp, dir_fd=fd)
                    if linked and self.published:  # taking the second name away changed the time of the new file
                        self.published(path, identity(os.stat(name, dir_fd=fd, follow_symlinks=False)))
                os.fsync(fd)
            return identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) if text is not None else None

    def tidy(self, path, tmp, texts):
        """Clean only this journal's staging names, including an interrupted hard link."""
        if not tmp or not re.fullmatch(r"\.wd-[0-9a-f]{32}", tmp):
            return
        self.temps[path] = tmp
        if self.missing(path):
            return  # stopped before its folder was made
        with self.parent(path) as (fd, target):
            for name in (tmp, tmp + "-old"):
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                if info.st_nlink == 2:
                    current = os.stat(target, dir_fd=fd, follow_symlinks=False)
                    if os.path.samestat(info, current):
                        os.unlink(name, dir_fd=fd)
                elif info.st_nlink == 1 and info.st_size <= TRANSFER:
                    # A concurrent editor's version may have been swapped into
                    # this name. Keep it unless its bytes match our journal.
                    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
                                           dir_fd=fd), "rb") as stream:
                        raw = stream.read(TRANSFER + 1)
                    if any(t is not None and payload(t).startswith(raw) for t in texts):
                        os.unlink(name, dir_fd=fd)


_libc = ctypes.CDLL(None, use_errno=True) if os.name == "posix" else None
_swap = getattr(_libc, "renameat2", None) or getattr(_libc, "renameatx_np", None)  # Linux, macOS


def swap(fd, a, b):
    """Exchanges two files of one folder in one step."""
    if _swap and not _swap(fd, os.fsencode(a), fd, os.fsencode(b), 2):
        return
    # A file system without it: the old text stays reachable under the other name, and the new one replaces it.
    spare = a + "-old"
    os.link(b, spare, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    try:
        os.replace(a, b, src_dir_fd=fd, dst_dir_fd=fd)
    except BaseException:
        os.unlink(spare, dir_fd=fd)
        raise
    os.rename(spare, a, src_dir_fd=fd, dst_dir_fd=fd)
