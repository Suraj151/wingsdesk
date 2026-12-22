"""Channel workspace names and machine-private links. Never send a link to a peer."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import uuid

from fastapi import HTTPException
from wingsdesk.sharing.safe_db import make_tables, sound


def directory(config):
    return Path(__file__).resolve().parents[2] / config.get("server", {}).get("data_dir", "./data")


def database(folder):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "workspaces.sqlite3"
    sound(path, "workspaces and their access")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(path)
    # link_names is a table of its own: an older version of the app can still write to links.
    # picks: folders chosen in the app's own window and not used yet. The page knows only the token.
    make_tables(db, """CREATE TABLE IF NOT EXISTS links(
        token TEXT PRIMARY KEY, scope TEXT, workspace TEXT, folder TEXT,
        UNIQUE(scope,workspace));
        CREATE TABLE IF NOT EXISTS link_names(token TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE IF NOT EXISTS picks(id INTEGER PRIMARY KEY, token TEXT UNIQUE, folder TEXT)""")
    return db


def name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", value):
        raise HTTPException(422, "Start with a letter. Use up to 40 letters, digits, - or _.")
    return value


def prompt_names(db, scope):
    """Read only a few public labels. No folder lookups or changes to links."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_names'").fetchone():
        return []
    return [r[0] for r in db.execute(
        "SELECT name FROM workspace_names WHERE scope=? ORDER BY name LIMIT 4", (scope,))]


def local_prompt_names(config, channel):
    path = directory(config) / "workspaces.sqlite3"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
        return prompt_names(db, channel)


def catalog(db, scope, new=None):
    """Only these two fields cross the LAN. Host and private catalogs use separate databases."""
    db.execute("""CREATE TABLE IF NOT EXISTS workspace_names(
        id TEXT PRIMARY KEY, scope TEXT, name TEXT COLLATE NOCASE, UNIQUE(scope,name))""")
    if new is not None:
        label = name(new)
        key = uuid.uuid4().hex
        if db.execute("SELECT count(*) FROM workspace_names WHERE scope=?", (scope,)).fetchone()[0] >= 200:
            raise HTTPException(409, "Workspace limit reached")
        try:
            db.execute("INSERT INTO workspace_names VALUES(?,?,?)", (key, scope, label))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "This channel already has a workspace with this name.") from None
        return dict(id=key, name=label)
    return [dict(id=k, name=n) for k, n in db.execute(
        "SELECT id,name FROM workspace_names WHERE scope=? ORDER BY name", (scope,))]


def members(value):
    """Who has a copy of it, as the host lists them."""
    if not isinstance(value, list):
        return []
    return [m for m in value[:500] if isinstance(m, str) and len(m) <= 128]


def decorate(folder, scope, rows):
    if not isinstance(rows, list) or len(rows) > 200:
        raise HTTPException(502, "Invalid workspace list")
    result = []
    if not rows:
        return result
    with closing(database(folder)) as db, db:
        links = {key: (token, linked) for key, token, linked in db.execute(
            "SELECT workspace,token,folder FROM links WHERE scope=?", (scope,))}
        names = dict(db.execute("SELECT token,name FROM link_names"))
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
                raise HTTPException(502, "Invalid workspace ID")
            label = name(row.get("name"))
            if key not in links:
                db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?,NULL)", (uuid.uuid4().hex, scope, key))
                links[key] = db.execute("SELECT token,folder FROM links WHERE scope=? AND workspace=?",
                                        (scope, key)).fetchone()
            token, linked = links[key]
            if names.get(token) != label:
                db.execute("INSERT OR REPLACE INTO link_names VALUES(?,?)", (token, label))
            result.append(dict(id=key, name=label, linked=bool(linked), git=bool(linked) and uses_git(Path(linked)),
                               folder=Path(linked).name if linked else None, link_id=token, copies=members(row.get("copies"))))
    return result


def uses_git(path):
    """Looked up on disk, without starting Git: the panel asks for every workspace each time it opens."""
    try:
        return any((place / ".git").exists() for place in (path, *path.parents))
    except OSError:
        return False


