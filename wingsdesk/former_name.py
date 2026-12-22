"""Carries an installation made under the app's former name over to WingsDesk.

This is the only file of the program that knows the former name. Everything here runs at
start, does nothing on a new installation, and can run again after an interruption.
Folders are renamed, never copied or deleted. A link stays at the old place because saved
conversations, and programs that are still running, know their folder by its old path.
Every settings file that is changed is first copied to <name>.before-wingsdesk.
"""
import contextlib
import errno
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import time
import tomllib

NAME, TITLE = "agentchattr", "AgentChattr"
NEW = "wingsdesk"
ROOT = Path(__file__).resolve().parents[1]
POLICY = f"org.{NAME}.pair"
# The exact system policy files that earlier releases installed.
POLICY_HASHES = {"c95a4049bf27c5fa1a4ea70c6aeba260deffff70cb235cf5ac7a573c36833327",
                 "bd698bc78565c34f1fd9234e056c48083f9082651240b1e120ff42be193f0140"}
SHORTCUTS = (f"{NAME}-desktop.desktop", f"{NAME}.desktop")
SHORTCUT_NAMES = (f"Name={TITLE}", f"Name={TITLE} Desktop")
MARK = ".moved-to-wingsdesk"
# Made again at every start, or only shown for a moment. The newer one is used and the older one kept beside it.
REMADE = re.compile(r"desktop-\d+\.key|owner-session\.key|\.moved-to-wingsdesk|claude-telemetry/[^/]+")
IN_USE = 3  # exit code of a server whose data folder another server is using
RENAME_UNFINISHED = 4  # ... that could not finish a channel's new name and must not tidy up before that
log = logging.getLogger("wingsdesk.former_name")


def environment(env=os.environ):
    """Launchers written for earlier releases set the same variables with the old prefix."""
    for key in [k for k in env if k.startswith(NAME.upper() + "_")]:
        env.setdefault(NEW.upper() + key[len(NAME):], env[key])


def _states(home):
    base = home / ".local/state"
    return base / NAME, base / NEW


def earlier_path(path, home=None):
    """The path under which this folder was known before, or None."""
    old, new = _states(home or Path.home())
    try:
        return old / Path(path).relative_to(new)
    except ValueError:
        return None


def current_path(path, home=None):
    """Where a path written down by an earlier release is now."""
    old, new = _states(home or Path.home())
    try:
        moved = new / Path(path).relative_to(old)
    except ValueError:
        return Path(path)
    # The move can be refused (see _move). Then the old folder is still the one in use.
    return Path(path) if old.is_dir() and not old.is_symlink() else moved


def agents_room(path, home=None):
    """The folder an agent starts in. If the settings name the app's own room where it isn't, use the one there is,
    or make a new empty one. Any other folder is the owner's choice and is returned as it stands."""
    old, new = (state / "room" for state in _states(home or Path.home()))
    path = Path(path)
    if path not in (old, new) or path.is_dir():
        return path
    other = old if path == new else new
    if other.is_dir():
        return other
    new.mkdir(mode=0o700, parents=True, exist_ok=True)
    return new


def _own(path):
    info = path.lstat()
    return not hasattr(os, "getuid") or info.st_uid == os.getuid()


def _link(old, new):
    # Windows may refuse links. The paths in the settings are updated, so only old records need it.
    with contextlib.suppress(OSError, NotImplementedError):
        old.symlink_to(new, target_is_directory=True)


def _both(old, new, under=""):
    """What to rename to bring old into new, and the names that are in the way."""
    moves, clashes = [], []
    for item in old.iterdir():
        there, name = new / item.name, under + item.name
        if not os.path.lexists(there):
            moves.append((item, there))
        elif REMADE.fullmatch(name):
            moves.append((item, there.with_name(item.name + ".before-wingsdesk")))
        elif item.is_dir() and there.is_dir() and not item.is_symlink() and not there.is_symlink():
            more, wrong = _both(item, there, name + "/")
            moves += more
            clashes += wrong
        else:
            clashes.append(name)
    return moves, clashes


def _remove_empty(folder):
    for item in list(folder.iterdir()):
        if item.is_dir() and not item.is_symlink():
            _remove_empty(item)
    folder.rmdir()  # refuses a folder that still has something in it


