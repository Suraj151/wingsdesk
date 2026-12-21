"""Start the real desktop app invisibly as a second workspace and report which page it shows. Usage: <app folder>"""
import json, os, signal, socket, subprocess, sys, tempfile, time, pathlib, urllib.request
root = pathlib.Path(sys.argv[1]).resolve()
def free():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t); (t/"project").mkdir(); (t/"home").mkdir(); (t/"state").mkdir(mode=0o700); p = [free() for _ in range(4)]
    env = dict(os.environ, HOME=str(t/"home"), WINGSDESK_WORKSPACE=str(t/"project"), WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off", QT_QPA_PLATFORM="offscreen",
               QTWEBENGINE_REMOTE_DEBUGGING=str(p[3]), QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu", LIBGL_ALWAYS_SOFTWARE="1")
    for k in ("TMUX", "TMUX_PANE"): env.pop(k, None)
    a = subprocess.Popen([str(root/".tools/desktop-qt/bin/python"), "-B", str(root/"desktop.py"), "--data-dir", str(t/"state/data"), "--upload-dir", str(t/"state/uploads"),
        "--port", str(p[0]), "--mcp-http-port", str(p[1]), "--mcp-sse-port", str(p[2])], cwd=root, env=env, stdout=open(t/"out", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    ok = False; last = None
    try:
        for _ in range(50):
            time.sleep(.5)
            try:
                last = [(x["title"], x["url"][:60]) for x in json.load(urllib.request.urlopen(f"http://127.0.0.1:{p[3]}/json/list", timeout=2)) if x["type"] == "page"]
                ok = any(f":{p[0]}" in u for _, u in last)
            except OSError: pass
            if ok or a.poll() is not None: break
        print("CHAT LOADED" if ok else "STUCK", last, "exit", a.poll()); print((t/"out").read_text()[-900:])
    finally:
        # The desktop starts run.py in this test's private process group.
        # Closing only the Qt parent leaves all three server ports in use.
        try:
            os.killpg(a.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            a.wait(12)
        except subprocess.TimeoutExpired:
            os.killpg(a.pid, signal.SIGKILL)
            a.wait()
        for port in p:
            deadline = time.monotonic() + 5
            while True:
                with socket.socket() as sock:
                    sock.settimeout(.2)
                    if sock.connect_ex(("127.0.0.1", port)):
                        break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Test listener still active on {port}")
                time.sleep(.1)
    if not ok:
        raise SystemExit(1)
