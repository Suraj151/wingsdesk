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
        return {str(j["id"]): j["title"] for j in state.jobs.list_all()}
    if kind == "rule":
        return {str(r["id"]): r["text"] for r in state.rules.list_all()}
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


def _file(key, channel):
    """The path of a file tag, if this computer's copy of that workspace has the file."""
    workspace, _, path = key.partition(":")
    root = next((r for w, r in _linked(channel) if w == workspace), None)
    try:
        return path if root and path in _names(root) else None
    except Exception:
        return None


def search(channel, q, most=8):
    """What the # list offers beside workspaces, jobs, rules and channels, which the page has already."""
    from wingsdesk.server import state
    q, found = q.lower(), []
    if channel not in state.room_settings.get("channels", []):
        return found
    for kind in SHARED if state.sharing and channel in state.sharing.rooms else KINDS:
        if kind in ("commit", "review", "result"):
            rows = [(i, " ".join(str(n).split())[:160]) for i, n in _known(kind, channel, None).items()]
            found += [dict(type=kind, id=i, name=n) for i, n in rows if q in n.lower() or q in re.sub(r"\s+", "-", n.lower())][:most]
        elif kind == "file":
            rows = []
            for workspace, root in _linked(channel):
                try:
                    rows += [(workspace, n) for n in _names(root) if q in n.rsplit("/", 1)[-1].lower() or q in n.rsplit("/", 1)[-1].lower().replace(".", "-")]
                except Exception:  # not a Git folder
                    continue
            rows.sort(key=lambda r: (not r[1].rsplit("/", 1)[-1].lower().startswith(q), len(r[1])))
            found += [dict(type="file", id=f"{w}:{n}", name=n) for w, n in rows[:most]]
    return found


def explain(tags):
    """For agents: what to do with a tag whose name doesn't say it. Reading only."""
    use = {"result": lambda r: f"chat_read(since_id={int(r['id']) - 1}, limit=1) gives the text", "commit": lambda r: "git show with the number in the name",
           "job": lambda r: (f"chat_read(job_id={r['id']}) first. " + ("Do the work, then report in the job as its header says. The person sees your report here."
                             if r.get("start") else "Answer about it here. Asking about a job does not start or repeat its work.")),
           "file": lambda r: f"a path in workspace {r['id'].partition(':')[0]}"}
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
        if r["type"] == "file":
            name = _file(r["id"], channel)
        else:
            if r["type"] not in lists:
                lists[r["type"]] = _known(r["type"], channel, workspaces)
            name = lists[r["type"]].get(r["id"])
        if name and r["label"] not in [f["label"] for f in found]:
            found.append(dict(r, name=" ".join(str(name).split())[:300 if r["type"] == "file" else 160]))
    return found
