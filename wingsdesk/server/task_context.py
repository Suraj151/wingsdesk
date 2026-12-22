"""Bounded labels for a single authenticated wake. Never infer a grant from a label."""
import json
import logging
import re
import sqlite3

from wingsdesk.server import channel_agents, state
from wingsdesk.server.store import reserved_channel

log = logging.getLogger(__name__)


def _label(value):
    return " ".join(str(value).split())[:64]


def _names(values, limit=4):
    return [_label(n) for n in sorted(set(values), key=str.casefold)[:limit]]


def describe(inst, channel, job, room, waiting=None, shared_names=None, team=None):
    """Use the already authenticated channel. No remote calls or filesystem paths."""
    name = inst["name"]
    info = {"agent": _label(name)}
    if room:
        if reserved_channel(channel):
            from wingsdesk.server.routes import shared
            member = shared.guest.current(channel)
            if member.channel_id != room:
                return {}
            owner, host = member.name, member.owner
        else:
            sharing = state.sharing
            if not sharing or sharing.rooms.get(channel) != room or not sharing.selection.includes(room, name):
                return {}
            owner = host = sharing.owner
        info = {"agent": _label(owner) + "/" + _label(name), "host": _label(host)}
        if isinstance(team, list):
            peers = [n for n in team[:6] if isinstance(n, str) and n != info["agent"]
                     and re.fullmatch(r"[\w-]{1,64}/[\w-]{1,64}", n)]
            if peers:
                info["team"] = peers
        if isinstance(shared_names, list):
            labels = [n for n in shared_names[:4] if isinstance(n, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", n)]
            if labels:
                info["team_workspaces"] = labels
        return info
    if reserved_channel(channel) or not channel_agents.allowed(channel, name):
        return {}
    if state.sharing and (channel in state.sharing.rooms or state.sharing.policy.guest_elsewhere(name)):
        return {}
    from wingsdesk.server import mcp_bridge as bridge
    if job:
        current = bridge.jobs.get(job) if bridge.jobs else None
        if not current or current.get("channel", "general") != channel:
            return info
        info["job"] = _label(current.get("title", ""))
    if state.room_settings.get("username"):
        info["owner"] = _label(state.room_settings["username"])
    if waiting:
        rows = json.loads(waiting["messages"])
        parent_id = rows[-1].get("reply_to") if rows else None
        if type(parent_id) is int and not any(r["id"] == parent_id for r in rows):
            parent = bridge.store.get_by_id(parent_id)
            if (parent and parent.get("channel", "general") == channel and not parent.get("shared_channel_id")
                    and not parent.get("deleted") and bridge._by_person(parent)):
                info["reply_to"] = [parent_id, _label(parent["sender"]), " ".join(parent["text"].split())[:160]]
    if state.skills:
        skills = state.skills.for_channel(channel, active_only=True)
        if skills:
            info["skills"] = _names(r["name"] for r in skills)
    if state.config and state.config.get("server", {}).get("data_dir"):
        from wingsdesk.server import workspaces
        try:
            labels = workspaces.local_prompt_names(state.config, channel)
            if labels:
                info["workspaces"] = labels
        except (OSError, sqlite3.Error):
            log.warning("Workspace labels unavailable for agent prompt")
    return info
