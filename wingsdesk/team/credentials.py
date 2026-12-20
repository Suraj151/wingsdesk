"""Private team membership storage, separate from room exports and project files."""
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


def _record(url, token):
    if not all(isinstance(v, str) and v.strip() and v.isprintable() for v in (url, token)):
        raise OSError("Invalid team credentials")
    return {"url": url, "token": token}


def _own_group(gid):
    """The person's own group with nobody else in it: Debian and Ubuntu make one, and new folders are writable for it."""
    try:
        import grp
        import pwd
        person, group = pwd.getpwuid(os.getuid()), grp.getgrgid(gid)
        return (gid == person.pw_gid and group.gr_name == person.pw_name and set(group.gr_mem) <= {person.pw_name}
                and not any(p.pw_gid == gid and p.pw_uid != person.pw_uid for p in pwd.getpwall()))
    except (ImportError, KeyError, OSError):
        return False


def _plain_rights(directory):
    """Whether the folder has no extended access list. With one, the group's bits are only its upper limit, and any other
    person or group in the list may write too. Not known counts as no."""
    try:
        os.getxattr(directory, "system.posix_acl_access", follow_symlinks=False)
    except OSError as exc:
        return exc.errno == errno.ENODATA
    except AttributeError:  # not Linux
        return False
    return False


class CredentialStore:
    def __init__(self, scope: str):
        if not os.path.isabs(scope):
            raise ValueError("Team credential scope must be an absolute path")
        key = hashlib.sha256(os.fsencode(os.path.normpath(scope))).hexdigest()
        self.path = Path.home() / ".local" / "state" / "wingsdesk" / "team-credentials" / (key + ".json")

    def _directory(self, create=False):
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise OSError("Private team credential storage unavailable")
        parent = self.path.parent
        private_ancestor = False
        for directory in [*reversed(parent.parents[:3]), parent]:
            if create:
                directory.mkdir(mode=0o700, exist_ok=True)
            try:
                info = directory.lstat()
            except FileNotFoundError:
                return False
            # Ubuntu often creates group-writable state folders inside a 0700 ~/.local.
            forbidden = 0 if private_ancestor else 0o022
            if forbidden and info.st_mode & 0o020 and _own_group(info.st_gid) and _plain_rights(directory):
                forbidden = 0o002
            if directory == parent:
                forbidden = 0o077
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & forbidden):
                raise PermissionError("Unsafe team credential directory")
            private_ancestor |= not (info.st_mode & 0o077)
        return True

    def read(self):
        if not self._directory():
            return None
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or info.st_mode & 0o077):
                raise PermissionError("Unsafe team credential file")
            raw = stream.read(16385)
        try:
            if len(raw) <= 16384:
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data, dict):
                    return _record(data.get("url"), data.get("token"))
        except (ValueError, RecursionError):
            pass
        raise OSError("Invalid team credential file")

    def save(self, url, token):
        payload = json.dumps(_record(url, token)).encode("utf-8")
        if len(payload) > 16384:
            raise OSError("Team credentials too large")
        self._directory(create=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(fd)
            os.replace(tmp, self.path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def clear(self):
        if self._directory():
            self.path.unlink(missing_ok=True)