def _move(old, new):
    """Rename old to new and leave a link. If both exist, move over what is missing, or nothing at all.

    The mark inside the folder says that the link is still to be made, also after an interruption."""
    mark = new / MARK
    if not os.path.lexists(old):
        if mark.is_file() and not new.is_symlink():
            _finish(old, new, mark)
        return False
    if old.is_symlink() or not old.is_dir() or not _own(old) or new.is_symlink():
        return False
    if not new.exists():
        new.parent.mkdir(parents=True, exist_ok=True)
        (old / MARK).touch()
        old.rename(new)
    else:
        moves, clashes = _both(old, new)
        if clashes:
            log.warning("Nothing was moved: %s and %s have files with the same names: %s", old, new,
                        ", ".join(sorted(clashes)))
            return False
        mark.touch()
        for item, there in moves:
            item.rename(there)
        _remove_empty(old)
    _finish(old, new, mark)
    return True


def _finish(old, new, mark):
    _link(old, new)
    if old.is_symlink():
        mark.unlink(missing_ok=True)


def _toml(text):
    try:
        tomllib.loads(text)
        return True
    except ValueError:
        return False


def _tables(change, keep):
    """Change a TOML text table by table. A table must not come twice: where the changed one is already there,
    the old one stays as it is (keep) or goes."""
    def apply(text):
        parts = re.split(r"(?m)^(?=\[)", text)
        heads = {part.partition("\n")[0].strip() for part in parts}
        out = []
        for part in parts:
            head = part.partition("\n")[0].strip()
            if change(head) != head and change(head) in heads:
                out += [part] if keep else []
                continue
            out.append(change(part))
            heads.add(change(head))
        return "".join(out)
    return apply


