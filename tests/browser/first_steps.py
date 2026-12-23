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
    return room.js("[...document.querySelectorAll('.first-steps li')].map(e => e.textContent)")


def click(room, text, box="body"):
    room.js(f"[...document.querySelectorAll('{box} button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}})).click()")


def sees(room, what):
    return room.js(f"!!document.querySelector('{what}')?.checkVisibility({{visibilityProperty: true}})")


with LiveRoom() as room, tempfile.TemporaryDirectory() as tmp:
    room.open_page()
    room.wait("!!document.querySelector('.first-steps')", "the first steps")
    check("in a browser the words say where agents are started", "Start an agent from the WingsDesk menu" in room.js("document.querySelector('#empty-chat').innerText"))
    room.call("Page.addScriptToEvaluateOnNewDocument", source=NATIVE)
    room.open_page()
    time.sleep(3)
    check("no guide opens by itself", not room.js("!!document.querySelector('dialog[open], #help-guide')"))

    check("the introduction includes the team", "you, your AI agents and your team" in room.js("document.querySelector('#empty-chat h2').innerText"))
    check("both desktop menu paths are visible", "Start an agent from the WingsDesk menu" in steps(room)[0] and "Terminals in the WingsDesk menu" in steps(room)[2], steps(room))
    check("mentions include people and agents", "Type @ to mention an agent or a team member." in steps(room))
    check("rules stand between workspaces and approvals", [next((n for n, t in enumerate(steps(room)) if t.startswith(w)), -1) for w in ("Workspaces", "Rules", "Check Approvals")] == [4, 5, 6], steps(room))
    check("and the button it names is there", room.js("document.querySelector('#rules-toggle').checkVisibility({visibilityProperty: true}) && document.querySelector('#rules-toggle').textContent.trim().startsWith('Rules')"))
    check("plain guide without shortcuts", not room.js("!!document.querySelector('#empty-chat button, #who-answers button')"))
    check("no extra warning above input", not sees(room, "#who-answers"))
    check("no empty agent warning beside Send", not sees(room, "#recipients-note"))
    shot(room, "none")

    # --- With agents ---
    room.register("claude")
    room.register("codex")
    room.wait("Recipients.current('').names.length === 2", "the agents")
    check("guide stays plain with agents", not room.js("!!document.querySelector('#empty-chat button')"))
    room.js("(i => { i.value = 'My own words'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))")
    room.js("FirstSteps.draw()")
    check("own words are never replaced", room.js("document.querySelector('#input').value") == "My own words")

    # --- Formatting ---
    check("Aa is there, its tools are closed", sees(room, "#format-toggle") and not sees(room, "#format-tools"))
    room.js("(i => { i.focus(); i.setSelectionRange(3, 6); })(document.querySelector('#input'))")
    room.wait("document.querySelector('#format-tools').checkVisibility({visibilityProperty: true})", "selected words open them")
    room.js("document.querySelector('[data-format=bold]').click()")
    check("and they work", room.js("document.querySelector('#input').value") == "My **own** words", room.js("document.querySelector('#input').value"))
    room.js("document.querySelector('#input').setSelectionRange(0, 0)")
    room.wait("!document.querySelector('#format-tools').checkVisibility({visibilityProperty: true})", "closed again")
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
        const tools = TeamWork.tools; TeamWork.tools = w => { const c = document.createElement('button'); c.textContent = 'Share a commit…'; c.dataset.needs = 'commit'; return w.git ? [c] : []; }; })()""")
    card = "document.querySelector('.workspace')"
    off = lambda: room.js(f"[...{card}.querySelectorAll('.workspace-row:not(.workspace-folder) button')].map(b => [b.textContent, b.disabled])")
    room.js("window.__git = false; Changes.toggle(true)")
    room.wait(f"!!{card}", "the card")
    check("nothing is grey", off() == [["Open files", False]], off())
    check("the missing step is written beside it", "Start change tracking to see what changed in a file" in room.js(f"{card}.innerText"), room.js(f"{card}.innerText"))
    shot(room, "no-git")
    room.js("window.__git = true; window.__commits = false; Workspaces.show()")
    room.wait(f"{card}.textContent.includes('first commit')", "sharing needs a commit")
    room.js(f"{card}.querySelector('.workspace-more summary').click()")
    room.wait(f"{card}.innerText.includes('first commit')", "More says so")
    check("only sharing is grey", off() == [["Open files", False], ["View changes", False], ["Share a commit…", True]], off())
    room.js("window.__commits = true; Workspaces.show()")
    room.wait(f"!{card}.textContent.includes('first commit')", "everything works")
    check("More stays open when the list is drawn again", room.js(f"{card}.querySelector('.workspace-more').open"))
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
