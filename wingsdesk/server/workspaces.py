"""Channel workspace names and machine-private links. Never send a link to a peer."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import uuid

from fastapi import HTTPException
from wingsdesk.sharing.safe_db import sound


def directory(config):
    return Path(__file__).resolve().parents[2] / config.get("server", {}).get("data_dir", "./data")


def database(folder):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "workspaces.sqlite3"
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(sound(path, "workspaces and their access"))
    db.execute("""CREATE TABLE IF NOT EXISTS links(
        token TEXT PRIMARY KEY, scope TEXT, workspace TEXT, folder TEXT,
        UNIQUE(scope,workspace))""")
    return db


def name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", value):
        raise HTTPException(422, "Start with a letter. Use up to 40 letters, digits, - or _.")
    return value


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
            raise HTTPException(409, "This channel already has that workspace") from None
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
            "SELECT workspace,token,folder IS NOT NULL FROM links WHERE scope=?", (scope,))}
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
                raise HTTPException(502, "Invalid workspace ID")
            label = name(row.get("name"))
            if key not in links:
                db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?,NULL)", (uuid.uuid4().hex, scope, key))
                links[key] = db.execute("SELECT token,folder IS NOT NULL FROM links WHERE scope=? AND workspace=?",
                                        (scope, key)).fetchone()
            token, linked = links[key]
            result.append(dict(id=key, name=label, linked=bool(linked), link_id=token, copies=members(row.get("copies"))))
    return result


def link(folder, token, selected):
    path = Path(selected).resolve(strict=True) if selected else None
    if path and not path.is_dir():
        raise OSError("Folder required")
    with closing(database(folder)) as db, db:
        if not db.execute("UPDATE links SET folder=? WHERE token=?", (str(path) if path else None, token)).rowcount:
            raise OSError("Unknown workspace")


def root(config, token):
    from .changes import ChangesError
    with closing(database(directory(config))) as db:
        row = db.execute("SELECT folder FROM links WHERE token=?", (token,)).fetchone()
    if not row or not row[0]:
        raise ChangesError(409, "Link this workspace to a folder first")
    path = Path(row[0])
    if not path.is_dir() or path.resolve() != path:
        raise ChangesError(409, "Workspace folder unavailable")
    return path


def local(config, channel, new=None):
    folder = directory(config)
    with closing(database(folder)) as db, db:
        rows = catalog(db, channel, new)
    return decorate(folder, "local:" + channel, [rows] if new is not None else rows)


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
    return decorate(directory(state.config), scope, [result] if new is not None else result)
