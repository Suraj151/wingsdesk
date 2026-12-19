"""The # tags of a message: which workspace, job, rule or channel the writer picked from the list.

A tag is {type, id, name, label}; `label` is the word after # in the text. Names come from this
computer's own lists, never from the sender. Adding a kind means adding one entry to `_known`.
"""
import re

from wingsdesk.sharing.tags import KINDS, MOST, SHARED, shape


def _known(kind, channel, workspaces):
    """{id: name} of one kind in this channel."""
    from wingsdesk.server import state
    if kind == "workspace":
        return {str(w["id"]): w["name"] for w in workspaces()}
    if kind == "job":
        return {str(j["id"]): j["title"] for j in state.jobs.list_all()}
    if kind == "rule":
        return {str(r["id"]): r["text"] for r in state.rules.list_all()}
    return {c: c for c in state.room_settings.get("channels", [])}


def workspaces(channel):
    from wingsdesk.server import state
    try:
        from wingsdesk.server import workspaces as store
    except ImportError:
        return []
    room = state.sharing.rooms.get(channel) if state.sharing else None
    return store.catalog(state.sharing.db, room) if room else store.local(state.config, channel)


def of(msg):
    return (msg.get("metadata") or {}).get("refs") or []


def check(raw, text, channel, workspaces, kinds=KINDS):
    """The tags that stand in the text and exist here, with the names they have here."""
    lists, found = {}, []
    for r in shape(raw):
        if r["type"] not in kinds or not re.search(rf"(?<!\S)\(*#{re.escape(r['label'])}(?![\w-])", text):
            continue
        if r["type"] not in lists:
            lists[r["type"]] = _known(r["type"], channel, workspaces)
        name = lists[r["type"]].get(r["id"])
        if name and r["label"] not in [f["label"] for f in found]:
            found.append(dict(r, name=" ".join(str(name).split())[:160]))
    return found
