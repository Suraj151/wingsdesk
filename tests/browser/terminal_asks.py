"""From the terminal to the page: the real server and the real wrapper with a small stand-in for Claude and Codex, in a tmux
server of its own. It shows every recorded question, from the first second, with no pairing, hook or telemetry.

Run: ../../.tools/desktop-qt/bin/python terminal_asks.py [folder for pictures]
"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from live_harness import ROOT, LiveRoom

sys.path.insert(0, str(ROOT))
from tests.test_terminal_asks import BRANCH, EXPECTED, SCREENS  # noqa: E402

AGENT = """#!%s
import os, select, sys, termios, tty
if sys.argv[1:2] in (["mcp"], ["--help"], ["--version"]): sys.exit(0)
here = os.path.dirname(os.path.abspath(__file__)); name = os.path.basename(__file__); shown = None
tty.setcbreak(0)
while True:
    with open(f"{here}/{name}.screen", encoding="utf-8") as f: now = f.read()
    if now == "EXIT":
        print("Error: the settings are damaged", flush=True); sys.exit(3)
    if now != shown:
        shown = now
        sys.stdout.write("\\x1b[2J\\x1b[H" + now.rstrip("\\n").replace("\\n", "\\r\\n")); sys.stdout.flush()
    if select.select([0], [], [], .1)[0]:
        with open(f"{here}/{name}.keys", "ab") as f: f.write(os.read(0, 4096))
"""
# The wrapper takes the programs the installer found (.tools/desktop-paths.json, shared with the installed app) before
# PATH. Here the stand-ins must win, whatever is installed on this computer: only tmux is taken from there.
STAND_INS = """import os, runpy, sys
from wingsdesk.server import config
found = config.desktop_tools
def tools():
    kept = {k: v for k, v in found().items() if k == "tmux"}
    os.environ["PATH"] = os.environ["WD_STAND_INS"] + os.pathsep + os.environ["PATH"]
    return kept
