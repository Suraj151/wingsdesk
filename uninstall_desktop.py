"""Remove the installed WingsDesk desktop, keeping the profile by default."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from wingsdesk import places
from wingsdesk.desktop import install_app as ia, installer, terminal_command


def _shortcuts(app):
    python = app / ".tools/desktop-qt/bin/python"
    if os.name == "posix":
        command = Path.home() / ".local/bin/wingsdesk"
        if (not command.is_symlink() and command.is_file() and
                command.read_bytes() == terminal_command._launcher(app, python).encode()):
            command.unlink()
    if sys.platform.startswith("linux"):
        menu = installer._linux_shortcut_path()
        if menu.is_file() and not menu.is_symlink():
            expected = "Exec=" + " ".join(map(installer.desktop_arg, (python, app / "desktop.py")))
            first = next((line for line in menu.read_text().splitlines() if line.startswith("Exec=")), "")
            if first == expected or first.startswith(expected + " "):
                menu.unlink()
    elif sys.platform == "darwin":
        bundle = Path.home() / "Applications/WingsDesk.app"
        script = bundle / "Contents/MacOS/WingsDesk"
        if not bundle.is_symlink() and script.is_file() and not script.is_symlink():
            expected = "#!/bin/sh\nexec " + shlex.join([str(python), str(app / "desktop.py")]) + "\n"
            if script.read_text() == expected:
                shutil.rmtree(bundle)
    elif os.name == "nt":
        link = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/WingsDesk.lnk"
        if link.is_file() and not link.is_symlink():
            result = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:WD_LINK);"
                "if ($s.WorkingDirectory -ne $env:WD_APP -or $s.TargetPath -ne $env:WD_EXE) {exit 3}"],
                env=dict(os.environ, WD_LINK=str(link), WD_APP=str(app),
                         WD_EXE=str(app / ".tools/desktop-qt/Scripts/pythonw.exe")))
            if result.returncode == 0:
                link.unlink()
            elif result.returncode != 3:
                raise ia.InstallError("Could not check the Start menu shortcut. Retry from PowerShell.")


def uninstall(ask=input):
    home = ia.default_home()
    if not places._exists(home, True):
        print("No installed WingsDesk found at", home)
        return False
    home = home.resolve()
    app = home / "app"
    state, _ = places.inspect_profile(home)
    if state == "legacy" or not os.path.lexists(app):
        print("No installed program found at", app)
        return False
    if state not in ("active", "repair"):
        raise ia.InstallError("The installation is incomplete. Run the installer again before uninstalling.")
    programs = []
    for name in ("app.previous", "app.new", "app"):
        folder = home / name
        if not places._exists(folder, True):
            continue
        if not places._exists(folder / ia.NOTE):  # the owner may keep something else there
            raise ia.InstallError(f"Cannot identify {folder}. Check its contents before retrying.")
        programs.append(folder)
    choice = ask(f"Remove WingsDesk from {home}? Type uninstall to keep settings, chats, uploads and backups, "
                 "or delete to erase those too. Enter cancels. ").strip()
    if choice not in ("uninstall", "delete"):
        return False
    if choice == "delete" and ask(f"Permanent deletion. Type the full path {home} to confirm. ").strip() != str(home):
        return False
    if ia.in_use(home) or any((home / "data").glob(".agent-*.live-ready")):
        raise ia.InstallError("Quit WingsDesk and stop the agents first, then try again.")
    if places._exists(home / "data/desktop-pairing.json"):
        subprocess.run([sys.executable, str(app / "desktop_setup.py"), "--uninstall"], cwd=app, check=True)
    _shortcuts(app)
    for folder in programs:
        shutil.rmtree(folder)
    if choice == "delete":
        for part in places.PARTS:
            shutil.rmtree(home / part)
        (home / "installed.json").unlink(missing_ok=True)
        if not any(home.iterdir()):
            home.rmdir()
        print("Removed the program and its profile. Other folders and external projects were left alone.")
    else:
        print("Removed the program. Reinstall to use your saved profile at", home)
    return True


if __name__ == "__main__":
    try:
        if not uninstall():
            print("No changes made.")
    except (EOFError, KeyboardInterrupt):
        sys.exit("Cancelled.")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"WingsDesk could not finish uninstalling. Check the installation folder and retry. {error}")
