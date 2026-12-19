#!/usr/bin/env python3
"""Build a clean release zip for WingsDesk.

Packages only user-facing files — no .git, no dev files, no logs, no caches.
Output: wingsdesk-{version}.zip in the repo root.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()
OUT_NAME = f"wingsdesk-{VERSION}"

# Files and dirs to include (relative to repo root)
INCLUDE_FILES = [
    "BUILD_COMMIT",
    "desktop.py", "install_desktop.py", "requirements-desktop.txt", "docs/DESKTOP.md",
    "launch_settings.py",
    "claude_permission_hook.py",
    "claude_telemetry_hook.py", "desktop_setup.py",
    "owner_panel.py", "org.wingsdesk.pair.policy", "docs/AGENT_OVERVIEW.md",
    "docs/TEAM_ROOMS.md", "team_host.py",
    "run.py",
    "wrapper.py",
    "config.toml",
    "config.local.toml.example",
    "requirements.txt",
    "README.md",
    "update.py",
    "docs/GUIDE.md",
    "LICENSE",
    "VERSION",
]

INCLUDE_DIRS = [
    "wingsdesk",
    "static",
    "docs/images",
    "windows",
    "macos-linux",
    "session_templates",
]


def build():
    if not (ROOT / ".git").exists():
        raise RuntimeError("Build from a Git checkout to include the tracked config template.")
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / OUT_NAME
        dest.mkdir()

        for f in INCLUDE_FILES:
            src = ROOT / f
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            if f == "config.toml":
                template = subprocess.check_output(["git", "show", "HEAD:config.toml"], cwd=ROOT)
                (dest / f).write_bytes(template)
            else:
                shutil.copy2(src, dest / f)

        for d in INCLUDE_DIRS:
            src = ROOT / d
            shutil.copytree(src, dest / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))

        out_path = ROOT / OUT_NAME
        if (ROOT / ".git").exists():
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True)
            (dest / "BUILD_COMMIT").write_text(revision.strip() + "\n", encoding="ascii")
        shutil.make_archive(str(out_path), "zip", tmp, OUT_NAME)

    print(f"Built {out_path}.zip")
    return f"{out_path}.zip"


if __name__ == "__main__":
    build()
