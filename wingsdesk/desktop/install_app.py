"""Put the program into ~/.wingsdesk/app, with the owner's settings, chats and uploads beside it.

The download (a Git checkout or an extracted ZIP) only brings the files and can be deleted afterwards. An update
replaces app/ and nothing else. Used by installer.py, before anything of the desktop environment exists: only the
standard library here.
"""
import contextlib
import hashlib
import http.client
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

from wingsdesk import former_name, paths, places

# Never part of the program. A ZIP that is used as an installation has these beside the program's files.
OWN = {".git", ".tools", ".venv", "venv", "data", "uploads", "backups", "config.local.toml", "config.local.toml.previous",
       "__pycache__", ".env", ".idea", ".vscode", ".claude", ".codex"}
MESSAGES = ("wingsdesk_log.jsonl", "agentchattr_log.jsonl", "room_log.jsonl")

NOTE = ".wingsdesk-program"
UPDATING = ".updating"  # beside app/: from the moment the program is replaced until the new one has passed its check
UPDATE_LOCK = ".update.lock"  # in data/: one update at a time, from a terminal or from the window


class InstallError(RuntimeError):
    """Said to the owner as it is."""


def default_home():
    return Path(os.environ.get("WINGSDESK_HOME") or Path.home() / ".wingsdesk")


def _git(source, *args):
    try:
        return subprocess.run(["git", *args], cwd=source, capture_output=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def program_files(source):
    """The program's files, as paths below `source`."""
    listed = _git(source, "ls-files", "-z") if (source / ".git").exists() else None
    if listed is not None:
        names = [Path(os.fsdecode(name)) for name in listed.split(b"\0") if name]
        return [name for name in names if (source / name).is_file() and not (source / name).is_symlink()]
    found = []
    for folder, folders, files in os.walk(source):
        here = Path(folder).relative_to(source)
        folders[:] = [f for f in folders if f != "__pycache__" and not (here == Path() and f in OWN)]
        found += [here / f for f in files if not f.endswith(".pyc") and not (here == Path() and f in OWN)
                  and not (source / here / f).is_symlink()]
    return found


def has_data(program):
    data = Path(program) / "data"
    return data.is_dir() and any((data / name).is_file() for name in (*MESSAGES, "settings.json", "jobs.json"))


def _launcher_programs():
    """Where the app in the menu starts from. That is the installation the owner uses."""
    files = [Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "applications" / name
             for name in ("wingsdesk-desktop.desktop", *former_name.SHORTCUTS)]
    files.append(Path.home() / "Applications/WingsDesk.app/Contents/MacOS/WingsDesk")
    for file in files:
        try:
            text = file.read_text("utf-8")
        except (OSError, UnicodeError):
            continue
        if match := re.search(r"(/[^\"'\n]+)/desktop\.py\b", text):
            yield Path(match[1].replace("\\\\", "\\"))


def earlier(source, home):
    """The installation whose chats move along, or None. The one in use comes before the download."""
    for program in (*_launcher_programs(), source, Path.home() / ".local/share/wingsdesk"):
        program = program.resolve()
        if program != (home / "app").resolve() and has_data(program) and not (program / ".git").is_file():
            return program
    return None


def _check_ours(home):
    """Only folders that this installer made may be replaced. One that is not finished has the note as its first file."""
    for name in ("app", "app.new", "app.previous"):
        folder = home / name
        if not os.path.lexists(folder):
            continue
        if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()) and not (folder / NOTE).is_file():
            raise InstallError(f"{folder} was not made by WingsDesk. Move it away and run the installation again. Nothing was changed.")


def _recover(home):
    """An update that was cut off in the middle: the version from before is put back, with its tools."""
    app, new, previous = (home / name for name in ("app", "app.new", "app.previous"))
    if not app.exists() and previous.is_dir():
        previous.rename(app)
    for other in (new, previous):
        if app.is_dir() and not (app / ".tools").exists() and (other / ".tools").is_dir():
            (other / ".tools").rename(app / ".tools")
    if new.exists():
        shutil.rmtree(new)


def copy_program(source, home):
    """Replace home/app in one step. The version before stays in app.previous until the next update."""
    stage(source, home)
    return swap(home)


def _revision(source):
    """What this copy of the program is. Changes that are in no commit are no known version."""
    if not (source / ".git").exists():
        return None
    revision = _git(source, "rev-parse", "HEAD")
    if revision and _git(source, "status", "--porcelain", "--untracked-files=no") != b"":
        revision = revision.strip() + b" with local changes\n"
    return revision


