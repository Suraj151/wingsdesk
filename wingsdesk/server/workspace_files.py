"""Owner-local text files. The transport never supplies a root or a command."""
from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import uuid

from .changes import ChangesError

MAX = 512 * 1024
SECRET = re.compile(r"(^\.|credential|password|secret|token(?!i[sz])|id_(rsa|dsa|ed25519|ecdsa)|"
                    r"(^|[._-])keys?([._-]|$)|\.(env|key|pem|p12|pfx|jks|kdbx|keystore)$)", re.I)


def check(condition, message="Invalid file request", status=422):
    if not condition:
        raise ChangesError(status, message)


def parts(path):
    check(isinstance(path, str) and 0 < len(path) <= 1024 and path.isprintable()
          and "\\" not in path and ":" not in path)
    items = path.split("/")
    check(len(items) <= 64 and all(x not in ("", ".", "..") and x.casefold() not in
          (".git", ".hg", ".svn", "commondir") and len(x.encode()) <= 255 for x in items))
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


def ignored(root, paths):
    if not paths:
        return set()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", "-c", "core.fsmonitor=false", "check-ignore",
                             "--no-index", "-z", "--stdin"], cwd=root, env=env,
                            input=b"".join(p.encode() + b"\0" for p in paths),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    if result.returncode not in (0, 1):
        # Non-Git folders can be shared. Never guess about ignore rules.
        check(not any((p / ".git").exists() or (p / ".gitignore").exists()
                      for p in [root, *root.parents]), "Unable to verify ignored files", 403)
        return {path for path in paths if any((p / ".gitignore").exists()
                for p in (root / path).parents if root in p.parents)}
    return {s.decode() for s in result.stdout.split(b"\0") if s}


class Tree:
    def __init__(self, root, exceptions):
        self.root = root
        self.temps = {}
        self.published = None
        self.exceptions = exceptions
        self.node = identity(root.stat())[:2]

    def allowed(self, paths):
        candidates = {p for p in paths if p not in self.exceptions}
        denied = ignored(self.root, candidates)
        return {p for p in paths if p in self.exceptions or
                (p not in denied and not any(SECRET.search(x) for x in parts(p)))}

    @contextmanager
    def parent(self, path):
        names = parts(path)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.root, flags)
        try:
            check(identity(os.fstat(fd))[:2] == self.node, "Folder changed", 409)
            for item in names[:-1]:
                no_repository(fd, item)
                child = os.open(item, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                check(os.fstat(fd).st_dev == self.node[0], "Different filesystem", 403)
            no_repository(fd, names[-1])
            yield fd, names[-1]
        finally:
            os.close(fd)

    def snapshot(self, path):
        with self.parent(path) as (fd, name):
            return self.load(fd, name, path in self.exceptions)

    @staticmethod
    def load(fd, name, allow_secret=False):
        try:
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return None, None
        check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_size <= MAX,
              "Only small regular text files are available", 403)
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as stream:
            s = os.fstat(stream.fileno())
            check(identity(before) == identity(s), "File changed", 409)
            raw = stream.read(MAX + 1)
            check(len(raw) <= MAX and b"\0" not in raw, "Unsupported file", 403)
            check(identity(os.fstat(stream.fileno())) == identity(s), "File changed", 409)
        text = raw.decode()
        check(allow_secret or not re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text),
              "Protected file", 403)
        return text, identity(s)

    def listing(self, folder):
        if folder:
            parts(folder)
        prefix = folder + "/" if folder else ""
        found = {}
        # Refuse symlinked directory components before walking.
        with self.parent(prefix + "placeholder") as (fd, _):
            seen = 0
            for base, dirs, names, current in os.fwalk(".", dir_fd=fd, follow_symlinks=False):
                seen += len(names) + len(dirs)
                check(seen <= 20000, "Choose a smaller folder", 413)
                rel = prefix + (base[2:] + "/" if base != "." else "")
                if "HEAD" in names and {"objects", "refs"} <= set(dirs):
                    dirs[:] = []
                    continue
                dirs[:] = [d for d in dirs if d.casefold() not in (".git", ".hg", ".svn")
                           and (not SECRET.search(d) or any(x.startswith(rel + d + "/") for x in self.exceptions))]
                for name in names:
                    path = rel + name
                    try:
                        parts(path)
                        s = os.stat(name, dir_fd=current, follow_symlinks=False)
                    except (ChangesError, OSError, UnicodeError):
                        continue
                    if stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_size <= MAX:
                        found[path] = s.st_size
        return [dict(path=p, size=found[p]) for p in sorted(self.allowed(found))]

    def replace(self, path, expected, text, mode):
        """Writes one file in a single step: whoever reads it sees the old or the new text, never none or half. A save
        by somebody else in between is put back and reported."""
        with self.parent(path) as (fd, name):
            check(self.load(fd, name, True)[1] == expected, "File changed. Refresh first.", 409)
            tmp = self.temps.get(path) or ".wd-" + uuid.uuid4().hex
            ours = False
            try:
                if text is not None:
                    out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
                    ours = True
                    with os.fdopen(out, "wb") as stream:
                        stream.write(text.encode())
                        stream.flush()
                        os.fchmod(out, mode & 0o777)
                        os.fsync(out)
                if not expected:
                    os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)  # refuses an existing file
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
                os.fsync(fd)
            return identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) if text is not None else None

    def tidy(self, path, tmp, texts):
        """Clean only this journal's staging names, including an interrupted hard link."""
        if not tmp or not re.fullmatch(r"\.wd-[0-9a-f]{32}", tmp):
            return
        self.temps[path] = tmp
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
                elif info.st_nlink == 1 and info.st_size <= MAX:
                    # A concurrent editor's version may have been swapped into
                    # this name. Keep it unless its bytes match our journal.
                    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
                                           dir_fd=fd), "rb") as stream:
                        raw = stream.read(MAX + 1)
                    if any(t is not None and t.encode().startswith(raw) for t in texts):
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
