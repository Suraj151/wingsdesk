"""Static files with content fingerprints, so a launch reuses the browser's copies and an update never shows stale ones.

The page names its files as /static/name?v=N. When it is served, each N becomes a short hash of the file's content,
and a request whose v= is that hash may be kept by the browser for a year without asking again ("immutable"), the
standard way to cache versioned assets. A changed file gets a new hash, so a new address; a forgotten N bump no longer
matters. Other requests (no v=, or a v= that is not the current hash) keep the usual ETag and Last-Modified checks.
"""

import hashlib
import os
import re
from pathlib import Path

from starlette.staticfiles import StaticFiles

IMMUTABLE = "public, max-age=31536000, immutable"
_REF = re.compile(r'((?:src|href)="/static/)([^"?#]+)\?v=[^"#]*"')
_hashes: dict[str, tuple[tuple[int, int], str]] = {}


def fingerprint(path) -> str | None:
    """12 hex digits of the file's SHA-256, remembered until its size or modification time changes."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    path = os.fspath(path)
    key, seen = (st.st_mtime_ns, st.st_size), _hashes.get(path)
    if seen and seen[0] == key:
        return seen[1]
    try:
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        return None
    _hashes[path] = (key, digest)
    return digest


def fingerprinted(html: str, static_dir: Path) -> str:
    """The page with each src/href="/static/name?v=..." pointing at the file's current fingerprint."""
    root = os.fspath(static_dir)

    def swap(m):
        name = m.group(2)
        if os.path.isabs(name) or ".." in name.split("/") or "\\" in name:
            return m.group(0)  # only files inside the static folder
        digest = fingerprint(os.path.join(root, name))
        return f'{m.group(1)}{name}?v={digest}"' if digest else m.group(0)
    return _REF.sub(swap, html)


class Assets(StaticFiles):
    """StaticFiles that marks a request immutable when its v= is the file's current fingerprint."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            query = scope.get("query_string", b"").decode("latin-1")
            v = next((p[2:] for p in query.split("&") if p.startswith("v=")), None)
            if v and len(v) == 12:
                # The file was found and served above, so its place is known: one stat, no second lookup.
                if fingerprint(os.path.join(self.directory, path)) == v:
                    response.headers["Cache-Control"] = IMMUTABLE
        return response
