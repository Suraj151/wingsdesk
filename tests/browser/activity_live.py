"""End-to-end check of the activity bar against the real server (no mocks).

Starts run.py on spare ports with an empty temporary data dir, registers a synthetic "claude" agent, sends a
message mentioning it from the page, then reports activity through the real heartbeat endpoint and checks the bar.
Run with the desktop Python and Chrome:  ../../.tools/desktop-qt/bin/python activity_live.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def post(url, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with urlopen(Request(url, json.dumps(body).encode(), headers), timeout=10) as r:
        return json.load(r)


def main():
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise SystemExit("Install Chrome or Chromium to run this test")
    port, http_port, sse_port = free_port(), free_port(), free_port()
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as profile:
        data = Path(tmp) / "data"
        data.mkdir()
        # The server writes its desktop key under HOME: keep it in the temp dir, never the user's state.
        home = Path(tmp) / "home"
        home.mkdir()
        env = dict(os.environ, WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off", HOME=str(home),  # its own group, as live_harness
                   WINGSDESK_NEARBY_GROUP=os.environ.get("WINGSDESK_NEARBY_GROUP") or "test-" + os.urandom(6).hex())
        server = subprocess.Popen([sys.executable, "run.py", "--port", str(port), "--mcp-http-port", str(http_port),
                                   "--mcp-sse-port", str(sse_port), "--data-dir", str(data),
                                   "--upload-dir", str(Path(tmp) / "uploads")],
                                  cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc = None
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(150):
                try:
                    urlopen(base + "/", timeout=1).read()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError("server exited")
                    time.sleep(.2)
            proc = subprocess.Popen([chrome, "--headless", "--mute-audio", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                                     "--no-first-run", "about:blank"], stderr=subprocess.DEVNULL)
            port_file = Path(profile) / "DevToolsActivePort"
            # Chrome writes the file in two steps: the port and then its path. Read it only once both lines are there.
            for _ in range(300):
                if port_file.exists() and len(port_file.read_text().splitlines()) >= 2:
                    break
                time.sleep(.1)
            dport = int(port_file.read_text().splitlines()[0])
            with urlopen(f"http://127.0.0.1:{dport}/json/list", timeout=5) as r:
                page = next(t for t in json.load(r) if t["type"] == "page")
            with connect(page["webSocketDebuggerUrl"]) as ws:
                seq = 0

                def call(method, **params):
                    nonlocal seq
                    seq += 1
                    ws.send(json.dumps(dict(id=seq, method=method, params=params)))
                    while True:
                        r = json.loads(ws.recv(timeout=15))
                        if r.get("id") == seq:
                            return r["result"]

                def js(expr):
                    r = call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
                    assert "exceptionDetails" not in r, r
                    return r["result"].get("value")

                def wait(expr, what):
                    for _ in range(200):
                        if js(expr):
                            return
                        time.sleep(.05)
                    raise AssertionError(what + ": " + expr + " | " + str(js("JSON.stringify({u: location.href, a: !!window.Activity, ws: typeof ws !== 'undefined' && ws ? ws.readyState : null, t: document.title, b: document.body?.innerText.slice(0, 200)})")))

                call("Page.enable")
                call("Network.enable")
                # Act as the desktop shell for this throwaway server, with the key it just wrote.
                key = (home / ".local" / "state" / "wingsdesk" / f"desktop-{port}.key").read_text().strip()
                call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
                call("Page.navigate", url=base + "/")
                wait("!!window.Activity && typeof ws !== 'undefined' && ws && ws.readyState === 1", "page connected")
                from live_harness import register_agent
                reg = register_agent(home, port, {"base": "claude"})
                name, token = reg["name"], reg["token"]
                post(base + f"/api/heartbeat/{name}", {"active": False}, token)
                wait(f"!!document.querySelector('#status-{name}')", "agent pill")

                # User mentions the agent: the server queues the trigger and the bar shows it.
                js(f"document.querySelector('#input').value = '@{name} run the tests'; sendMessage()")
                wait(f"document.querySelector('.activity-chip[data-agent=\"{name}\"]')?.dataset.activity === 'queued'",
                     "queued chip")
                assert js("document.querySelector('.activity-chip').classList.contains('pinned')")

                # Real heartbeat with a tool verb.
                post(base + f"/api/heartbeat/{name}", {"active": True, "detail": "tool:command"}, token)
                wait(f"document.querySelector('.activity-chip[data-agent=\"{name}\"] .activity-what')?.textContent"
                     " === 'Running a command'", "tool chip")

                # A reload receives the snapshot.
                call("Page.reload")
                wait(f"document.querySelector('.activity-chip[data-agent=\"{name}\"]')?.dataset.activity === 'tool:command'",
                     "snapshot after reload")

                # The agent replies in the channel: activity ends and the bar hides.
                post(base + "/api/send", {"sender": name, "text": "done", "channel": "general"}, token)
                wait("document.querySelector('#activity-bar').hidden", "bar cleared after reply")
                print("Activity bar end-to-end passed (queued, tool verb, reload snapshot, cleared on reply)", flush=True)
        finally:
            if proc:
                proc.terminate()
                proc.wait(timeout=10)
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    main()
