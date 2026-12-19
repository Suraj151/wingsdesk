"""The real app started with each of its saved files damaged: empty, cut in half, random bytes.

It has to start, the other features have to work, and the damaged bytes must not be thrown away: a person may need them.
Takes some minutes, so it is run by hand or in a full check: python tests/damaged_data.py [part of a file name]
"""
import json
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.sharing_server import Server  # noqa: E402

SKIP = ("server.log", ".key", "-shm", "-wal", ".lock", ".ready", ".pane", ".log")


def seed(s):
    s.api("POST", "/api/jobs", {"title": "A job", "body": "b", "channel": "general", "type": "job"})
    reg = s.api("POST", "/api/register", {"base": "claude"})
    s.api("POST", "/api/sharing/one/invites", {"uses": 2})
    s.api("POST", "/api/workspaces?channel=general", {"name": "shop"})
    return reg


def alive(s):
    s.api("GET", "/api/jobs")
    s.api("GET", "/api/messages?limit=5")
    s.api("GET", "/api/workspaces?channel=general")
    s.api("GET", "/api/workspace-use?channel=general")
    s.api("POST", "/api/jobs", {"title": "After", "body": "", "channel": "general", "type": "job"})
    s.api("POST", "/api/register", {"base": "codex"})


def main(only=""):
    rng, bad = random.Random(1), []
    with tempfile.TemporaryDirectory() as root:
        root = Path(root)
        s = Server(root / "seed")
        seed(s)
        s.stop()
        files = [p.relative_to(s.data) for p in sorted(s.data.rglob("*")) if p.is_file() and not p.name.endswith(SKIP) and only in p.name]
        print("files:", *files)
        for rel in files:
            whole = (s.data / rel).read_bytes()
            for kind, bytes_ in (("empty", b""), ("cut", whole[:len(whole) // 2]), ("random", rng.randbytes(max(len(whole), 200))), ("wrong form", b'{"a": [1, {"b": null}]}\n' if rel.suffix.startswith(".json") else b"text")):
                if bytes_ == whole:
                    continue
                at = root / "run"
                shutil.rmtree(at, ignore_errors=True)
                try:
                    run = Server.__new__(Server)
                    run.root, run.data, run.home = at, at / "data", at / "home"
                    run.port, run.mcp, run.sse, run.process = s.port, s.mcp, s.sse, None
                    shutil.copytree(s.root / "data", run.data)
                    run.home.mkdir()
                    (run.data / rel).write_bytes(bytes_)
                    run.start()
                    alive(run)
                    said = ""
                except Exception as error:
                    said = f"{type(error).__name__}: {str(error).strip().splitlines()[-1][:200]}"
                finally:
                    run.stop()
                # Agents register again by themselves, so those two small files are simply written anew.
                if not said and bytes_ and rel.name not in ("registry.json", "renames.json") and not any(bytes_ in p.read_bytes() for p in run.data.rglob("*") if p.is_file()):
                    said = "the damaged content is gone"
                print("FAIL" if said else "ok", rel, kind, said, flush=True)
                if said:
                    bad.append(f"{rel} {kind}")
    if bad:
        raise SystemExit(f"{len(bad)} problems: " + ", ".join(bad))
    print("damaged data: all passed")


if __name__ == "__main__":
    main(*sys.argv[1:])
