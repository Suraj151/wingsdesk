"""A newcomer's first minutes: an empty channel shows the next step, the message box says who can answer, formatting is
closed until it is wanted, and a button that can't be used yet says what is missing.
Run: ../../.tools/desktop-qt/bin/python first_steps.py [--shots DIR]"""
import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from layout_matrix import AUDIT
from live_harness import LiveRoom
from panel_tools import check

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
NATIVE = "window.pywebview = {api: {start_agent_menu: async () => { window.__menu = (window.__menu || 0) + 1; return true; }, choose_workspace_folder: async () => window.__pick}}"


def shot(room, name):
    if SHOTS:
        time.sleep(.3)
        (SHOTS / f"first-{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


def steps(room):
    return room.js("[...document.querySelectorAll('.first-steps strong')].map(e => e.textContent)")


def click(room, text, box="body"):
    room.js(f"[...document.querySelectorAll('{box} button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility()).click()")


def sees(room, what):
    return room.js(f"!!document.querySelector('{what}')?.checkVisibility()")


with LiveRoom() as room, tempfile.TemporaryDirectory() as tmp:
    room.open_page()
    room.wait("!!document.querySelector('.first-steps')", "the first steps")
    check("in a browser the words say where agents are started", "WingsDesk → Start agent" in room.js("document.querySelector('#empty-chat').innerText"))
    room.call("Page.addScriptToEvaluateOnNewDocument", source=NATIVE)
    room.open_page()
    time.sleep(3)
    check("no guide opens by itself", not room.js("!!document.querySelector('dialog[open], #help-guide')"))

    # --- Nobody can answer ---
    check("the first step is an agent", steps(room) == ["Start an agent", "Add your project"], steps(room))
    check("one main button", room.js("document.querySelectorAll('.first-steps .review-main').length") == 1)
    check("the message box says why nobody answers", "nobody answers yet" in room.js("document.querySelector('#who-answers').innerText"))
    click(room, "Start an agent…", "#who-answers")
    check("it opens the app's own menu", room.js("window.__menu") == 1)
    shot(room, "none")

    # --- With agents ---
    room.register("claude")
    room.register("codex")
    room.wait("document.querySelector('#recipients-names').textContent === 'Everyone'", "the agents")
    check("the steps follow", steps(room) == ["Ask Claude something", "Add your project"], steps(room))
    check("the line is gone", not sees(room, "#who-answers"))
    click(room, "Try an example", "#empty-chat")
    check("an example is written, not sent", room.js("document.querySelector('#input').value").startswith("@claude ") and room.js("document.querySelectorAll('#messages .message').length") == 0)
    room.js("(i => { i.value = 'My own words'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))")
    click(room, "Try an example", "#empty-chat")
    check("own words are never replaced", room.js("document.querySelector('#input').value") == "My own words")

    # --- Formatting ---
    check("Aa is there, its tools are closed", sees(room, "#format-toggle") and not sees(room, "#format-tools"))
    room.js("(i => { i.focus(); i.setSelectionRange(3, 6); })(document.querySelector('#input'))")
    room.wait("document.querySelector('#format-tools').checkVisibility()", "selected words open them")
    room.js("document.querySelector('[data-format=bold]').click()")
    check("and they work", room.js("document.querySelector('#input').value") == "My **own** words", room.js("document.querySelector('#input').value"))
    room.js("document.querySelector('#input').setSelectionRange(0, 0)")
    room.wait("!document.querySelector('#format-tools').checkVisibility()", "closed again")
    room.js("document.querySelector('#format-toggle').click()")
    check("a click opens them", sees(room, "#format-tools"))
    room.open_page()
    check("and that is kept", sees(room, "#format-tools"))
    room.js("document.querySelector('#format-toggle').click()")
    shot(room, "agents")

    # --- A project whose next step is missing ---
    project = Path(tmp) / "helloworldapp"
    project.mkdir()
    sys.path.insert(0, str(room.root if hasattr(room, "root") else Path(__file__).resolve().parents[2]))
    from wingsdesk.server.workspaces import has_commit, uses_git
    check("no Git, no commit", not uses_git(project) and not has_commit(project))
    git = lambda *a: subprocess.run(["git", "-C", str(project), "-c", "user.name=T", "-c", "user.email=t@example.com", *a], check=True, capture_output=True)
    git("init", "-q")
    check("Git without a commit", uses_git(project) and not has_commit(project))
    (project / "a.txt").write_text("1")
    git("add", "."), git("commit", "-qm", "Start")
    check("a commit", has_commit(project))
    git("pack-refs", "--all"), git("gc", "-q")
    check("also when it is packed", has_commit(project))
    git("checkout", "-q", "--detach")
    check("also without a branch", has_commit(project))
    git("worktree", "add", "-q", str(Path(tmp) / "second"))
    check("also in a second worktree", has_commit(Path(tmp) / "second"))

    room.js("""(() => { const real = fetch; window.fetch = async (url, o) => String(url).startsWith('/api/workspaces?')
        ? new Response(JSON.stringify({workspaces: [{id: 'x', name: 'helloworldapp', linked: true, folder: 'helloworldapp', git: window.__git, commits: window.__commits, link_id: 'x'}]}), {headers: {'Content-Type': 'application/json'}}) : real(url, o);
        const tools = TeamWork.tools; TeamWork.tools = w => { const b = document.createElement('button'), c = document.createElement('button'); b.textContent = 'Show what I’m working on…'; c.textContent = 'Share a commit…'; c.dataset.needs = 'commit'; return [b, c]; }; })()""")
    card = "document.querySelector('.workspace')"
    off = lambda: room.js(f"[...{card}.querySelectorAll(':scope > .workspace-row:not(.workspace-folder) button')].map(b => [b.textContent, b.disabled])")
    room.js("window.__git = false; Changes.toggle(true)")
    room.wait(f"!!{card}", "the card")
    check("two grey buttons at most", off() == [["View changes", True], ["Share a commit…", True]], off())
    check("the missing step is written beside them", "Start change tracking to enable these" in room.js(f"{card}.innerText"), room.js(f"{card}.innerText"))
    shot(room, "no-git")
    room.js("window.__git = true; window.__commits = false; Workspaces.show()")
    room.wait(f"{card}.innerText.includes('first commit')", "sharing needs a commit")
    check("only sharing is grey", off() == [["View changes", False], ["Show what I’m working on…", False], ["Share a commit…", True]], off())
    room.js("window.__commits = true; Workspaces.show()")
    room.wait(f"!{card}.innerText.includes('first commit')", "everything works")
    check("nothing is grey", not any(b[1] for b in off()), off())
    room.js("Changes.toggle(false)")

    room.js(AUDIT)
    for width, height in ((1280, 800), (800, 600), (375, 740)):
        room.resize(width, height)
        time.sleep(.3)
        bad = room.js("__audit('#empty-chat')")
        check(f"the steps fit at {width}", not bad, bad)
        shot(room, str(width))
print("First steps passed")
