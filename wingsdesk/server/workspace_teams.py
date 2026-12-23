"""One own workspace in team channels: tag and untag a hosted or a joined channel (workspaces.tag_team, untag_team).

Like one item shared in many Slack channels. Each channel keeps its own link (token) to the same folder, with its own
permissions, letters and history; own_links groups the tokens of one folder of this person. Untagging hides it and ends
the rights given in that channel (closed, as when the folder moves); the link stays with its history, and tagging the
channel again brings that back, but not the rights: members are allowed again. Only Remove deletes.

Only this person's own folders are tagged. A member's copy of somebody else's workspace is never touched here.
"""
from contextlib import closing
import json
import logging
import os
from pathlib import Path

from fastapi import HTTPException

from . import state, workspaces

log = logging.getLogger(__name__)
AWAY = "host away"
OLDER = ("The host of #{} runs an older WingsDesk and can’t hide one copy from a channel. Your copy is closed for "
         "#{} all the same; the name stays in its list until the host updates WingsDesk.")


def tables(db):
    """What waits for the host of a joined channel. The groups and the off state are workspaces.py's (members_of, is_off, set_off)."""
    db.executescript("""
        -- A hide the host of a joined channel did not get: sent again when it is there (connected()).
        CREATE TABLE IF NOT EXISTS team_pending(token TEXT PRIMARY KEY, channel TEXT NOT NULL, workspace TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS team_pending_unlink AFTER DELETE ON links BEGIN DELETE FROM team_pending WHERE token=OLD.token; END;
    """)


def database():
    db = workspaces.database(workspaces.directory(state.config))
    tables(db)
    return db


def scope(channel):
    """(scope of this computer's links, joined?) of a team channel."""
    from .store import reserved_channel
    if reserved_channel(channel):
        from .routes import shared
        from wingsdesk.sharing.guest import SharedError
        try:
            member = shared.guest.current(channel)
        except AttributeError:
            raise HTTPException(404, "Unknown team channel") from None
        except SharedError as error:  # deleted (410), removed (403), not here (404), host unsure (502)
            if error.status == 410:
                channel_gone(channel)
            raise HTTPException(error.status, str(error)) from None
        return f"guest:{channel}:{member.channel_id}:{member.member_id}", True
    if state.sharing and channel in state.sharing.rooms:
        return "host:" + state.sharing.rooms[channel], False
    raise HTTPException(404, "Unknown team channel")


def group(own_id):
    """The links of one own workspace: [{token, scope, workspace, folder, name, off}]."""
    with closing(database()) as db:
        rows = workspaces.members_of(db, own_id) if workspaces.has_own(db) else []
    return [dict(token=t, scope=sc, workspace=k, folder=f, name=n, off=bool(o)) for t, sc, k, f, o, n in rows]


def removed(folder, link):
    """Whether this link was untagged: its channel may no longer use the folder (workspaces.is_off)."""
    with closing(workspaces.database(folder)) as db:
        return workspaces.is_off(link, db=db)


def own_of(token):
    """The own workspace of a link, after the start-up grouping of workspaces.py."""
    with closing(database()) as db, db:
        workspaces.adopt(db)
        return workspaces.group_of(db, token)


def set_off(token, off):
    """Only through workspaces.set_off, the one writer of the off state that every check reads. Taking out also ends the
    rights of that channel (closed, as gate_folder does) and calls the access_removed_hooks (live views, terminals)."""
    workspaces.set_off(token, off)


def pending(token, channel=None, workspace=None):
    """Keeps (or with channel None: drops) the hide that waits for the host."""
    with closing(database()) as db, db:
        if channel is None:
            db.execute("DELETE FROM team_pending WHERE token=?", (token,))
        else:
            db.execute("INSERT OR REPLACE INTO team_pending VALUES(?,?,?)", (token, channel, workspace))


def away(error, joined):
    """The host of a joined channel is not there: one plain problem for the PUT, never a half-done tag."""
    if joined and error.status_code in (502, 503, 504):
        return HTTPException(409, AWAY)
    return error


def older(error):
    """What an older host says to an operation it doesn't know (sharing/work.py of that version): 404 or 405."""
    return error.status_code in (404, 405)


async def call(channel, joined, *args):
    from .routes import channel_work
    try:
        return await channel_work.execute(channel, *args)
    except HTTPException as error:
        raise away(error, joined) from None


async def announce(channel, workspace=None):
    from .broadcast import _broadcast
    await _broadcast(json.dumps({"type": "workspaces", "channel": channel}))
    if workspace:
        await _broadcast(json.dumps({"type": "workspace-access-removed", "channel": channel, "workspace": workspace,
                                     "message": f"Access removed from #{channel}"}))


async def offer(channel, joined, scope_, also=None):
    """Tells the host which workspaces of the channel this computer has a folder for: an untagged one is not among them.
    `also`: one about to be taken out, so that the host knows it was this person's copy."""
    with closing(database()) as db:
        ids = {w for t, w in db.execute("SELECT token,workspace FROM links WHERE scope=? AND folder IS NOT NULL", (scope_,))
               if not workspaces.is_off(t, db=db)}
    await call(channel, joined, "POST", "copies", {"ids": sorted(ids | ({also} if also else set()))})


async def hide(channel, joined, where, workspace):
    """The host takes this copy out of the channel. -> warning text or None. Raises for any other refusal."""
    try:
        await offer(channel, joined, where, also=workspace)
        await call(channel, joined, "POST", f"workspaces/{workspace}/off", {"off": True})
    except HTTPException as error:
        if error.status_code == 409 and error.detail == AWAY:
            return "away"
        if not older(error):
            raise
        try:
            await offer(channel, joined, where)
        except HTTPException:
            pass
        return OLDER.format(channel, channel)
    return None


