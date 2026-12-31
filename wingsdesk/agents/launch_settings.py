"""Owner-confirmed settings for the next CLI launch. No shell evaluation."""
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path

from wingsdesk.agents import claude_launch
from wingsdesk.approvals.claude_permission_hook import ask_panel

MODES = {"gemini": ("default", "ask", "auto_edit"), "claude": claude_launch.MODES, "codex": ("default", "workspace-write", "auto-review", "read-only", "locked")}
_locks = {name: threading.Lock() for name in MODES}


def models(cli):
    if cli == "gemini":
        return ("default", "auto", "pro", "flash")
    if cli == "claude":
        return claude_launch.MODELS
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        data = json.loads((root / "models_cache.json").read_text())
        return ("default", *(m["slug"] for m in data["models"]
                             if m.get("visibility") == "list" and
                             re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", m["slug"])))
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return ("default",)


def path_for(directory, cli):
    if cli not in MODES:
        raise ValueError("Unknown provider")
    return Path(directory) / f"overview-{cli}.json"


def read(directory, cli):
    path = path_for(directory, cli)
    try:
        settings = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(settings, dict):
            raise ValueError
    except ValueError:  # never start with more rights than were chosen
        raise ValueError(f"The model and permissions saved for {cli.capitalize()} can't be read:\n{path}\n\n"
                         "Choose Help → Repair WingsDesk…, then Go back. Or delete this file to use the defaults.") from None
    mode, model = settings.get("preset", "default"), settings.get("model", "default")
    if mode not in MODES[cli]:
        raise ValueError("Invalid permission preset")
    return {"choices": MODES[cli], "preset": mode, "models": models(cli), "nextModel": model}


def save(directory, cli, mode, model="default"):
    path = path_for(directory, cli)
    if mode not in MODES[cli] or model not in models(cli):
        raise ValueError("Unknown selection")
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        json.dump({"preset": mode, "model": model}, tmp)
    os.replace(tmp.name, path)


def remember_claude(directory, model):
    """A confirmed local choice changes the model only."""
    with _locks["claude"]:
        previous = read(directory, "claude")
        if previous["nextModel"] != model:
            save(directory, "claude", previous["preset"], model)


def propose(cfg, instances, body):
    try:
        base = instances[body["name"]]["base"]
        cli = Path(cfg["agents"][base]["command"]).stem.lower()
        directory = cfg["server"].get("data_dir", "./data")
        model, mode = body["model"], body["preset"]
        if cli not in MODES or mode not in MODES[cli] or model not in models(cli):
            return "invalid"
    except (TypeError, KeyError):
        return "invalid"
    lock = _locks[cli]
    if not lock.acquire(blocking=False):
        return "pending"
    try:
        old = read(directory, cli)
        if (old["nextModel"], old["preset"]) == (model, mode):
            return "saved"
        detail = (f"Save settings for future {cli} launches in this installation?\n"
                  f"Model  {old['nextModel']} → {model}\nPermissions  {old['preset']} → {mode}\n"
                  "This persists until changed. No running process will restart.")
        if cli == "gemini" and mode == "auto_edit":
            detail += ("\nGemini can edit files without individual confirmation. "
                       "Review other tool requests in the Gemini terminal.")
        elif mode in ("auto", "acceptEdits"):
            detail += "\nThis mode may permit actions without prompting for each one."
        if cli == "codex" and mode in ("workspace-write", "auto-review"):
            folder = (Path(__file__).resolve().parents[2] / cfg["agents"][base].get("cwd", ".")).resolve()
            detail += (f"\nCurrent workspace: {folder}\nThis applies to all Codex launches in this installation. "
                       "Codex can run commands and edit or delete files in writable folders without asking. "
                       "Use only with trusted projects.")
            if mode == "auto-review":
                detail += " Codex can approve or deny requests automatically for the initial conversation."
            else:
                detail += " You review requests for additional access."
        reply = ask_panel("Save launch settings", detail, provider=cli)
        if not reply or reply.get("decision") != "allow":
            return "denied" if reply and reply.get("decision") == "deny" else "unpaired"
        save(directory, cli, mode, model)
        return "saved"
    finally:
        lock.release()


def _replace(args, flags, value):
    result = []
    it = iter(args)
    for arg in it:
        if arg in flags:
            if next(it, None) is None:
                raise ValueError("Missing flag value")
        elif not any(arg.startswith(flag + "=") for flag in flags):
            result.append(arg)
    return result + [flags[0], value]


CHAT_TOOLS = ("chat_read", "chat_send", "chat_claim", "chat_who", "chat_channels", "chat_join")


def room_chat_args(directory, project_dir, cli):
    directory = Path(directory)
    marker = directory / "desktop-pairing.json"
    room = directory / "desktop-room"
    if (cli not in ("claude", "codex") or not marker.is_file() or marker.is_symlink()
            or room.is_symlink() or room.resolve() != Path(project_dir).resolve()):
        return []
    try:
        if json.loads(marker.read_text()).get("chat_access") is not True:
            return []
    except (OSError, ValueError, AttributeError):
        return []  # can't be read: the agent asks
    if cli == "claude":
        return ["--allowedTools", *("mcp__wingsdesk__" + t for t in CHAT_TOOLS)]
    return [arg for tool in CHAT_TOOLS for arg in
            ("-c", f'mcp_servers.wingsdesk.tools.{tool}.approval_mode="approve"')]


def launch_marker(directory, registration):
    """A local display hint tied to one wrapper, never used to grant permissions."""
    identity = registration.get("identity_id")
    if isinstance(identity, str) and re.fullmatch("[a-f0-9]{32}", identity):
        return Path(directory) / ("launch-mode-" + identity)


def session_marker(directory, registration):
    """The session ID one wrapper runs now ("" while a new session has none yet). A display hint only."""
    identity = registration.get("identity_id") if registration else None
    if isinstance(identity, str) and re.fullmatch("[a-f0-9]{32}", identity):
        return Path(directory) / ("cli-session-" + identity)


def selected_session(directory, registration):
    """(session ID or "", time it was selected) or None when the wrapper published none."""
    marker = session_marker(directory, registration)
    try:
        if not marker or marker.is_symlink():
            return None
        stat = marker.stat()
        if stat.st_size > 80:
            return None
        sid = marker.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if sid and not re.fullmatch(r"[A-Za-z0-9-]{8,64}", sid):
        return None
    return sid, stat.st_mtime


def launch_args(directory, cli, args, *, registration=None):
    if cli not in MODES:
        return args
    data = read(directory, cli)
    mode, model = data["preset"], data["nextModel"]
    result = _apply_args(cli, args, mode, model, data["models"])
    if registration and mode != "default":
        marker = launch_marker(directory, registration)
        if marker:
            try:
                marker.write_text(mode, encoding="ascii")
            except OSError:
                pass  # Display telemetry must not block startup.
    return result


def _apply_args(cli, args, mode, model, available_models):
    if model not in available_models:
        print("Saved model unavailable. Using launcher model.", file=sys.stderr)
        model = "default"
    if mode == model == "default":
        return args
    # A launcher can pass the same preset through the wrapper twice.
    if cli == "codex" and mode == "auto-review" and args[-1:] == ["--approve-for-me"]:
        args = args[:-1]
    out = list(args)
    if model != "default":
        out = _replace(out, ("--model", "-m"), model)
    if mode == "default":
        return out
    if any(a in ("--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox",
                 "--full-auto", "--yolo", "--approve-for-me", "--not-so-yolo") for a in args):
        raise ValueError("Launch flags conflict with preset")
    if cli == "gemini":
        if any(a.partition("=")[0] in ("-y", "--yolo") for a in args):
            raise ValueError("Explicit Gemini approval flags conflict with the preset")
        return _replace(out, ("--approval-mode",), "default" if mode == "ask" else mode)
    if cli == "claude":
        return _replace(out, ("--permission-mode",), mode)
    if mode in ("workspace-write", "auto-review"):
        flags = ["--approve-for-me"] if mode == "auto-review" else [
            "--sandbox", "workspace-write", "--ask-for-approval", "on-request",
            "-c", 'approvals_reviewer="user"']
        if out[-len(flags):] == flags:
            out = out[:-len(flags)]
        if any(a.partition("=")[0] in ("--sandbox", "--ask-for-approval") or
               a.startswith(("-s", "-a")) or "approvals_reviewer=" in a for a in out):
            raise ValueError("Explicit Codex permission flags conflict with the selected Codex preset")
        return out + flags
    for i, arg in enumerate(args):
        if arg in ("--sandbox", "-s") and args[i+1:i+2] != ["read-only"]:
            raise ValueError("Explicit sandbox conflicts with preset")
        if arg.startswith(("--sandbox=", "-s=")) and arg.split("=", 1)[1] != "read-only":
            raise ValueError("Explicit sandbox conflicts with preset")
    out = _replace(out, ("--sandbox","-s"), "read-only")
    out = _replace(out, ("--ask-for-approval", "-a"), "never" if mode == "locked" else "on-request")
    return out


if __name__ == "__main__":
    # The installed launcher runs from its own app directory, with its original
    # virtualenv, working directory and MCP registration arguments.
    cli = sys.argv[1]
    if cli not in MODES:
        raise SystemExit("Unsupported launcher")
    args = launch_args(Path.cwd() / "data", cli, sys.argv[2:])
    os.execv(sys.executable, [sys.executable, "wrapper.py", cli, *args])
