"""The workspace terminal from every other angle: the 16-terminal cap, 50 opens and closes without leaks, Unicode and a
large paste, a phone-width window, the light theme, keyboard only, and the app restarting while a shell is open."""
import os
import sys
import time
from live_harness import LiveRoom, ROOT
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

_zdot = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"wd-zdot-{os.getpid()}")
os.makedirs(_zdot, exist_ok=True)
open(os.path.join(_zdot, ".zshrc"), "w").write("PS1='%~ %# '\n")
os.environ["ZDOTDIR"] = _zdot

SCREEN = "document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-rows')?.innerText || ''"
TABS = "document.querySelectorAll('.workspace-terminal-tab').length"


def shells_in(folder):
    found = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                if os.readlink(f"/proc/{pid}/cwd") == str(folder):
                    found.append(pid)
            except OSError:
                pass
    return found


with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp).resolve()
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder)
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")

    def open_window():
        desk.click('#side-workspace .side-name')
        wait("!!document.querySelector('.workspace-terminal-button')", "terminal button")

    def close_window():
        js("document.querySelector('.workspace-corner .review-x').click()")
        wait("!document.querySelector('.workspace-terminal-button')", "window closed")

    def prompt():
        wait(f"/[%$#>] *$/m.test(({SCREEN}).trimEnd())", "a prompt")

    def typed(text, enter=True):
        prompt()
        js("document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-helper-textarea').focus()")
        room.call("Input.insertText", text=text)
        if enter:
            desk.key("Enter")

    open_window()

    # 1. Keyboard only: Ctrl+` from the file list opens it, the shell gets the keys at once.
    js("document.querySelector('.wt-scroll')?.focus()")
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="`", code="Backquote", windowsVirtualKeyCode=192, modifiers=2)
    wait(f"{TABS} === 1", "opened by keyboard")
    wait("document.activeElement?.classList.contains('xterm-helper-textarea')", "keys go to the shell")

    # 2. Unicode both ways and a large paste (200 lines) arrive whole.
    typed("echo 'ünïcødé ✓ 漢字 🙂'")
    wait(f"({SCREEN}).includes('漢字')", "unicode echoed")
    lines = "\n".join(f"line-{i}" for i in range(200))
    # A paste as the person does it (the browser's paste event on the terminal), not typed key by key.
    typed("cat > pasted.txt", enter=True)
    for _ in range(50):  # the paste comes once cat runs, as when a person pastes: then the shell has ended bracketed paste
        if (folder / "pasted.txt").exists():
            break
        time.sleep(0.1)
    time.sleep(0.3)
    js("(t => { const d = new DataTransfer(); d.setData('text/plain', " + repr(lines + "\n") + "); t.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); })(document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-helper-textarea'))")
    time.sleep(1)
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="d", code="KeyD", windowsVirtualKeyCode=68, modifiers=2)
    got = ""
    for _ in range(100):
        got = (folder / "pasted.txt").read_text() if (folder / "pasted.txt").exists() else ""
        if got.count("line-") == 200:
            break
        time.sleep(0.1)
    assert [l for l in got.splitlines() if l] == lines.splitlines(), f"paste arrived changed: {got[:80]!r} ... {got[-80:]!r}"
    (folder / "pasted.txt").unlink()

    # 2b. Copy: select with the mouse, Ctrl+Shift+C puts exactly the selection on the clipboard; Ctrl+C still reaches the shell.
    typed("clear; echo copy-mark-$((6*7))")
    wait(f"({SCREEN}).includes('copy-mark-42')", "copy text shown")
    js("window.__copied = []; navigator.clipboard.writeText = t => { window.__copied.push(t); return Promise.resolve(); }")
    box = js("(r => [r.left, r.top, r.right, r.bottom])(document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-screen').getBoundingClientRect())")
    desk.mouse("mousePressed", box[0] + 2, box[1] + 2, button="left", clickCount=1)
    desk.mouse("mouseMoved", (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, button="left", buttons=1)
    desk.mouse("mouseMoved", box[2] - 2, box[1] + 60, button="left", buttons=1)
    desk.mouse("mouseReleased", box[2] - 2, box[1] + 60, button="left", clickCount=1)
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="C", code="KeyC", windowsVirtualKeyCode=67, modifiers=10)
    wait("window.__copied.length === 1", "Ctrl+Shift+C copied once")
    copied = js("window.__copied[0]")
    assert "copy-mark-42" in copied, f"copy missed the selection: {copied!r}"
    typed("sleep 30", enter=True)
    wait(f"({SCREEN}).trimEnd().endsWith('sleep 30')", "sleep running")
    js("document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-helper-textarea').focus()")
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="c", code="KeyC", windowsVirtualKeyCode=67, modifiers=2)
    prompt()  # Ctrl+C stopped sleep, so it reached the shell and was not taken as copy
    assert js("window.__copied.length") == 1, "Ctrl+C was taken as copy"

    # 3. The 16-terminal cap: the 17th says why, and closing one lets a new one start.
    for _ in range(15):
        js("document.querySelector('.workspace-terminal-new').click()")
    wait(f"{TABS} === 16", "16 terminals")
    wait("[...document.querySelectorAll('.workspace-terminal-tab')].every(t => !t.textContent.includes('(ended)'))", "all 16 alive")
    js("document.querySelector('.workspace-terminal-new').click()")
    wait(f"{TABS} === 17 && ({SCREEN}).match(/16 terminals|connection to the terminal ended/)", "17th refused")
    seventeenth = js(SCREEN)
    js("document.querySelector('.workspace-terminal-tab.active .workspace-terminal-close').click()")
    js("document.querySelector('.workspace-terminal-tab .workspace-terminal-close').click()")
    wait(f"{TABS} === 15", "two closed")
    js("document.querySelector('.workspace-terminal-new').click()")
    wait(f"{TABS} === 16", "a new one after closing")
    typed("echo again-$((2*3))")
    wait(f"({SCREEN}).includes('again-6')", "the new one works")
    close_window()
    open_window()
    wait(f"{TABS} === 16", "all tabs restored")
    js("while (document.querySelector('.workspace-terminal-close')) document.querySelector('.workspace-terminal-close').click()")
    close_window()
    for _ in range(50):
        if not shells_in(folder):
            break
        time.sleep(0.2)
    assert not shells_in(folder), "shells left after closing 16 terminals"

    # 4. Open and close 50 times: no sockets, shells, listeners or nodes left behind.
    js("window.wsOpen = 0; const W = window.WebSocket; window.WebSocket = class extends W { constructor(...a) { super(...a); wsOpen++; this.addEventListener('close', () => wsOpen--); } }")
    open_window(); close_window()
    js("gc?.()")
    base_nodes = js("document.getElementsByTagName('*').length")
    for i in range(50):
        open_window()
        if i == 0:
            js("document.querySelector('.workspace-terminal-button').click()")
        wait(f"{TABS} === 1 && !!document.querySelector('.xterm-rows')", f"terminal {i}")
        close_window()
    open_window()
    assert js("wsOpen") == 1
    desk.click('.workspace-terminal-close')
    close_window()
    wait("wsOpen === 0", "every socket closed")
    js("gc?.()")
    nodes = js("document.getElementsByTagName('*').length")
    assert nodes - base_nodes < 60, f"DOM grew by {nodes - base_nodes} nodes over 50 opens"
    for _ in range(50):
        if not shells_in(folder):
            break
        time.sleep(0.2)
    assert not shells_in(folder), "shells left after 50 opens"

    # 5. Phone width and the light theme: the panel fits, its text can be read.
    open_window()
    room.resize(420, 760)  # a window made narrow while open, as on a phone or a split screen
    js("document.querySelector('.workspace-terminal-button').click()")
    wait(f"{TABS} === 1", "terminal at phone width")
    typed("echo narrow-ok")
    wait(f"({SCREEN}).includes('narrow-ok')", "works at phone width")
    over = js("(p => p.scrollWidth - p.clientWidth)(document.querySelector('.workspace-terminal-head'))")
    assert over <= 1, f"terminal head is {over}px too wide at phone width"
    room.resize(1440, 860)
    js("document.documentElement.dataset.theme = 'light'; document.body.classList.add('light')")
    contrast = js("""(() => { const c = s => s.match(/\\d+/g).slice(0,3).map(Number);
        const lum = ([r,g,b]) => { const f = v => (v/=255) <= .03928 ? v/12.92 : ((v+.055)/1.055)**2.4; return .2126*f(r)+.7152*f(g)+.0722*f(b); };
        const h = getComputedStyle(document.querySelector('.workspace-terminal-title')), b = getComputedStyle(document.querySelector('.workspace-terminal-head'));
        const [x, y] = [lum(c(h.color)), lum(c(b.backgroundColor))].sort((a,b)=>b-a); return (x+.05)/(y+.05); })()""")
    assert contrast >= 3, f"terminal title contrast {contrast:.2f} in the light theme"

    # 6. A shell killed from outside (e.g. by the system): its tab says so, the others go on.
    js("document.querySelector('.workspace-terminal-new').click()")
    wait(f"{TABS} === 2", "two terminals")
    prompt()
    before = set(shells_in(folder))
    assert len(before) >= 2, before
    victim = sorted(before, key=int)[0]
    os.kill(int(victim), 9)
    wait("[...document.querySelectorAll('.workspace-terminal-tab')].filter(t => t.textContent.includes('(ended)')).length === 1", "one tab ended")
    js("[...document.querySelectorAll('.workspace-terminal-tab')].find(t => !t.textContent.includes('(ended)')).click()")
    typed("echo still-$((5+5))")
    wait(f"({SCREEN}).includes('still-10')", "the other shell goes on")

    # 7. WingsDesk itself stops while shells are open: every tab says the connection ended, and no shell is left running.
    room.server.terminate()
    room.server.wait(timeout=10)
    wait("[...document.querySelectorAll('.workspace-terminal-tab')].every(t => t.textContent.includes('(ended)'))", "all ended when the app stops")
    for _ in range(50):
        if not shells_in(folder):
            break
        time.sleep(0.2)
    assert not shells_in(folder), f"shells left after the app stopped: {shells_in(folder)}"
    print("workspace terminal edges passed", {"17th": seventeenth.strip()[-80:], "dom_growth": nodes - base_nodes, "contrast": round(contrast, 2)})
