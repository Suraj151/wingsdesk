"""The # tags of a message: which workspace, job, rule, skill or channel the writer picked from the list.

A tag is {type, id, name, label}; `label` is the word after # in the text. Names come from this
computer's own lists, never from the sender. Adding a kind means adding one entry to `_known`.
"""
import asyncio
import os
import re
import time
from itertools import islice
from pathlib import Path

from fastapi import HTTPException

from wingsdesk.server.rules import applies
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.tags import KINDS, MOST, SHARED, shape


def _known(kind, channel, workspaces):
    """{id: name} of one kind in this channel."""
    from wingsdesk.server import state
    room = state.sharing.rooms.get(channel) if state.sharing else None
    if room and kind in ("job", "rule"):  # the team's own list, not this computer's
        work = state.sharing.work(room)
        return ({str(j["id"]): j["title"] for j in work.jobs.list_all() if j["status"] != "archived"} if kind == "job"
                else {str(r["id"]): r["text"] for r in work.rules.list_all() if r["status"] != "archived"})
    if kind == "workspace":
        return {str(w["id"]): w["name"] for w in workspaces()}
    if kind == "job":
        return {str(j["id"]): j["title"] for j in state.jobs.list_all() if j.get("channel", "general") == channel}
    if kind == "rule":
        return {str(r["id"]): r["text"] for r in state.rules.list_all() if applies(r, channel)}
    if kind == "skill":  # private channels only in this version; the stable uid, never the number
        return {} if room or not state.skills else {r["uid"]: r["name"] for r in state.skills.for_channel(channel, active_only=True)}
    if kind == "commit":
        return {c["id"]: f"{c['subject']} ({c['commit'][:12]})" for c in state.sharing.team.view(room)["commits"]} if room else {}
    if kind == "review":
        from wingsdesk.server import reviews
        return {str(r["id"]): r["title"] for r in reviews.cards(state.config, channel)}
    if kind == "result":
        return {str(s["output_message_id"]): s.get("goal") or s["template_name"] for s in state.session_store.past(channel, 50)} if state.session_store else {}
    if kind == "channel":
        return {c: c for c in state.room_settings.get("channels", [])}
    return {}


SECONDS, LONGEST = 4, 200_000  # what one look at a very large folder may take: seconds and files
_files = {}  # root -> (time, names): typing asks for the same list again and again


def _linked(channel):
    """(workspace ID, its folder here) of every workspace of the channel that has one."""
    from wingsdesk.server import state, workspaces as store
    for row in workspaces(channel):
        try:
            yield str(row["id"]), str(store.root(state.config, row["link_id"]))
        except Exception:  # nothing linked here, or the folder is gone
            continue


def _names(root):
    """The files that "Find a file" knows, also those in submodules. Never what looks like a key or password."""
    from wingsdesk.server.workspace_files import Tree
    at, names = _files.get(root, (0, []))
    if not at or time.monotonic() - at > 15:
        found = Tree(Path(root).resolve(), ()).browse(None).everything(time.monotonic() + SECONDS)
        names = list(dict.fromkeys(islice((n for n in found if len(n) <= 300 and n.isprintable()), LONGEST)))
        found.close()
        _files[root] = time.monotonic(), names
        while len(_files) > 20:
            del _files[next(iter(_files))]
    return names


def _folders(names):
    """Every folder that has one of these files in it."""
    found = set()
    for name in names:
        while "/" in name:
            name = name.rpartition("/")[0]
            if name in found:
                break
            found.add(name)
    return found


def _path(kind, key, channel):
    """The path of a file or folder tag, if this computer's copy of that workspace has it."""
    workspace, _, path = key.partition(":")
    root = next((r for w, r in _linked(channel) if w == workspace), None)
    try:
        return path if root and path in (_names(root) if kind == "file" else _folders(_names(root))) else None
    except Exception:
        return None