def _rewrite(path, change):
    """Change the text of one of our own settings files, keeping a copy and its access rights."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1 << 20 or not _own(path):
            return False
        before = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return False
    after = change(before)
    if after == before or (path.suffix == ".toml" and _toml(before) and not _toml(after)):
        return False  # never make a readable file unreadable
    backup = path.with_name(path.name + ".before-wingsdesk")
    if not os.path.lexists(backup):
        shutil.copy2(path, backup)
    temp = path.with_name(path.name + ".wingsdesk-new")
    temp.write_bytes(after.encode("utf-8"))
    temp.chmod(stat.S_IMODE(info.st_mode))
    os.replace(temp, path)
    return True


def _program_paths(text, root, home):
    """Point commands that reach this installation through an older link straight at it."""
    def direct(match):
        path = Path(match[0])
        for parent in path.parents:
            if parent.is_symlink() and parent.resolve() == root:
                return str(root / path.relative_to(parent))
        return match[0]
    return re.sub(re.escape(str(home)) + r"(?:/[\w.+@-]+)+", direct, text)


def _chat_tools(text):
    """The same chat tools under their new name. Nothing else is allowed or removed."""
    text = text.replace(f"mcp__{NAME}__", f"mcp__{NEW}__")
    return text.replace(f"mcp_servers.{NAME}.", f"mcp_servers.{NEW}.")


def own_folders(home=None):
    """New folders for this person only. Access keys of shared channels are kept only where nobody else can write."""
    state = _states(Path(home or Path.home()))[1].parent
    for folder in (state.parent, state):
        if not os.path.lexists(folder):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)


def move_state(home=None, root=ROOT):
    """Before the settings are read: the app's private folder, the agents' room and its settings."""
    home = Path(home or Path.home())
    old, new = _states(home)
    moved = _move(old, new)

    def paths(text):
        for a, b in ((str(old), str(new)), (old.as_posix(), new.as_posix()),
                     (str(old).replace("\\", "\\\\"), str(new).replace("\\", "\\\\"))):
            text = re.sub(re.escape(a) + r"(?![\w.-])", lambda _: b, text)
        return text

    if new.is_dir() and not new.is_symlink() and (old.is_symlink() or not os.path.lexists(old)):
        for name in ("config.toml", "config.local.toml"):
            _rewrite(root / name, paths)
        room = new / "room"
        if room.is_dir() and not room.is_symlink():
            def room_settings(text):
                return _program_paths(paths(_chat_tools(text)), root, home)
            for name in (".claude/settings.local.json", ".codex/config.toml", ".codex/hooks.json"):
                _rewrite(room / name, _tables(room_settings, False) if name.endswith(".toml") else room_settings)
            # Codex remembers by its path that the owner trusts this folder.
            # The file is the owner's: an entry that Codex has already written again for the new path is not doubled.
            _rewrite(Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml", _tables(paths, True))
            _move_conversations(old / "room", room, home)
    elif old.is_dir() and not (old / "room").is_symlink():
        # The move was refused, so the agents stay in the old folder. Codex doesn't start with the old tool names.
        for name in (".claude/settings.local.json", ".codex/config.toml"):
            _rewrite(old / "room" / name, _tables(_chat_tools, False) if name.endswith(".toml") else _chat_tools)
    return moved


def _move_conversations(old, new, home):
    """Claude Code files a folder's conversations and memory under the folder's path."""
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "projects"
    before, after = (projects / re.sub(r"[^A-Za-z0-9]", "-", str(p)) for p in (old, new))
    with contextlib.suppress(OSError):
        _move(before, after)


@contextlib.contextmanager
def only_server(data, wait=5, name=".server.lock"):
    """Yields whether this is the only server of this data folder. Held for as long as the server runs.
    Another `name`: the same for another program, such as an update.
    None: this disk has no locks, so nobody can tell."""
    data = Path(data)
    data.mkdir(parents=True, exist_ok=True)
    until = time.monotonic() + wait
    with (data / name).open("a+b") as file:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
            except OSError as error:
                held = False if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) else None
            if held is not False or time.monotonic() >= until:
                break
            time.sleep(0.1)
        yield held


def move_chat(data):
    """The chat file. Call only while no server is using this data folder.

    If a server of an earlier release was still running, it wrote a new file under the old name.
    Those messages are added to the chat, with new numbers, and the file is kept."""
    old, new = Path(data) / f"{NAME}_log.jsonl", Path(data) / f"{NEW}_log.jsonl"
    if not old.is_file() or old.is_symlink():
        return
    if not os.path.lexists(new):
        old.rename(new)
        return
    if new.is_symlink():
        return
    kept = next(p for n in range(1, 1000) if not os.path.lexists(p := old.with_name(f"{old.name}.added-{n}")))
    before = new.read_bytes()
    have, last, numbers = set(), -1, {}
    for row in _rows(before):
        have.add((row.get("sender"), row.get("text"), row.get("timestamp")))
        last = max(last, row["id"])
        if type(row.get("former_id")) is int:  # added by an earlier start; later replies may still mean it
            numbers[row["former_id"]] = row["id"]
    added = []
    for row in _rows(old.read_bytes()):
        if (row.get("sender"), row.get("text"), row.get("timestamp")) in have:
            numbers.setdefault(row["id"], row["id"])  # or the number it got when it was added before
            continue
        last += 1
        numbers[row["id"]] = last
        row["former_id"], row["id"] = row["id"], last
        if row.get("reply_to") in numbers:
            row["reply_to"] = numbers[row["reply_to"]]
        added.append(json.dumps(row, ensure_ascii=False) + "\n")
    if added:
        temp = new.with_name(new.name + ".wingsdesk-new")
        temp.write_bytes(before + (b"" if before.endswith(b"\n") or not before else b"\n") + "".join(added).encode("utf-8"))
        temp.chmod(stat.S_IMODE(new.stat().st_mode))
        os.replace(temp, new)
    old.rename(kept)


def _rows(data):
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and type(row.get("id")) is int:
            yield row


def chat_file(data):
    """The chat file to use, also when it could not be renamed yet."""
    old, new = Path(data) / f"{NAME}_log.jsonl", Path(data) / f"{NEW}_log.jsonl"
    return old if old.is_file() and not new.exists() else new


def move_shortcut(path, matches):
    """Give this installation's own menu entry its new file name."""
    for name in SHORTCUTS[:1]:
        old = path.with_name(name)
        if os.path.lexists(path) or not old.is_file() or old.is_symlink() or not _own(old):
            continue
        commands = [line for line in old.read_text("utf-8", "replace").splitlines() if line.startswith("Exec=")]
        if commands and matches(commands[0]):
            old.rename(path)


def service_helper():
    """The optional helper of machines that run the app as user services, under either name."""
    folder = Path.home() / ".local/bin"
    return next((folder / name for name in (NEW, NAME) if (folder / name).is_file()), folder / NEW)


def service_unit(name):
    return f"{service_helper().name}-{name}.service"
