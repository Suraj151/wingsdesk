"""The form of a message's # tags, for both sides of a shared channel. Uses nothing of the local server."""
import re

MOST = 10
KINDS = ("workspace", "job", "rule", "channel")
SHARED = ("workspace",)  # members of a shared channel each have their own jobs, rules and channels
_LABEL = re.compile(r"[^\W\d][\w-]{0,79}")


def shape(raw):
    """Well-formed tags only; everything else is left out. Says nothing about whether they exist."""
    found = []
    for r in raw[:MOST] if isinstance(raw, list) else []:
        if (isinstance(r, dict) and r.get("type") in KINDS
                and all(isinstance(r.get(k), str) and 0 < len(r[k]) <= 128 for k in ("id", "label"))
                and _LABEL.fullmatch(r["label"])):
            name = r.get("name")
            name = " ".join(name.split())[:160] if isinstance(name, str) else ""
            found.append(dict(type=r["type"], id=r["id"], name=name or r["label"], label=r["label"]))
    return found