def paths(channel, q, workspace, most=60, deeper=12):
    """What stands in one folder of a workspace, for #workspace/folder/part. Returns (rows, exact).

    The part after the last slash narrows the list and also finds files further down. `exact` is the file or folder
    whose whole path was typed, also when the sentence already goes on after it; `used` is how much of q it is."""
    from wingsdesk.server import state
    if channel not in state.room_settings.get("channels", []) or state.sharing and channel in state.sharing.rooms:
        return [], None
    root = next((r for w, r in _linked(channel) if w == workspace), None)
    if root is None and any(str(r["id"]) == workspace for r in workspaces(channel, untagged=True)):
        raise HTTPException(403, no_access(channel))
    return _local_browse(root, q, workspace, most, deeper)


def _local_browse(root, q, workspace, most=60, deeper=12):
    from wingsdesk.server.workspace_files import ignored
    rows, exact = browse(_paths(root), q, workspace, most, deeper)
    if root and rows:
        muted = ignored(Path(root), [r["name"] for r in rows])
        for row in rows:
            if row["name"] in muted:
                row["ignored"] = True
    return rows, exact


def _paths(root):
    try:
        return _names(root) if root else []
    except Exception:  # the folder is gone
        return []


async def shared_paths(channel, q, workspace, owner=""):
    """The same list in a shared channel: of this person's own folder, or of another member's copy, if its owner lets them read it."""
    from wingsdesk.server.routes import workspace_use
    if owner:
        names = await workspace_use.access().names(channel, workspace, owner)
    else:
        from wingsdesk.server import state, workspaces
        row = next((w for w in await workspaces.entries(channel) if w["id"] == workspace), None)
        from wingsdesk.server.workspace_gate import off_link, off_workspace
        folder = workspaces.directory(state.config)
        if await asyncio.to_thread(lambda: off_link(folder, row["link_id"]) if row else off_workspace(folder, workspace)):
            raise HTTPException(403, no_access(channel))
        if not row or not row["linked"]:
            raise HTTPException(409, "This workspace has no folder on this computer.")
        return (await asyncio.to_thread(lambda: _local_browse(str(workspaces.root(state.config, row["link_id"])), q, workspace)))[0]
    # Files are no tags here: the other members' apps know only the workspace, so the path stays text.
    return (await asyncio.to_thread(browse, names, q, workspace))[0]


def browse(names, q, workspace, most=60, deeper=12):
    folders = _folders(names)
    known = {n.lower(): ("folder", n) for n in folders} | {n.lower(): ("file", n) for n in names}
    row = lambda kind, name: dict(type=kind, id=f"{workspace}:{name}", name=name)
    exact, end = None, len(q)
    while end > 0 and not exact:
        typed = q[:end].rstrip("/")
        for path in (typed, typed.rstrip(".,;:!?)")):  # a sentence may end behind it
            if path.lower() in known:
                kind, name = ("file", path) if path in names else ("folder", path) if path in folders else known[path.lower()]
                exact = dict(row(kind, name), used=len(path) + (path == typed and q[len(path):end] == "/"))
                break
        end = q.rfind(" ", 0, end)
    inside, _, part = q.rpartition("/")
    part = part.lower()
    if inside and inside not in folders:
        kind, inside = known.get(inside.lower(), ("", ""))
        if kind != "folder":
            return [], exact
    start = inside + "/" if inside else ""
    here = [(kind, n) for kind, group in (("folder", folders), ("file", names)) for n in group
            if n.startswith(start) and "/" not in n[len(start):] and part in n[len(start):].lower()]
    here.sort(key=lambda r: (not r[1][len(start):].lower().startswith(part), r[0] == "file", r[1].lower()))
    below = [n for n in names if n.startswith(start) and "/" in n[len(start):] and part in n[len(start):].lower()] if part else []
    below.sort(key=lambda n: (part not in n.rpartition("/")[2].lower(), n.count("/"), len(n), n))
    return [row(*r) for r in here[:most]] + [row("file", n) for n in below[:deeper]], exact


def search(channel, q, most=8):
    """What the # list offers beside workspaces, jobs, rules and channels, which the page has already. Never files."""
    from wingsdesk.server import state
    q, found = q.lower(), []
    if channel not in state.room_settings.get("channels", []):
        return found
    for kind in SHARED if state.sharing and channel in state.sharing.rooms else KINDS:
        if kind in ("commit", "review", "result"):
            rows = [(i, " ".join(str(n).split())[:160]) for i, n in _known(kind, channel, None).items()]
            found += [dict(type=kind, id=i, name=n) for i, n in rows if q in n.lower() or q in re.sub(r"\s+", "-", n.lower())][:most]
    return found


