"""Room settings: saved in data/settings.json and shown by every page."""

import contextlib
from contextlib import closing
import sqlite3
from pathlib import Path

from wingsdesk import channel_name, former_name
from wingsdesk.server import state
from wingsdesk.server.work_store import read_json, write_json


def _settings_path() -> Path:
    data_dir = state.config.get("server", {}).get("data_dir", "./data")
    return Path(data_dir) / "settings.json"


ROOM_SUBTITLE_MAX = 40


def normalize_room_subtitle(value):
    """Clean a room subtitle, or return None if it is not usable.

    Collapses any internal whitespace so a pasted newline cannot break the
    header across two lines, and caps the length so a long name cannot crowd
    out the rest of the header.
    """
    if not isinstance(value, str):
        return None
    return " ".join(value.split())[:ROOM_SUBTITLE_MAX]


def apply_room_subtitle(new: dict):
    """Apply a subtitle from a settings payload, if present and usable."""
    if "subtitle" not in new:
        return
    cleaned = normalize_room_subtitle(new["subtitle"])
    if cleaned is not None:
        state.room_settings["subtitle"] = cleaned


def _used_channels():
    """The channels that still have something in them. Without the saved list they would seem to be deleted: their jobs
    and schedules would move to #general, and their sharing would end."""
    rows = [*(state.store.get_recent(1_000_000) if state.store else ())]
    for kept in (state.jobs, state.schedules, state.session_store):
        rows += [row for row in (kept.list_all() if kept else ()) if not row.get("channel_deleted")]
    names = [row.get("channel", "general") for row in rows]
    shared = _settings_path().with_name("channel-sharing.sqlite3")
    if shared.exists():
        with contextlib.suppress(sqlite3.Error), closing(sqlite3.connect(shared)) as db:
            names += [name for name, in db.execute("SELECT channel FROM rooms")]
    return [n for n in dict.fromkeys(["general", *names]) if channel_name.valid(n)]


loaded = False  # _load_settings: whether settings.json was read; without it nothing is deleted as "gone" (channels.tidy)


def _load_settings():
    saved = read_json(_settings_path(), "settings", lambda s: isinstance(s, dict) and isinstance(s.get("channels", []), list)
                      and all(isinstance(c, str) for c in s.get("channels", [])))
    global loaded
    loaded = saved is not None  # the channel list was read from the file (not guessed from the messages)
    state.room_settings.update({"channels": _used_channels()} if saved is None else saved)
    # settings.json is hand-editable, so the file bypasses every check the
    # live update path applies. Re-normalise on load rather than trust it.
    state.room_settings["subtitle"] = normalize_room_subtitle(state.room_settings.get("subtitle")) or ""
    # Ensure "general" always exists and is first
    if "channels" not in state.room_settings or not state.room_settings["channels"]:
        state.room_settings["channels"] = ["general"]
    elif "general" not in state.room_settings["channels"]:
        state.room_settings["channels"].insert(0, "general")
    from wingsdesk.server import channel_agents
    channel_agents.clean()


def replies_in_a_row(configured):
    """How often agents may answer each other before they pause. Until December 2026 the configuration came with 4, and that
    was saved without anyone choosing it. Such a 4 becomes 100 once; a 4 chosen after that stays."""
    kept = state.room_settings
    if configured == 4 and "hops_default" not in kept and _settings_path().exists() and kept.get("max_agent_hops", 4) == 4:
        kept["max_agent_hops"] = 100
    kept["hops_default"] = 100
    return kept.setdefault("max_agent_hops", configured)


def _save_settings():
    write_json(_settings_path(), state.room_settings, indent=2)


def _page_settings():
    # Display the original default under the new name without rewriting saved settings.
    if state.room_settings.get("title") == former_name.NAME:
        return dict(state.room_settings, title="WingsDesk")
    return state.room_settings
