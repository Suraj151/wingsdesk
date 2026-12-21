"""Exercise team membership churn on a temporary database without a listener.

Run with nice -n 15 .tools/desktop-qt/bin/python -B qa/team_memory.py
"""
import asyncio
import gc
from pathlib import Path
import sys
import tempfile
import tracemalloc

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk.team.service import create_app


def rss_kib():
    status = Path("/proc/self/status")
    if status.exists():
        for line in status.read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    return None


async def exercise(root):
    app = create_app(root / "churn.sqlite")
    owner = app.state.owner_token
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
        async def call(method, url, token=None, **kwargs):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            response = await client.request(method, url, headers=headers, **kwargs)
            return response.raise_for_status().json()

        async def wave():
            members = []
            for i in range(12):
                invite = (await call("POST", "/invites", owner))["invite"]
                member = await call("POST", "/join", json={"invite": invite, "name": f"User{i}"})
                token = member["token"]
                await call("PUT", "/agents", token, json={"agents": ["codex", "claude"]})
                await call("GET", "/sync", token)
                members.append(member)
            assert len(app.state.published) == len(members)
            for index, member in enumerate(members):
                if index % 3:
                    await call("POST", "/revoke", owner, json={"member_id": member["member_id"]})
                else:
                    await call("POST", "/leave", member["token"])
            assert not app.state.published
            assert len((await call("GET", "/sync", owner))["members"]) == 1

        tracemalloc.start(1)
        for i in range(11):
            await wave()
            await asyncio.sleep(0)
            gc.collect()
            current, peak = tracemalloc.get_traced_memory()
            if i == 0:
                baseline = current
                tracemalloc.reset_peak()
            if i in (0, 5, 10):
                print(f"post-warmup members={12*i} grants={len(app.state.published)} "
                      f"heap_delta_KiB={(current-baseline)/1024:.1f} "
                      f"peak_above_baseline_KiB={(peak-baseline)/1024:.1f} RSS_KiB={rss_kib()}", flush=True)
        tracemalloc.stop()
        if current - baseline > 512 * 1024:
            raise AssertionError("Investigate more than 512 KiB retained after 120 memberships")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(exercise(Path(folder)))
