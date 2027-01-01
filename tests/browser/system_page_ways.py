"""What the page offers under each access level, and that it fits what the owner's app allows: staging, commit, closing a
discussion, the agents of the computer, in an open window while the level changes. Both directions: the guest holds Full
system access on the host's computer, and the host on the guest's.

Two real installations. Run: python system_page_ways.py [--shots FOLDER]
"""
import json
import subprocess
import time

from live_harness import WINDOW, LiveRoom
from system_rooms import DIALOG, api, begin, card, chat, click, give, ok, panel, pick, says, shot, workspace

ASKS = "document.querySelector('#workspace-asks')"
MEMBERS = "document.querySelector('#members-dialog')"
COMMIT = f"(b => !!b && b.checkVisibility({{visibilityProperty: true}}))({WINDOW}?.querySelector('.wt-commit-button'))"
STAGE = f"[...({WINDOW}?.querySelectorAll('button') || [])].some(b => /^stage/.test(b.dataset.git || '') && !b.hidden)"


BOX = f"[...({WINDOW}?.querySelectorAll('.workspace-file') || [])].find(f => f.checkVisibility({{visibilityProperty: true}}))"
DONE_BUTTON = f"[...({BOX}?.querySelectorAll('.ff-header button') || [])].find(b => b.textContent === 'Mark done' && b.checkVisibility({{visibilityProperty: true}}))"
DONE = "!!" + DONE_BUTTON


def shut(page):
    """Close the files window, if it is open."""
    page.js(f"{WINDOW}?.querySelector('.workspace-corner .review-x')?.click()")


def git(folder, *words):
    return subprocess.run(["git", "-c", "user.name=maya", "-c", "user.email=maya@example.org", *words], cwd=folder, check=True, capture_output=True, text=True).stdout


def level(owner, name, minutes=None):
    """The owner changes what the other one may do, on the card of the workspace."""
    panel(owner)
    click(owner, "Change…")
    owner.wait(f"!!{DIALOG}", "the access window")
    pick(owner, name)
    if name.startswith("Full"):
        if name == "Full system access":
            owner.js(f"{DIALOG}.querySelector('.workspace-system input[type=checkbox]').click()")
        owner.js("document.querySelector('.workspace-danger input').click()")
    click(owner, "Save", DIALOG)
    owner.wait(f"!{DIALOG}", "saved", 400)


def asks_to_use(page):
    return page.js("[...document.querySelectorAll('button')].filter(b => b.checkVisibility({visibilityProperty: true}) && /^Ask to use|^Ask again/.test(b.textContent)).length")


def files(page, where):
    """Open the files window. A click can meet the card just while it is drawn again, as with a person: then once more."""
    for _ in range(3):
        click(page, "Open files", where)
        try:
            return page.wait(f"!!({WINDOW})", "the files window", 50)
        except AssertionError:
            shot(page, "page-click-lost")
            print("note: a click on Open files opened nothing", page.js("JSON.stringify([window.__errors, [...document.querySelectorAll('.toast, .snackbar')].map(e => e.innerText)])"), flush=True)
    raise AssertionError("Open files does not open the window")


def holds(page, what, text, seconds=60):
    """Like wait, but says what the window shows when it does not come."""
    try:
        page.wait(f"!!({WINDOW}) && ({text})", what, seconds * 10)
    except AssertionError:
        shot(page, "page-failed")
        raise AssertionError(what + "; the window shows: " + str(page.js(f"{WINDOW}?.innerText || 'no window'"))[:700]) from None
    print("ok:", what, flush=True)


