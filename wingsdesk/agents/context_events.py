"""When an agent may have lost what it was told: the session events the prompt builder reacts to.

The wrapper owns the agent's terminal, so every kind of agent passes here. Each wake-up asks `pending()` once:
  restart      the program in the pane is a new process (the wrapper started the CLI again)
  new session  the CLI went on in another conversation (/resume, /clear, a new chat)
  compacted    the CLI summarised its conversation. Claude: compact_boundary in its transcript, or the
               SessionStart/PreCompact hook. Codex: a "compacted" row in its rollout (Codex has no hook for it).
Kinds that give no signal still get the full context on start, on a rules change and on the cadence.
Only the end of each file is read, from where the last look stopped, and only for one marker.
"""
import json
import os
import re
from pathlib import Path

FLAG_ENV = "WINGSDESK_CONTEXT_FLAG"
_MARKER = {"claude": b'"compact_boundary"', "codex": b'"type":"compacted"'}
_STEP = 4 << 20       # bytes read at most in one look; a longer jump counts as a compaction, to be safe
_HOOK = {"compact": "compacted", "precompact": "compacted", "resume": "new session", "clear": "new session",
         "startup": "new session"}


def flag_path(queue_file):
    return Path(f"{queue_file}.context-lost")


def touch_flag(path, source):
    """For hooks: the next prompt brings the full context. Only a short word is stored."""
    try:
        Path(path).write_text(re.sub(r"[^a-z]", "", str(source).lower())[:16] or "compact", "ascii")
    except OSError:
        pass


def _children(pid):
    try:
        return [int(c) for c in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]
    except (OSError, ValueError):
        return []


def _processes(pid):
    """The pane's program and, if a shell or env started it, its children (two levels)."""
    found = [pid]
    for child in _children(pid):
        found += [child, *_children(child)]
    return found[:16]


KEEP = 20  # events kept for each agent


def _log(folder):
    return Path(folder) / "context_events.json"


def record(agent, event, folder=None, now=None):
    """Note an event for the agent's history (lane AH reads it with recent())."""
    if not folder or not agent:
        return
    import time
    path = _log(folder)
    try:
        rows = json.loads(path.read_text("utf-8"))
        rows = rows if isinstance(rows, dict) else {}
    except (OSError, ValueError):
        rows = {}
    rows[agent] = [*(rows.get(agent) or [])[-(KEEP - 1):], {"event": event, "at": int(now or time.time())}]
    try:
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(rows), "utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        pass


def recent(agent, folder=None):
    """-> [{"event": "compacted"|"restart"|"new session", "at": unix seconds}], oldest first, at most KEEP."""
    if folder is None:
        from wingsdesk.server import state
        folder = ((state.config or {}).get("server") or {}).get("data_dir")
    if not folder:
        return []
    try:
        rows = json.loads(_log(folder).read_text("utf-8"))
    except (OSError, ValueError):
        return []
    found = rows.get(agent) if isinstance(rows, dict) else None
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


class SessionEvents:
    def __init__(self, provider, flag=None, claude_home=None, codex_home=None, folder=None):
        self.provider = (provider or "").lower()
        self.folder = folder
        self.flag = Path(flag) if flag else None
        self.claude_home = Path(claude_home) if claude_home else Path.home() / ".claude"
        self.codex_home = Path(codex_home or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        self.pid = None
        self.session = None
        self.file = None  # (path, inode, offset)

    def pending(self, pid):
        """The newest event since the last call, or None. The first look only learns where things are."""
        reason = None
        if pid != self.pid:
            reason = "restart" if self.pid is not None and pid is not None else None
            self.pid, self.session, self.file = pid, None, None
        if self.flag:
            try:
                said = self.flag.read_text("ascii")[:16]
                self.flag.unlink()
                reason = reason or _HOOK.get(said, "compacted")
            except (OSError, UnicodeError):
                pass
        if pid is None or self.provider not in _MARKER:
            return reason
        try:
            sid, path = self._claude(pid) if self.provider == "claude" else self._codex(pid)
            st = path.stat() if path else None
        except (OSError, ValueError, TypeError, KeyError):
            return reason
        if not sid or st is None:
            return reason
        if sid != self.session or not self.file or self.file[:2] != (path, st.st_ino):
            if self.session is not None and sid != self.session:
                reason = reason or "new session"
            self.session, self.file = sid, (path, st.st_ino, st.st_size)
            return reason
        offset = self.file[2]
        if st.st_size != offset:
            found = st.st_size < offset or st.st_size - offset > _STEP
            end = st.st_size
            if not found:
                try:
                    with path.open("rb") as stream:
                        stream.seek(offset)
                        data = stream.read(st.st_size - offset)
                except OSError:
                    return reason
                end = offset + data.rfind(b"\n") + 1  # a line still being written is looked at next time
                found = _MARKER[self.provider] in data[:end - offset]
            self.file = (path, st.st_ino, end)
            if found:
                reason = reason or "compacted"
        return reason

    def _claude(self, pid):
        from wingsdesk.agents.claude_overview import project_slug
        for each in _processes(pid):
            try:
                data = json.loads((self.claude_home / "sessions" / f"{each}.json").read_text("utf-8")[:65536])
            except (OSError, ValueError):
                continue
            sid, cwd = data.get("sessionId"), data.get("cwd")
            if isinstance(sid, str) and re.fullmatch(r"[A-Za-z0-9-]{1,80}", sid) and isinstance(cwd, str):
                return sid, self.claude_home / "projects" / project_slug(Path(cwd)) / f"{sid}.jsonl"
        return None, None

    def _codex(self, pid):
        """The main conversation among the rollouts the process holds open; its workers have a parent."""
        from wingsdesk.agents.codex_overview import _identity
        root = (self.codex_home / "sessions").resolve()
        best = None
        for each in _processes(pid):
            try:
                links = list(Path(f"/proc/{each}/fd").iterdir())
            except OSError:
                continue
            for link in links:
                try:
                    target = Path(os.readlink(link))
                except OSError:
                    continue
                if not target.name.startswith("rollout-") or target.suffix != ".jsonl" or root not in target.parents:
                    continue
                try:
                    st = target.stat()
                    meta = _identity(target, st.st_ino)
                except (OSError, ValueError, TypeError):
                    continue
                if meta and not meta[2] and (best is None or st.st_mtime_ns > best[0]):
                    best = (st.st_mtime_ns, meta[1], target)
        return (best[1], best[2]) if best else (None, None)
