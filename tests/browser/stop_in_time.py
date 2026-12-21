"""Closing the app while a request is still open: the server stops in time instead of waiting for it without end."""
import socket
import time

from live_harness import LiveRoom
from page_tools import check, finish, ready

with LiveRoom() as room:
    ready(room)
    half = socket.create_connection(("127.0.0.1", int(room.js("location.port"))), timeout=5)
    half.sendall(b"POST /api/schedules HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Session-Token: " + room.js("SESSION_TOKEN").encode()
                 + b"\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{")
    time.sleep(1)
    start = time.monotonic()
    room.server.terminate()
    room.server.wait(timeout=20)
    took = time.monotonic() - start
    half.close()
    check("the server stops within the 8 seconds the window waits", took < 7, took)
    print(f"stopped after {took:.1f} s")
finish("stop_in_time")
