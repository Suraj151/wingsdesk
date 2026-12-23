"""Somebody new adds a local model on the Agents page: every way in, wrong inputs, Test, Add, Start, a question in the
chat, Stop, Remove. With a new start of the page and of the app, in six themes and in a narrow window.

Its own copy of the app and a stand-in for the model: no settings of the owner are touched, no real agent starts."""
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import live_harness
from layout_matrix import AUDIT, THEMES
from page_tools import api, check, click, finish, key, ready, says, settled, soon, write

SHOTS = os.environ.get("WD_SHOTS")
mode, asked = dict(now="works"), []
os.environ["WD_TEST_KEY"] = "right-key"


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def say(self, code, body):
        out = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        if mode["now"] == "key" and self.headers.get("Authorization") != "Bearer right-key":
            return self.say(401, dict(error="raw-error-text"))
        self.say(200, dict(data=[dict(id="llama3.2:latest"), dict(id="tiny")])) if self.path == "/v1/models" else self.say(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        asked.append(body)
        if mode["now"] == "slow":
            time.sleep(20)
        if self.path != "/v1/chat/completions" or body["model"] not in ("llama3.2", "tiny"):
            return self.say(404, dict(error=dict(message="raw-error-text")))
        self.say(200, dict(choices=[dict(message=dict(content="Hello from your model"))]))


def shot(room, name):
    if SHOTS:
        import base64
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        (Path(SHOTS) / f"{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot")["data"]))


def serve(port=0):
    web = ThreadingHTTPServer(("127.0.0.1", port), Model)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    return web


