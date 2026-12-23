"""Everything a channel has follows its new name, and ends with the channel.

A new kind of thing with a `channel` gets one line in rename() and one in delete().
"""
from contextlib import closing
import logging
import sqlite3

from wingsdesk.server import channel_agents, settings, state
from wingsdesk.server.store import reserved_channel

log = logging.getLogger(__name__)
_renamed = {}  # old name -> new name, since this start


def current(name):
    """The channel's name now. An agent or a page that was told the old one still reaches it."""
    known, seen = state.room_settings.get("channels", []), set()
    while name not in known and name in _renamed and name not in seen:
        seen.add(name)
        name = _renamed[name]
    return name


def known(name):
    return name in state.room_settings.get("channels", []) or reserved_channel(name)


RETRY = (.5, 2.0)  # _files: seconds before the 2nd and 3rd try of a database that was busy


def _files(act, *names, sleep=None):
    """Workspaces and reviews have databases of their own. A damaged one must not stop the others. A busy one ("database
    is locked") is tried again; still failing it is logged as an error, and for a deleted channel tidy() finishes it
    at the next start, so no link and no access of the gone channel stay behind."""
    import time
    from wingsdesk.server import reviews, workspaces
    for part in (workspaces, reviews):
        for wait in (*RETRY, None):
            try:
                getattr(part, act)(state.config, *names)
                break
            except sqlite3.OperationalError:
                if wait is None:
                    log.error("%s: %s %s failed, finished at the next start", part.__name__, act, names, exc_info=True)
                    break
                (sleep or time.sleep)(wait)
            except (OSError, sqlite3.Error, RuntimeError):
                log.exception("%s: %s failed", part.__name__, act)
                break


def change_name(old, new):
    """The new list is saved first, with a note of what is being done. Stopped half way, the next start finishes it.
    Without the note a shared channel would seem to be deleted then, and its members, files and jobs would go."""
    names = state.room_settings["channels"]
    at = names.index(old)
    names[at], state.room_settings["renaming"] = new, [old, new]
    try:
        settings._save_settings()
    except OSError:
        names[at] = old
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
        shared = settings._settings_path().with_name("channel-sharing.sqlite3")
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
    _files("rename_channel", old, new)
    mcp_bridge.migrate_cursors_rename(old, new)


def delete(name):
    """Messages, workspace names, reviews and the summary go with it. Jobs move to #general as they are, scheduled
    messages are paused there, so a person can use them again. Rules go to the archive."""
    delete_live(name)
    delete_files(name)


def delete_live(name):
    """The part of delete() that belongs to the event loop: the shared channels' own database and waiters, the activity
    marks (timers on the loop), the router's and the mention watcher's memory. Quick: no files written here."""
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.broadcast import _progress
    _renamed.pop(name, None)
    if state.sharing:
        state.sharing.delete(name)
    for store in (state.router, mcp_bridge.mentions, _progress):
        if store:
            store.delete_channel(name)


def delete_files(name):
    """The part of delete() that writes files (messages, jobs, rules, ... and the workspace and review databases). Each
    store has its own thread lock: run it in a thread (asyncio.to_thread), so a busy disk or database never holds up
    the loop."""
    from wingsdesk.server import mcp_bridge
    for store in (state.store, state.jobs, state.rules, state.skills, state.expectations, state.session_store, state.schedules, state.summaries):
        if store:
            store.delete_channel(name)
    channel_agents.delete_channel(name)
    _files("delete_channel", name)
    mcp_bridge.migrate_cursors_delete(name)


def tidy():
    """At the start: what older versions left behind in channels that are gone. Nobody could see it, and scheduled
    messages went on."""
    for store in (state.jobs, state.schedules, state.session_store):
        for name in {row.get("channel", "general") for row in store.list_all() if not row.get("channel_deleted")}:
            # With messages it was not deleted: the settings file is damaged, and the channel may come back.
            if not known(name) and not state.store.get_recent(1, channel=name):
                store.delete_channel(name)
    # A delete whose workspace database was busy to the end (_files): its links, and the access through them, go now.
    # Only with the channel list read from settings.json: guessed from the messages (file missing or damaged), a channel
    # that has workspaces but no messages would look gone.
    if not settings.loaded:
        return
    from wingsdesk.server import workspaces
    try:
        left = workspaces.local_channels(state.config)
    except (OSError, sqlite3.Error):
        log.exception("workspaces: channels left behind not checked")
        left = set()
    for name in sorted(left):
        if not known(name) and not state.store.get_recent(1, channel=name):
            _files("delete_channel", name)
