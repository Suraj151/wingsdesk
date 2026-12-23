"""The Workspaces panel as a first-time user meets it, and the agents' names above the message box.

Only what works is offered: no Git buttons without Git, no agents in a channel that has none, no red error for a
normal state. Pictures go to WD_SHOTS when it is set. Run: ../../.tools/desktop-qt/bin/python workspaces_panel.py
"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from live_harness import OPENED, ROOT, WINDOW, LiveRoom, open_file, type_text, wait_text

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

OUT = os.environ.get("WD_SHOTS")
PANEL = "document.querySelector('#changes-panel')"


def shot(room, name):
    if OUT:
        Path(OUT, name + ".png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


def buttons(room, where="#workspace-list"):
    return room.js(f"[...document.querySelectorAll('{where} button')].map(b => b.textContent)")


def choose(room, path):
    """What the app's own folder window does: the page gets a name and a token."""
    got = json.dumps(workspaces.pick(room.tmp / "data", path))
    room.js(f"window.__pick = {got}; 1")


def click(room, text, where="document"):
    room.js(f"[...{where}.querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)}).click()")


def fill(room, name):
    room.js(f"(() => {{ const i = document.querySelector('#workspace-name'); i.value = '{name}'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


def main():
    if OUT:
        Path(OUT).mkdir(parents=True, exist_ok=True)
    with LiveRoom() as room, tempfile.TemporaryDirectory() as tmp:
        room.call("Page.addScriptToEvaluateOnNewDocument", source="window.pywebview = {api: {choose_workspace_folder: async () => window.__pick}}")
        room.open_page()
        for name in ("claude", "codex"):
            room.register(name)
        room.wait("document.querySelectorAll('#members-faces .agent-dot').length === 2", "both agents")

        # An agent's picture among the members has the colour of its tag at the top right.
        for busy, tag, state in ((True, "", "working"), (True, "ov-terminal", "waiting"), (True, "ov-problem", "problem"), (False, "", "idle")):
            room.js(f"""(() => {{ const tag = document.querySelector('#status-claude'); tag.classList.remove('ov-terminal', 'ov-problem');
                if ('{tag}') tag.classList.add('{tag}');
                updateStatus({{claude: {{available: true, busy: {json.dumps(busy)}}}}}); }})()""")
            dots = room.js("""[...document.querySelectorAll('#members-faces .agent-dot')].map(d => [d.dataset.agent, d.dataset.state, getComputedStyle(d).backgroundColor,
                getComputedStyle(document.querySelector('#status-' + d.dataset.agent + ' .status-dot')).backgroundColor])""")
            assert dots[0][:2] == ["claude", state] and len(dots) == 2 and all(d[2] == d[3] for d in dots), dots
            shot(room, "dot-" + state)

        # Nothing yet: one explanation, one field. No agents, no Git words, no error.
        room.js("document.querySelector('#changes-toggle').click()")
        room.wait("!!document.querySelector('.workspace-about')", "the first look")
        text = room.js(PANEL + ".innerText")
        assert "helloworldapp" in text and "simulator" not in text.lower() and "Git" not in text and "@codex" not in text, text
        assert buttons(room) == ["Choose folder…", "Create"], buttons(room)
        off = "[...document.querySelectorAll('.workspace-new button')].at(-1).disabled"
        assert room.js(off), "a name and a folder are needed"
        shot(room, "empty")

        plain, project = Path(tmp).resolve() / "plain", Path(tmp).resolve() / "project"
        plain.mkdir()
        project.mkdir()
        (plain / "notes.txt").write_text("keep me\n")
        git = lambda *a: subprocess.run(["git", "-C", str(project), "-c", "user.name=A", "-c", "user.email=a@example.com", *a], check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        (project / "hello.py").write_text("print('hello')\n")
        git("add", ".")
        git("commit", "-qm", "Start")
        (project / "hello.py").write_text("print('hello world')\n")

        fill(room, "helloworldapp")
        assert room.js(off), "the folder is missing"
        choose(room, plain)
        click(room, "Choose folder…")
        room.wait("document.querySelector('.workspace-picked').textContent === 'plain'", "the chosen folder's name")
        assert room.js("document.querySelector('#workspace-name').value") == "helloworldapp" and not room.js(off)
        shot(room, "filled")
        click(room, "Create")

        # A folder without Git: one small option, and the other buttons wait for it.
        room.wait("!!document.querySelector('.workspace')", "its card")
        # "Edit channels": the person's own workspace can be put into more channels (the channel names on the card).
        assert buttons(room) == ["Edit channels", "×", "Open files", "Start change tracking", "Change folder…", "Unlink", "Rename…", "New workspace…"], buttons(room)
        view = "[...document.querySelectorAll('.workspace .workspace-row button')].find(b => b.textContent === 'View changes')"
        assert room.js("document.querySelector('.workspace-title').innerText.includes('Yours')"), "whose it is"
        assert room.js("!document.querySelector('.workspace-more').open && !document.querySelector('.workspace-folder').checkVisibility({visibilityProperty: true})"), "what is rarely needed is folded"
        room.js("document.querySelector('.workspace-more summary').click()")
        room.wait("document.querySelector('.workspace-folder').checkVisibility({visibilityProperty: true})", "More shows it")
        assert room.js("!" + view + " && !document.querySelector('.workspace .workspace-row button').disabled"), "no View changes until tracking is on"
        assert not room.js("!!document.querySelector('#changes-panel .changes-error')")
        assert room.js("document.querySelector('.workspace-folder strong').textContent") == "plain", "which folder it is"
        assert str(plain) not in room.js("document.documentElement.innerHTML"), "no path without the desktop lookup"
        # The native owner bridge alone supplies a path, even when names repeat.
        room.js("""window.pywebview.api.workspace_paths = async tokens =>
            ({[tokens[0]]: '/local/' + 'long'.repeat(28) + '/plain'})""")
        room.js("Workspaces.show()")
        room.wait("document.querySelector('.workspace-local-path')?.textContent.startsWith('/local/')", "full local path")
        for width in (375, 1280):
            room.resize(width, 800)
            assert room.js("""(() => {
                const foot = document.querySelector('.workspace-folder');
                const label = foot.querySelector('.workspace-local-path');
                return label.scrollWidth <= label.clientWidth && foot.scrollWidth <= foot.clientWidth &&
                    [...foot.querySelectorAll('button')].every(b => b.getBoundingClientRect().top >= label.getBoundingClientRect().bottom);
            })()"""), width
        shot(room, "no-git")
        room.js("window.oldIs = Shared.is; Shared.is = () => true; Workspaces.show()")
        room.wait("!document.querySelector('.workspace-local-path')", "shared channel hides local paths")
        room.js("Shared.is = window.oldIs; delete window.pywebview.api.workspace_paths; Workspaces.show()")

        # The form shows the whole path of the chosen folder, before it is created. Only the token is sent.
        click(room, "New workspace…")
        room.wait("!!document.querySelector('#workspace-name')", "the form")
        fill(room, "paths")
        long = "/home/maya/" + "long" * 30 + "/plain"
        room.js("window.__pick = {pick: 'p-long', name: 'plain', path: %s}" % json.dumps(long))
        room.js("[...document.querySelectorAll('.workspace-new button')].find(b => b.textContent === 'Choose folder…').click()")
        # A change from elsewhere (another member, an agent) redraws the list at the same moment: the choice still shows.
        room.js("Workspaces.refresh(); 1")
        room.wait("document.querySelector('.workspace-picked')?.textContent === %s" % json.dumps(long), "the whole path before creating")
        for width in (375, 1280):
            room.resize(width, 800)
            assert room.js("(e => e.scrollWidth <= e.clientWidth)(document.querySelector('.workspace-picked'))"), width
        room.js("""window.oldFetch = window.fetch; window.fetch = (u, o) => { if (o?.method === 'POST') window.__sent = o.body; return oldFetch(u, o); }""")
        click(room, "Create")
        room.wait("!!window.__sent", "sent")
        assert "/home/maya" not in room.js("window.__sent") and "p-long" in room.js("window.__sent"), room.js("window.__sent")
        room.js("window.fetch = window.oldFetch")
        room.wait("!document.querySelector('.workspace-new button[type=submit]').disabled", "refused, the form stays")
        click(room, "Cancel", "document.querySelector('.workspace-new')")
        room.wait("!document.querySelector('#workspace-name')", "the form closes")

        # The same name or the same folder again is refused, and what was typed stays.
        click(room, "New workspace…")
        room.wait("!!document.querySelector('#workspace-name')", "the form")
        fill(room, "HelloWorldApp")
        choose(room, project)
        click(room, "Choose folder…")
        room.wait("document.querySelector('.workspace-picked')?.textContent === 'project'", "another folder")
        click(room, "Create")
        room.wait("document.querySelector('#workspace-list').innerText.includes('already have a workspace named helloworldapp')", "the name is used")
        assert room.js("document.querySelector('#workspace-name').value") == "HelloWorldApp"
        shot(room, "used-name")
        fill(room, "shop")
        choose(room, plain)
        click(room, "Change…")
        room.wait("document.querySelector('.workspace-picked')?.textContent === 'plain'", "the used folder")
        click(room, "Create")
        room.wait("document.querySelector('#workspace-list').innerText.includes('already belongs to your workspace helloworldapp')", "the folder is used")
        # The same refusal while a change from elsewhere redraws the list: the refusal is not lost.
        room.js("""window.__race = 0; window.oldFetch2 = window.fetch; window.fetch = (u, o) => {
            const r = window.oldFetch2(u, o);
            if (window.__race === 1 && String(u).startsWith('/api/workspaces?') && o?.method === 'GET') { window.__race = 2; setTimeout(() => Workspaces.refresh()); }
            if (o?.method === 'POST') window.__race = 1;
            return r; }; document.querySelector('#workspace-list p.review-warn-text').textContent = ''; 1""")
        room.js("document.querySelector('#workspace-name').focus()")
        click(room, "Create")
        room.wait("window.__race === 2 && document.querySelector('#workspace-list').innerText.includes('already belongs to your workspace helloworldapp')", "the refusal stays after a redraw")
        room.wait("!document.querySelector('.workspace-new button[type=submit]').disabled", "the form can be sent again")
        room.js("window.fetch = window.oldFetch2; 1")

        click(room, "Start change tracking")
        room.wait("!document.querySelector('.workspace-start') && !!" + view, "tracking is on")
        assert (plain / ".git").is_dir() and (plain / "notes.txt").read_text() == "keep me\n"
        room.js("window.pywebview.api.workspace_paths = async ([token]) => ({[token]: " + json.dumps(str(plain)) + "})")
        click(room, "View changes")
        room.wait("document.querySelector('.changes-head strong')?.textContent === " + json.dumps(str(plain)), "local path in Changes")
        room.js("delete window.pywebview.api.workspace_paths")
        room.wait("[...document.querySelectorAll('.changes-path')].some(e => e.textContent === 'notes.txt')", "a new project's first file")
        assert "every file is new" in room.js("document.querySelector('.changes-scope').textContent")
        (plain / "notes.txt").unlink()
        assert "View changes" not in buttons(room), "nothing to open: the changes stand there"
        click(room, "↻ Refresh", PANEL)
        room.wait("document.querySelector('.changes-listbox').textContent.includes('Add or edit a file to see changes here')", "an empty new project")
        assert "last commit" not in room.js("document.querySelector('#changes-body').textContent")
        click(room, "All workspaces", PANEL)

        room.wait("!!document.querySelector('#workspace-name')?.checkVisibility({visibilityProperty: true})", "the form again")
        choose(room, project)
        click(room, "Change…")
        room.wait("document.querySelector('.workspace-picked')?.textContent === 'project'", "the project")
        click(room, "Create")
        # Git is there already, so nothing has to be started.
        room.wait("document.querySelectorAll('.workspace').length === 2", "the second card")
        assert "Start change tracking" not in buttons(room)
        # Alone in a private channel there is nobody to share with.
        assert "Share a commit…" not in buttons(room)
        shot(room, "two")
        # The cross stands in the card's top right corner, away from the folder, and its question right below the name.
        for width in (375, 1280):
            room.resize(width, 800)
            assert room.js("""[...document.querySelectorAll('.workspace')].every(c => { const r = c.getBoundingClientRect(), x = c.querySelector('.workspace-x').getBoundingClientRect();
                return x.width >= 24 && x.right <= r.right && r.right - x.right < 20 && x.top >= r.top && x.top - r.top < 20 && !c.querySelector('.workspace-folder .workspace-x'); })"""), width
        room.js("document.querySelector('.workspace-x').click()")
        assert room.js("document.querySelector('.workspace-sure').getBoundingClientRect().height > 0 && document.activeElement.textContent === 'Keep'")
        shot(room, "remove-question")
        # A change from elsewhere draws the list again, but never under an open question or a half typed name.
        room.js("window.asked = document.querySelector('.workspace-sure'); Workspaces.refresh().then(() => 1)")
        assert room.js("asked.isConnected && document.activeElement.textContent === 'Keep'"), "the question stays while others change something"
        room.js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        assert room.js("!document.querySelector('.workspace-sure') && document.activeElement.className === 'workspace-x' && !document.querySelector('#changes-panel').classList.contains('hidden')"), "kept, and the panel stays open"
        room.wait("!asked.isConnected && document.activeElement.className === 'workspace-x'", "drawn again afterwards, and the keyboard stays on the cross")
        room.js("document.querySelector('[aria-label=\"Workspace shop\"] .workspace-more summary').click()")
        click(room, "Rename…", "document.querySelector('[aria-label=\"Workspace shop\"]')")
        room.js("window.typed = document.activeElement; typed.value = 'half a na'; Workspaces.refresh().then(() => 1)")
        assert room.js("typed.isConnected && document.activeElement === typed && typed.value === 'half a na'"), "the half typed name stays"
        click(room, "Cancel", "document.querySelector('[aria-label=\"Workspace shop\"]')")
        click(room, "View changes", "document.querySelector('[aria-label=\"Workspace shop\"]')")
        room.wait("document.querySelectorAll('.changes-file').length === 1", "its changes")
        assert room.js("document.querySelector('.changes-title h3').textContent") == "Changes in shop"
        assert room.js("document.querySelector('.workspace.active h3').textContent") == "shop"
        assert room.js("[...document.querySelectorAll('.workspace, .workspace-add')].filter(e => e.checkVisibility({visibilityProperty: true})).length") == 1, "only the chosen workspace"
        tall = room.js("""(() => { const p = document.querySelector('#changes-panel').getBoundingClientRect(), b = document.querySelector('#changes-panel .changes-diffbox').getBoundingClientRect(),
            left = ['#workspace-list', '.changes-listbox'].map(s => document.querySelector(s).getBoundingClientRect().right);
            return p.width < 680 || (Math.abs(p.bottom - b.bottom) < 2 && b.top - p.top < 60 && left.every(x => x <= b.left + 1)); })()""")
        assert tall, "the chosen file has the whole height, everything else stands on its left"
        shot(room, "changes")
        # Ready questions go into the message box with a real tag. What was typed before stays, and nothing is sent.
        box = "document.querySelector('#input')"
        room.js(f"{box}.value = 'Good morning'; document.querySelector('.changes-file').click()")
        room.wait("!!document.querySelector('.changes-ask')", "a question beside the file")
        click(room, "Explain this file")
        assert room.js(f"{box}.value") == "Good morning\n@claude explain the file hello.py in #shop", room.js(f"{box}.value")
        tags = room.js(f"Tags.refs({box}.value).map(r => [r.type, r.name])")
        assert tags == [["workspace", "shop"]], tags
        assert room.js(f"document.activeElement === {box}")
        assert room.js(PANEL + ".classList.contains('hidden')"), "the message box is in sight"
        assert not room.js("document.querySelectorAll('#messages .chat-bubble').length"), "nothing was sent"
        shot(room, "ask")
        room.js(f"{box}.value = ''; {box}.dispatchEvent(new Event('input', {{bubbles: true}}))")
        room.js("document.querySelector('#changes-toggle').click()")  # back to the workspaces, as a person does
        room.wait(f"!{PANEL}.classList.contains('hidden') && !{PANEL}.getAnimations({{subtree: true}}).length", "the workspaces again, drawn in place")
        # Every button lies inside the card it belongs to, and cards don't touch, in a column or side by side on a wide page.
        assert room.js("""(() => { const c = [...document.querySelectorAll('.workspace')].map(e => e.getBoundingClientRect());
            return c.every((r, i) => c.slice(0, i).every(q => Math.max(r.top - q.bottom, q.top - r.bottom, r.left - q.right, q.left - r.right) >= 8)) && [...document.querySelectorAll('.workspace')].every(e => {
                const r = e.getBoundingClientRect(); return [...e.querySelectorAll('button')].every(b => { const q = b.getBoundingClientRect(); return q.left >= r.left && q.right <= r.right; }); }); })()""")
        room.js("document.querySelector('.changes-title button')?.click()")  # a page opened again starts at its list (page_start.py)
        room.wait("!document.querySelector('#changes-body').firstChild && !document.querySelector('.workspace.active')", "put away")
        assert room.js("[...document.querySelectorAll('.workspace, .workspace-add')].filter(e => e.checkVisibility({visibilityProperty: true})).length") == 3
        # The own files open in one window. Whatever is opened next takes its place, and never only closes it.
        own = "[...document.querySelectorAll('#workspace-list [aria-label=\"Workspace %s\"] button')].find(b => b.textContent === 'Open files')"
        name = f"[...document.querySelectorAll('.workspace-window')].map(w => w.querySelector('h2').textContent).join()"
        room.js(f"(b => {{ b.click(); b.click(); }})({own % 'shop'})")
        open_file(room, "hello.py")
        room.wait(f"{name} === 'shop'", "a double click opens one window")
        wait_text(room, "print('hello world')\n", "the own file")
        click(room, "Ask an agent", OPENED)
        room.wait(f"{box}.value.includes('in #shop, file hello.py, line 1')", "the question names workspace, file and line: " + room.js(f"{box}.value"))
        assert room.js(f"Tags.refs({box}.value).map(r => [r.type, r.name])") == [["workspace", "shop"]] and not room.js("document.querySelectorAll('#messages .chat-bubble').length")
        room.js(f"{box}.value = ''; {box}.dispatchEvent(new Event('input', {{bubbles: true}}))")
        room.js(f"{own % 'helloworldapp'}.click()")
        room.wait(f"{name} === 'helloworldapp'", "the other workspace takes its place", 200)
        room.js(f"{own % 'shop'}.click()")
        open_file(room, "hello.py")
        type_text(room, "# typed just before leaving\n", whole=False)
        room.js("window.__asked = ''; window.confirm = t => { window.__asked = t; return false; }; switchChannel('general')")
        if room.js(f"!!{WINDOW}"):  # the last words were still on their way: it asks, and stays
            assert "not sent" in room.js("__asked"), "it stays without saying why"
            room.wait(f"{OPENED}.querySelector('.workspace-state').textContent === 'Saved'", "they arrive", 200)
            room.js("switchChannel('general')")
        room.wait(f"!{WINDOW}", "going to a channel closes the window at the first click")
        for _ in range(100):
            if "typed just before leaving" in (project / "hello.py").read_text():
                break
            room.js("new Promise(r => setTimeout(r, 100))")
        else:
            raise AssertionError("the last words before closing were lost: " + (project / "hello.py").read_text())
        room.js("PageStart['changes-panel'].show()")
        room.wait("document.querySelectorAll('#workspace-list .workspace').length === 2", "the list again")
        # "Rename…" while the list is still being read: the late answer must not throw the field away.
        shop = "[...document.querySelectorAll('.workspace')].find(e => e.querySelector('h3').textContent === '%s')"
        room.js("""PageStart['changes-panel'].close?.(); window.__real = window.fetch; window.__late = 0;
            window.fetch = (u, x) => String(u).startsWith('/api/workspaces?') && !x?.method?.match(/P/) ? new Promise(ok => setTimeout(ok, 900)).then(() => __real(u, x)).finally(() => __late++) : __real(u, x);
            PageStart['changes-panel'].show(); 1""")
        click(room, "Rename…", shop % "shop")
        room.js("(() => { const i = document.querySelector('.workspace-manage input'); i.value = 'half a na'; i.dispatchEvent(new Event('input')); })()")
        room.wait("__late > 0", "the late answer")
        room.js("new Promise(r => setTimeout(r, 400))")
        assert room.js("document.querySelector('.workspace-manage input')?.value") == "half a na", "a late answer threw away the new name"
        room.js("window.fetch = __real; 1")
        click(room, "Cancel", shop % "shop")
        room.wait("!document.querySelector('.workspace-manage input')", "the question is closed")
        # Another name, then out of the list. Its folder stays.
        shop = "[...document.querySelectorAll('.workspace')].find(e => e.querySelector('h3').textContent === '%s')"
        click(room, "Rename…", shop % "shop")
        room.js("(() => { const i = document.querySelector('.workspace-manage input'); i.value = 'my store'; i.dispatchEvent(new Event('input')); })()")
        click(room, "Save", shop % "shop")
        room.wait("!!(" + shop % "my-store" + ")", "the new name")
        click(room, "×", shop % "my-store")
        assert "The folder and all its files stay" in room.js("document.querySelector('.workspace-sure').textContent")
        shot(room, "remove")
        click(room, "Keep", shop % "my-store")
        assert not room.js("!!document.querySelector('.workspace-sure')") and room.js("document.querySelectorAll('.workspace').length") == 2, "kept"
        click(room, "×", shop % "my-store")
        click(room, "Remove", shop % "my-store")
        room.wait("document.querySelectorAll('.workspace').length === 1", "removed")
        room.wait("document.querySelectorAll('#side-workspace .side-item').length === 1", "also on the left")
        assert (project / "hello.py").is_file(), "the folder stays"
        print("Workspaces panel passed (agents' names, first look, folder, no Git, changes)", flush=True)


if __name__ == "__main__":
    main()