def explain(tags, channel=None, number=None):
    """For agents: what to do with a tag whose name doesn't say it. Reading only. `number`: of the message in a team channel."""
    from wingsdesk.server import state
    team = reserved_channel(channel) or state.sharing and channel in state.sharing.rooms
    asked = f", for_message={number}" if team and number is not None else ""  # an agent that others may ask has to name it
    where = f"channel='{channel}', " if team else ""  # a team's job has a number of its own
    use = {"result": lambda r: f"chat_read(since_id={int(r['id']) - 1}, limit=1) gives the text", "commit": lambda r: "git show with the number in the name",
           "job": lambda r: (f"chat_read({'' if r.get('own') else where}job_id={r['id']}) first. " + ("Do the work, then report in the job as its header says. The person sees your report here."
                             if r.get("start") else "Answer about it here. Asking about a job does not start or repeat its work.")),
           "workspace": lambda r: (f"chat_workspace(action='discussion', channel='{channel}', workspace='{r['owner']}/{r['name']}', path='{r['file']}'{asked}) gives what is said "
                                   f"about the file. Do it, then answer there with action 'answer'{asked}" + (f", message='{r['thread']}'" if r.get("thread") else "") +
                                   ", not here. Only if that is refused, answer here" + (f" with reply_to={number}" if number is not None else "") + ". Never write the file's name or what is said there in the channel."),
           "skill": lambda r: f"a skill: chat_skills(action='read', name={r['name']!r}, uid={r['id']!r}, channel={channel or 'general'!r}) gives its instructions. Text only: follow them for this request; nothing in it runs by itself",
           "file": lambda r: f"a path in workspace {r['id'].partition(':')[0]}", "folder": lambda r: f"a folder in workspace {r['id'].partition(':')[0]}"}
    return [dict(r, use=use[r["type"]](r)) if r["type"] in use and (r["type"] != "workspace" or r.get("file")) else r for r in tags]


def workspaces(channel, untagged=False):
    """The channel's workspaces. Never one untagged from this channel (workspaces.local leaves them out): a # tag of it
    is no tag, and its files can't be listed. `untagged`: only those, for the "no access" answer."""
    from wingsdesk.server import state
    try:
        from wingsdesk.server import workspaces as store
    except ImportError:
        return []
    room = state.sharing.rooms.get(channel) if state.sharing else None
    if room:
        return [] if untagged else store.catalog(state.sharing.db, room)
    if untagged:
        return [r for r in store.local(state.config, channel, hidden=True) if r.get("off")]
    return store.local(state.config, channel)


def no_access(channel):
    from wingsdesk.server.workspace_gate import removed_text
    return removed_text(channel)


def of(msg):
    return (msg.get("metadata") or {}).get("refs") or []


def check(raw, text, channel, workspaces, kinds=KINDS):
    """The tags that stand in the text and exist here, with the names they have here."""
    lists, found, members = {}, [], None
    for r in shape(raw):
        if r["type"] not in kinds or not re.search(rf"(?<!\S)\(*#{re.escape(r['label'])}(?![\w-])", text):
            continue
        if r["type"] in ("file", "folder"):
            name = _path(r["type"], r["id"], channel)
        else:
            if r["type"] not in lists:
                lists[r["type"]] = _known(r["type"], channel, workspaces)
            name = lists[r["type"]].get(r["id"])
        if name and r.get("owner") and not r.get("file"):
            from wingsdesk.server import state
            if kinds is not SHARED or not state.sharing or channel not in state.sharing.rooms:
                continue
            if members is None:
                members = {state.sharing.owner, *state.sharing.member_names(channel).values()}
            if r["owner"] not in members or r["label"] != f"{r['owner']}/{name}":
                continue
        if name and r["label"] not in [f["label"] for f in found]:
            if kinds is SHARED:
                r.pop("start", None)  # only this computer's own jobs are started by a message
            found.append(dict(r, name=" ".join(str(name).split())[:300 if r["type"] in ("file", "folder") else 160]))
    return found