def has_commit(path):
    """False only for a folder whose Git has no commit yet. Read from disk, like uses_git."""
    try:
        root = next((p / ".git" for p in (path, *path.parents) if (p / ".git").exists()), None)
        if root is None or not root.is_dir():  # another worktree keeps its branches elsewhere: it has commits
            return root is not None
        head = (root / "HEAD").read_text("utf-8").strip()
        if not head.startswith("ref: "):
            return True
        return (root / head[5:]).exists() or (root / "packed-refs").exists() or (root / "reftable").exists()
    except (OSError, UnicodeError):
        return True


def link(folder, token, selected):
    path = Path(selected).resolve(strict=True) if selected else None
    if path and not path.is_dir():
        raise OSError("Folder required")
    with closing(database(folder)) as db, db:
        if not db.execute("UPDATE links SET folder=? WHERE token=?", (str(path) if path else None, token)).rowcount:
            raise OSError("Unknown workspace")


def pick(folder, selected):
    """Keeps a folder the owner chose, and gives the page a token for it."""
    path = Path(selected).resolve(strict=True)
    if not path.is_dir():
        raise OSError("Folder required")
    token = uuid.uuid4().hex
    with closing(database(folder)) as db, db:
        db.execute("INSERT INTO picks(token,folder) VALUES(?,?)", (token, str(path)))
        db.execute("DELETE FROM picks WHERE id <= (SELECT max(id) FROM picks) - 20")
    return dict(pick=token, name=path.name or str(path))


def picked(folder, token):
    with closing(database(folder)) as db:
        row = db.execute("SELECT folder FROM picks WHERE token=?", (token,)).fetchone() if isinstance(token, str) else None
    if not row or not Path(row[0]).is_dir():
        raise HTTPException(409, "Choose the folder again.")
    return row[0]


async def alive(scope):
    """The channel a link belongs to, or None when that channel is gone: its folder is free again."""
    from . import state
    kind, _, rest = scope.partition(":")
    if kind == "local":
        return rest if rest in state.room_settings["channels"] else None
    if kind == "host":
        return next((c for c, room in (state.sharing.rooms if state.sharing else {}).items() if room == rest), None)
    from .routes import shared
    from wingsdesk.sharing.guest import SharedError
    channel, room, _member = rest.rsplit(":", 2)
    try:
        return channel if (await shared._guest()).current(channel).channel_id == room else None
    except SharedError:
        return None


async def unique(folder, path, label=None, but=None):
    """Among this person's own workspaces each name and each folder is used once."""
    with closing(database(folder)) as db:
        rows = db.execute("SELECT scope,name,folder FROM links LEFT JOIN link_names USING(token) WHERE folder IS NOT NULL AND token IS NOT ?", (but,)).fetchall()
    for scope, used, where in rows:
        same_name = label and used and used.casefold() == label.casefold()
        if (where == path or same_name) and await alive(scope):
            raise HTTPException(409, f"This folder already belongs to your workspace {used or 'in another channel'}. Choose another folder."
                                if where == path else f"You already have a workspace named {used}. Choose another name.")


async def create(channel, label, token=None):
    from . import state
    folder, label = directory(state.config), name(label)
    path = picked(folder, token) if token is not None else None
    await unique(folder, path, label)
    if path:
        # A teammate has this project already: the same name is the same workspace, and this is the person's own copy of it.
        same = next((r for r in await entries(channel) if r["name"].casefold() == label.casefold() and not r["linked"]), None)
        if same:
            return await relink(channel, same["id"], token)
    row = (await entries(channel, label))[0]
    if path:
        link(folder, row["link_id"], path)
        row.update(linked=True, git=uses_git(Path(path)), commits=has_commit(Path(path)), folder=Path(path).name)
    return row


async def relink(channel, key, token):
    from . import state
    folder = directory(state.config)
    row = next((r for r in await entries(channel) if r["id"] == key), None)
    if not row:
        raise HTTPException(404, "Unknown workspace")
    path = picked(folder, token)
    await unique(folder, path, but=row["link_id"])
    link(folder, row["link_id"], path)
    return {**row, "linked": True, "git": uses_git(Path(path)), "commits": has_commit(Path(path)), "folder": Path(path).name}


