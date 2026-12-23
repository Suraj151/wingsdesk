"""The terminal of a workspace window: opens in the folder, types, resizes, several tabs, a flood of output, hide and show, closing."""
import base64
import os
import sys
import time
from live_harness import LiveRoom, ROOT
from panel_tools import Agent, Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

SHOT = os.environ.get("WINGSDESK_SHOTS")


def shells_in(folder):
    """Shells of this test still running in the folder (Linux)."""
    found = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                if os.readlink(f"/proc/{pid}/cwd") == str(folder):
                    found.append(pid)
            except OSError:
                pass
    return found


# A quiet zsh for the test, without the user's own start-up files or zsh's first-run menu.
_zdot = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"wd-zdot-{os.getpid()}")
os.makedirs(_zdot, exist_ok=True)
open(os.path.join(_zdot, ".zshrc"), "w").write("PS1='%~ %# '\n")
os.environ["ZDOTDIR"] = _zdot

with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp).resolve()
    (folder / 'hello.txt').write_text('hello')
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder)
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click('#side-workspace .side-name')
    wait("!!document.querySelector('.workspace-terminal-button')", "terminal button on an own workspace")

    screen = "document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-rows')?.innerText || ''"

    def typed(text):
        # Wait for the shell's prompt first: keys typed before it can be swallowed by start-up scripts.
        wait(f"/[%$#>] *$/m.test(({screen}).trimEnd()) || ({screen}).includes('(q)  Quit')", "a prompt")
        if "(q)  Quit" in js(screen):  # zsh's first-run menu on a computer without ~/.zshrc: leave it alone
            js("document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-helper-textarea').focus()")
            room.call("Input.insertText", text="q")
            wait(f"/[%$#>] *$/m.test(({screen}).trimEnd())", "a prompt after the menu")
        js("document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-helper-textarea').focus()")
        room.call("Input.insertText", text=text)
        desk.key("Enter")

    # 1. The button opens a shell in the workspace's own folder.
    desk.click('.workspace-terminal-button')
    wait("!document.querySelector('.workspace-terminal').hidden && document.querySelectorAll('.workspace-terminal-tab').length === 1", "panel with one tab")
    typed("pwd; echo marker-$((40+2))")
    wait(f"({screen}).includes('marker-42')", "shell answers")
    assert str(folder) in js(screen), js(screen)
    assert js("document.querySelector('.workspace-terminal-button').getAttribute('aria-pressed')") == "true"

    # 2. Resize: the shell learns the new size.
    js("window.termPanel = document.querySelector('.workspace-terminal')")
    before = js("termPanel.offsetHeight")
    js("document.querySelector('.workspace-terminal-line').focus()")
    for _ in range(5):
        desk.key("ArrowUp")
    wait(f"termPanel.offsetHeight > {before + 40}", "taller panel")
    typed("echo size:$(stty size)")
    wait(f"/size:\\d+ \\d+/.test({screen})", "stty size printed")
    rows = int(js(f"({screen}).match(/size:(\\d+) /)[1]"))
    assert rows > 5, rows  # the shell got the panel's size, not a default of 0

    # 3. A second tab, independent of the first.
    desk.click('.workspace-terminal-new')
    wait("document.querySelectorAll('.workspace-terminal-tab').length === 2", "second tab")
    typed("echo second-$((1+1))")
    wait(f"({screen}).includes('second-2')", "second shell answers")

    # 4. A flood of output: the page stays usable and the end arrives.
    typed("seq 1 300000; echo flood-done")
    room.wait(f"({screen}).includes('flood-done')", "end of the flood", tries=1200)
    assert js("1 + 1") == 2

    if SHOT:
        typed("clear; ls; git status --short | head -5")
        time.sleep(1)
        with open(SHOT, "wb") as f:
            f.write(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

    # 5. Ctrl+` hides and shows; the shells keep running.
    js("document.querySelector('.workspace-terminal-screen:not([hidden]) .xterm-helper-textarea').focus()")
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="`", code="Backquote", windowsVirtualKeyCode=192, modifiers=2)
    wait("document.querySelector('.workspace-terminal').hidden", "hidden by Ctrl+`")
    desk.click('.workspace-terminal-button')
    wait("!document.querySelector('.workspace-terminal').hidden && document.querySelectorAll('.workspace-terminal-tab').length === 2", "shown again with both tabs")
    # The panel's own button only hides (a chevron, not ×); the corner button and the left panel say the shells still run.
    assert js("document.querySelector('.workspace-terminal-hide').textContent") == "⌄"
    desk.click('.workspace-terminal-hide')
    wait("document.querySelector('.workspace-terminal').hidden && document.querySelector('.workspace-terminal-button').textContent === 'Terminal · 2'", "hidden panel counts its shells")
    wait("document.querySelector('#side-workspace .side-name').innerText.includes('2 terminals running')", "left panel counts running shells")
    desk.click('.workspace-terminal-button')
    wait("!document.querySelector('.workspace-terminal').hidden && document.querySelector('.workspace-terminal-button').textContent === 'Terminal'", "shown: plain Terminal button")
    # A tab closed while its socket is still connecting never comes back in the count (late onopen).
    js("""(async () => {
        document.querySelector('.workspace-terminal-new').click();
        for (let i = 0; i < 50 && document.querySelectorAll('.workspace-terminal-tab').length < 3; i++) await new Promise(r => setTimeout(r, 0));
        document.querySelector('.workspace-terminal-tab.active .workspace-terminal-close').click();
    })()""")
    wait("document.querySelectorAll('.workspace-terminal-tab').length === 2", "connecting tab closed")
    time.sleep(1.5)
    assert js(f"WorkspaceTerminal.shellCount(activeChannel, tagWorkspaces().find(w=>w.linked).id)") == 2, "a closed connecting tab must not count"

    # 6. Exit in one shell: its tab says so; × closes it.
    typed("exit 3")
    wait("[...document.querySelectorAll('.workspace-terminal-tab')].some(t => t.textContent.includes('(ended)'))", "ended tab")
    desk.click('.workspace-terminal-tab.active .workspace-terminal-close')
    wait("document.querySelectorAll('.workspace-terminal-tab').length === 1", "one tab left")

    # 7. Leave the reader for chat. Output must drain past the 512 KiB ack limit.
    typed("sleep 1; seq 1 300000; echo restored-$((31+11)); touch finished")
    js("document.querySelector('.workspace-terminal-hide').click()")
    wait("document.querySelector('.workspace-terminal-button').textContent === 'Terminal · 1'", "hidden count before leaving")
    desk.click('.workspace-corner .review-x')
    wait("!document.querySelector('.workspace-terminal')", "back to chat")
    wait("document.querySelector('#side-workspace .side-name').innerText.includes('Terminal running')", "terminal visible from chat")
    agent = Agent(room, "claude")
    wait("!!agentConfig.claude", "agent online")
    desk.share("launch", "claude")
    second = room.tmp / "second"
    second.mkdir()
    other = desk.api("workspaces?channel=launch", "POST", {"name": "second"})
    assert "link_id" in other, other
    workspaces.link(room.tmp / "data", other["link_id"], second)
    js("Tags.load('launch')")
    wait("!!document.querySelector('#side-workspace .side-name')", "second workspace")
    desk.click('#side-workspace .side-name')
    wait("!!document.querySelector('.workspace-terminal-button')", "other window")
    assert js("!document.querySelector('.workspace-terminal-tab')")
    desk.click('.workspace-terminal-button')
    typed("echo other-$((3+4))")
    wait(f"({screen}).includes('other-7')", "second workspace shell")
    desk.go("general")
    wait("activeChannel === 'general' && !!document.querySelector('#side-workspace .side-name')", "general again")
    desk.until(lambda: (folder / "finished").exists(), "command completed while away", 400)
    desk.click('#side-workspace .side-name')
    # Remounted hidden: the count is right at once, with no new socket event.
    wait("document.querySelector('.workspace-terminal')?.hidden && document.querySelector('.workspace-terminal-button').textContent === 'Terminal · 1'", "remounted hidden with its count")
    desk.click('.workspace-terminal-button')
    wait(f"({screen}).includes('restored-42')", "same terminal with background output")
    typed("echo back-$((10+5))")
    wait(f"({screen}).includes('back-15')", "restored shell accepts input")
    # Closing the tab explicitly ends the remaining shell.
    assert shells_in(folder), "a shell should be running in the folder"
    desk.click('.workspace-terminal-tab.active .workspace-terminal-close')
    desk.click('.workspace-corner .review-x')
    wait("!document.querySelector('.workspace-terminal')", "window closed")
    for _ in range(50):
        if not shells_in(folder):
            break
        time.sleep(0.2)
    assert not shells_in(folder), f"shells left running: {shells_in(folder)}"
    wait("!document.querySelector('#side-workspace .side-name').innerText.includes('Terminal running')", "last tab clears indicator")
    # An unrelated removal leaves a parked shell running. Removing its own link ends it.
    desk.click('#side-workspace .side-name')
    desk.click('.workspace-terminal-button')
    wait("WorkspaceTerminal.hasShell(activeChannel, tagWorkspaces().find(w=>w.linked).id)", "connected again")
    desk.click('.workspace-corner .review-x')
    js("Hub.emit('workspace-access-removed', {channel:'elsewhere', workspace:tagWorkspaces().find(w=>w.linked).id})")
    assert js("WorkspaceTerminal.hasShell(activeChannel, tagWorkspaces().find(w=>w.linked).id)")
    js("""const removed = Array.from({length:9}, (_,i)=>({channel:'other'+i,workspace:'else'}));
        removed.push({channel:activeChannel,workspace:tagWorkspaces().find(w=>w.linked).id});
        Hub.emit('workspace-access-removed', {...removed[0], removed})""")
    wait("!WorkspaceTerminal.hasShell(activeChannel, tagWorkspaces().find(w=>w.linked).id)", "parked shell removed")
    desk.until(lambda: not shells_in(folder), "parked process ended", 400)
    desk.go("launch")
    wait("document.querySelector('#side-workspace .side-name')?.innerText.includes('Terminal running')", "team shell still running")
    desk.click('#side-workspace .side-name')
    wait(f"({screen}).includes('other-7')", "team shell restored after channel switch")
    assert 'restored-42' not in js(screen)
    assert shells_in(second), "team shell running before page reload"
    room.call("Page.reload")
    desk.until(lambda: not shells_in(second), "full page reload disconnects the shell", 200)
    print('workspace terminal passed')
