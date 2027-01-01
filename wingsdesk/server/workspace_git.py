"""Index operations run on the workspace owner’s app. Commit is local only."""
import os
import subprocess
import threading

from . import system_access
from .changes import ChangesError, _git
from .workspace_files import check, identity

_writing = threading.Lock()
STALE = "Changes have moved on. Refresh Changed files and try again."


def apply(gate, link, body, member=None):
    action = body.get("action")
    if member is not None:
        ticket, rights = gate.ticket(link, member)
        # Full system access has the owner's terminal too: the same commit, with the owner's Git identity and hooks.
        check(action in ("stage", "unstage", "stage_all", "unstage_all") or action == "commit" and system_access.whole(rights), "Owner only", 403)
        check(rights["read"] and rights["modify"] and rights["review"] in ("end", "full"), "Edit access required", 403)
    check(action in ("stage", "unstage", "stage_all", "unstage_all", "commit"))
    repo = body.get("repo", "")
    check(isinstance(repo, str) and isinstance(body.get("state"), str))
    check(_writing.acquire(blocking=False), "Another Git operation is running. Try again shortly.", 409)
    try:
        with gate.session(link, member, write=False) as tx:
            tx.rights(member)
            root = tx.tree.root
            check(gate.repository(tx.tree, repo)[0] == repo, STALE, 409)
            cwd = root / repo
            node = identity(cwd.stat())[:2]
        shown = gate.changed(link, member, repo=repo, verify=True)
        check(shown.get("git" if member is None else "index") and shown["repo_path"] == repo and shown["tag"] == body["state"], STALE, 409)
        check(not shown["cut"], "Too many changes to show. Use the terminal to review them.", 409)
        check(cwd.resolve() == cwd and identity(cwd.stat())[:2] == node, STALE, 409)
        rows = shown["files"]
        prefix = repo + "/" if repo else ""
        if action == "commit":
            message = body.get("message")
            check(isinstance(message, str) and message.strip() and len(message) <= 10000 and "\0" not in message,
                  "Enter a commit message of up to 10,000 characters.")
            staged = {r["path"][len(prefix):] for r in rows if r.get("staged")}
            check(staged, "Stage files before committing.", 409)
            # A workspace may cover only part of a repository. Never commit unseen entries.
            base = _git(cwd, "rev-parse", "--show-prefix")[0].decode().removesuffix("\n")
            names, cut = _git(cwd, "diff", "--cached", "--name-only", "--no-renames", "-z", "--ignore-submodules=none")
            check(not cut and set(names.split(b"\0")[:-1]) == {os.fsencode(base + p) for p in staged},
                  "Other staged files are outside this list. Review the full repository in the terminal.", 409)
            args, data = ["commit", "-F", "-"], message.encode()
        else:
            stage = action.startswith("stage")
            side = "unstaged" if stage else "staged"
            available = {r["path"] for r in rows if r.get(side)}
            if action.endswith("_all"):
                paths = sorted(available)
            else:
                paths = body.get("paths")
                check(isinstance(paths, list) and len(paths) == 1 and isinstance(paths[0], str))
            check(paths and all(p in available and p.startswith(prefix) for p in paths), STALE, 409)
            # A tracked file may have been replaced by a directory. Passing
            # that path to Git would also stage hidden descendants recursively.
            directories = {r["path"] for r in rows if r.get("repo")}
            for path in paths:
                target = root / path
                check(not target.is_symlink() and target.parent.resolve() == target.parent
                      and (not target.is_dir() or path in directories),
                      "This path changed type. Review it in the terminal.", 409)
            args = ["add", "-A"] if stage else ["reset", "-q"]
            args.extend(["--pathspec-from-file=-", "--pathspec-file-nul"])
            data = b"".join(os.fsencode(p[len(prefix):]) + b"\0" for p in paths)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_LITERAL_PATHSPECS="1", GIT_TERMINAL_PROMPT="0")
        if member is not None:
            if action != "commit":
                args[:0] = ["-c", "core.hooksPath=" + os.devnull]
            check(gate.still(ticket), "Access changed. Refresh first.", 403)
        try:
            result = subprocess.run(["git", "--no-pager", "-c", "core.fsmonitor=false", *args],
                                    cwd=cwd, env=env, input=data, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, timeout=60)
            if result.returncode:
                if member is not None:
                    raise ChangesError(409, "Git could not update the index. Refresh and try again.")
                detail = result.stderr[-1000:].decode(errors="replace").strip()
                raise ChangesError(409, detail or "Git could not complete the operation. Check git status.")
            return {"ok": True}
        finally:
            gate.marks.forget(root)
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise ChangesError(503, "Git could not finish. Check git status before trying again.") from exc
    finally:
        _writing.release()
