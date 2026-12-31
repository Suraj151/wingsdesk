"""Room-only owner setup. No unattended installation or live-session changes."""
import argparse
import json
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def add_notifications(rules, existing=None):
    command = shlex.join([sys.executable, "-B", str(ROOT / "claude_telemetry_hook.py"), "hook"])
    for name in ("Notification", "PostToolUse", "PostToolUseFailure", "UserPromptSubmit", "Stop", "StopFailure",
                 "SessionStart", "PreCompact", "PostModelSwitch"):
        entry = {"hooks": existing["hooks"] if existing else
                 [{"type": "command", "command": command, "timeout": 5}]}
        if name == "Notification":
            entry["matcher"] = "permission_prompt"
        items = rules.setdefault(name, [])
        if name == "Notification":
            extra = dict(entry, matcher="elicitation_dialog|auth_success")
            if extra not in items:
                items.append(extra)
        if entry not in items:
            items.append(entry)


def setup(room, provider):
    path = room / (".codex/hooks.json" if provider == "codex" else ".claude/settings.local.json")
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Refusing a symlinked configuration")
    config = json.loads(path.read_text()) if path.exists() else {}
    command = shlex.join([sys.executable, "-B", str(ROOT / "claude_permission_hook.py"),
                          "--provider", provider])
    rules = config.setdefault("hooks", {})
    setting = [{"matcher": ".*" if provider == "codex" else "*",
                "hooks": [{"type": "command", "command": command, "timeout": 310}]}]
    if "PermissionRequest" in rules and rules["PermissionRequest"] != setting:
        raise ValueError("Existing permission hook preserved. Review it before merging.")
    unchanged = rules.get("PermissionRequest") == setting
    rules["PermissionRequest"] = setting
    if provider == "claude":
        add_notifications(rules)
        config.setdefault("statusLine", {"type": "command", "command": shlex.join(
            [sys.executable, "-B", str(ROOT / "claude_telemetry_hook.py"), "statusline"])})
    if unchanged and json.loads(path.read_text()) == config:
        return path
    path.parent.mkdir(exist_ok=True, mode=0o700)
    if path.exists():
        backup = path.with_suffix(".before-owner-panel")
        if backup.exists():
            import secrets
            backup = path.with_suffix(".before-owner-panel-" + secrets.token_hex(4))
        with backup.open("xb") as stream:
            stream.write(path.read_bytes())
    temp = path.with_suffix(".owner-new")
    with temp.open("x") as stream:
        json.dump(config, stream, indent=2)
    temp.replace(path)
    return path


if __name__ == "__main__":
    import os
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("room", type=Path)
    args = parser.parse_args()
    if not sys.stdin.isatty() or not args.room.is_dir():
        sys.exit("Run interactively with your room directory.")
    print("Each opted-in CLI will send approval details to your paired local panel.")
    print("It may wait up to five minutes. Only use this on a trusted desktop.")
    for name in ("codex", "claude"):
        if input(f"Enable {name} hooks in {args.room.resolve()}? Type yes to proceed: ") == "yes":
            print(setup(args.room.resolve(), name))
    print("Review and trust the hooks in the CLIs. Restart the wrappers if required.")