def left(folder):
    """Models of this test that still run."""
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
    local = copy / "config.local.toml"
    local.write_text("# my own note\n[agents.handmade]\ntype = \"api\"\nbase_url = \"http://localhost:1/v1\"\nmodel = \"x\"\n")
    web = serve()
    port = web.server_port
    with live_harness.LiveRoom() as room:
        try:
            ready(room)
            js = room.js
            value = lambda name: js(f"document.querySelector('#agent-add [name={name}]').value")
            result = "document.querySelector('.add-agent-result').textContent"
            is_open = "document.querySelector('#agent-overview').open && document.querySelector('#agent-add').checkVisibility({visibilityProperty: true})"
            row = "#ov-models [data-name=my-model]"

            def fill(name, text):
                click(room, f"#agent-add [name={name}]")
                write(room, text, over=True)

            def test(words, what, seconds=8):
                click(room, "#agent-add button", "Test")
                soon(room, f"{result}.includes({json.dumps(words)})", what, seconds)
                check("no raw error in it", "raw-error" not in js(result) and "Error" not in js(result), js(result))

            # --- Ways in and out ---
            click(room, "#overview-toggle")
            soon(room, "document.querySelector('#ov-add').checkVisibility({visibilityProperty: true})", "Agents has the button Add agent")
            check("Tools and Add agent tabs are visible", js("document.querySelector('#agent-tabs').checkVisibility({visibilityProperty: true})"))
            soon(room, "document.querySelector('#ov-models').innerText.includes('handmade')", "a model written by hand is listed")
            click(room, "#ov-add")
            soon(room, is_open + " && document.activeElement.name === 'name'", "it opens in the same page, the cursor is in Name")
            soon(room, "document.querySelectorAll('.add-agent-known .add-agent-row').length === 9", "the nine known agents are listed")
            check("each says whether it is installed", js("[...document.querySelectorAll('.add-agent-known .add-agent-row')].every(r => /Installed|Not installed/.test(r.textContent) && r.querySelector('p'))"))
            check("only Add is the main button", js("[...document.querySelectorAll('#agent-overview .review-main')].filter(b => b.checkVisibility({visibilityProperty: true})).map(b => b.textContent)") == ["Add"])
            shot(room, "add-agent")
            key(room, "Escape")
            soon(room, "!document.querySelector('#agent-overview').open", "Escape closes the page")
            js("document.querySelector('#overview-toggle').focus()")
            key(room, "Enter")
            soon(room, "document.querySelector('#ov-add').checkVisibility({visibilityProperty: true})", "with the keyboard: Agents opens, with nothing typed on its first page")
            js("document.querySelector('#ov-add').focus()")
            key(room, "Enter")
            soon(room, is_open, "Enter opens the form")
            click(room, "#agent-add button", "← Back to agents")
            soon(room, "!document.querySelector('#agent-add').checkVisibility({visibilityProperty: true}) && document.activeElement.id === 'ov-add'", "back, and the keyboard is where it was")
            click(room, "#ov-add")

            js("window.pywebview = {api: {start_agent_menu: async () => { window.menus = (window.menus || 0) + 1; }}}; window.dispatchEvent(new Event('pywebviewready'))")
            here = js("document.querySelectorAll('.add-agent-known button').length")
            check("desktop launch stays in the menu", here == 0)
            js("delete window.pywebview; window.dispatchEvent(new Event('pywebviewready'))")

            # --- Nothing typed is lost ---
            fill("name", "My model")
            check("it says how to call it", "@my-model" in js("document.querySelector('#agent-add-name').textContent"))
            click(room, ".add-agent-places button", "Ollama")
            check("Ollama fills the address", value("address") == "http://localhost:11434/v1")
            click(room, ".add-agent-places button", "LM Studio")
            check("LM Studio too", value("address") == "http://localhost:1234/v1")
            click(room, ".add-agent-places button", "llama.cpp")
            check("llama.cpp too", value("address") == "http://localhost:8080/v1")
            click(room, ".add-agent-places button", "Other")
            check("Other empties it and waits there", value("address") == "" and js("document.activeElement.name") == "address")
            write(room, "http://localhost:5/v1")
            click(room, "#agent-overview .page-close")
            soon(room, "!document.querySelector('#agent-overview').open", "the cross closes")
            click(room, "#settings-toggle")
            click(room, "#overview-toggle")
            soon(room, "document.querySelector('#ov-add').checkVisibility({visibilityProperty: true}) && !document.querySelector('#agent-add').checkVisibility({visibilityProperty: true})", "after Settings it opens with the agents")
            click(room, "#ov-add")
            soon(room, is_open, "and Add opens the form")
            check("with what was typed", [value("name"), value("address")] == ["My model", "http://localhost:5/v1"])
            js("ws.send(JSON.stringify({type: 'channel_create', name: 'second'}))")
            room.wait("channelList.includes('second')", "second channel")
            click(room, "[data-channel=second]")
            click(room, "#overview-toggle")
            soon(room, "document.querySelector('#ov-add').checkVisibility({visibilityProperty: true}) && !document.querySelector('#agent-add').checkVisibility({visibilityProperty: true})", "after another channel too")
            click(room, "#ov-add")
            soon(room, is_open + " && document.querySelector('#agent-add [name=name]').value === 'My model'", "and after another channel")
            click(room, "#agent-tab-tools")
            soon(room, "document.querySelector('#agent-tools').hidden === false && document.querySelector('#agent-tools button') !== null", "the tab Tools opens when its part is there")
            key(room, "ArrowLeft")
            soon(room, "document.querySelector('#ov-add').checkVisibility({visibilityProperty: true}) && !document.querySelector('#agent-add').checkVisibility({visibilityProperty: true})", "the arrow key leads back to the agents")
            click(room, "#ov-add")
            soon(room, is_open + " && document.querySelector('#agent-add [name=name]').value === 'My model'", "and the form still has what was typed")
            click(room, "#agent-add details summary")
            fill("key_env", "sk-real")
            room.call("Page.reload")
            settled(room)
            click(room, "#overview-toggle")
            soon(room, "document.querySelector('#ov-add').checkVisibility({visibilityProperty: true}) && !document.querySelector('#agent-add').checkVisibility({visibilityProperty: true})", "a new start of the page begins with the agents")
            click(room, "#ov-add")
            soon(room, is_open + " && document.querySelector('#agent-add [name=address]').value === 'http://localhost:5/v1'", "and after a new start of the page")
            check("a key is never kept by the page", "sk-real" not in js("JSON.stringify([{...sessionStorage}, {...localStorage}])") and value("key_env") == "")

            # --- Wrong inputs ---
            click(room, "#agent-add button", "Add")
            soon(room, result + ".includes('model’s name') && document.activeElement.name === 'model'", "without a model: it says so and goes there")
            fill("model", "llama3.2")
            for name, words in (("qwen", "already used"), ("Claude", "already used"), ("handmade", "already used"), ("a/b", "only the letters"), ("", "Write a name")):
                fill("name", name)
                key(room, "Enter")
                soon(room, f"{result}.includes({json.dumps(words)}) && document.activeElement.name === 'name'", f"name {name!r}: {words}")
            fill("name", "My model")
            fill("address", "localhost 1")
            key(room, "Enter")
            soon(room, result + ".includes('isn’t an address')", "a wrong address")
            fill("address", f"http://127.0.0.1:{port}/v1")
            js("document.querySelector('#agent-add details').open = true")
            fill("key_env", "sk-real")
            key(room, "Enter")
            soon(room, result + ".includes('never the key itself')", "a key instead of its name is refused")
            check("nothing was written", "sk-real" not in local.read_text() and "my-model" not in local.read_text())
            fill("key_env", "")

            # --- Test ---
            test("It works", "Test: it works")
            check("the names of its models can be chosen", js("[...document.querySelectorAll('#agent-add-models option')].map(o => o.value)") == ["llama3.2:latest", "tiny"])
            fill("model", "nothing")
            test("doesn’t have this model", "Test: wrong model, with the names it has")
            check("it names them", "tiny" in js(result))
            fill("model", "llama3.2")
            fill("address", f"http://127.0.0.1:{port}/wrong")
            test("isn’t a model", "Test: wrong address")
            fill("address", f"http://127.0.0.1:{port}/v1")
            mode["now"] = "key"
            test("asks for an access key", "Test: it needs a key")
            check("the box for it opens", js("document.querySelector('#agent-add details').open && document.activeElement.name === 'key_env'"))
            fill("key_env", "WD_TEST_KEY")
            test("It works", "Test: with the key")
            fill("key_env", "HOME")
            test("refused the access key", "Test: wrong key")
            fill("key_env", "WD_TEST_KEY")
            web.shutdown()
            web.server_close()
            test("Nothing answers", "Test: the model is off")
            mode["now"] = "works"
            web = serve(port)

            # --- Add, start, ask, stop ---
            shot(room, "add-agent-filled")
            js("document.querySelector('#agent-add [name=model]').focus()")
            key(room, "Enter")
            soon(room, f"document.querySelector('{row}')?.textContent.includes('Not running')", "Enter adds it; it is listed")
            says(room, "My model is added", "and the page says what comes next")
            saved = tomllib.loads(local.read_text())["agents"]
            check("the file has it, with the note that was there", local.read_text().startswith("# my own note") and "handmade" in saved and saved["my-model"]["api_key_env"] == "WD_TEST_KEY", saved)
            check("and never the key", "right-key" not in local.read_text())
            soon(room, f"document.activeElement === document.querySelector('{row} button')", "the keyboard is on Start")
            key(room, "Enter")
            soon(room, f"document.querySelector('{row}').textContent.includes('Running')", "Start, without a terminal", 20)
            check("one process", len(left(room.tmp)) == 1, left(room.tmp))
            shot(room, "model-running")
            check("a second start is refused", "already running" in api(room, "/api/local-models/my-model/start", {}).get("error", ""))
            key(room, "Escape")
            soon(room, "document.body.innerText.includes('My model')", "the chat shows it")

            def ask(text, count):
                click(room, "#input")
                write(room, text)
                key(room, "Enter")
                soon(room, f"[...document.querySelectorAll('#messages .message')].filter(m => m.textContent.includes('Hello from your model')).length >= {count}", f"it answers: {text}", 15)

            ask("@my-model hello", 1)

            # --- The app starts again: the model goes on ---
            args = room.server.args
            same = [int(args[args.index(flag) + 1]) for flag in ("--port", "--mcp-http-port", "--mcp-sse-port")]
            live_harness.free_port = lambda: same.pop(0)  # the app keeps its ports
            room.restart_server()
            ready(room)
            click(room, "#overview-toggle")
            soon(room, f"document.querySelector('{row}')?.textContent.includes('Running')", "after a new start of the app it still runs", 15)
            key(room, "Escape")
            click(room, "[data-channel=second]")
            ask("@my-model again", 1)
            click(room, "#overview-toggle")
            mode["now"] = "slow"
            js("ws.send(JSON.stringify({type: 'message', text: '@my-model take long', sender: 'user', channel: 'second'}))")
            before = len(asked)
            end = time.time() + 8
            while len(asked) == before and time.time() < end:
                time.sleep(.1)
            click(room, row + " button", "Stop")
            soon(room, f"document.querySelector('{row}').textContent.includes('Not running')", "Stop, also in the middle of an answer", 10)
            time.sleep(.5)
            check("its process has ended", not left(room.tmp), left(room.tmp))
            mode["now"] = "works"
            click(room, row + " button", "Start")
            soon(room, f"document.querySelector('{row}').textContent.includes('Running')", "it starts again", 20)
            check("under the same name", js(f"document.querySelector('{row} p').textContent").startswith("@my-model ·"), js(f"document.querySelector('{row} p').textContent"))

            # --- Looks ---
            js(AUDIT)
            for what in ("list", "form"):
                if what == "form":
                    click(room, "#ov-add")
                    click(room, "#agent-add button", "Add")
                    soon(room, result + " !== ''", "an error to look at")
                for theme in THEMES:
                    js(f"document.documentElement.dataset.theme = '{theme}'")
                    time.sleep(.35)
                    bad = js("__contrast('#agent-overview')")
                    check(f"{what}, {theme}: readable", not bad, bad)
                    if what == "form":
                        shot(room, f"theme-{theme}")
                js("document.documentElement.dataset.theme = 'default'")
                for width in (320, 375, 760, 1280):
                    room.resize(width, 740)
                    time.sleep(.3)
                    shot(room, f"{what}-{width}")
                    bad = js("__audit('#agents-page')")
                    check(f"{what}, {width} wide: nothing is cut off", not bad, bad)
                    wide = js("[...document.querySelectorAll('#agents-page .tool-body')].filter(b => b.scrollWidth > b.clientWidth).map(b => [b.id, b.scrollWidth, b.clientWidth, [...b.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > b.getBoundingClientRect().left + b.clientWidth).map(e => e.className || e.tagName).slice(0, 6)])")
                    check(f"{what}, {width} wide: no scrolling sideways", not wide, wide)
            room.resize(1280, 800)
            check("buttons of one row stand level", js("(b => b.length === 2 && Math.abs(b[0].top - b[1].top) < 1 && Math.abs(b[0].height - b[1].height) < 1)([...document.querySelectorAll('.add-agent-form .add-agent-buttons button')].map(b => b.getBoundingClientRect()))"))
            click(room, "#agent-add button", "← Back to agents")

            # --- Remove ---
            click(room, row + " button", "Remove…")
            soon(room, "document.querySelector('#ask-once')?.textContent.includes('stopped first')", "Remove asks once")
            key(room, "Escape")
            time.sleep(.3)
            check("Escape keeps it", js(f"!!document.querySelector('{row}') && document.querySelector('#agent-overview').open") and "my-model" in local.read_text())
            click(room, row + " button", "Remove…")
            click(room, "#ask-once button", "Remove")
            soon(room, f"!document.querySelector('{row}')", "removed", 15)
            check("the file is as before", local.read_text().strip() == "# my own note\n[agents.handmade]\ntype = \"api\"\nbase_url = \"http://localhost:1/v1\"\nmodel = \"x\"", local.read_text())
            time.sleep(.5)
            check("and nothing runs", not left(room.tmp), left(room.tmp))

            # --- A damaged file ---
            local.write_text("[oops\n")
            click(room, "#ov-add")
            soon(room, "document.querySelector('.add-agent-form .shared-error').textContent.includes('mistake')", "a damaged settings file is explained")
            for name, text in (("name", "Other one"), ("address", "http://localhost:1/v1"), ("model", "m")):
                fill(name, text)
            key(room, "Enter")
            soon(room, result + ".includes('mistake')", "Add says it too")
            check("and the file is left alone", local.read_text() == "[oops\n")
            check("no page errors", js("window.__errors || []") == [])
            if (room.tmp / "server.err").read_text().count("Traceback"):
                check("no server errors", False, (room.tmp / "server.err").read_text()[-1500:])
        finally:
            for pid in left(room.tmp):
                os.kill(pid, signal.SIGKILL)
    web.shutdown()
finish("add_agent")
