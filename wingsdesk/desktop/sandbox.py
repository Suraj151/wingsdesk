"""Optional Ubuntu Codex prerequisite check for the desktop installer."""
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

PROFILE = Path("/etc/apparmor.d/bwrap-userns-restrict")
EXTRA = Path("/usr/share/apparmor/extra-profiles/bwrap-userns-restrict")
DOCS = "https://developers.openai.com/codex/concepts/sandboxing#prerequisites"


def probe():
    binary = shutil.which("bwrap")
    if not binary:
        return "bubblewrap is missing"
    result = subprocess.run([binary, "--unshare-net", "--ro-bind", "/", "/", "/bin/true"],
                            capture_output=True, text=True, timeout=10)
    if result.returncode:
        return result.stderr.strip() or "Bubblewrap check failed"
    return ""


def admin(*args):
    subprocess.run(["sudo", *args], check=True)


def profile_blocked():
    disabled = PROFILE.parent / "disable" / PROFILE.name
    return disabled.exists() or disabled.is_symlink() or PROFILE.is_symlink()


def repair(missing):
    if missing:
        admin("/usr/bin/apt-get", "update")
        admin("/usr/bin/apt-get", "install", "bubblewrap")
        error = probe()
        if not error or "loopback" not in error.lower():
            return error
    if profile_blocked():
        return "Bubblewrap profile disabled or linked by the administrator"
    if not PROFILE.exists():
        if not EXTRA.is_file():
            if not missing:
                admin("/usr/bin/apt-get", "update")
            admin("/usr/bin/apt-get", "install", "apparmor-profiles", "apparmor-utils")
        if not PROFILE.exists():
            if not EXTRA.is_file() or PROFILE.is_symlink():
                return "Cannot safely install the Ubuntu Bubblewrap profile"
            admin("/usr/bin/install", "-m", "0644", str(EXTRA), str(PROFILE))
    if profile_blocked() or not PROFILE.is_file():
        return "Unexpected Bubblewrap profile path"
    admin("/usr/sbin/apparmor_parser", "-r", str(PROFILE))
    return probe()


def check_codex(interactive):
    if sys.platform != "linux":
        return
    try:
        release = platform.freedesktop_os_release()
        if release.get("ID") != "ubuntu" or release.get("VERSION_ID") != "24.04":
            return
        error = probe()
        if not error:
            print("Codex Bubblewrap network check passed.")
            return
        print("Codex sandbox check:", error, flush=True)
        binary = shutil.which("bwrap")
        missing = not binary
        if binary and Path(binary).resolve() != Path("/usr/bin/bwrap").resolve():
            print("Custom Bubblewrap binary detected. Check the desktop PATH:", binary)
        elif profile_blocked():
            print("Administrator-managed profile detected. Leaving it unchanged.")
        elif not shutil.which("sudo"):
            print("Ask your administrator to check Bubblewrap. sudo is unavailable.")
        elif (interactive and sys.stdin.isatty() and os.geteuid() != 0
                and (missing or "loopback" in error.lower())):
            print("Optional Codex repair for Ubuntu 24.04. This uses sudo to install missing "
                  "Bubblewrap or AppArmor packages and load the system Bubblewrap profile "
                  "if needed. Existing profile files are preserved.")
            if input("Apply this system repair? [y/N] ").strip().lower() in ("y", "yes"):
                error = repair(missing)
                if not error:
                    print("Codex Bubblewrap network check passed after repair.")
                    return
                print("Codex sandbox still unavailable:", error)
    except (OSError, subprocess.SubprocessError, EOFError, RuntimeError) as exc:
        print("Codex sandbox check or repair failed:", exc)
    print("Continuing desktop setup. Codex sandbox commands may fail. See", DOCS, file=sys.stderr)
