"""Create a private Python environment and an app shortcut for this installation."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import plistlib
import re
import stat
import tempfile
import shlex
import shutil
import subprocess
import sys
import venv

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk import former_name, paths

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / ".tools" / "desktop-qt"


def desktop_arg(value):
    # Desktop entry Exec fields have two levels of escaping, plus % field codes.
    text = str(value)
    if any(c in text for c in "\r\n"):
        raise ValueError("Move WingsDesk to a path without line breaks")
    for ch in ('\\', '"', '$', chr(96)):
        text = text.replace(ch, '\\' + ch)
    return '"' + text.replace('\\', '\\\\').replace('%', '%%') + '"'


def _linux_shortcut_path():
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return home / "applications/wingsdesk-desktop.desktop"


def _linux_command_matches(command):
    # Match the quoted interpreter and exact second argument emitted by
    # shortcut(). A mention in a later argument or comment is insufficient.
    expected = re.escape(desktop_arg(ROOT / "desktop.py"))
    return bool(re.match(r'^Exec="/(?:[^"\\]|\\\\.)+" ' + expected + r'(?: |$)', command))


def refresh_linux_shortcut(display_name, icon_path):
    """Refresh the label, icon and New window action of this install's existing launcher.

    Return True on replacement. Leave missing, ambiguous or foreign entries
    alone. Installation and launch flags remain the installer's responsibility.
    """
    if not sys.platform.startswith("linux"):
        return False
    path = _linux_shortcut_path()
    if path.is_absolute():
        former_name.move_shortcut(path, _linux_command_matches)
    icon = Path(icon_path)
    if (not path.is_absolute() or not icon.is_absolute() or not display_name.strip()
            or not display_name.isprintable() or not str(icon).isprintable()):
        raise ValueError("Use a printable shortcut name and absolute icon path")
    if not icon.is_file():
        return False
    try:
        original = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(original.st_mode) or original.st_uid != os.getuid()
            or original.st_nlink != 1 or original.st_size > 65536):
        return False
    lines = path.read_bytes().decode("utf-8").splitlines(keepends=True)
    if sum(line.strip() == "[Desktop Entry]" for line in lines) != 1:
        return False
    indices = {}
    main = False
    seen_exec = False
    for index, line in enumerate(lines):
        if line.startswith("["):
            main = line.strip() == "[Desktop Entry]"
            seen_exec = False
        elif line.partition("=")[0].strip() == "Exec" and "=" in line:
            if seen_exec:
                return False
            seen_exec = True
            if main:
                indices["Exec"] = index
        elif main and not line.startswith("#") and "=" in line:
            key = line.partition("=")[0].strip()
            if key in ("Type", "Name", "Icon", "Actions"):
                if key in indices:
                    return False
                indices[key] = index
    if not {"Type", "Exec", "Name", "Icon"} <= indices.keys() or lines[indices["Type"]].strip() != "Type=Application":
        return False
    if not _linux_command_matches(lines[indices["Exec"]].rstrip("\r\n")):
        return False
    replacements = {"Name": display_name.strip(), "Icon": str(icon)}
    changed = False
    for key, value in replacements.items():
        i = indices[key]
        ending = lines[i][len(lines[i].rstrip("\r\n")):]
        new = key + "=" + value.replace("\\", "\\\\") + ending
        changed |= lines[i] != new
        lines[i] = new
    if not any(line.strip() == "[Desktop Action NewWindow]" for line in lines):
        nl = "\r\n" if lines[0].endswith("\r\n") else "\n"
        command = lines[indices["Exec"]].rstrip("\r\n")
        if "Actions" in indices:
            i = indices["Actions"]
            actions = lines[i].partition("=")[2].strip().split(";")
            actions = [a for a in actions if a and a != "NewWindow"]
            lines[i] = "Actions=" + ";".join(actions + ["NewWindow"]) + ";" + nl
        else:
            lines.insert(indices["Exec"], "Actions=NewWindow;" + nl)
        lines.extend([nl, "[Desktop Action NewWindow]" + nl, "Name=New window…" + nl,
                      command + " --new-window" + nl])
        changed = True
    if not changed:
        return False
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            out.write("".join(lines).encode("utf-8"))
            os.fchmod(out.fileno(), original.st_mode & 0o777)
        # Another install may have replaced the launcher during startup.
        current = path.lstat()
        if not os.path.samestat(original, current) or original.st_ctime_ns != current.st_ctime_ns:
            return False
        os.replace(temp, path)
        return True
    finally:
        temp.unlink(missing_ok=True)


def _finish_linux_upgrade(path):
    """Archive only this installation's obsolete menu entry, retaining its actions."""
    old = path.with_name(former_name.SHORTCUTS[1])
    if old.is_file() and not old.is_symlink():
        info = old.stat()
        if info.st_uid == os.getuid() and info.st_nlink == 1 and info.st_size <= 65536:
            lines = old.read_text(encoding="utf-8", errors="replace").splitlines()
            main = lines[1:next((i for i, line in enumerate(lines[1:], 1) if line.startswith("[")), len(lines))]
            commands = [line for line in main if line.startswith("Exec=")]
            local = (Path.home() / ".local/share" / former_name.NAME).resolve() == ROOT
            legacy = f"Exec={Path.home()}/.local/bin/{former_name.NAME} open"
            if (lines[:1] == ["[Desktop Entry]"] and "Type=Application" in main
                    and any(line in main for line in (*former_name.SHORTCUT_NAMES,
                                                      "Name=WingsDesk (legacy launcher)"))
                    and len(commands) == 1 and (_linux_command_matches(commands[0])
                                               or (local and commands[0] == legacy))):
                backup = old.with_suffix(".desktop.pre-wingsdesk")
                if not os.path.lexists(backup):
                    old.rename(backup)
    return path


