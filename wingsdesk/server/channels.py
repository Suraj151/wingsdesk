"""Everything a channel has follows its new name, and ends with the channel.

A new kind of thing with a `channel` gets one line in rename() and one in delete().
"""
import asyncio
from contextlib import closing
import logging
import sqlite3

from wingsdesk.server import channel_agents, settings, state
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing import safe_db

log = logging.getLogger(__name__)
_renamed = {}  # old name -> new name, since this start
_removing = {}  # deleted channel -> the task that removes what it had


def current(name):
    """The channel's name now. An agent or a page that was told the old one still reaches it."""
    known, seen = state.room_settings.get("channels", []), set()
    while name not in known and name in _renamed and name not in seen:
        seen.add(name)
        name = _renamed[name]
    return name


def known(name):
    return own(name) or reserved_channel(name)


def own(name):
    """Kept on this computer. Messages, jobs, schedules and sessions of a channel that somebody else shares are not: put here,
    nobody could ever open them."""
    return name in state.room_settings.get("channels", [])


def place(name):
    """Where a message for this channel is kept now, or None when the channel was deleted. While a new name is being saved
    the messages still have the old one: rename() takes them along."""
    names = state.room_settings.get("channels")
    if not names or name in (state.room_settings.get("renaming") or ())[:1]:
        return name
    name = current(name)
    return name if name in names else None


RETRY = (.5, 2.0)  # _files: seconds before the 2nd and 3rd try of a database that was busy


def _files(act, *names, sleep=None):
    """Workspaces and reviews have databases of their own. A damaged one must not stop the others. A busy one ("database
    is locked") is tried again; still failing it is logged as an error, and for a deleted channel tidy() finishes it
    at the next start, so no link and no access of the gone channel stay behind. -> whether all of it is done"""
    import time
    from wingsdesk.server import reviews, workspaces
    done = True
    for part in (workspaces, reviews):
        for wait in (*RETRY, None):
            try:
                getattr(part, act)(state.config, *names)
                break
            except sqlite3.OperationalError:
                if wait is None:
                    log.error("%s: %s %s failed, finished at the next start", part.__name__, act, names, exc_info=True)
                    done = False
                    break
                (sleep or time.sleep)(wait)
            except (OSError, sqlite3.Error, RuntimeError):
                log.exception("%s: %s failed", part.__name__, act)
                done = False
                break
    return done


def change_name(old, new):
    """The new list is saved first, with a note of what is being done. Stopped half way, the next start finishes it.
    Without the note a shared channel would seem to be deleted then, and its members, files and jobs would go.
    The list of its agents is saved with the name: a channel without one has every agent."""
    names = state.room_settings["channels"]
    at = names.index(old)
    names[at], state.room_settings["renaming"] = new, [old, new]
    agents = state.room_settings.get(channel_agents.KEY)
    channel_agents.delete_channel(new)  # a list left behind there is not this channel's
    channel_agents.rename_channel(old, new)
    try:
        settings._save_settings()
    except OSError:
        names[at] = old
        if agents is not None:
            state.room_settings[channel_agents.KEY] = agents
        del state.room_settings["renaming"]
        raise
    rename(old, new)
    del state.room_settings["renaming"]
    settings._save_settings()


class RenameUnfinished(RuntimeError):
    pass


def finish_renaming():
    """At the start, before anything asks which channels there are."""
    note = state.room_settings.get("renaming")
    if not note:
        return
    if isinstance(note, list) and len(note) == 2 and all(isinstance(n, str) for n in note) and known(note[1]) and not known(note[0]):
        # A damaged file is set aside here, or no start would ever get past this.
        shared = safe_db.sound(settings._settings_path().with_name("channel-sharing.sqlite3"), "team channels")
        if shared.exists():
            with closing(sqlite3.connect(shared)) as db, db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='rooms'").fetchone():
                    db.execute("UPDATE rooms SET channel=? WHERE channel=?", (note[1], note[0]))
        rename(*note)
    del state.room_settings["renaming"]
    settings._save_settings()


def rename(old, new):
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.broadcast import _progress
    _renamed.pop(new, None)
    _renamed[old] = new
    if state.sharing:
        state.sharing.rename(old, new)
    for store in (state.store, state.jobs, state.rules, state.skills, state.expectations, state.session_store, state.schedules, state.summaries, state.router,
                  state.session_engine, mcp_bridge.mentions, _progress):
        if store:
            store.rename_channel(old, new)
    channel_agents.rename_channel(old, new)
    # What an earlier rename could not move yet goes on to the newest name. change_name() and finish_renaming() save it.
    pairs = {a: new if b == old else b for a, b in moving().items()}
    if not _files("rename_channel", old, new):
        pairs[old] = new
    state.room_settings["moving"] = pairs
    mcp_bridge.migrate_cursors_rename(old, new)


