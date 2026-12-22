"""Files that go and come back, by the host who owns the folder and by a member, as both see it in their windows.

maya hosts #launch and owns shop, ben may do everything. maya deletes and renames with the mouse, ben renames back to a name
that is free again, a file comes back while ben has it open. Run: ../../.tools/desktop-qt/bin/python workspace_names.py
"""
import json
import subprocess
import sys
import time

from live_harness import EDITOR, OPENED, ROOT, WINDOW, LiveRoom, file_text, open_file
from workflow_tools import User
import workflows_shared as shared

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def until(ok, what, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if ok():  # noqa
            print("ok:", what, flush=True)
            return
        time.sleep(.05)
    raise AssertionError(what)


def api(u, path, body=None):
    return u.js(f"""fetch('/api/{path}', {{method: {json.dumps('GET' if body is None else 'POST')}, headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
        body: {'undefined' if body is None else 'JSON.stringify(' + json.dumps(body) + ')'}}}).then(async r => ({{status: r.status, body: await r.json()}}))""")


def state(u):
    return u.js(f"{OPENED}?.querySelector('.workspace-state')?.textContent")


def menu(u, path, choice, name=None):
    """Right click on the file in the tree, then the choice; a new name is typed like a person types it."""
    u.js(f"(i => {{ i.value = {json.dumps(path)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({WINDOW}.querySelector('.wt-find'))")
    u.wait(f"!![...{WINDOW}.querySelectorAll('[role=tree][aria-label=Files] [role=treeitem]')].find(e => e.dataset.path === {json.dumps(path)})", "the tree shows " + path)
    # By its path, not by the element: the row is drawn again when somebody's picture moves onto it.
    x, y = u.spot(f".workspace-window [role=tree][aria-label=Files] [role=treeitem][data-path={json.dumps(path)}]")
    u.mouse("mouseMoved", x, y)
    for kind in ("mousePressed", "mouseReleased"):
        u.mouse(kind, x, y, button="right", clickCount=1)
    u.js("window.confirm = () => true")
    u.click(("[role=menuitem]", choice))
    if name:
        u.wait("!!document.querySelector('.review-share input')", "a box for the name")
        u.js("document.querySelector('.review-share input').select()")
        u.type(name)
        u.key("Enter")
    u.js(f"(i => {{ i.value = ''; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({WINDOW}.querySelector('.wt-find'))")


with LiveRoom(1440, 900) as one, LiveRoom(1440, 900) as two:
    maya, ben = User(one, "maya"), User(two, "ben")
    shared.own_port(one)
    for u in (maya, ben):
        u.start()
    shared.menu(maya, "New team channel")
    maya.wait("!!document.querySelector('#new-shared-dialog')", "the dialog", 400)
    maya.type("launch")
    maya.click("#new-shared-dialog .primary")
    invite = shared.code(maya)
    shared.menu(ben, "Join a team channel")
    ben.wait("document.activeElement.closest('#join-dialog') !== null", "ready for the code")
    ben.type(invite)
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "what it is", 400)
    ben.fill("#join-dialog .shared-card ~ label input", "ben")
    ben.click("#join-dialog .primary")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    shop = (one.tmp / "shop").resolve()
    (shop / "notes").mkdir(parents=True)
    (shop / "notes/todo.md").write_text("# Todo\n- one\n")
    (shop / "README.md").write_text("# Shop\n")
    (shop / "old.txt").write_text("old\n")
    for step in (["init", "-q"], ["add", "-A"], ["-c", "user.name=m", "-c", "user.email=m@example.com", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(shop), *step], check=True)
    workspaces.link(one.tmp / "data", made["link_id"], shop)
    maya.js("WorkspaceUse.load()")
    ben.shows("workspace", "maya/shop", "ben sees the workspace", 600)
    ben.click("#side-workspace .side-item .side-name")
    ben.click(("button", "Ask for access"))
    maya.wait("document.querySelector('#workspace-asks').innerText.includes('ben wants')", "maya is asked", 600)
    maya.click(("#workspace-asks button", "Choose access…"))
    maya.js("[...document.querySelectorAll('.review-share label')].find(l => l.innerText.startsWith('Full access')).id = 'full'")
    maya.click("#full")
    maya.click(".workspace-danger")
    maya.click((".review-share button", "Allow"))
    ben.shows("workspace", "Full access", "ben is allowed", 600)
    for u in (maya, ben):
        u.wait("!!document.querySelector('#side-workspace .side-item')", "the workspace on the left", 600)
        u.click("#side-workspace .side-item .side-name")
        u.wait(f"{WINDOW}?.querySelectorAll('[role=treeitem]').length > 2", "the files", 600)
        open_file(u.room, "notes/todo.md")

    # --- The owner, who hosts the channel, deletes and renames in her own workspace ---
    menu(maya, "old.txt", "Delete")
    until(lambda: not (shop / "old.txt").exists(), "the host deletes a file of her own")
    check("and is not told that it is not possible", not any("Not possible" in t for t in maya.texts(".toast")), maya.texts(".toast"))
    ben.click((".workspace-file:not([hidden]) .workspace-views button", "Discussion"))
    ben.js(f"{OPENED}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
    ben.type("Is one enough?")
    ben.key("Enter")
    maya.wait(f"{OPENED}?.querySelector('.workspace-views')?.innerText.includes('Discussion 1')", "maya sees ben's question")
    menu(maya, "notes/todo.md", "Rename", "notes/list.md")
    until(lambda: (shop / "notes/list.md").exists() and not (shop / "notes/todo.md").exists(), "renamed")
    maya.wait(f"{OPENED}?.dataset.path === 'notes/list.md' && {OPENED}?.querySelector('.workspace-views')?.innerText.includes('Discussion 1')", "the question goes along with the new name", 300)
    ben.wait(f"{OPENED}?.querySelector('.workspace-state')?.textContent === 'The file is gone.'", "ben's tab says the file is gone", 300)

    # --- ben gives it the old name again: free, though Git still lists it as deleted ---
    menu(ben, "notes/list.md", "Rename", "notes/todo.md")
    until(lambda: (shop / "notes/todo.md").exists() and (shop / "notes/todo.md").read_text() == "# Todo\n- one\n" and not (shop / "notes/list.md").exists(), "the old name is free again")
    ben.wait(f"{OPENED}?.dataset.path === 'notes/todo.md' && {OPENED}?.querySelector('.workspace-state')?.textContent === 'Saved'", "ben's tab goes on by itself", 300)
    ben.wait(f"{OPENED}?.querySelector('.workspace-views')?.innerText.includes('Discussion 1')", "with the question", 300)

    # --- A file goes away under ben's eyes and comes back: the tab goes on, and he can type ---
    open_file(ben.room, "README.md")
    (shop / "README.md").unlink()
    ben.wait(f"{OPENED}?.querySelector('.workspace-state')?.textContent === 'The file is gone.'", "told", 300)
    (shop / "README.md").write_text("# Shop again\n")
    ben.wait(f"{OPENED}?.querySelector('.workspace-state')?.textContent === 'Saved'", "the tab is alive again", 400)
    check("with the new text", file_text(ben.room) == "# Shop again\n", file_text(ben.room))
    ben.js(EDITOR % (OPENED, "v.focus(); v.dispatch({selection: {anchor: v.state.doc.length}});"))
    ben.type("ok\n")
    until(lambda: (shop / "README.md").read_text() == "# Shop again\nok\n", "and what ben types is saved")

    # --- ben calls maya's agent in a discussion, which he may not ask: he is told that it gets no message ---
    maya.room.register("claude")
    ben.wait("getMentionCandidates().length > 0", "ben's list of names")
    ben.click((".workspace-file:not([hidden]) .workspace-views button", "Discussion"))
    ben.js(f"{OPENED}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
    ben.type("@maya and @maya/claude, is this right?")
    ben.js("window.confirm = t => { window.__asked = t; return false; }")
    ben.key("Escape")  # by mistake, as to close the list of names
    check("the window asks before the message is lost", "not sent" in (ben.js("window.__asked") or "") and ben.js(f"!!{WINDOW}?.open"), ben.js("window.__asked"))
    ben.js("window.confirm = () => true")
    ben.key("Enter")
    ben.told("@maya/claude gets no message", "ben is told who was not called")
    maya.wait("[...document.querySelectorAll('#messages .message')].some(m => m.textContent.includes('@maya please look at the discussion'))", "maya is called", 300)

    # --- With Suggest edits: a sent suggestion leaves no mark of unsent text ---
    member = next(g["member"] for g in api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["grants"] if g["name"] == "ben")
    api(maya, "workspace-use/answer", dict(channel="launch", workspace=made["id"], member=member, rights=dict(read=True, create=True, modify=True, delete=False, review="before")))
    ben.wait(f"!!{OPENED}?.querySelector('.workspace-suggest')", "ben may suggest now", 600)
    ben.click((".workspace-file:not([hidden]) button", "Suggest a change"))
    ben.wait(f"!!{OPENED}.querySelector('.workspace-note')", "his draft")
    ben.js(f"(async () => {{ const {{EditorView}} = await import('/static/vendor/codemirror.js?v=3'); const v = EditorView.findFromDOM({OPENED}.querySelector('.workspace-place .cm-content')); v.focus(); v.dispatch({{selection: {{anchor: v.state.doc.length}}}}); }})()")
    ben.type("suggested\n")
    ben.wait(f"{WINDOW}.querySelector('.workspace-tab.dirty') !== null", "unsent: a dot on the tab")
    ben.click((".workspace-file:not([hidden]) button", "Suggest to maya"))
    ben.told("maya gets your suggestion")
    ben.wait(f"!{WINDOW}.querySelector('.workspace-tab.dirty, .wt-dirty') && !!{OPENED}?.querySelector('.cm-content')", "sent: no dot on the tab or in the tree", 300)
    errors = {u.name: u.js("__errors.splice(0)") for u in (maya, ben)}
    check("no errors in the pages", not any(errors.values()), errors)
    print("workspace_names: all passed")