def shortcut(python, *, services=False, extra=()):
    args = [str(python), str(ROOT / "desktop.py"), *extra]
    if services:
        args.append("--user-services")
    if sys.platform == "darwin":
        bundle = Path.home() / "Applications/WingsDesk.app"
        mac = bundle / "Contents/MacOS"
        mac.mkdir(parents=True, exist_ok=True)
        resources = mac.parent / "Resources"
        resources.mkdir(exist_ok=True)
        icon = resources / "WingsDesk.icns"
        subprocess.run(["/usr/bin/sips", "-s", "format", "icns",
                        str(ROOT / "static/wingsdesk.png"), "--out", str(icon)], check=True)
        (mac.parent / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIconFile": icon.name, "CFBundleDisplayName": "WingsDesk",
            "CFBundleName": "WingsDesk", "CFBundleExecutable": "WingsDesk",
            "CFBundleIdentifier": "org.wingsdesk.desktop", "CFBundlePackageType": "APPL",
            "NSHighResolutionCapable": True,
        }))
        script = mac / "WingsDesk"
        script.write_text("#!/bin/sh\nexec " + shlex.join(args) + "\n", encoding="utf-8")
        script.chmod(0o755)
        return bundle
    if sys.platform == "win32":
        path = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/WingsDesk.lnk"
        path.parent.mkdir(parents=True, exist_ok=True)
        # Keep all executable paths out of the PowerShell program.
        env = dict(os.environ, AC_LINK=str(path), AC_EXE=str(python.with_name("pythonw.exe")),
                   AC_ARGS=subprocess.list2cmdline(args[1:]), AC_ROOT=str(ROOT))
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "$ErrorActionPreference='Stop';"
                        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:AC_LINK);"
                        "$s.TargetPath=$env:AC_EXE; $s.Arguments=$env:AC_ARGS;"
                        "$s.WorkingDirectory=$env:AC_ROOT; $s.IconLocation=$env:AC_ROOT+'\\static\\wingsdesk.ico';"
                        "$s.Save()"], check=True, env=env)
        return path
    path = _linux_shortcut_path()
    former_name.move_shortcut(path, _linux_command_matches)
    if path.is_symlink() or (path.exists() and (
            not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_uid != os.getuid())):
        raise ValueError("Unexpected shortcut type or owner")
    if not services and not extra and path.exists():
        # An ordinary upgrade must not reset a previously selected service
        # mode, port or room. Keep the installed command byte-for-byte.
        if refresh_linux_shortcut("WingsDesk", ROOT / "static/wingsdesk.png"):
            return _finish_linux_upgrade(path)
        if any(_linux_command_matches(line) for line in path.read_text(encoding="utf-8").splitlines()):
            return _finish_linux_upgrade(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    command = " ".join(map(desktop_arg, args))
    path.write_text("[Desktop Entry]\nType=Application\nName=WingsDesk\n"
                    f"Exec={command}\nIcon={ROOT / 'static/wingsdesk.png'}\n"
                    "Terminal=false\nCategories=Network;Chat;\nActions=NewWindow;\n\n"
                    "[Desktop Action NewWindow]\nName=New window…\n"
                    f"Exec={command} --new-window\n", encoding="utf-8")
    path.chmod(0o755)
    return _finish_linux_upgrade(path)


def dedicated_room():
    """Fresh installs run agents in data/desktop-room instead of the parent folder (often
    Documents). Existing installs (a data folder already present) keep their room paths."""
    if paths.profile(ROOT):
        return False  # an installed app got its folders from install_app
    data = ROOT / "data"
    if data.exists() or data.is_symlink():
        return False
    (data / "desktop-room").mkdir(mode=0o700, parents=True)
    (data / "desktop-install.json").write_text('{"dedicated_room": true}\n', encoding="utf-8")
    return True


def check_sharing_files(root):
    """Catch incomplete ZIP replacements before touching user settings or launching."""
    files = ["wingsdesk/sharing/" + name + ".py" for name in
             ("channel_agents", "host", "guest", "member_agents", "relay", "live", "network", "lan")]
    files += ["static/shared.js", "static/activity.js", "static/activity.css"]
    missing = [path for path in files if not (root / path).is_file()]
    if missing:
        raise SystemExit("Incomplete WingsDesk installation. Missing " + ", ".join(missing)
                         + ". Restore the complete application in the same folder and rerun setup. "
                         "Keep config.toml, data/ and uploads/.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shortcut-only", action="store_true", help="Use the existing desktop environment")
    parser.add_argument("--user-services", action="store_true", help="Use an existing WingsDesk Linux service launcher")
    parser.add_argument("--no-launch", action="store_true", help="Verify existing tools and install without opening windows")
    parser.add_argument("--here", action="store_true", help="For development: use this folder itself, with its own data")
    parser.add_argument("--fresh", action="store_true", help="Start empty without asking. An earlier installation stays as it is")
    parser.add_argument("--download", action="store_true", help="Update: fetch the newest version from GitHub and install it")
    parser.add_argument("--yes", action="store_true", help="Update: agree in advance to stop running agents and to replace the "
                                                           "installed version, also by one that can't be proven newer. For scripts")
    parser.add_argument("--window", action="store_true", help=argparse.SUPPRESS)  # the Update now button: ask and report in a window
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Use Python 3.11 or newer")
    if args.user_services and (not sys.platform.startswith("linux") or
                               not former_name.service_helper().is_file()):
        parser.error("--user-services requires the existing Linux wingsdesk service launcher")
    check_sharing_files(ROOT)
    if args.download or not (args.here or args.shortcut_only or paths.profile(ROOT)):
        from wingsdesk.desktop import install_app
        sys.exit(install_app.main(ROOT, args))
    python = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not args.shortcut_only:
        from wingsdesk.desktop.sandbox import check_codex
        check_codex(interactive=not args.no_launch)
        dedicated_room()
        if not python.exists():
            venv.create(ENV, with_pip=True)
        elif subprocess.run([str(python), "-m", "pip", "--version"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL).returncode:
            # Environments created by uv may have no pip. Seed only this private environment.
            subprocess.run([str(python), "-m", "ensurepip", "--upgrade"], check=True)
        requirements = str(ROOT / "requirements-desktop.txt")
        uv = ROOT / ".tools/bin/uv"
        # Reuse cached Qt packages when available. A new machine only needs pip.
        cached = False
        if uv.is_file() and os.access(uv, os.X_OK):
            wheels = uv.parent.parent / "qt-wheels"
            local = sorted(str(w) for w in wheels.glob("pyside6_*.whl"))
            cmd = [str(uv), "pip", "install", "--offline", "--python", str(python), "-r", requirements]
            result = subprocess.run(cmd + local, cwd=ROOT, capture_output=True)
            cached = result.returncode == 0
            if not cached:
                print("Local package cache incomplete. Continuing with pip.", flush=True)
        if not cached:
            subprocess.run([str(python), "-m", "pip", "install", "-r", requirements],
                           check=True, cwd=ROOT)
        if subprocess.run([str(python), "-m", "wingsdesk.server.voice_engine"], cwd=ROOT).returncode:
            print("Browser dictation remains available in supported browsers.", file=sys.stderr)
    subprocess.run([str(python), str(ROOT / "desktop.py"), "--check"], check=True, cwd=ROOT)
    if not args.shortcut_only:
        if not args.no_launch and sys.platform.startswith("linux"):
            from wingsdesk.approvals.setup import refresh_alerts
            try:
                if refresh_alerts():
                    print("Updated Claude alerts in the enrolled room. Restart Claude when ready.")
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                print("Could not refresh Claude alerts:", exc, file=sys.stderr)
        setup = [str(python), "-m", "wingsdesk.desktop.first_run"]
        if args.no_launch:
            setup.append("--no-launch")
        status = subprocess.run(setup, cwd=ROOT).returncode
        from wingsdesk.desktop.first_run import TOOLS_MISSING
        if status and not (args.no_launch and status == TOOLS_MISSING):
            print("Setup did not finish. Your chats and settings are safe. Run the installation again to go on.", file=sys.stderr)
            sys.exit(status if status > 0 else 1)
    # Resolve conflicts at launch so a second install can join the live room.
    # Never silently bind the shortcut to a port without desktop approvals.
    installed = shortcut(python, services=args.user_services)
    print("Installed", installed)
    if os.name == "posix" and paths.profile(ROOT) and not args.user_services:
        from wingsdesk.desktop import terminal_command
        try:
            print("Terminal command installed at", terminal_command.install(ROOT, python))
        except OSError as error:
            sys.exit(f"Could not install the wingsdesk command. Check ~/.local/bin and rerun the installer. {error}")
    if sys.platform.startswith("linux") and (cache := shutil.which("update-desktop-database")):
        subprocess.run([cache, str(installed.parent)], check=False)
    if not args.no_launch and not args.shortcut_only and not os.environ.get("WINGSDESK_KEEP_CLOSED"):
        binary = python.with_name("pythonw.exe") if os.name == "nt" else python
        flags = ["--user-services"] if args.user_services else []
        subprocess.Popen([str(binary), str(ROOT / "desktop.py"), *flags], cwd=ROOT,
                         start_new_session=os.name != "nt", stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
