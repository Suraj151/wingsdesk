"""Recognize native Claude installations whose executable is named after a release."""
from pathlib import Path
import re
import shutil
import sys
import os

from wingsdesk.server.config import desktop_tools


def _process_path(pid):
    if sys.platform == "darwin":
        import ctypes
        path = ctypes.create_string_buffer(4096)
        proc_pidpath = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath
        if proc_pidpath(pid, path, len(path)) <= 0:
            raise OSError("Cannot identify Claude process")
        return Path(os.fsdecode(path.value))
    return Path(os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)"))


def is_claude_command(command: str, pid: int) -> bool:
    if command == "claude":
        return True
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", command) or pid <= 0:
        return False
    binary = desktop_tools().get("claude") or shutil.which("claude")
    if not binary:
        return False
    try:
        executable = Path(binary).resolve(strict=True)
        running = _process_path(pid)
        if running.name != command:
            return False
        # A self-update may move the launcher symlink and unlink the old binary.
        # Only trust sibling releases inside Claude's dedicated versions directory.
        if executable.parent.parts[-2:] == ("claude", "versions"):
            return running.parent == executable.parent
        return running == executable
    except (OSError, RuntimeError, AttributeError, OverflowError):
        return False
