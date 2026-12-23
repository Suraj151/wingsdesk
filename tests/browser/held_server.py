"""run.py with slow answers, for held_answers.py: the version check takes 4 s, and /api/test-slow as long as asked."""
import asyncio
import runpy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from wingsdesk.desktop import updates  # noqa: E402
from wingsdesk.server.app import app  # noqa: E402

_check = updates.check


def slow_check(refresh=False):
    time.sleep(4)  # like a slow network: web 5 s + git 2 s at worst
    return _check(refresh)


updates.check = slow_check


async def test_slow(body: dict):
    await asyncio.sleep(min(float(body.get("s", 1)), 30))
    return {"echo": body.get("name"), "done": time.time() * 1000}

app.add_api_route("/api/test-slow", test_slow, methods=["POST"])
sys.argv = ["run.py"] + sys.argv[1:]
runpy.run_path(str(ROOT / "run.py"), run_name="__main__")
