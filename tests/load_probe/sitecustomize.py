"""Only for tests/co_owner_load.py: the started app writes what it holds to $WD_PROBE at SIGUSR2, after a full collection.
Python loads one sitecustomize only, so this one also runs that of tests/loopback (no door to the network)."""
import gc
import json
import os
import signal
import sys
import threading
import tracemalloc

_loopback = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "loopback", "sitecustomize.py")
exec(compile(open(_loopback, encoding="utf-8").read(), _loopback, "exec"), {"__name__": "sitecustomize", "__file__": _loopback})

OUT = os.environ.get("WD_PROBE")
if OUT and any(a.endswith("run.py") for a in sys.orig_argv):
    TRACED = os.environ.get("WD_PROBE_PLAIN") != "1"  # the tracing takes memory itself: RSS is read in a run without it
    if TRACED:
        tracemalloc.start(1)

    def look(*_):
        import asyncio
        for _ in range(3):
            gc.collect()
        now, peak = tracemalloc.get_traced_memory()
        tasks = [t for t in gc.get_objects() if isinstance(t, asyncio.Task) and not t.done()]
        status = open("/proc/self/status").read()
        top = tracemalloc.take_snapshot().statistics("filename")[:25] if TRACED else []
        said = dict(traced=now, rss=int(status.split("VmRSS:")[1].split()[0]) * 1024, fds=len(os.listdir("/proc/self/fd")),
                    threads=threading.active_count(), tasks=len(tasks), objects=len(gc.get_objects()),
                    top={str(s.traceback[0].filename)[-60:]: s.size for s in top})
        temp = OUT + ".new"
        with open(temp, "w") as f:
            json.dump(said, f)
        os.replace(temp, OUT)
    signal.signal(signal.SIGUSR2, look)