with LiveRoom() as maya, LiveRoom() as ben:
    agents = begin(maya, {"ben": ben})
    hers, his = agents[maya][0], agents[ben][0]
    shop = workspace(maya, "shop")
    git(shop, "init", "-q")
    git(shop, "config", "user.name", "maya")
    git(shop, "config", "user.email", "maya@example.org")
    git(shop, "add", "-A")
    git(shop, "commit", "-qm", "first")
    (shop / "README.md").write_text("changed\n")
    (shop / "NEW.md").write_text("new\n")
    SHOP = card("shop")
    print("the host listens on", sorted(line.split()[3] for line in subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True).stdout.splitlines() if f"pid={maya.server.pid}," in line), flush=True)
    for page in (maya, ben):
        page.js("window.__errors = []; addEventListener('error', e => __errors.push(e.message + ' ' + e.filename + ':' + e.lineno)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason?.stack || e.reason))); 1")

    panel(ben)
    says(ben, "maya/shop", "ben sees the copy")
    click(ben, "Ask for access", SHOP)
    click(maya, "Choose access…", ASKS)
    maya.wait(f"!!{DIALOG}", "the access window")
    pick(maya, "Read only")
    click(maya, "Allow", DIALOG)
    says(ben, "Permission given: Read only", "read only is given", SHOP)
    files(ben, SHOP)
    holds(ben, "the files", f"{WINDOW}.innerText.includes('NEW.md')")
    time.sleep(2)
    ok("read only: no commit button", not ben.js(COMMIT))
    ok("read only: nothing to stage with", not ben.js(STAGE))

    level(maya, "Full access")
    holds(ben, "Full access: ben can stage in the open window", STAGE)
    ok("Full access: no commit button", not ben.js(COMMIT))

    # A discussion of maya's: ben may not close it yet.
    files(maya, SHOP)
    for page in (maya, ben):
        page.wait(f"[...{WINDOW}.querySelectorAll('[role=treeitem]')].some(r => r.innerText.includes('README.md'))", "the file is listed", 600)
        page.js(f"[...{WINDOW}.querySelectorAll('[role=treeitem]')].find(r => r.innerText.includes('README.md')).click()")
        click(page, "Discussion", BOX)
        page.wait(f"!!{BOX}.querySelector('.file-feedback > .ff-form .ff-input')", "a place to write", 300)
    maya.js(f"{BOX}.querySelector('.file-feedback > .ff-form .ff-input').focus()")
    maya.call("Input.insertText", text="Look here")
    for kind in ("keyDown", "keyUp"):
        maya.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, **({"text": "\r"} if kind == "keyDown" else {}))
    holds(ben, "ben sees maya's discussion", f"{BOX}.querySelector('.file-feedback').innerText.includes('Look here')")
    ok("Full access: ben cannot close it", not ben.js(DONE))
    shut(maya)

    level(maya, "Full system access")
    holds(ben, "the open window says the new level", f"{WINDOW}.innerText.includes('Full system access')")
    holds(ben, "and now offers Commit", COMMIT)
    holds(ben, "and Mark done on maya's discussion", DONE)
    ben.js(f"{DONE_BUTTON}.click()")
    holds(ben, "ben closes maya's discussion", f"{BOX}.querySelector('.file-feedback').innerText.includes('Done by ben')")
    shot(ben, "page-commit")
    ben.js(f"{WINDOW}.querySelector('[data-git=stage_all]').click()")
    holds(ben, "both files are staged", f"{WINDOW}.innerText.includes('Staged (2)')")
    ben.js(f"(t => {{ t.value = 'by ben'; t.dispatchEvent(new Event('input', {{bubbles: true}})); }})({WINDOW}.querySelector('.wt-commit-message'))")
    holds(ben, "commit is ready", f"!{WINDOW}.querySelector('.wt-commit-button').disabled")
    ben.js(f"{WINDOW}.querySelector('.wt-commit-button').click()")
    end = time.time() + 30
    while "by ben" not in git(shop, "log", "--format=%s %an") and time.time() < end:
        time.sleep(.2)
    ok("ben's commit is in maya's repository, with maya's Git name", "by ben maya" in git(shop, "log", "--format=%s %an"), git(shop, "log", "--format=%s %an"))
    ok("nothing is left to commit", git(shop, "status", "--porcelain") == "", git(shop, "status", "--porcelain"))

    (shop / "README.md").write_text("again\n")
    panel(maya)
    click(maya, "End access", SHOP)
    ben.wait(f"!({COMMIT})", "after the end Commit is gone", 900)
    print("ok: after the end Commit is gone", flush=True)

    # The other way round: maya, the host, holds it on ben's computer.
    workspace(ben, "barn", ben.js("activeChannel"))
    BARN = card("barn")
    shut(ben)
    shut(maya)
    added = api(ben, f"/api/shared/{ben.js('activeChannel')}/agents/add", {"agent": his})
    ok("ben adds his agent to the channel", "error" not in added, added)
    chat(maya)
    maya.js("closePages(); document.querySelector('#members-btn').click()")
    maya.wait(f"{MEMBERS}?.innerText.includes({json.dumps(his)})", "ben's agent is listed", 900)
    ok("control: without it maya has to ask for ben's agent", asks_to_use(maya))
    maya.js(f"{MEMBERS}.close()")
    panel(maya)
    says(maya, "ben/barn", "maya sees ben's copy")
    click(maya, "Ask for access", BARN)
    ben.js("closePages()")
    give(ben)
    says(maya, "Full system access", "maya has it", BARN)
    chat(maya)
    maya.js("closePages(); document.querySelector('#members-btn').click()")
    maya.wait(f"{MEMBERS}?.innerText.includes('Allowed to use')", "Members: ben's agent may be used", 900)
    ok("nothing is left to ask for", not asks_to_use(maya))
    shot(maya, "page-members")
    maya.js(f"{MEMBERS}.close()")
    maya.js(f"(i => {{ i.value = '@ben/{his} hello'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input'))")
    time.sleep(1)
    ok("the message field does not say that maya may not", "not allowed" not in maya.js("document.querySelector('.composer, #composer, footer, #input')?.closest('form, footer, div')?.parentElement?.innerText || ''"))
    queue = ben.tmp / "data" / f"{his}_queue.jsonl"
    lines = lambda: [json.loads(x) for x in queue.read_text().splitlines()] if queue.exists() else []
    job = api(maya, "/api/channel-work/launch/jobs", {"title": "Orders", "status": "open"})
    before = len(lines())
    api(maya, f"/api/channel-work/launch/jobs/{job['id']}/messages", {"text": f"@ben/{his} start with this"})
    end = time.time() + 30
    while len(lines()) == before and time.time() < end:
        time.sleep(.2)
    ok("a job wakes ben's agent without another question", any(x.get("job_id") == job["id"] for x in lines()[before:]), lines()[before:])
    panel(maya)
    click(maya, "End access", BARN)
    chat(maya)
    maya.js("closePages(); document.querySelector('#members-btn').click()")
    maya.wait(f"!{MEMBERS}?.innerText.includes('Allowed to use')", "after the end it is no longer allowed", 900)
    ok("and maya would have to ask", asks_to_use(maya))
    print("The page under each level passed")
