"""A private channel became a shared one: its jobs go along, with their messages and files, into the list that the members read.

The new job is saved first and the old one goes last. An interrupted move is finished at the next start: a job is known by
its `uid`, so it never appears twice. A job keeps its number wherever that is free there. One that can't go along safely
stays private, in #general, and says why.
"""
import copy
import hashlib
import logging
import mimetypes
import os
from pathlib import Path
import shutil
import sqlite3
import time

from wingsdesk.server import job_copies, mcp_bridge, refs, state
from wingsdesk.server.session_store import RUNNING
from wingsdesk.sharing.files import IMAGES

log = logging.getLogger(__name__)


class Stays(Exception):
    """Why this job stays private, in words that go on after "because"."""


def to_shared(host, channel, room):
    there = host.work(room).jobs
    rows = sorted(j["id"] for j in state.jobs.list_all(channel=channel))
    waiting = list(rows)
    while waiting:
        found = state.jobs.get(waiting[0])
        if not found or found.get("channel") != channel:  # deleted meanwhile
            waiting.pop(0)
            continue
        found = copy.deepcopy(found)
        job = dict(copy.deepcopy(found), uid=job_copies.key(found))
        if there.number(job.get("uid")) is None:
            try:
                why = _why_not(job)
                moved = None if why else _for_members(host, room, job)
            except Stays as reason:
                why = str(reason)
            except (OSError, sqlite3.Error):
                log.exception("The files of a job were not copied")
                why = "its files could not be copied"
            if why:
                _keep(there, channel, job, why)
                waiting.pop(0)
                continue
        else:  # the last time ended here: only what was written since then is missing there
            moved = _for_members(host, room, job)
        number = there.adopt(moved)
        if state.jobs.hand_over(found, room, number, channel):  # otherwise an agent wrote in it just now: once more
            waiting.pop(0)
            mcp_bridge.job_moved(job["id"], channel, number)
    changed = _links(there, channel, room)
    if rows:
        host.work(room).change(channel)
    return changed


def _why_not(job):
    try:
        own = job_copies.find(state.config, job)
    except (OSError, ValueError, sqlite3.Error):
        raise Stays("the app can’t read whether it has its own copy of a project") from None
    if own:
        return f"it has its own copy of #{own['workspace']}, which works only in a private channel"
    for s in state.session_store.list_all() if state.session_store else ():
        if s.get("state") in RUNNING and ((s.get("setup") or {}).get("job") or {}).get("id") == job["id"]:
            return f"the session “{s.get('template_name', '?')}” is working on it"
    if job["status"] != "archived" and state.agents:
        asked = set() if job.get("ready") else set(job.get("asked", ())) - set(job.get("finished", ()))
        for name, now in state.agents.get_status().items():
            if now["busy"] and (name in asked or mcp_bridge.last_job(name) == job["id"]):
                return f"{now['label']} is working on it right now"
    return ""


def _keep(there, channel, job, why):
    there.reserve(job["id"])  # what was written about it before must never lead to another job
    state.jobs.stay(job["id"], f"#{channel} is a team channel now. This job stayed private, because {why}. You find it in #general.")
    title = " ".join(job["title"].split())
    state.store.add("system", f"The job “{title}” of #{channel} stayed private, because {why}. It is in #general now.", msg_type="system", channel="general")


def _agent(name):
    return bool(state.router and state.router.is_agent(name) or state.registry and state.registry.is_agent_family(name))


def _for_members(host, room, job):
    """The job as the shared list keeps it: who wrote what is said with the member it belongs to."""
    full = lambda name: f"{host.owner}/{name}" if name and _agent(name) else name
    job.update(channel=room, creator_id="owner", anchor_msg_id=None, assignee=full(job.get("assignee", "")))  # older messages of the chat stay private
    for key in ("asked", "finished"):
        if key in job:
            job[key] = [full(name) for name in job[key]]
    for number, msg in enumerate(job["messages"]):
        msg.setdefault("uid", f"{job['uid']}-{number}")
        if msg.get("type") != "system" and msg["sender"] != "system":
            msg.update(member_id="owner", **(dict(kind="agent", owner_member_id="owner", owner=host.owner) if _agent(msg["sender"]) else dict(kind="person")))
        files, lost = [], []
        for n, att in enumerate(msg.get("attachments") or ()):
            found = _file(host, room, msg["uid"], n, att)
            files.append(found) if found else lost.append(f"The file “{att.get('name') or 'without a name'}” is no longer there.")
        msg["attachments"] = files
        if lost:
            msg["text"] = "\n\n".join(filter(None, [msg.get("text"), *lost]))
    return job


def _file(host, room, uid, n, att):
    """A file of a message, in the folder of the shared files. A second time it finds the one it made."""
    folder = Path(state.config.get("images", {}).get("upload_dir", "./uploads"))
    url, name = att.get("url") or "", "".join(c for c in str(att.get("name") or "file") if c.isprintable()).strip()[:120] or "file"
    source = folder / url.rsplit("/", 1)[-1]
    key = hashlib.sha1(f"{room}:{uid}:{n}".encode()).hexdigest()
    row = host.db.execute("SELECT * FROM files WHERE file_id=?", (key,)).fetchone()
    if row and (host.files.path / key).is_file():
        return host.files.describe(row)
    if not url.startswith("/uploads/") or not source.is_file():
        return None
    size = source.stat().st_size
    used = host.db.execute("SELECT coalesce(sum(size),0) FROM files WHERE room=?", (room,)).fetchone()[0]
    if used + size > host.files.quota:
        raise Stays("its files need more space than a team channel has")
    host.files.path.mkdir(mode=0o700, exist_ok=True)
    part = host.files.path / (key + ".part")
    shutil.copyfile(source, part)
    os.replace(part, host.files.path / key)
    mime = IMAGES.get(source.suffix.lower())
    with host.db:
        host.db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?)", (key, room, "owner", name, size,
                        mime or mimetypes.guess_type(name)[0] or "application/octet-stream", "image" if mime else "file", "job:" + uid, int(time.time())))
    return host.files.describe(host.db.execute("SELECT * FROM files WHERE file_id=?", (key,)).fetchone())


def _links(there, channel, room):
    """The owner's older messages about these jobs: a job that stayed private is marked, and one whose number the members had
    given to another job gets its new number. The others lead to the right job as they are."""
    new = {old: to["id"] for old, to in state.jobs.moved.items() if to.get("room") == room and to["id"] != old}
    stayed = {old for old, to in there.moved.items() if not to} - {old for old, to in state.jobs.moved.items() if to.get("room") == room}
    here = lambda number: str(number).isdigit() and (int(number) in new or int(number) in stayed)
    changes = {}
    for msg in state.store.get_since(-1, channel) if new or stayed else ():
        meta = msg.get("metadata") or {}
        if msg.get("shared_channel_id") == room or meta.get("job_moved"):
            continue
        tags = [dict(r, id=str(new.get(int(r["id"]), r["id"])), **({"own": True} if int(r["id"]) in stayed else {})) if r["type"] == "job" and here(r["id"]) else r for r in refs.of(msg)]
        job = meta.get("job_id")
        if tags != refs.of(msg) or here(job):
            changes[msg["id"]] = {**meta, "job_moved": True, **({"refs": tags} if tags else {}),
                                  **({"job_id": new.get(job, job), "own": job in stayed} if here(job) else {})}
    return state.store.update_metadata(changes) if changes else []
