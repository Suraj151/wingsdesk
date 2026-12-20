"""The app closes and opens again while a local model runs: idle, in the middle of an answer, and with a request still
open. The server stops in time, the model is there again with its answer, and no process is left over."""
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import live_harness
from page_tools import api, check, finish, ready, soon

answer, calls = dict(text="one", wait=0), []


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        text, wait = answer["text"], answer["wait"]
        self.rfile.read(int(self.headers["Content-Length"]))
        calls.append(text)
        time.sleep(wait)
        out = json.dumps(dict(data=[], choices=[dict(message=dict(content=text))])).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        except OSError:
            pass

    def do_GET(self):
        self.send_error(404)


def running(folder):
    found = []
    for p in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            line = p.read_bytes().split(b"\0")
        except OSError:
            continue
        if b"wingsdesk.agents.wrapper_api" in line and any(str(folder).encode() in part for part in line):
            found.append(int(p.parent.name))
    return found


with tempfile.TemporaryDirectory() as folder:
    copy = Path(folder) / "app"
    shutil.copytree(live_harness.ROOT, copy, ignore=shutil.ignore_patterns(
        ".git", ".tools", ".venv", "data", "uploads", "tests", "docs", "qa", "__pycache__", "config.local.toml*"))
    live_harness.ROOT = copy
    web = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{web.server_port}/v1"
    with live_harness.LiveRoom() as room:
        try:
            ready(room)
            args = room.server.args
            ports = [int(args[args.index(flag) + 1]) for flag in ("--port", "--mcp-http-port", "--mcp-sse-port")]

            def restart(what):
                """As the app does it: the same ports again."""
                room.call("Page.navigate", url="about:blank")
                start = time.time()
                room.server.terminate()
                try:
                    room.server.wait(8)  # the window's own limit, see Server.close in desktop/main.py
                except subprocess.TimeoutExpired:
                    room.server.kill()
                    room.server.wait()
                check(f"{what}: the server stops by itself in time", time.time() - start < 6, f"{time.time() - start:.1f} s")
                same = list(ports)
                live_harness.free_port = lambda: same.pop(0)
                secret = room._start_server()
                room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": secret})
                ready(room)
                soon(room, "Object.keys(agentConfig).join() === 'my-model'", f"{what}: the model is there again, once, under its name", 15)
                check(f"{what}: still one process", len(running(room.tmp)) == 1, running(room.tmp))

            def say(text):
                room.js("ws.send(JSON.stringify({type: 'message', sender: 'user', channel: 'general', text: " + json.dumps("@my-model " + text) + "}))")

            def said(text, what):
                soon(room, f"[...document.querySelectorAll('#messages .message')].filter(m => m.textContent.includes({json.dumps(text)})).length === 1", what, 15)

            check("added", api(room, "/api/local-models", dict(name="My model", address=base, model="m")).get("name") == "my-model")
            check("started", api(room, "/api/local-models/my-model/start", {}).get("name") == "my-model")
            answer.update(text="first answer")
            say("hello")
            said("first answer", "it answers")
            restart("idle")
            answer.update(text="second answer")
            say("and now?")
            said("second answer", "idle: it answers again")

            answer.update(text="long answer", wait=6)
            say("take your time")
            end = time.time() + 8
            while "long answer" not in calls and time.time() < end:
                time.sleep(.05)
            restart("in the middle of an answer")
            said("long answer", "in the middle of an answer: the answer still comes, once")

            # A test of a slow model is still waiting, and a program has sent only half of its request.
            answer.update(text="never", wait=30)
            room.js("fetch('/api/local-models/test', {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: "
                    + json.dumps(json.dumps(dict(address=base, model="m"))) + "}); 1")
            half = socket.create_connection(("127.0.0.1", ports[0]))
            half.sendall(f"POST /api/local-models HTTP/1.1\r\nHost: 127.0.0.1:{ports[0]}\r\nX-Session-Token: {room.js('SESSION_TOKEN')}\r\nContent-Length: 99\r\n\r\n{{".encode())
            end = time.time() + 8
            while "never" not in calls and time.time() < end:
                time.sleep(.05)
            restart("with requests still open")
            half.close()
            answer.update(text="last answer", wait=0)
            say("still well?")
            said("last answer", "with requests still open: it answers again")

            check("stopped from the new app", api(room, "/api/local-models/my-model/stop", {}).get("ok") is True)
            time.sleep(.5)
            check("no process is left over", not running(room.tmp), running(room.tmp))
            check("stopped is not started by the next restart", api(room, "/api/local-models")["models"][0]["running"] == [])
        finally:
            for pid in running(room.tmp):
                os.kill(pid, signal.SIGKILL)
    web.shutdown()
finish("model_restart")
