"""Room settings: saved in data/settings.json and shown by every page."""

import json
import re as _re
from pathlib import Path

from wingsdesk import former_name
from wingsdesk.server import state


# Channel validation
# "shared-" names belong to channels that other people share with this person (sharing/guest.py).
_CHANNEL_NAME_RE = _re.compile(r'^(?!shared-)[a-z0-9][a-z0-9\-]{0,19}$')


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


def _load_settings():
    p = _settings_path()
    if p.exists():
        try:
            saved = json.loads(p.read_text("utf-8"))
            state.room_settings.update(saved)
        except Exception:
            pass
    # settings.json is hand-editable, so the file bypasses every check the
    # live update path applies. Re-normalise on load rather than trust it.
    state.room_settings["subtitle"] = normalize_room_subtitle(state.room_settings.get("subtitle")) or ""
    # Ensure "general" always exists and is first
    if "channels" not in state.room_settings or not state.room_settings["channels"]:
        state.room_settings["channels"] = ["general"]
    elif "general" not in state.room_settings["channels"]:
        state.room_settings["channels"].insert(0, "general")


def _save_settings():
    p = _settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state.room_settings, indent=2), "utf-8")


def _page_settings():
    # Display the original default under the new name without rewriting saved settings.
    if state.room_settings.get("title") == former_name.NAME:
        return dict(state.room_settings, title="WingsDesk")
    return state.room_settings
