"""Which agents are in a private channel. Team channels have their own list (sharing/channel_agents.py).

The lists are in the room settings. A channel without a list has every agent, as always; the first removal makes one, and
from then on nobody joins by itself. `allowed` is asked for every wake-up and by every tool, so there is one rule for both.
"""
from wingsdesk.server import state
from wingsdesk.server.store import reserved_channel

KEY = "channel_agents"


def lists():
    found = state.room_settings.get(KEY)
    return found if isinstance(found, dict) else {}


def clean():
    """settings.json can be edited by hand."""
    channels = state.room_settings.get("channels", [])
    kept = {c: list(dict.fromkeys(n for n in names if isinstance(n, str)))
            for c, names in lists().items() if c in channels and isinstance(names, list)}
    if kept or KEY in state.room_settings:
        state.room_settings[KEY] = kept


def allowed(channel, name):
    host = state.sharing
    if reserved_channel(channel):
        return True     # another person's channel: sharing/member_agents.py decides
    if host and channel in host.rooms:
        return host.selection.includes(host.rooms[channel], name)
    names = lists().get(channel)
    return names is None or name in names


def members(channel):
    """The list, or for a channel without one those who run now and those who wrote there before."""
    names = lists().get(channel)
    if names is not None:
        return list(names)
    wrote = {m["sender"] for m in state.store.get_recent(1000, channel=channel)} if state.store else set()
    return sorted(set(state.registry.get_all_names()) | {n for n in wrote if state.registry.is_agent_family(n)})


def change(channel, name, add):
    """-> the new lists, not saved yet."""
    names = [n for n in members(channel) if n != name]
    return {**lists(), channel: [*names, name] if add else names}


def rename_channel(old, new):
    if old in lists():
        state.room_settings[KEY] = {new if c == old else c: names for c, names in lists().items() if c != new}


def delete_channel(name):
    if name in lists():
        state.room_settings[KEY] = {c: names for c, names in lists().items() if c != name}


def rename_agent(old, new):
    """An agent keeps its channels under a new name, such as claude-1 once a second Claude starts. -> changed?"""
    if old == new or not any(old in names for names in lists().values()):
        return False
    state.room_settings[KEY] = {c: list(dict.fromkeys(new if n == old else n for n in names)) for c, names in lists().items()}
    return True
