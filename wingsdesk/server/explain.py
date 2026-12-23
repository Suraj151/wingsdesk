"""Whole files with an agent's explanations at their lines, in the review window. The owner can make a small edit there.

A report is kept with the change reviews (kind "file"): notes and fingerprints, never the code. Files are read and
written with the rules of shared workspaces: small text files of one folder, never what looks like a key.
"""
from contextlib import closing
import json
import re
import time
import uuid

from . import reviews, workspaces
from .changes import ChangesError
from .workspace_files import MAX, Tree, check, parts, version

MOST = 10  # files in one explanation


def _rows(text):
    """The lines as an editor counts them. A last line end doesn't start another line."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _open(root, path):
    tree = Tree(root, set())
    try:
        check(path in tree.allowed({path}), "This file is protected or ignored", 403)
        text, stamp = tree.snapshot(path)
    except UnicodeError:
        raise ChangesError(403, "This is not a UTF-8 text file") from None
    except FileNotFoundError:
        text = None
    except OSError:
        raise ChangesError(403, "This file can't be opened here") from None
    check(text is not None, f"No such file: {path}", 404)
    return tree, text, stamp


def create(config, instances, agent, channel, title, summary, steps, questions, workspace=None):
    check(isinstance(steps, list) and 0 < len(steps) <= 50, "Use 1 to 50 steps", 400)
    check(isinstance(questions, list) and len(questions) <= 50, "Use at most 50 questions", 400)
    report = dict(id=uuid.uuid4().hex, kind="file", channel=reviews._text(channel, 128), agent=agent, source=agent,
                  created=int(time.time()), title=reviews._text(title, 160), problem="", fix=reviews._text(summary, 3000),
                  tests=[], questions=[reviews._text(q) for q in questions], steps=[], versions={}, branch="", head="", truncated=False)
    if workspace:
        report["workspace"] = {k: workspace[k] for k in ("id", "name")}
        report["link_token"] = workspace["link_id"]
        root = workspaces.root(config, report["link_token"])
    else:
        root = reviews._root(config, instances, agent)
    report["root"] = str(root)
    sizes = {}
    for item in steps:
        check(isinstance(item, dict), "Invalid step", 400)
        path, start = item.get("path"), item.get("start")
        end = item.get("end", start)
        parts(path)
        if path not in sizes:
            check(len(sizes) < MOST, f"Explain at most {MOST} files at once", 400)
            text = _open(root, path)[1]
            sizes[path], report["versions"][path] = len(_rows(text)), version(text)
        check(type(start) is int and type(end) is int and 1 <= start <= end <= sizes[path],
              f"{path} has lines 1 to {sizes[path]}", 400)
        report["steps"].append(dict(agent=agent, title=reviews._text(item.get("title"), 160), path=path,
                                    note=reviews._text(item.get("note"), 3000), start=start, end=end, side="new"))
    with closing(reviews._database(config)) as db, db:
        reviews.keep(db, report)
    return report["id"]


def _load(config, key):
    with closing(reviews._database(config)) as db:
        row = db.execute("SELECT body FROM reviews WHERE id=?", (key,)).fetchone()
    report = json.loads(row[0]) if row else {}
    check(report.get("kind") == "file", "Explanation not found", 404)
    reviews.still_open(config, report)
    root = workspaces.root(config, report["link_token"]) if "link_token" in report else reviews._known(config, report["root"])
    check(str(root) == report["root"], "Workspace folder changed. Ask for a fresh explanation.", 409)
    return report, root


def get(config, key, path=None):
    """The window's data: the same shape as a change review, with each explained place where a change would be."""
    report, root = _load(config, key)
    if path is not None:
        check(path in report["versions"], "File not in this explanation", 404)
        _, text, _ = _open(root, path)
        return _file(report, path, text)
    files = []
    for path in report["versions"]:
        try:
            got = _file(report, path, _open(root, path)[1])
        except ChangesError:  # gone or protected now
            got = dict(outdated=True, steps=[dict(s, state="outdated", rows=[]) for s in report["steps"] if s["path"] == path], edits=[])
        files.append(dict(path=path, status="read", outdated=got["outdated"], edits=got["edits"], steps=got["steps"], binary=False, truncated=False))
    out = {k: v for k, v in report.items() if k not in ("root", "link_token", "versions", "source")}
    # In the order the agent tells it, not file by file.
    left = {f["path"]: iter(f.pop("steps")) for f in files}
    out.update(files=files, steps=[next(left[s["path"]]) for s in report["steps"]], folder=root.name, outdated=any(f["outdated"] for f in files))
    return out


def _file(report, path, text):
    lines, outdated = _rows(text), version(text) != report["versions"][path]
    steps, edits = [], {}
    for s in report["steps"]:
        if s["path"] != path:
            continue
        if outdated or s.get("edited"):
            steps.append(dict(s, state="outdated", rows=[]))
            continue
        row = s["start"] + 1  # the first row is the heading of the whole file
        steps.append(dict(s, state="matched", rows=[row]))
        e = edits.setdefault(row, dict(row=row, old=0, new=s["start"], removed=0, added=0, explained=True))
        e["added"] = max(e["added"], s["end"] - s["start"] + 1)
    count = len(lines)
    return dict(path=path, outdated=outdated, steps=steps, edits=[edits[r] for r in sorted(edits)], binary=False, truncated=False,
                version=version(text), ended=text.endswith("\n"), diff=f"@@ -1,{count} +1,{count} @@\n" + "".join(f" {line}\n" for line in lines) if count else "")


def save(config, key, path, seen, text):
    """The owner's own edit, from the paired page only. Refused when the file isn't the one they were shown."""
    report, root = _load(config, key)
    check(path in report["versions"], "File not in this explanation", 404)
    check(isinstance(text, str) and "\0" not in text, "Only text can be saved", 422)
    tree, before, stamp = _open(root, path)
    check(isinstance(seen, str) and version(before) == seen, "This file changed in the meantime. Your text is kept here, nothing was overwritten.", 409)
    # A text field has only \n. The file keeps the line ends it had.
    text = re.sub(r"\r\n?", "\n", text)
    if "\r" in before:
        check(before.count("\r") == before.count("\r\n") == before.count("\n"), "This file mixes line ends. Use your editor for it.", 422)
        text = text.replace("\n", "\r\n")
    check(len(text.encode()) <= MAX, "This text is too large", 413)
    if text == before:
        return dict(version=seen, added=0, removed=0)
    old, new = _rows(before), _rows(text)
    top = 0
    while top < min(len(old), len(new)) and old[top] == new[top]:
        top += 1
    tail = 0
    while tail < min(len(old), len(new)) - top and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    tree.replace(path, stamp, text, stamp[4])
    with closing(reviews._database(config)) as db, db:
        row = db.execute("SELECT body FROM reviews WHERE id=?", (key,)).fetchone()
        if row:
            now = json.loads(row[0])
            if now["versions"].get(path) == seen:  # explanations below move along, those of edited lines no longer fit
                now["versions"][path] = version(text)
                for s in now["steps"]:
                    if s["path"] != path or s["end"] <= top:
                        continue
                    if s["start"] > len(old) - tail:
                        s["start"] += len(new) - len(old)
                        s["end"] += len(new) - len(old)
                    else:
                        s["edited"] = True
                db.execute("UPDATE reviews SET body=? WHERE id=?", (json.dumps(now), key))
    return dict(version=version(text), added=len(new) - top - tail, removed=len(old) - top - tail,
                channel=report["channel"], workspace=report.get("workspace", {}).get("name") or root.name)
