# WingsDesk memory checks

Run from the repository root with the desktop Python environment on Linux.
Use a quiet machine for performance comparisons. Run the same commands while
other work is active to check responsiveness under contention. The tests use
temporary rooms and synthetic messages. No active room credentials are needed.

```sh
nice -n 15 .tools/desktop-qt/bin/python -B qa/memory_stress.py server --seconds 240
nice -n 15 .tools/desktop-qt/bin/python -B qa/memory_stress.py desktop --seconds 90
nice -n 15 .tools/desktop-qt/bin/python -B qa/team_memory.py
(cd tests && PYTHONPATH=.. WINGSDESK_TEST_TRAY_CYCLES=1 nice -n 15 ../.tools/desktop-qt/bin/python -B -m unittest test_desktop_integration.RealGui.test_tray_cycles test_team_bridge_stress test_page_writer test_history_delivery)
```

For long runs set `--seconds 7200` on the server or desktop command. The
sampler exits early below 1.5 GiB of available host memory. A stopped run is
incomplete. The desktop scenario uses offscreen Qt and a fake room. It exercises
tray updates and the native bridge, without rendering the full live chat page.
Run the separate browser tests for that workload.

## What the numbers mean

- The server exercises the real WebSocket handler with simulated transports.
  Each cycle replays 120 saved messages to 12 pages, broadcasts 100 messages
  of 8 or 64 KiB, cancels one blocked writer and checks all 1,100 remaining
  deliveries in order. A weak-reference check after collection catches retained
  pages. Any unexpected pending task fails the run. Do not replace the stubs
  with call-recording mocks, which retain arguments and distort the slope.
- Python allocation snapshots show retained Python objects after collection.
  Linux RSS includes shared libraries in every process. PSS apportions shared
  pages between processes. Compare desktop process-tree PSS alongside RSS,
  proportional swap, thread counts and open descriptors. A stable heap with
  increasing PSS merits checking native allocations. Shared library activity
  can also move PSS without a leak.
- The team host runs one warm-up wave and ten measured waves of 12 members.
  Each advertises agents, then leaves or is revoked. No active grants may remain.
  The separate bridge tests cover saturated HTTP pools and cancelled long polls.
- Initial investigation thresholds are 512 KiB retained Python heap, 16 MiB
  server PSS and 32 MiB desktop PSS after warm-up. They are regression alarms,
  not proof that smaller leaks cannot exist. Repeat a failure with the same
  duration and inspect the top allocation differences before changing limits.
