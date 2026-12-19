"""Everything a channel has follows its new name, and ends with the channel.

A new kind of thing with a `channel` gets one line in rename() and one in delete().
"""
import logging
import sqlite3

from wingsdesk.server import state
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


def _files(act, *names):
    """Workspaces and reviews have databases of their own. A damaged one must not stop the others."""
    from wingsdesk.server import reviews, workspaces
    for part in (workspaces, reviews):
        try:
            getattr(part, act)(state.config, *names)
        except (OSError, sqlite3.Error, RuntimeError):
            log.exception("%s: %s failed", part.__name__, act)


def rename(old, new):
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.broadcast import _progress
    _renamed.pop(new, None)
    _renamed[old] = new
    if state.sharing:
        state.sharing.rename(old, new)
    for store in (state.store, state.jobs, state.rules, state.session_store, state.schedules, state.summaries, state.router,
                  state.session_engine, mcp_bridge.mentions, _progress):
        if store:
            store.rename_channel(old, new)
    _files("rename_channel", old, new)
    mcp_bridge.migrate_cursors_rename(old, new)


def delete(name):
    """Messages, workspace names, reviews and the summary go with it. Jobs move to #general as they are, scheduled
    messages are paused there, so a person can use them again. Rules go to the archive."""
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.broadcast import _progress
    _renamed.pop(name, None)
    if state.sharing:
        state.sharing.delete(name)
    for store in (state.store, state.jobs, state.rules, state.session_store, state.schedules, state.summaries, state.router,
                  mcp_bridge.mentions, _progress):
        if store:
            store.delete_channel(name)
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