def connected(channel):
    """The host of a joined channel answers again (guest.py, after offline or at the start): what waited goes now."""
    import asyncio
    with closing(database()) as db:
        waiting = db.execute("SELECT 1 FROM team_pending WHERE channel=?", (channel,)).fetchone()
    if waiting:
        return asyncio.create_task(resend(channel))


async def resend(channel):
    with closing(database()) as db:
        rows = [(t, w, sc, workspaces.is_off(t, db=db)) for t, w, sc in db.execute(
            "SELECT p.token,p.workspace,l.scope FROM team_pending p JOIN links l USING(token) WHERE p.channel=?", (channel,))]
    for token, workspace, where, off in rows:
        if not off:  # tagged again meanwhile: nothing to hide
            pending(token)
            continue
        try:
            said = await hide(channel, reserved(channel), where, workspace)
        except HTTPException as error:  # refused for good (left, removed): it can't be done any more
            log.info("A waiting hide was refused: %s", error.detail)
            said = None
        except Exception:
            log.exception("A waiting hide failed")
            return
        if said == "away":
            return
        pending(token)
    await announce(channel)


def channel_gone(channel):
    """The host deleted a joined channel: this app's links for it go, with what waited for it. A group left without an
    active channel then loses its untagged links too (workspaces.drop_orphans, the rule for a deleted private channel).
    Folders and files stay."""
    with closing(database()) as db, db:
        rows = [(t,) for t, where in db.execute("SELECT token,scope FROM links WHERE scope LIKE 'guest:%'")
                if where.split(":")[1] == channel]
        if not rows:
            return
        owns = [workspaces.group_of(db, t) for t, in rows] if workspaces.has_own(db) else []
        for token, in rows:
            db.execute("DELETE FROM link_names WHERE token=?", (token,))
            db.execute("DELETE FROM links WHERE token=?", (token,))
        workspaces.drop_orphans(db, owns)


def reserved(channel):
    from .store import reserved_channel
    return reserved_channel(channel)


async def tag_team(own_id, channel):
    """The own workspace joins a team channel: a name in the host's list and a link to the same folder. -> the row."""
    where, joined = scope(channel)  # first: a deleted or unknown channel says so
    rows = group(own_id)
    if not rows:
        raise HTTPException(404, "Unknown workspace")
    folder = next((r["folder"] for r in rows if r["folder"]), None)
    label = next((r["name"] for r in rows if r["name"]), None)
    if not folder or not label:
        raise HTTPException(409, "Choose a folder for this workspace first.")
    if not Path(folder).is_dir() or os.path.realpath(folder) != folder:  # moved, or a link put in its place since
        raise HTTPException(409, "The folder of this workspace moved. Choose it again.")
    here = next((r for r in rows if r["scope"] == where), None)
    if here:  # tagged before: the same link, with its permissions and history
        if here["off"]:
            try:
                await call(channel, joined, "POST", f"workspaces/{here['workspace']}/off", {"off": False})
            except HTTPException as error:
                if error.status_code == 409 or not older(error):
                    raise
                # an older host never hid it
            set_off(here["token"], False)
        pending(here["token"])
        row = await found(channel, here["token"])
    else:
        try:
            entries = await workspaces.entries(channel)
            same = next((r for r in entries if r["name"].casefold() == label.casefold()), None)
            if same and same["linked"]:
                raise HTTPException(409, f"#{channel} already has your workspace {same['name']} with another folder. "
                                         "Rename one of them first.")
            # The same name is the same workspace: a teammate's copy, or one made before. Else a new name in the host's list.
            row = same or (await workspaces.entries(channel, label))[0]
        except HTTPException as error:
            raise away(error, joined) from None
        workspaces.link(workspaces.directory(state.config), row["link_id"], folder, own=own_id)
        set_off(row["link_id"], False)
        row = dict(row, linked=True, git=workspaces.uses_git(Path(folder)), folder=Path(folder).name)
    try:
        await offer(channel, joined, where)
    except HTTPException as error:  # listed already; the others see the copy at the next offer
        log.info("Copies not offered: %s", error.detail)
    await announce(channel)
    return row


async def found(channel, token):
    row = next((r for r in await workspaces.entries(channel) if r["link_id"] == token), None)
    if row is None:
        raise HTTPException(409, f"#{channel} has removed this workspace. Tag it again to add it once more.")
    return row


async def untag_team(own_id, channel):
    """Out of one team channel: hidden there and its rights end; the link and its history stay.
    -> {} or {"warning": text} (the host could not hide it yet) or {"problem": text} (the host refused: it stays tagged).
    The folder is closed for that channel at once, also when the host is away; rights that ended stay ended."""
    where, joined = scope(channel)
    rows = group(own_id)
    here = next((r for r in rows if r["scope"] == where), None)
    if not here:
        raise HTTPException(404, f"This workspace is not in #{channel}.")
    set_off(here["token"], True)  # rights end, live views and terminals close
    result = {}
    try:
        said = await hide(channel, joined, where, here["workspace"])
    except HTTPException as error:
        set_off(here["token"], False)
        await announce(channel)
        return {"problem": str(error.detail)}
    if said == "away":
        pending(here["token"], channel, here["workspace"])
        result = {"warning": f"The host of #{channel} is away. Your copy is closed for #{channel}; its members "
                             "see it gone when the host is back."}
    elif said:
        result = {"warning": said}
    await announce(channel, here["workspace"])
    return result