def fingerprint(folder):
    """What the program's files hold: their paths and contents, so two copies can be compared without their history.
    The installer's own notes are not part of it. None if a file can't be read."""
    digest = hashlib.sha256()
    try:
        for name in sorted(program_files(folder), key=lambda n: n.as_posix()):
            if name.as_posix() in (NOTE, "BUILD_COMMIT"):
                continue
            with open(folder / name, "rb") as file:
                digest.update(name.as_posix().encode("utf-8", "surrogateescape") + b"\0")
                digest.update(hashlib.file_digest(file, "sha256").digest())
    except OSError:
        return None
    return digest.hexdigest()


def stage(source, home):
    """Copy and check the new version beside the one in use, which can go on working meanwhile."""
    app, new = home / "app", home / "app.new"
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_ours(home)
    _recover(home)
    try:
        new.mkdir(mode=0o700)
        (new / NOTE).write_text("Made by the WingsDesk installer. An update replaces this folder.\n", encoding="utf-8")
        for name in program_files(source):
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, new / name)
        if revision := _revision(source):
            (new / "BUILD_COMMIT").write_bytes(revision)
        for name in ("run.py", "wrapper.py", "desktop.py", "install_desktop.py", "VERSION", "config.toml"):
            if not (new / name).is_file():
                raise InstallError(f"The download is incomplete: {name} is missing. Download WingsDesk again and repeat the installation.")
    except OSError as exc:
        shutil.rmtree(new, ignore_errors=True)
        raise InstallError(f"The program could not be copied to {app}: {exc.strerror or exc}. Is there enough free disk space? "
                           "Nothing was changed.") from exc
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise


def swap(home):
    """The staged version becomes the one in use. If that fails, the version from before is still there."""
    app, new, previous = (home / name for name in ("app", "app.new", "app.previous"))
    if hasattr(os, "sync"):
        os.sync()  # a power cut must not leave a program of empty files
    try:
        if app.exists():
            if previous.exists():
                shutil.rmtree(previous)
            if (app / ".tools").is_dir():
                (app / ".tools").rename(new / ".tools")
            app.rename(previous)
        new.rename(app)
    except BaseException as exc:
        _recover(home)
        if isinstance(exc, OSError):
            raise InstallError(f"The program in {app} could not be replaced: {exc.strerror or exc}. "
                               "Nothing was changed.") from exc
        raise
    return app


def roll_back(home):
    """Undo swap(): the version from before is in use again, with the tools."""
    app, new, previous = (home / name for name in ("app", "app.new", "app.previous"))
    if not previous.is_dir():
        return False
    if app.is_dir():
        if new.exists():
            shutil.rmtree(new)
        app.rename(new)
    _recover(home)
    return True


