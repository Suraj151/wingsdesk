"""Linux isolated memory checks. Run via the desktop Python, never the live room."""
import argparse
import asyncio
import gc
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import tracemalloc
import weakref

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def guard():
    available = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                     if line.startswith("MemAvailable:"))
    if available < 1536 * 1024:
        raise SystemExit("Stopped QA below 1.5 GiB available memory")


def metrics(pid):
    todo = [pid]
    seen = set()
    data = dict(pss_kib=0, swap_pss_kib=0, rss_kib=0, descriptors=0, threads=0)
    while todo:
        child = todo.pop()
        if child in seen:
            continue
        seen.add(child)
        root = Path("/proc") / str(child)
        try:
            for task in (root / "task").iterdir():
                data["threads"] += 1
                try:
                    todo.extend(map(int, (task / "children").read_text().split()))
                except FileNotFoundError:
                    pass
            for line in (root / "smaps_rollup").read_text().splitlines():
                field = {"Pss:": "pss_kib", "Rss:": "rss_kib", "SwapPss:": "swap_pss_kib"}.get(line.split()[0])
                if field:
                    data[field] += int(line.split()[1])
            data["descriptors"] += len(list((root / "fd").iterdir()))
        except (FileNotFoundError, ProcessLookupError):
            continue
    data["processes"] = len(seen)
    return data


def desktop(seconds):
    with tempfile.TemporaryDirectory() as home, tempfile.TemporaryFile() as output:
        env = dict(os.environ, HOME=home, TMPDIR=home, QT_API="pyside6", QT_QPA_PLATFORM="offscreen",
                   QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --mute-audio", QT_OPENGL="software",
                   QT_QUICK_BACKEND="software", SOAK_SECONDS=str(seconds))
        proc = subprocess.Popen([sys.executable, "-B", "qa/gui_scenarios.py", "soak"], cwd=ROOT,
                                env=env, stdout=output, stderr=output, start_new_session=True)
        start = time.monotonic()
        samples = []
        try:
            while proc.poll() is None:
                guard()
                elapsed = int(time.monotonic() - start)
                if elapsed > seconds + 60:
                    raise TimeoutError("Desktop did not exit")
                sample = metrics(proc.pid)
                print(elapsed, sample, flush=True)
                if elapsed >= 10 and elapsed < seconds:
                    samples.append(sample)
                try:
                    proc.wait(timeout=max(5, seconds / 100))
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
        output.seek(0)
        log = output.read().decode(errors="replace")
        results = {}
        for line in log.splitlines():
            if line.startswith("RESULT "):
                results.update(json.loads(line[7:]))
        print(results)
        if proc.returncode or not results.get("loop_exited") or not samples:
            raise RuntimeError(log[-1500:])
        if results["menu_qaction_children"] >= results["menu_visible_actions"] + 10:
            raise AssertionError("Tray actions accumulated")
        check_growth(samples, {"pss_kib": 32768, "descriptors": 20, "threads": 10})


def check_growth(samples, limits):
    for field, threshold in limits.items():
        delta = samples[-1][field] - samples[0][field]
        print(field, "growth", delta, "peak", max(s[field] for s in samples))
        if delta > threshold:
            raise AssertionError(f"{field} grew by {delta}, investigate above {threshold}")


async def server(seconds):
    from wingsdesk.server import broadcast, state
    from wingsdesk.server.routes import ws
    from test_history_delivery import HistoryDeliveryTests
    fixture = HistoryDeliveryTests()
    fixture.setUp()
    # unittest.mock retains every call. Non-recording stubs keep the measurement
    # about the application, even when a run lasts several hours.
    from types import SimpleNamespace
    state.jobs = state.schedules = state.rules = SimpleNamespace(list_all=lambda: [])
    state.agents = SimpleNamespace(get_status=dict)
    state.router = SimpleNamespace(is_paused=lambda channel: False)
    live = weakref.WeakSet()

    class Page:
        query_params = {"token": "test"}

        def __init__(self, slow):
            live.add(self)
            self.ready = asyncio.Event()
            self.close = asyncio.Event()
            self.slow = slow
            self.n = 0

        async def accept(self):
            pass

        async def receive_text(self):
            self.ready.set()
            await self.close.wait()
            raise ws.WebSocketDisconnect()

        async def send_text(self, raw):
            if self.slow:
                await asyncio.Event().wait()
            frame = json.loads(raw)
            if frame["type"] == "message":
                if frame["data"]["id"] != self.n:
                    raise AssertionError("Out of order")
                self.n += 1

    async def cycle():
        pages = [Page(i == 0) for i in range(12)]
        tasks = [asyncio.create_task(ws.websocket_endpoint(p)) for p in pages]
        await asyncio.gather(*(p.ready.wait() for p in pages))
        for i in range(100):
            await broadcast.broadcast({"id": i, "text": "x" * (8192 if i % 10 else 65536)})
            if i % 20 == 0:
                await asyncio.sleep(0)
        tasks[0].cancel()
        for page in pages[1:]:
            page.close.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        if any(p.n != 100 for p in pages[1:]) or state.ws_clients:
            raise AssertionError("Lost messages or retained websocket")
        if not tasks[0].cancelled() or any(t.exception() for t in tasks[1:]):
            raise AssertionError("Unexpected handler result")

    try:
        for i in range(120):
            fixture.messages.add("QA", "warm" * 256, _bulk=True)
        tracemalloc.start()
        samples = []
        interval = max(5, seconds / 100)
        start = time.monotonic()
        waves = 0
        while True:
            guard()
            await asyncio.wait_for(cycle(), 8)
            waves += 1
            elapsed = time.monotonic() - start
            if waves <= 2 or elapsed >= (len(samples) - 1) * interval or elapsed >= seconds:
                await asyncio.sleep(0)
                gc.collect()
                if live or asyncio.all_tasks() != {asyncio.current_task()}:
                    raise AssertionError("Retained pages or tasks")
                data = metrics(os.getpid())
                current, peak = tracemalloc.get_traced_memory()
                data.update(heap_kib=current // 1024, peak_heap_kib=peak // 1024)
                print(round(elapsed, 2), waves, data, flush=True)
                samples.append(data)
                if len(samples) == 2:
                    baseline = tracemalloc.take_snapshot()
                if elapsed >= seconds:
                    break
            await asyncio.sleep(.04)
        print("waves", waves, "connections", waves * 12, "ordered deliveries", waves * 1100)
        for item in tracemalloc.take_snapshot().compare_to(baseline, "lineno")[:5]:
            print(item)
        check_growth(samples[1:], {"heap_kib": 512, "pss_kib": 16384, "descriptors": 2, "threads": 2})
    finally:
        tracemalloc.stop()
        fixture.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=["desktop", "server"])
    parser.add_argument("--seconds", type=int, default=90)
    args = parser.parse_args()
    if args.seconds < 30:
        parser.error("Use at least 30 seconds for warmup and repeated samples")
    guard()
    if args.scenario == "desktop":
        desktop(args.seconds)
    else:
        asyncio.run(server(args.seconds))