config.desktop_tools = tools
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
BOX = "document.getElementById('terminal-questions')"
UNKNOWN = "Codex\n\n  Pick a flavour for this terminal\n  > vanilla\n    chocolate\n\n  Signed in as me@example.com\n"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def picture(room, folder, name):
    if folder:
        Path(folder, name + ".png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


def main(pictures=None):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name in ("bin", "tmux", "project"):
            (tmp / name).mkdir()
        for var in ("TMUX", "TMUX_PANE"):
            os.environ.pop(var, None)
        os.environ.update(TMUX_TMPDIR=str(tmp / "tmux"), WINGSDESK_WORKSPACE=str(tmp / "project"), PATH=f"{tmp / 'bin'}:{os.environ['PATH']}")

        def show(name, screen):
            part = tmp / "bin" / (name + ".part")
            part.write_text(screen, "utf-8")
            part.replace(tmp / "bin" / (name + ".screen"))

        for name in ("claude", "codex"):
            (tmp / "bin" / name).write_text(AGENT % sys.executable)
            (tmp / "bin" / name).chmod(0o755)
        wrappers = {}
        with LiveRoom() as room:
            def start(name):
                args = [sys.executable, "-c", STAND_INS, str(ROOT / "wrapper.py"), name, "--desktop-session", "new", "--port", room.base.rsplit(":", 1)[1],
                        "--mcp-http-port", room.mcp_url.split(":")[2].split("/")[0], "--data-dir", str(room.tmp / "data"), "--background"]
                wrappers[name] = subprocess.Popen(args, cwd=ROOT, env=dict(os.environ, HOME=str(room.home), TERM="xterm-256color", WD_STAND_INS=str(tmp / "bin")),
                                                  stdin=subprocess.DEVNULL, stdout=open(tmp / f"{name}.log", "w"), stderr=subprocess.STDOUT)

            def text():
                return room.js(f"{BOX}.hidden ? '' : {BOX}.innerText")

            def says(words, limit=12):
                began = time.monotonic()
                while time.monotonic() - began < limit:
                    if words in text():
                        return time.monotonic() - began
                    time.sleep(.1)
                raise AssertionError(f"{words!r} is not in the chat after {limit} s: {text()!r} "
                                     + room.js("fetch('/api/overview', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.text())")[:1500]
                                     + (tmp / "codex.log").read_text()[-600:])

            def quiet():
                room.wait(f"{BOX}.hidden", "nothing is asked any more", 240)

            try:
                room.open_page()
                room.js("window.opened = []; window.pywebview = {api: {open_terminal: async name => { opened.push(name); return true; }}}; true")
                show("codex", SCREENS["codex-trust"])
                show("claude", SCREENS["claude-nologin"])
                start("codex")
                took = says("Codex asks whether it may trust this folder.", 25)
                check(f"Codex's first question is in the chat {took:.1f} s after its start", True)
                start("claude")
                says("Claude needs you to sign in.", 25)
                check("Claude's expired sign-in is in the chat before anything was asked", True)
                room.js(f"[...{BOX}.querySelectorAll('button:not(.notice-close)')].forEach(b => b.click()), true")
                room.wait("opened.sort().join() === 'claude,codex'", "each button opens the terminal of its agent")
                for theme in ("dark", "light"):
                    room.js(f"document.documentElement.dataset.theme = '{theme}'")
                    for width, height in ((1280, 800), (360, 740)):
                        room.resize(width, height)
                        check(f"it fits, {theme}, {width} px", room.js(f"{BOX}.scrollWidth <= {BOX}.clientWidth && {BOX}.getClientRects().length > 0"))
                        picture(room, pictures, f"start-{theme}-{width}")
                room.resize(1280, 800)

                room.js("document.querySelector('#input').value = '@codex hello'; void sendMessage()")
                time.sleep(4)
                keys = tmp / "bin" / "codex.keys"
                check("a message is not typed into the question", not keys.exists(), keys.exists() and keys.read_bytes())
                show("codex", SCREENS["codex-ready"])
                until = time.monotonic() + 15
                while not (keys.exists() and b"\n" in keys.read_bytes().replace(b"\r", b"\n")) and time.monotonic() < until:
                    time.sleep(.2)
                check("it arrives once the question is answered", keys.exists() and b"#general | Private." in keys.read_bytes() and b"chat_read" in keys.read_bytes(), keys.exists() and keys.read_bytes())

                show("claude", SCREENS["claude-ready"])
                quiet()
                show("claude", BRANCH)
                time.sleep(9)  # longer than the still-screen fallback and an overview refresh
                check("account switch leaves chat quiet", room.js(f"{BOX}.hidden"), text())
                picture(room, pictures, "account-ready")
                slowest = 0
                for name, (state, words) in EXPECTED.items():
                    agent = name.split("-")[0]
                    if state == "idle":
                        continue
                    show(agent, SCREENS[name])
                    slowest = max(slowest, says(f"{agent.capitalize()} " + (words if words and words[0].islower() and state == "question" else ""), 12))
                    if words:
                        says(words.split("http")[0].strip()[:60], 5)
                    check(name, room.js(f"{BOX}.querySelectorAll('button:not(.notice-close)').length") == 1)
                    show(agent, SCREENS[agent + "-ready"])
                    quiet()
                check(f"the slowest came after {slowest:.1f} s", slowest < 9)

                show("codex", UNKNOWN)
                took = says("Codex is waiting for something in its terminal.", 20)
                check(f"an unknown question after {took:.1f} s, with its last lines", "Pick a flavour" in text() and "example.com" not in text(), text())
                room.js("window.AgentsPanel.focus('codex')")
                room.wait("document.querySelector('.ov-agent .ov-alert')?.innerText.includes('Pick a flavour')", "the agent's card says it too")
                for theme in ("dark", "light"):
                    room.js(f"document.documentElement.dataset.theme = '{theme}'")
                    for width, height in ((1280, 800), (360, 740)):
                        room.resize(width, height)
                        room.js("document.querySelector('.ov-agent .ov-alert').scrollIntoView({block: 'center'})")
                        picture(room, pictures, f"card-{theme}-{width}")
                        room.js("document.querySelector('#agent-overview').close()")
                        time.sleep(.3)
                        picture(room, pictures, f"unknown-{theme}-{width}")
                        room.js("window.AgentsPanel.focus('codex')")
                        room.wait("!!document.querySelector('.ov-agent .ov-alert')", "the card")
                room.js("document.querySelector('#agent-overview').close()")
                room.resize(1280, 800)
                show("codex", SCREENS["codex-ready"])
                quiet()

                long = SCREENS["claude-ready"].replace("────", '● It shows "Trust this folder?"\n  ❯ 1. Yes\n    2. No\n  enter to confirm · esc to cancel\n\n────', 1)
                show("claude", long)
                time.sleep(12)
                check("words quoted in an answer raise nothing", text() == "", text())

                show("codex", "EXIT")
                room.js("true")
                subprocess.run(["tmux", "kill-session", "-t", "=wingsdesk-codex"], env=os.environ, capture_output=True)
                room.wait("document.querySelector('#messages').innerText.includes('Codex closed twice right after it started')", "a crash at the start is told", 900)
                check("a crash at the start is told", True)
            finally:
                for process in wrappers.values():
                    process.terminate()
                subprocess.run(["tmux", "kill-server"], env=os.environ, capture_output=True)
    print("terminal_asks: all passed")


if __name__ == "__main__":
    main(*sys.argv[1:])
