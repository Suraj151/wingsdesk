"""The Profile section of an agent's card in Agents. Run python tests/browser/agent_profile.py (Chrome, websockets).

A private loopback fixture (tests/browser/overview.py) serves the page; no live WingsDesk, agent or chat is needed.
Checks: read-only fields in their own frames, a measure without data is never shown, a missing profile shows no
section, the open state survives the next poll, nothing overflows at desktop and phone widths."""
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from websockets.sync.client import connect  # noqa: E402
import overview  # noqa: E402

PROFILE = {
    "kind": "codex", "model": "gpt-6", "capacity": 272000, "first_seen": 1_800_000_000, "last_seen": 1_800_003_600,
    "channels": ["general", "ops"], "active_share": {"mean": 0.92, "seconds": 11160},
    "reply5": {"mean": 0.75, "low": 0.45, "high": 0.93, "n": 6.0}, "reply30": None,
    "noting": {"mean": 0.333, "low": 0.025, "high": 0.776, "n": 1.0}, "reported_share": None, "rejections": None,
    "slips": [["decision:655", 2.0], ["tool:this task works only in #…", 1.0]],
    "kinds": {"ui": {"mean": 0.125, "low": 0.017, "high": 0.316, "n": 6.0},
              "test": {"mean": 0.917, "low": 0.81, "high": 0.99, "n": 10.0}},
    "latency": 130.0, "reply_chars": 640.0, "at_once": None, "errors_per_100": {"mean": 3.1, "n": 64.0},
    "retries": None, "restarts_per_day": None, "compactions": 4, "compaction_every": 2400,
    "pauses": None, "limit_until": None, "pastes_failed": None, "corrections": 2.0,
}


class Fixture(overview.Fixture):
    profile = PROFILE

    def do_GET(self):
        if urlsplit(self.path).path != "/api/overview":
            return super().do_GET()
        now = int(time.time())
        agents = [dict(name="codex", provider="codex", label="Codex", state="idle", updated=now, model="gpt-6",
                       permissions="read-only", children=[], profile=Fixture.profile),
                  dict(name="claude", provider="claude", label="Claude", state="idle", updated=now, children=[],
                       profile=None)]
        body = json.dumps({"agents": agents}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def exercise(ws, url):
    seq = 0

    def call(method, **params):
        nonlocal seq
        seq += 1
        ws.send(json.dumps(dict(id=seq, method=method, params=params)))
        while True:
            reply = json.loads(ws.recv(timeout=10))
            if reply.get("id") == seq:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def js(expr):
        response = call("Runtime.evaluate", expression=expr, returnByValue=True)
        if "exceptionDetails" in response:
            raise AssertionError(response)
        return response["result"].get("value")

    def wait(expr):
        for _ in range(150):
            if js(expr):
                return
            time.sleep(.05)
        raise AssertionError(expr)

    card = "document.querySelector('#overview-list .ov-agent[data-agent=codex]')"
    for width, height in ((1280, 800), (375, 812)):
        call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 500)
        Fixture.profile = PROFILE
        call("Page.navigate", url=f"{url}/?desktop=1&width={width}")
        wait("!!document.querySelector('#overview-toggle') && !!window.AgentsPanel")
        js("window.AgentsPanel.refresh(true); document.querySelector('#overview-toggle').click()")
        wait(f"!!{card}?.querySelector('.ov-profile')")
        summary = js(f"{card}.querySelector('.ov-profile summary').textContent")
        fields = js(f"Array.from({card}.querySelectorAll('.ov-field'), f => [f.querySelector('dt').textContent, "
                    "f.querySelector('dd').textContent, f.querySelector('small')?.textContent || ''])")
        labels = [f[0] for f in fields]
        assert summary == f"Profile · {len(fields)} measures", summary
        assert ["Kind and model", "codex · gpt-6"] == fields[0][:2], fields[0]
        assert "Answers a mention within 30 min" not in labels and "Retries after an error" not in labels, labels
        assert ["Answers a mention within 5 min", "75%", "90%: 45%–93% · n 6"] in fields, fields
        assert ["Done well: ui work", "13% · needs care", "90%: 2%–32% · n 6"] in fields, fields
        assert ["Done well: test work", "92% · strong", "90%: 81%–99% · n 10"] in fields, fields
        assert any(f[0] == "Slips most on" and f[1].startswith("decision [655] (2×); tool error: ") for f in fields), fields
        assert ["Compactions", "4", "about every 40 min"] in fields, fields
        # Read-only: no input, button or link inside.
        assert js(f"{card}.querySelector('.ov-profile').querySelectorAll('input,button,select,a,textarea').length") == 0
        # One frame per field, nothing overflowing its frame or the card.
        assert js(f"""Array.from({card}.querySelectorAll('.ov-field')).every(f => {{
            const s = getComputedStyle(f); return s.borderTopStyle === 'solid' && f.scrollWidth <= f.clientWidth + 1; }})""")
        # Closed until opened, and stays open across the next poll.
        assert js(f"{card}.querySelector('.ov-profile').open") is False
        js(f"{card}.querySelector('.ov-profile summary').click()")
        assert js(f"{card}.querySelector('.ov-profile').open")
        js("window.AgentsPanel.refresh(true)")
        time.sleep(.4)
        assert js(f"{card}.querySelector('.ov-profile').open"), "open state lost on refresh"
        assert js(f"(() => {{const r = {card}.querySelector('.ov-profile').getBoundingClientRect(); return r.width > 0 && r.right <= innerWidth + 1}})()")
        # No data at all: no section, no empty labels.
        Fixture.profile = {"kind": "", "model": "", "channels": [], "kinds": {}, "slips": [], "compactions": 0}
        js("window.AgentsPanel.refresh(true)")
        wait(f"!{card}?.querySelector('.ov-profile')")
        print(f"Agent profile section passed at {width}x{height}: {len(fields)} measures", flush=True)


def main():
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise SystemExit("Install Chrome or Chromium to run this smoke test")
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server, tempfile.TemporaryDirectory() as profile:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen([chrome, "--headless", "--mute-audio", "--remote-debugging-port=0",
                                 f"--user-data-dir={profile}", "--disable-background-networking",
                                 "--no-first-run", "about:blank"], stderr=subprocess.DEVNULL)
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            # Chrome writes the file in two steps: the port and then its path. Read it only once both lines are there.
            for _ in range(300):
                if port_file.exists() and len(port_file.read_text().splitlines()) >= 2:
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Chrome exited before DevTools was ready")
                time.sleep(.1)
            port = int(port_file.read_text().splitlines()[0])
            with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                page = next(t for t in json.load(response) if t["type"] == "page")
            with connect(page["webSocketDebuggerUrl"]) as ws:
                exercise(ws, f"http://127.0.0.1:{server.server_port}")
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    main()
