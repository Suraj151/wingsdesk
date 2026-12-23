"""Content search out of process, as VS Code does it: ripgrep (rg) as a child process reads the files and says which ones
have the words, so the app's own threads don't hold the interpreter while they read every file of a large folder.

rg only narrows. It gets the names Git gave for one batch (in Git's order), and answers which of them may hold a match.
Everything else stays in workspace_gate.Gate._search: who may read which file (the per-member filter and .gitignore), the
size limits, text and key checks, the lines, the 500-line cap, the time limit and the cut flag. So the answer is the same
with or without rg. That holds because rg's answer is never smaller than Python's:
- The words go to rg as a fixed string, the whole word option left out (it only takes matches away).
- rg reads the raw bytes (no encoding guess, binary files searched as text); Python reads valid UTF-8 only.
- A regex goes to Python alone: re2 and rg's own regex differ in details such as \\b, \\W or \\S.
- Anything unsure answers None, and then Python looks at the whole batch as before: rg missing or failing, a file rg could
  not read (exit 2), the time running out, a case-insensitive term outside ASCII (case folding may differ) or a term with
  control characters.

rg is found in WINGSDESK_RG, then on PATH, then in the app's own tools folder, then the copy VS Code brings along. Nothing
is installed. WINGSDESK_RG=off turns it off.
"""
import glob
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

META = set("\\.+*?()|[]{}^$#&-~")  # what rg's regex syntax gives a meaning to
_found = []  # [path or None], looked up once
_lock = threading.Lock()

PLACES = ("~/.wingsdesk/app/.tools/bin/rg",
          "/usr/share/code/resources/app/node_modules.asar.unpacked/@vscode/ripgrep*/bin/*/rg",
          "/usr/share/code/resources/app/node_modules.asar.unpacked/@vscode/ripgrep/bin/rg",
          "/opt/visual-studio-code/resources/app/node_modules.asar.unpacked/@vscode/ripgrep*/bin/*/rg",
          "/snap/code/current/usr/share/code/resources/app/node_modules.asar.unpacked/@vscode/ripgrep*/bin/*/rg",
          "/Applications/Visual Studio Code.app/Contents/Resources/app/node_modules.asar.unpacked/@vscode/ripgrep*/bin/*/rg")


def _works(path):
    try:
        out = subprocess.run([path, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and out.stdout.startswith(b"ripgrep ")


def program():
    """The rg to use, or None."""
    with _lock:
        if not _found:
            chosen = os.environ.get("WINGSDESK_RG", "")
            if chosen == "off":
                _found.append(None)
            else:
                candidates = [chosen] if chosen else [shutil.which("rg") or ""]
                for place in PLACES:
                    candidates.extend(sorted(glob.glob(os.path.expanduser(place))))
                _found.append(next((c for c in candidates if c and os.access(c, os.X_OK) and _works(c)), None))
        return _found[0]


def reset():
    """Look for rg again (tests, or after it was installed)."""
    with _lock:
        _found.clear()


def maybe(root, paths, locate, deadline):
    """The names of `paths` (relative to root) that may hold a match of this search, or None: then each one has to be read."""
    query = getattr(locate, "query", None)
    rg = program()
    if not paths or not query or rg is None or query.get("regex"):
        return None
    term = query.get("text", "")
    if not term or any(ord(c) < 32 or ord(c) == 127 for c in term):
        return None
    case = query.get("case") is True
    if not case and not term.isascii():
        return None
    left = deadline - time.monotonic()
    if left <= 0.05:
        return None
    if case:
        pattern = ["--fixed-strings", "--regexp", term]
    else:  # Python's IGNORECASE also takes i for İ and ı, rg's case folding doesn't
        pattern = ["--regexp", "".join("[iI\u0130\u0131]" if c in "iI" else "\\" + c if c in META else c for c in term)]
    args = [rg, "--files-with-matches", "--null", "--text", "--encoding", "none", "--no-config",
            "--no-ignore", "--hidden", "--no-messages", "--max-depth", "0", "--case-sensitive" if case else "--ignore-case",
            *pattern, "--", *(os.path.join(".", p) for p in paths)]
    env = {k: v for k, v in os.environ.items() if k != "RIPGREP_CONFIG_PATH"}
    try:
        done = subprocess.run(args, cwd=Path(root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=left)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode == 1:
        return set()
    if done.returncode != 0:
        return None  # a file it could not read: Python decides for the whole batch
    said = set()
    for item in done.stdout.split(b"\0"):
        if item:
            name = os.fsdecode(item)
            said.add(name[2:] if name.startswith("./") else name)
    return said