def starts(app):
    """Does this version find everything it needs? Opens nothing."""
    python = app / ".tools/desktop-qt" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    try:
        return subprocess.run([str(python), str(app / "desktop.py"), "--check"], cwd=app, capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def settle(app):
    """At a start: was an update cut off, for example by a power cut? Then the version that is complete is used.
    True if that is the one from before, so this start has to begin again with its files."""
    home = paths.profile(app)
    if not home or not (home / UPDATING).is_file():
        return False
    with former_name.only_server(home / "data", wait=0, name=UPDATE_LOCK) as alone:
        if alone is False:
            return False  # it is still going on and looks after everything itself
        back = not starts(app)
        if back and (os.name == "nt" or not roll_back(home)):  # Windows can't move the Python that is running
            raise InstallError("An update of WingsDesk was cut off before it was finished. Your chats and settings are safe. "
                               "Download WingsDesk again and run its installer to finish it.")
        (home / UPDATING).unlink(missing_ok=True)
        return back


def fresh_profile(source, home):
    """First installation: empty folders and the settings as they come with the program."""
    template = _git(source, "show", "HEAD:config.toml") if (source / ".git").exists() else None
    stage = Path(tempfile.mkdtemp(prefix=".new-", dir=home))
    try:
        for part in places.PARTS:
            (stage / part).mkdir(mode=0o700)
        (stage / "config/config.toml").write_bytes(template or (source / "config.toml").read_bytes())
        (stage / "data/desktop-room").mkdir(mode=0o700)
        (stage / "data/desktop-install.json").write_text('{"dedicated_room": true}\n', encoding="utf-8")
        places.publish(home, source, stage)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def in_use(home):
    """Is the app from this folder open?"""
    return held(home / "data")


def held(data, name=".server.lock"):
    """Does a running program hold this lock? Leaves nothing behind."""
    if not (data / name).is_file():
        return False
    with former_name.only_server(data, wait=0, name=name) as alone:
        return alone is False


def agree_empty(old, args):
    """The owner of an earlier installation must not be surprised by an empty chat."""
    if args.fresh:
        return True
    text = (f"WingsDesk found your earlier installation in {old}.\n"
            "The new one starts empty. The earlier chats are not copied, and their folder stays as it is.")
    if not sys.stdin or not sys.stdin.isatty():
        raise InstallError(text + "\nNothing was changed. To go on, run the installation again and add --fresh.")
    print("\n" + text)
    return input("Install an empty WingsDesk? [y/N] ").strip().lower() in ("y", "yes")


REPO = "https://github.com/Suraj151/wingsdesk"
ZIP = REPO + "/archive/refs/heads/main.zip"  # the release branch; development goes on in dev


@contextlib.contextmanager
def newest(address=None):
    """The newest version from GitHub, in a folder that is deleted afterwards."""
    with tempfile.TemporaryDirectory(prefix="wingsdesk-") as folder:
        file = Path(folder) / "wingsdesk.zip"
        print("Downloading the newest WingsDesk …", flush=True)
        try:
            request = urllib.request.Request(address or ZIP, headers={"User-Agent": "WingsDesk"})
            with urllib.request.urlopen(request, timeout=60) as answer, file.open("wb") as out:
                shutil.copyfileobj(answer, out)
            with zipfile.ZipFile(file) as archive:
                archive.extractall(Path(folder) / "files")
        except (OSError, http.client.HTTPException, zipfile.BadZipFile) as exc:
            raise InstallError(f"The newest version could not be downloaded: {exc}. Check the internet connection and try again. "
                               "Nothing was changed.") from exc
        found = [p for p in (Path(folder) / "files").iterdir() if (p / "VERSION").is_file()]
        if len(found) != 1:
            raise InstallError("The download is incomplete. Try again. Nothing was changed.")
        if not (found[0] / "wingsdesk/desktop/install_app.py").is_file():
            raise InstallError("The version on GitHub is older than yours and can't be installed this way. Nothing was changed.")
        yield found[0]


def install(source, home=None, agree=lambda old: True):
    """Returns the program folder, or None if the owner said no."""
    source, home = Path(source).resolve(), Path(home or default_home())
    if home.is_symlink() or home.exists() and not home.is_dir():
        raise InstallError(f"{home} is not a normal folder. Move it away and run the installation again.")
    home = home.resolve()
    if source.is_relative_to(home):
        raise InstallError(f"This download lies inside {home}, where the installed app lives. "
                           "Move the download to another folder, such as Documents, and run the installation again.")
    if in_use(home):
        raise InstallError("WingsDesk is open. Choose WingsDesk → Quit WingsDesk… and run the installation again.")
    try:
        state, _ = places.inspect_profile(home)
        if state == "occupied":
            raise InstallError(f"{home} already has folders that WingsDesk did not make. Move them away and run the installation again.")
        first = state in ("legacy", "interrupted")
        old = earlier(source, home) if first else None
        if old and not agree(old):
            return None
        app = copy_program(source, home)
        if first:
            fresh_profile(source, home)
        places.activate(home)
    except places.RecoveryRequired as exc:
        raise InstallError(str(exc)) from exc
    return app


def main(source, args):
    """Install the files, then go on with the installed program: its own Python environment, the shortcut, the first start."""
    home = Path(paths.profile(source) or default_home()).resolve()  # an installed app updates itself, not another one
    if paths.profile(home / "app") and (home / "app" / NOTE).is_file():
        from wingsdesk.desktop import update_flow
        return update_flow.main(home, source, args)
    try:
        with newest() if args.download else contextlib.nullcontext(source) as files:
            app = install(files, agree=lambda old: agree_empty(old, args))
    except InstallError as exc:
        sys.exit(f"\n{exc}")
    if app is None:
        print("Nothing was changed.")
        return 0
    print(f"The program is in {app}. You can delete the download.", flush=True)
    return finish(app).returncode


def finish(app, **options):
    """The rest of the installation is done by the installed version itself."""
    env = dict(os.environ, WINGSDESK_UPDATING="1") if (app.parent / UPDATING).is_file() else None
    flags = [flag for flag in sys.argv[1:] if flag not in ("--fresh", "--download", "--yes", "--window")]
    return subprocess.run([sys.executable, str(app / "install_desktop.py"), *flags], cwd=app, env=env, **options)
