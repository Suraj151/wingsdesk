"""Which agents are in a private channel. Team channels have their own list (sharing/channel_agents.py). It is kept here too,
as it was last (keep_team_lists): it counts while team channels are off, or their file can't be read.

The lists are in the room settings. A channel without a list has every agent, as always; the first removal makes one, and
from then on nobody joins by itself. `allowed` is asked for every wake-up and by every tool, so there is one rule for both.
"""
import logging

from wingsdesk.server import state
from wingsdesk.server.store import reserved_channel

log = logging.getLogger(__name__)
KEY = "channel_agents"


def lists():
    found = state.room_settings.get(KEY)
    return found if isinstance(found, dict) else {}


def clean():
    """settings.json can be edited by hand."""
    channels, note = state.room_settings.get("channels", []), state.room_settings.get("renaming")
    if isinstance(note, list):
        channels = [*channels, *note]  # a rename that broke off: finish_renaming() still needs the list of the old name
    kept = {c: list(dict.fromkeys(n for n in names if isinstance(n, str)))
            for c, names in lists().items() if c in channels and isinstance(names, list)}
    if kept or KEY in state.room_settings:
        state.room_settings[KEY] = kept


def _names(channel):
    """The names under which its list and its team room can be now, the newest first. There are two while a rename is not
    finished: a missing list must not mean "every agent" then, for what has moved and for what has not."""
    from wingsdesk.server import channels
    channel = channels.moving().get(channel, channel)
    note = channels.unfinished()
    return note[::-1] if channel in note else [channel]


def room(channel):
    """The team room of this channel, or None."""
    rooms = state.sharing.rooms if state.sharing else {}
    return next((rooms[c] for c in _names(channel) if c in rooms), None)


def _list(channel):
    return next((lists()[c] for c in _names(channel) if c in lists()), None)


def keep_team_lists():
    _keep({c: sorted(state.sharing.selection.names(r)) for c, r in state.sharing.rooms.items()})


def with_team_messages():
    """The channels that are or were team channels, from what was written there."""
    return {m.get("channel", "general") for m in state.store.get_since(-1) if m.get("shared_channel_id")}


def close_unknown_teams():
    """Team channels are off, or their damaged file was set aside. One without a list here has nobody until the owner adds
    agents: who was in it is not known."""
    _keep({c: [] for c in with_team_messages() if c in state.room_settings["channels"] and not room(c) and _list(c) is None})


def _keep(more):
    from wingsdesk.server import settings
    kept = {**lists(), **more}
    if kept == lists():
        return
    state.room_settings[KEY] = kept
    try:
        settings._save_settings()
    except OSError:
        log.exception("The agents of the team channels could not be saved")
    settle()


def settle():
    """Every way an agent leaves a channel ends here (own or team channel, one of another person, by its owner or by the
    host, or because the membership ended): what is shown live about it there ends at once. On the server's loop."""
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.broadcast import _progress, _schedule_status
    _progress.settle(allowed)
    if mcp_bridge.mentions.settle(allowed):
        _schedule_status()
    if state.session_engine:
        state.session_engine.settle()


def allowed(channel, name):
    from wingsdesk.server import channels
    if reserved_channel(channel):
        from wingsdesk.server.routes import shared
        local = shared.guest and shared.guest.local
        return not local or local.includes(channel, name)  # another person's channel: sharing/member_agents.py decides
    if channel in channels.leaving():
        return False    # deleted, with its list; what is left of it is for nobody
    if team := room(channel):
        return state.sharing.selection.includes(team, name)
    names = _list(channel)
    return names is None or name in names


def members(channel):
    """The list, or for a channel without one those who run now and those who wrote there before."""
    names = _list(channel)
    if names is not None:
        return list(names)
    wrote = {m["sender"] for m in state.store.get_recent(1000, channel=channel)} if state.store else set()
    return sorted(set(state.registry.get_all_names()) | {n for n in wrote if state.registry.is_agent_family(n)})


def change(channel, name, add):
    """-> the new lists, not saved yet."""
    names = [n for n in members(channel) if n != name]
    return {**lists(), channel: [*names, name] if add else names}


def rename_channel(old, new):
    """A list that the new name has already is newer: the owner made it after a rename that broke off."""
    if old in lists():
        state.room_settings[KEY] = {**{c: names for c, names in lists().items() if c != old}, new: lists().get(new, lists()[old])}


def delete_channel(name):
    if name in lists():
        state.room_settings[KEY] = {c: names for c, names in lists().items() if c != name}


def rename_agent(old, new):
    """An agent keeps its channels under a new name, such as claude-1 once a second Claude starts. -> changed?"""
    if old == new or not any(old in names for names in lists().values()):
        return False
    state.room_settings[KEY] = {c: list(dict.fromkeys(new if n == old else n for n in names)) for c, names in lists().items()}
    return True
