"""Local-only, user-confirmed editor navigation for a registered room folder."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
from urllib.parse import urlsplit

from wingsdesk.server.config import load_config
from wingsdesk.desktop.agents import ROOT, live_instances
from wingsdesk.desktop.ui import is_local_http, origin

_lock = threading.Lock()


def _folder(ui, name):
    if (getattr(getattr(ui, "room_server", None), "guest", False)
            or not is_local_http(ui.server_url)
            or origin(ui.window.get_current_url()) != origin(ui.server_url)):
        return None
    instance = live_instances(ui.data_dir).get(name)
    if not instance or instance.get("state") != "active":
        return None
    cfg = load_config(ROOT)
    server = cfg.get("server", {})
    if ((ROOT / server.get("data_dir", "./data")).resolve() != Path(ui.data_dir).resolve()
            or urlsplit(ui.server_url).port != server.get("port", 8300)):
        return None
    agent = cfg.get("agents", {}).get(instance.get("base"))
    if not agent:
        return None
    root = (ROOT / agent.get("cwd", ".")).resolve(strict=True)
    if root == Path(root.anchor) or not root.is_dir():
        return None
    return root, instance["token"]


def _file(root, path):
    file = Path(path)
    if ".." in file.parts or ":" in path or "\\" in path:
        return None
    resolved = (root / file).resolve(strict=True)
    if (not resolved.is_relative_to(root) or not resolved.is_file()
            or ".git" in resolved.relative_to(root).parts
            or resolved.suffix.lower() == ".code-workspace"
            or not str(resolved).isprintable() or ":" in str(resolved.relative_to(root))):
        return None
    return resolved


def _commit(ui, root, ref):
    from wingsdesk.server.changes import ChangesError, _git
    try:
        # Only resolve a literal commit ID, never a branch or arbitrary revision expression.
        oid, _ = _git(root, "rev-parse", "--verify", ref + "^{commit}")
        oid = oid.decode("ascii").strip()
        if not oid.startswith(ref) or not re.fullmatch("[a-f0-9]{40,64}", oid):
            return "missing"
        _git(root, "merge-base", "--is-ancestor", oid, "HEAD")
        summary, cut = _git(root, "show", "--no-ext-diff", "--no-textconv", "--no-color",
                            "--relative", "--format=%h · %cs%n%s", "--stat=72,44,12",
                            oid, "--", ".", limit=1800)
    except ChangesError:
        return "missing"
    if not summary.strip():
        return "missing"
    text = "".join(c for c in summary.decode(errors="replace") if c.isprintable() or c == "\n")
    # Native confirmation dialogs may infer rich text from commit subjects.
    ui.window.create_confirmation_dialog("Git commit", text.replace("<", "‹") + ("…" if cut else ""))
    return "opened"


def open_in_editor(ui, name, path, line=1):
    if (not isinstance(name, str) or not isinstance(path, str) or not path.isprintable()
            or not 0 < len(path) <= 4096 or type(line) is not int or not 1 <= line <= 10_000_000):
        return "invalid"
    if not _lock.acquire(blocking=False):
        return "busy"
    try:
        target = _folder(ui, name)
        if not target:
            return "unavailable"
        root, token = target
        if re.fullmatch("git:[a-fA-F0-9]{7,64}", path):
            return _commit(ui, root, path[4:].lower())
        file = _file(root, path)
        if file is None:
            return "invalid"
        code = shutil.which("code")
        if not code or not os.path.isabs(code) or code.lower().endswith((".cmd", ".bat")):
            return "unavailable"
        question = f"Open this file in VS Code for @{name}?\n\n{file}\nLine {line}"
        if not ui.window.create_confirmation_dialog("Open in editor", question.replace("<", "‹")):
            return "cancelled"
        if _folder(ui, name) != target or _file(root, path) != file:
            return "unavailable"
        process = subprocess.Popen([code, "--goto", f"{file}:{line}"], shell=False,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        threading.Thread(target=process.wait, daemon=True).start()
        return "opened"
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError, RuntimeError):
        return "unavailable"
    finally:
        _lock.release()
