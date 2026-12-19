"""Run with WD_COMPARE=1 on either version for identical baseline operations."""
import asyncio
import gc
import os
from pathlib import Path
import statistics
import time
from tests.sharing_room import Room


def rss():
    if Path('/proc/self/status').exists():
        return int(Path('/proc/self/status').read_text().split('VmRSS:')[1].split()[0])


class WorkLoad(Room):
    async def test_members(self):
        compare = bool(os.getenv("WD_COMPARE"))
        loop = asyncio.get_running_loop()
        loop.set_debug(False)
        code = await self.invite()
        clients = [await self.member(code, f"user{i}") for i in range(8)]
        samples = []
        async def call(c, method, path, **data):
            start = time.perf_counter()
            res = await c.post("work", json=dict(method=method, path=path, data=data))
            samples.append((time.perf_counter() - start)*1000)
            self.assertEqual(res.status_code, 200, res.text[:100])
            return res.json()["result"]

        async def cycle(i, n):
            c = clients[i]
            other = clients[(i+1) % len(clients)]
            label = f"{i}-{n}"
            job = await call(c, "POST", "jobs", title=label, status="open")
            path = f"jobs/{job['id']}"
            await call(other, "PATCH", path, title="updated "+label)
            if compare:
                await call(c, "DELETE", path)
                await call(c, "PATCH", path, status="open")
                await call(c, "POST", "rules", action="propose", text=label)
            else:
                await call(other, "DELETE", path)
                saved = await call(c, "PATCH", path, status="restore")
                self.assertEqual((saved["status"], saved["title"]), ("open", "updated "+label))
                rule = await call(c, "POST", "rules", action="add", text=label)
                for action in ("edit", "delete", "restore"):
                    saved = await call(other, "POST", "rules", action=action, id=rule["id"], text="updated "+label)
                self.assertEqual((saved["status"], saved["text"]), ("active", "updated "+label))
            return job["id"]

        ids = set()
        for n in range(int(os.getenv("WD_CYCLES", "5"))):
            ids.update(await asyncio.gather(*(cycle(i, n) for i in range(len(clients)))))
            if n % 5 == 4:
                gc.collect()
                print("round", n+1, "rss KiB", rss(), flush=True)
        self.assertEqual(len(ids), (n+1)*len(clients))
        snapshot = await call(clients[0], "GET", "")
        self.assertEqual({j["id"] for j in snapshot["jobs"]}, ids)
        self.assertEqual(len(snapshot["rules"]), len(ids))
        print("requests", len(samples), "p50/p95/p99 ms", [round(statistics.quantiles(samples,n=100)[i],2) for i in (49,94,98)], flush=True)
        for _ in range(int(os.getenv("WD_IDLE", "0"))):
            start = time.process_time()
            await asyncio.sleep(5)
            print("idle cpu %", round((time.process_time()-start)*20,3), "rss KiB", rss(), flush=True)