def track(config, token):
    """Turns Git on in the owner's own folder. Files stay as they are and nothing is committed."""
    from .changes import ChangesError, _git
    path = root(config, token)
    if uses_git(path):
        return
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise ChangesError(409, "This is your whole home folder. Choose the project’s own folder first.")
    try:
        _git(path, "init", "-q")
    except FileNotFoundError:
        raise ChangesError(503, "Git is not installed on this computer. Install Git, then try again.") from None
    except ChangesError:
        raise ChangesError(503, "Change tracking could not be started. Check that you may write in this folder.") from None


def root(config, token):
    from .changes import ChangesError
    if token.startswith("copy:"):
        from . import job_copies
        return job_copies.root(config, token[5:])
    with closing(database(directory(config))) as db:
        row = db.execute("SELECT folder FROM links WHERE token=?", (token,)).fetchone()
    if not row or not row[0]:
        raise ChangesError(409, "This workspace has no folder on this computer yet. Open Workspaces and click Choose folder… on its card")
    path = Path(row[0])
    if not path.is_dir() or path.resolve() != path:
        raise ChangesError(409, "Workspace folder unavailable")
    return path


def local(config, channel, new=None):
    folder = directory(config)
    with closing(database(folder)) as db, db:
        rows = catalog(db, channel, new)
    return decorate(folder, "local:" + channel, [rows] if new is not None else rows)


def used(config):
    """The private channels that have a workspace."""
    with closing(database(directory(config))) as db, db:
        catalog(db, "")  # makes the table in a new installation
        return {scope for scope, in db.execute("SELECT DISTINCT scope FROM workspace_names")}


def first(config, project):
    """A window opened for a project folder has that folder as its first workspace. Once only: removed stays removed."""
    folder = directory(config)
    with closing(database(folder)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS started(folder TEXT PRIMARY KEY)")
        new = db.execute("INSERT OR IGNORE INTO started VALUES(?)", (str(project),)).rowcount
        if not new or db.execute("SELECT 1 FROM links WHERE folder IS NOT NULL").fetchone():
            return
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(project).name).strip("-_")[:40]
    if not label[:1].isalpha():
        label = ("project-" + label)[:40].strip("-_")
    if any(r["name"].casefold() == label.casefold() for r in local(config, "general")):
        return
    link(folder, local(config, "general", label)[0]["link_id"], project)


def resolve(rows, value):
    from .changes import ChangesError
    if not rows and not value:
        return None
    key = value.removeprefix("#").casefold()
    matches = [r for r in rows if r["id"] == key or r["name"].casefold() == key] if key else rows
    if len(matches) != 1:
        choices = ", ".join("#" + r["name"] for r in rows[:12])
        raise ChangesError(409, "Choose an exact workspace in this channel: " + (choices or "none available"))
    return matches[0]


async def entries(channel, new=None):
    from . import state
    from .routes import channel_work, shared
    from .store import reserved_channel
    if reserved_channel(channel):
        from wingsdesk.sharing.guest import SharedError
        try:
            member = (await shared._guest()).current(channel)
        except SharedError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        room = member.channel_id
        scope = f"guest:{channel}:{room}:{member.member_id}"
    elif state.sharing and channel in state.sharing.rooms:
        room = state.sharing.rooms[channel]
        scope = "host:" + room
    else:
        if channel not in state.room_settings["channels"]:
            raise HTTPException(404, "Unknown channel")
        return local(state.config, channel, new)
    if not room:
        raise HTTPException(409, "Channel unavailable")
    result = await channel_work.execute(channel, "POST" if new is not None else "GET", "workspaces",
                                        {"name": name(new)} if new is not None else {}, expected=room)
    rows = decorate(directory(state.config), scope, [result] if new is not None else result)
    if new is None:
        forget(directory(state.config), scope, [r["id"] for r in rows])
    me = scope.rsplit(":", 1)[1] if scope.startswith("guest:") else None  # the host may always remove one
    for row in rows:
        row["kept"] = bool(me and set(row["copies"]) - {me})
    return rows