def leaving():
    """Deleted channels that something is still kept of. Everything a channel has is kept under its name, so such a name is not
    given again: the new channel would lose what is put into it meanwhile, or get the old one's workspaces with the access
    to them. Saved with the settings before anything is removed; what a stop or a busy database left, free() or tidy() removes."""
    kept = state.room_settings.get("leaving")
    return [n for n in kept if isinstance(n, str)] if isinstance(kept, list) else []


def moving():
    """{old name: new name} of renamed channels whose workspaces or reviews are still kept under the old name, because their
    database was busy. They belong to the channel with the new name: _finish() or tidy() takes them there, and until then
    no other channel gets the old name."""
    kept = state.room_settings.get("moving")
    return {a: b for a, b in kept.items() if isinstance(b, str)} if isinstance(kept, dict) else {}


def unfinished():
    """[old name, new name] of a rename that broke off, or []. Some of the channel is still kept under its old name, and only the
    next start can finish it (finish_renaming). Until then no channel is made or renamed: a new one of the old name would get
    what is left there, and another rename would replace the note."""
    note = state.room_settings.get("renaming")
    return note if isinstance(note, list) else [note] if note else []


def taken():
    """The names that a new channel can't have now."""
    return [*state.room_settings["channels"], *leaving(), *moving(), *unfinished()]


def _arriving(name):
    """The tasks that just take something to this channel from its earlier name."""
    return [_removing[a] for a, b in moving().items() if b == name and a in _removing]


async def settled(name):
    """Before a channel is renamed or deleted: what is on its way to it has arrived."""
    while busy := _arriving(name):
        await asyncio.wait(busy)


