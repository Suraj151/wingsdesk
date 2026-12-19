"""The # tags of a message: which workspace, job, rule or channel the writer picked from the list.

A tag is {type, id, name, label}; `label` is the word after # in the text. Names come from this
computer's own lists, never from the sender. Adding a kind means adding one entry to `_known`.
"""
import os
import re
import time

from wingsdesk.sharing.tags import KINDS, MOST, SHARED, shape


def _known(kind, channel, workspaces):
    """{id: name} of one kind in this channel."""
    from wingsdesk.server import state
    if kind == "workspace":
        return {str(w["id"]): w["name"] for w in workspaces()}
    if kind == "job":
        return {str(j["id"]): j["title"] for j in state.jobs.list_all() if j.get("channel", "general") == channel}
    if kind == "rule":
        return {str(r["id"]): r["text"] for r in state.rules.list_all() if r.get("channel", "") in ("", channel)}
    if kind == "commit":
        room = state.sharing.rooms.get(channel) if state.sharing else None
        return {c["id"]: f"{c['subject']} ({c['commit'][:12]})" for c in state.sharing.team.view(room)["commits"]} if room else {}
    if kind == "review":
        from wingsdesk.server import reviews
        return {str(r["id"]): r["title"] for r in reviews.cards(state.config, channel)}
    if kind == "result":
        return {str(s["output_message_id"]): s.get("goal") or s["template_name"] for s in state.session_store.past(channel, 50)} if state.session_store else {}
    if kind == "channel":
        return {c: c for c in state.room_settings.get("channels", [])}
    return {}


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
    """The files Git knows or would add. Never what looks like a key or password."""
    from wingsdesk.server.changes import _git
    from wingsdesk.server.workspace_files import SECRET
    at, names = _files.get(root, (0, []))
    if not at or time.monotonic() - at > 15:
        raw, _ = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", limit=4 << 20)
        names = [n for n in dict.fromkeys(os.fsdecode(p) for p in raw.split(b"\0") if p)
                 if len(n) <= 300 and n.isprintable() and not any(SECRET.search(p) for p in n.split("/"))]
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
    try:
        names = _names(root) if root else []
    except Exception:  # not a Git folder
        names = []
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


def explain(tags):
    """For agents: what to do with a tag whose name doesn't say it. Reading only."""
    use = {"result": lambda r: f"chat_read(since_id={int(r['id']) - 1}, limit=1) gives the text", "commit": lambda r: "git show with the number in the name",
           "job": lambda r: (f"chat_read(job_id={r['id']}) first. " + ("Do the work, then report in the job as its header says. The person sees your report here."
                             if r.get("start") else "Answer about it here. Asking about a job does not start or repeat its work.")),
           "file": lambda r: f"a path in workspace {r['id'].partition(':')[0]}", "folder": lambda r: f"a folder in workspace {r['id'].partition(':')[0]}"}
    return [dict(r, use=use[r["type"]](r)) if r["type"] in use else r for r in tags]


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
        if r["type"] in ("file", "folder"):
            name = _path(r["type"], r["id"], channel)
        else:
            if r["type"] not in lists:
                lists[r["type"]] = _known(r["type"], channel, workspaces)
            name = lists[r["type"]].get(r["id"])
        if name and r["label"] not in [f["label"] for f in found]:
            found.append(dict(r, name=" ".join(str(name).split())[:300 if r["type"] in ("file", "folder") else 160]))
    return found
