"""The form of a message's # tags, for both sides of a shared channel. Uses nothing of the local server."""
import re

MOST = 10
KINDS = ("workspace", "file", "folder", "commit", "review", "result", "job", "rule", "skill", "channel")
SHARED = ("workspace", "commit", "job", "rule")  # of the channel itself; the rest is on one member's computer only
_LONG = {"file": 400, "folder": 400}  # An ID has up to 128 characters, these are workspace:path
_LABEL = re.compile(r"[^\W\d][\w-]{0,79}")


def _workspace_copy(r):
    owner, label = r.get("owner"), r.get("label")
    return (r.get("type") == "workspace" and isinstance(owner, str) and isinstance(label, str)
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", owner) and label.startswith(owner + "/")
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", label[len(owner) + 1:]))


def shape(raw):
    """Well-formed tags only; everything else is left out. Says nothing about whether they exist."""
    found = []
    for r in raw[:MOST] if isinstance(raw, list) else []:
        if (isinstance(r, dict) and r.get("type") in KINDS
                and all(isinstance(r.get(k), str) and 0 < len(r[k]) <= _LONG.get(r["type"] if k == "id" else "", 128) for k in ("id", "label"))
                and (_LABEL.fullmatch(r["label"]) or _workspace_copy(r))):
            name = r.get("name")
            name = " ".join(name.split())[:300] if isinstance(name, str) else ""
            found.append(dict(type=r["type"], id=r["id"], name=name or r["label"], label=r["label"]))
            if _workspace_copy(r):
                found[-1]["owner"] = r["owner"]
            elif r["type"] == "workspace" and isinstance(r.get("file"), str) and re.fullmatch("[0-9a-f]{24}", r["file"]) and isinstance(r.get("owner"), str) and 0 < len(r["owner"]) <= 64:
                found[-1].update(file=r["file"], owner=r["owner"])  # the discussion of one of its files, without the file's name
                if isinstance(r.get("thread"), str) and re.fullmatch("[0-9a-f]{24}", r["thread"]):
                    found[-1]["thread"] = r["thread"]  # which message in it
            if r["type"] == "job" and r.get("start") is True:  # the message asks an agent to work on it
                found[-1]["start"] = True
    return found