def _room_left(name):
    """Whether the shared channels' database still has the deleted channel, with its members. They would get in again."""
    shared = settings._settings_path().with_name("channel-sharing.sqlite3")
    if not shared.exists():
        return False
    with closing(sqlite3.connect(shared.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='rooms'").fetchone()
                    and db.execute("SELECT 1 FROM rooms WHERE channel=?", (name,)).fetchone())


def why(name):
    """In words, why this name can't be used yet, and what the person can do."""
    team = "Restart WingsDesk, then try again. Until then, use another name."
    try:
        if name in leaving() and _room_left(name):
            return f"The old team channel #{name} could not be removed with its members, or team channels are off now. {team}"
    except Exception:
        log.warning("Team channels can't be read", exc_info=True)
        return f"The file of the team channels can’t be read, so nobody knows whether members of an old #{name} would get in. {team} WingsDesk repairs that file when it starts."
    return f"Something of the old #{name} could not be cleared away: a file is in use, or the disk is full. Try again in a moment, or use another name."


def team_off(name):
    """Team channels are off, and this is one of them. When their file can't be read, the messages tell."""
    try:
        return state.sharing is None and _room_left(name)
    except Exception:
        log.warning("Team channels can't be read", exc_info=True)
        return name in channel_agents.with_team_messages()


def _delete_rest(name):
    return delete_files(name) and not _room_left(name)


async def remove(name):
    """Deletes a channel while the app goes on. -> whether nothing of it is left. OSError: nothing was deleted."""
    await settled(name)
    if not own(name):
        return True  # another window did it meanwhile
    before, names = dict(state.room_settings), state.room_settings["channels"]
    at = names.index(name)
    del names[at]
    with_it = [name, *(a for a, b in moving().items() if b == name)]  # what a rename had not moved yet goes too
    state.room_settings["leaving"] = [*(n for n in leaving() if n not in with_it), *with_it]
    state.room_settings["moving"] = {a: b for a, b in moving().items() if b != name}
    try:
        settings._save_settings()
    except OSError:
        names.insert(at, name)
        state.room_settings.update(before)
        for key in {"leaving", "moving"} - before.keys():
            del state.room_settings[key]
        raise
    running = state.session_engine.get_active(name) if state.session_engine else None
    if running:
        try:
            state.session_engine.end_session(running["id"], "its channel was deleted")
        except Exception:  # it goes with the channel all the same
            log.exception("The session in #%s did not end", name)
    return all([await _finish(n) for n in with_it])


async def _finish(name):
    """What is left under a name that no channel has any more: taken to the renamed channel, or deleted. -> whether all is done"""
    if own(name) or name not in leaving() and name not in moving():
        return True  # done meanwhile, and maybe there is a new channel of that name. While it is noted there can't be one
    new = moving().get(name)

    async def rest():
        try:
            done = await (asyncio.to_thread(_files, "rename_channel", name, new) if new else asyncio.to_thread(_delete_rest, name))  # files and databases: never on the loop
        except Exception:  # whatever it is: the name stays noted, and the pages hear that the channel is gone
            log.exception("#%s is gone, but not all that it had", name)
            done = False
        if done:
            _gone(name)
        return done
    if name not in _removing:
        try:
            if not new:
                delete_live(name)
        except Exception:
            log.exception("#%s is deleted, but not all that it had", name)
            return False
        task = _removing[name] = asyncio.create_task(rest())
        task.add_done_callback(lambda _: _removing.pop(name))
    return await asyncio.shield(_removing[name])  # the window that asked may close


def _gone(name):
    state.room_settings["leaving"] = [n for n in leaving() if n != name]
    state.room_settings["moving"] = {a: b for a, b in moving().items() if a != name}
    try:
        settings._save_settings()
    except OSError:
        log.warning("#%s stays noted as being deleted", name, exc_info=True)  # looked at once more at the next start


def ready(name, old=None):
    """Whether a new channel, or the channel `old`, can get this name now. True holds until the caller awaits something."""
    return name not in leaving() and name not in moving() and not (old and _arriving(old))


async def free(name, old=None):
    """Waits until everything of the channel that had this name before is deleted, or moved to its new name, and tries that
    again if need be. -> False: something is still there. Ask ready() again afterwards."""
    if old:
        await settled(old)
    return await _finish(name)


def delete(name):
    """Messages, workspace names, reviews and the summary go with it. Jobs move to #general as they are, scheduled
    messages are paused there, so a person can use them again. Rules go to the archive."""
    delete_live(name)
    delete_files(name)


def delete_live(name):
    """The part of delete() that belongs to the event loop: the shared channels' own database and waiters, the activity
    marks (timers on the loop), the list of its agents, the router's and the mention watcher's memory. Quick: no files written here."""
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.broadcast import _progress
    _renamed.pop(name, None)
    channel_agents.delete_channel(name)  # on the loop, as every change of the lists: none gets lost
    if state.sharing:
        state.sharing.delete(name)
    for store in (state.router, mcp_bridge.mentions, _progress):
        if store:
            store.delete_channel(name)


def delete_files(name):
    """The part of delete() that writes files (messages, jobs, rules, ... and the workspace and review databases). Each
    store has its own thread lock: run it in a thread (asyncio.to_thread), so a busy disk or database never holds up
    the loop. -> whether nothing of the channel is left"""
    from wingsdesk.server import mcp_bridge
    for store in (state.store, state.jobs, state.rules, state.skills, state.expectations, state.session_store, state.schedules, state.summaries):
        if store:
            store.delete_channel(name)
    mcp_bridge.migrate_cursors_delete(name)
    return _files("delete_channel", name)


def tidy():
    """At the start: what older versions left behind in channels that are gone. Nobody could see it, and scheduled
    messages went on."""
    for name in [*leaving(), *moving()] if settings.loaded else ():
        new = moving().get(name)
        try:
            if known(name) or (_files("rename_channel", name, new) if new else _delete_rest(name)):
                _gone(name)
        except Exception:  # never in the way of the start: the name stays noted
            log.exception("#%s is deleted, but not all that it had", name)
    for store in (state.jobs, state.schedules, state.session_store):
        for name in {row.get("channel", "general") for row in store.list_all() if not row.get("channel_deleted")}:
            # With messages it was not deleted: the settings file is damaged, and the channel may come back.
            if known(name) or state.store.get_recent(1, channel=name):
                continue
            try:
                store.delete_channel(name)
            except Exception:  # the others are cleared up all the same. Noted, so nobody gets this name or what is left of it
                log.exception("%s of the deleted #%s not cleared up", type(store).__name__, name)
                if settings.loaded and name not in leaving():
                    state.room_settings["leaving"] = [*leaving(), name]
    # A delete whose workspace database was busy to the end (_files): its links, and the access through them, go now.
    # Only with the channel list read from settings.json: guessed from the messages (file missing or damaged), a channel
    # that has workspaces but no messages would look gone.
    if not settings.loaded:
        return
    from wingsdesk.server import workspaces
    try:
        left = workspaces.local_channels(state.config)
    except Exception:
        log.exception("workspaces: channels left behind not checked")
        left = set()
    for name in sorted(left - moving().keys()):  # those are the renamed channel's
        if not known(name) and not state.store.get_recent(1, channel=name):
            _files("delete_channel", name)