def forget(folder, scope, ids):
    """Somebody removed the others from the channel: their folders are free again. Files stay."""
    with closing(database(folder)) as db, db:
        for token, key in db.execute("SELECT token,workspace FROM links WHERE scope=?", (scope,)).fetchall():
            if key not in ids:
                db.execute("DELETE FROM links WHERE token=?", (token,))
                db.execute("DELETE FROM link_names WHERE token=?", (token,))


def rename_channel(config, old, new):
    """A private channel keeps its workspaces and their folders under its new name. Shared ones have the room's ID."""
    with closing(database(directory(config))) as db, db:
        catalog(db, old)
        db.execute("UPDATE OR IGNORE workspace_names SET scope=? WHERE scope=?", (new, old))
        db.execute("UPDATE OR IGNORE links SET scope=? WHERE scope=?", ("local:" + new, "local:" + old))


def to_shared(config, shared, channel, room):
    """A private channel became a shared one: its workspaces go along, with their IDs, folders and permissions. Members
    see the names only. `shared`: the database of the shared channels. The private entries go last, so after an
    interruption the next start does the rest."""
    with closing(database(directory(config))) as db:
        rows = catalog(db, channel)
        if not rows:
            return False
        with shared:
            for row in rows:
                if shared.execute("SELECT 1 FROM workspace_names WHERE id=?", (row["id"],)).fetchone():
                    continue
                used = {n.casefold() for n, in shared.execute("SELECT name FROM workspace_names WHERE scope=?", (room,))}
                label, number = row["name"], 2
                while label.casefold() in used:  # a member has made one with this name already: both stay
                    label, number = f"{row['name'][:36]}-{number}", number + 1
                shared.execute("INSERT INTO workspace_names VALUES(?,?,?)", (row["id"], room, label))
        with db:
            for row in rows:
                old = db.execute("SELECT token FROM links WHERE scope=? AND workspace=?", ("local:" + channel, row["id"])).fetchone()
                if old:
                    # The list was opened between the two steps: that link has no folder yet.
                    db.execute("DELETE FROM links WHERE scope=? AND workspace=? AND folder IS NULL", ("host:" + room, row["id"]))
                    db.execute("UPDATE OR IGNORE links SET scope=? WHERE token=?", ("host:" + room, old[0]))
                db.execute("DELETE FROM workspace_names WHERE id=? AND scope=?", (row["id"], channel))
    return True


def delete_channel(config, name):
    """The names go with the channel, the folders and files stay."""
    folder = directory(config)
    with closing(database(folder)) as db, db:
        catalog(db, name)
        db.execute("DELETE FROM workspace_names WHERE scope=?", (name,))
    forget(folder, "local:" + name, [])


def rename(db, scope, key, new):
    try:
        db.execute("UPDATE workspace_names SET name=? WHERE id=? AND scope=?", (name(new), key, scope))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "This channel already has a workspace with this name.") from None


async def edit(channel, key, new=None):
    """Another name for a workspace, or without one: out of the list. The folder and its files stay as they are."""
    from . import state
    from .routes import channel_work
    from .store import reserved_channel
    row = next((r for r in await entries(channel) if r["id"] == key), None)
    if not row:
        raise HTTPException(404, "Unknown workspace")
    if row.get("kept"):
        raise HTTPException(409, "Someone else still uses this workspace. Ask the channel’s host to change it.")
    if new is not None:
        await unique(directory(state.config), None, name(new), but=row["link_id"])
    if reserved_channel(channel) or state.sharing and channel in state.sharing.rooms:
        if new is None:
            await channel_work.execute(channel, "DELETE", "workspaces/" + key)
        else:
            await channel_work.execute(channel, "PATCH", "workspaces/" + key, {"name": new})
        await entries(channel)
        return
    folder = directory(state.config)
    with closing(database(folder)) as db, db:
        if new is None:
            db.execute("DELETE FROM workspace_names WHERE id=? AND scope=?", (key, channel))
        else:
            rename(db, channel, key, new)
    forget(folder, "local:" + channel, [r["id"] for r in local(state.config, channel)])
