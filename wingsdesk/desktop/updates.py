"""Local installation details and read-only checks against the branch it was installed from: main (releases) or dev."""
import http.client
import json
from pathlib import Path
import platform
import re
import subprocess
import threading
import time
import urllib.request

from wingsdesk import paths

ROOT = Path(__file__).resolve().parents[2]
REPO = "https://github.com/Suraj151/wingsdesk"
RELEASE = "main"  # what users install; dev is where development goes on
BRANCHES = (RELEASE, "dev")
API = "https://api.github.com/repos/Suraj151/wingsdesk/commits?sha={branch}&per_page=100&page={page}"
LOCK = threading.Lock()
_cache = None


def _read(name):
    try:
        return (ROOT / name).read_text(encoding="utf8").strip()
    except (OSError, UnicodeError):
        return ""


def _git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, timeout=2,
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def _local():
    git = (ROOT / ".git").exists()
    # A checkout follows its own branch: a dev clone stays on dev. A ZIP or an installed app comes from the release branch.
    branch = _git("branch", "--show-current") if git else RELEASE
    revision = _git("rev-parse", "HEAD") if git else _read("BUILD_COMMIT")
    if not re.fullmatch("[0-9a-f]{40}", revision):
        revision = ""
    supported = branch in BRANCHES
    if git:
        origin = _git("remote", "get-url", "origin").lower().removesuffix(".git")
        supported &= origin in (REPO.lower(), "git@github.com:suraj151/wingsdesk")
    installed = paths.profile(ROOT) is not None
    steps = ["Finish active work, close the app and back up the installation folder."]
    if installed:
        steps = ["Let the agents finish their work. The update has to stop them, because they use the files it replaces.",
                 "Double-click windows\\Update Desktop.bat in the WingsDesk download." if platform.system() == "Windows"
                 else "Open a terminal and run `wingsdesk update`.",
                 "It lists what is still running and asks before it stops anything. No, or Enter, changes nothing.",
                 "After a yes it downloads the newest version, stops the agents, closes WingsDesk, installs and opens WingsDesk again. "
                 "Your chats, settings and uploads stay.",
                 "Start your agents again under WingsDesk → Start agent. The update names the ones it stopped."]
    elif git:
        steps.append("Open a terminal in the installation folder. Run git status and save local changes first.")
        if not supported:
            steps.append("Verify the remote and branch with the maintainer before updating this checkout.")
        elif platform.system() == "Windows":
            steps.append("Run git pull --ff-only and rerun the Windows installer if dependencies changed.")
        else:
            steps.append("Run sh macos-linux/update.sh to pull and refresh the installation. "
                         "Append --user-services if used at setup. Stop if Git reports conflicts.")
    else:
        steps.extend([f"Download the {branch} ZIP and extract it into a separate folder.",
                      "Copy its contents into the existing installation folder, replacing app files. "
                      "Keep config.toml, data/ and uploads/. Avoid nesting the extracted folder.",
                      "Rerun setup if dependencies changed."])
    if not installed:
        steps.append("Restart any separately managed server, reopen WingsDesk if needed and check Help → About.")
    return dict(current=_read("VERSION"), install="app" if installed else "git" if git else "zip", revision=revision[:10],
                branch=branch, python=platform.python_version(), repo=REPO,
                url=REPO + (f"/tree/{branch}" if git else f"/archive/refs/heads/{branch}.zip"), steps=steps), revision, supported


def info():
    return _local()[0]


def _fetch(branch, page=1):
    req = urllib.request.Request(API.format(branch=branch, page=page), headers={"User-Agent": "WingsDesk"})
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.loads(response.read(2_000_000))


def _compare(rows, revision):
    # Prove ancestry using only public data. Never send a local SHA to GitHub.
    if not isinstance(rows, list) or not rows:
        raise ValueError
    by_id = {row["sha"]: row for row in rows}
    head = rows[0]["sha"]
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError
    return (head, rows[0]["commit"]["message"].splitlines()[0][:200]) if _contains(by_id, head, revision) else ("", "")


def _contains(by_id, head, revision):
    todo, seen = [head], set()
    while todo:
        sha = todo.pop()
        if sha == revision:
            return True
        if sha in by_id and sha not in seen:
            seen.add(sha)
            todo.extend(p["sha"] for p in by_id[sha]["parents"])
    return False


def release(revision, target=None, pages=5):
    """For the installer: (newest release or `target`, whether that is certainly not older than `revision`).
    Goes further back than check(), for an app that wasn't updated for long. Raises OSError without a connection."""
    by_id, head = {}, target
    for page in range(1, pages + 1):
        rows = _fetch(RELEASE, page) if page > 1 else _fetch(RELEASE)
        by_id.update((row["sha"], row) for row in rows)
        if not re.fullmatch("[0-9a-f]{40}", head := head or rows[0]["sha"]):
            raise ValueError("Not a revision")
        if not revision or _contains(by_id, head, revision):
            return head, bool(revision)
        if len(rows) < 100:
            break
    return head, False


def check(refresh=False):
    global _cache
    data, revision, supported = _local()
    data.update(state="unknown", latest="", available=False, notes="", checked_at=0, error="")
    if not supported or not revision:
        data["error"] = (f"Updates are checked for the {RELEASE} and dev branches only; this checkout is on “{data['branch']}”."
                         if revision and data["branch"] not in BRANCHES else
                         "Cannot verify the installed revision against the project’s branch.")
        return data
    with LOCK:
        now = time.monotonic()
        if _cache and _cache[3] == data["branch"] and now - _cache[0] < (15 if refresh else 1800 if _cache[1] else 60):
            _, rows, checked, _ = _cache
        else:
            try:
                rows = _fetch(data["branch"])
            except (OSError, ValueError, TimeoutError, http.client.HTTPException):
                rows = None
            checked = int(time.time())
            _cache = (now, rows, checked, data["branch"])
    data["checked_at"] = checked
    try:
        head, notes = _compare(rows, revision)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        data["error"] = "Could not check GitHub. Check connectivity or try again later."
        return data
    if not head:
        data["error"] = f"Installed revision was not found in the latest 100 {data['branch']} commits. Check the repository manually."
        return data
    available = head != revision
    data.update(state="update_available" if available else "current", available=available,
                latest=head[:10], notes=notes if available else "")
    return data
