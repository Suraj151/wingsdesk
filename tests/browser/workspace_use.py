"""Two real installations and one workspace: ben asks, maya chooses what is allowed, ben reads, suggests and edits.

Nothing is faked. Maya hosts and owns the folder in the first half, ben owns one in the second.
Run: ../../.tools/desktop-qt/bin/python workspace_use.py [--shots FOLDER]
"""
import asyncio
import base64
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from layout_matrix import AUDIT, THEMES
from live_harness import COVERED, OPENED, ROOT, WINDOW, Held, LiveRoom, file_locked, file_text, files_ready, find_files, open_file, reach, type_text, wait_text

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json()}))"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None, method=None):
    return page.js(API % (path, repr(method or ("POST" if body is not None else "GET")), f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))


def shot(page, name):
    if SHOTS:
        page.call("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)  # a row under the mouse looks like the chosen one
        time.sleep(.4)
        (SHOTS / f"use-{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def terminal_click(page, text, within):
    # TerminalPair.action requires trusted browser input.
    reach(page, within)
    x, y = page.js(f"""(() => {{
        const b = [...{within}.querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility());
        b.scrollIntoView({{block: 'center'}});
        const r = b.getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2];
    }})()""")
    for event in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)


def click(page, text, within="document"):
    reach(page, within)
    page.wait(f"[...({within})?.querySelectorAll('button') || []].some(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}}))", "button " + text, 400)
    page.js(f"""(() => {{ const b = [...{within}.querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility({{visibilityProperty: true}}));
        if (!b) throw new Error('no button ' + {json.dumps(text)}); b.click(); }})()""")


def save_key(page, mac=False):
    page.js(f"{OPENED}.querySelector('.cm-content').focus()")
    page.js("window.saveHandled = !document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key:'s', bubbles:true, cancelable:true, " +
            ("metaKey" if mac else "ctrlKey") + ":true}))")
    check("save shortcut handled inside the file", page.js("window.saveHandled"))


def close_window(page):
    page.js(f"{WINDOW}.querySelector('.workspace-corner .review-x').click()")


def draft(page, start=None):
    """A suggestion is written apart from the common text."""
    page.wait(f"!!{OPENED}?.querySelector('.workspace-note')", "the own draft", 400)
    if start is not None:
        wait_text(page, start, "it starts with the text of the file")


def wait_file(path, what, there=True):
    for _ in range(150):
        if path.exists() == there:
            return check(what, True)
        time.sleep(.1)
    check(what, False, path)


def wait_disk(path, text, what):
    for _ in range(150):
        if path.read_bytes() == text:
            return check(what, True)
        time.sleep(.1)
    check(what, False, path.read_bytes())


def put(page, selector, text):
    page.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


def says(page, selector, text, what, tries=400):
    if selector == "#workspace-list":  # read on the Workspaces page: a closed one is not drawn again, so it is opened first
        reach(page, "document.querySelector('#workspace-list')")
    page.wait(f"document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})", what, tries)


async def tool(url, token, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool("chat_workspace", args)).content[0].text


def readable(page, what):
    """Text contrast and fit in all six themes, and the window on a phone."""
    page.js(AUDIT)
    before = page.js("document.documentElement.dataset.theme || ''")
    page.wait("!document.querySelector('.toast')", "notices gone: one that fades out has no fair contrast")
    for name in THEMES:
        page.js(f"document.documentElement.dataset.theme = {json.dumps(name)}")
        time.sleep(.3)
        bad = page.js("__contrast()")
        check(f"{what} is readable in {name}", not bad, bad)
    page.js(f"document.documentElement.dataset.theme = {json.dumps(before)}")
    for size in ((360, 740), (1280, 800)):
        page.resize(*size)
        time.sleep(.3)
        bad = page.js("__audit('dialog[open]:last-of-type')")
        check(f"{what} fits at {size[0]}", not bad, bad)


def folder(room, name):
    path = (room.tmp / name).resolve()
    (path / "src").mkdir(parents=True)
    (path / "src/cart.py").write_text("def total(items):\n    return sum(i.price for i in items)\n")
    (path / "README.md").write_text("Shop\n")
    (path / "old.txt").write_text("old\n")
    (path / ".env").write_text("PASSWORD=never-leaves\n")
    (path / ".gitignore").write_text("*.log\n")
    (path / "build.log").write_text("never-leaves\n")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def allow(page, who, choice):
    says(page, "#workspace-asks", f"{who} wants to use your workspace", "the request", 600)
    page.js("window.same = document.querySelector('#workspace-asks button'); WorkspaceUse.load().then(() => 1)")
    assert page.js("same.isConnected"), "read again, nothing new: the button under the mouse is not replaced"
    click(page, "Choose access…", "document.querySelector('#workspace-asks')")
    page.js(f"[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith({json.dumps(choice)})).click()")


with LiveRoom() as maya, LiveRoom() as ben:
    agents = {"maya": maya.register("claude"), "ben": ben.register("codex")}

    def alive():
        while True:
            for room, (name, key) in ((maya, agents["maya"]), (ben, agents["ben"])):
                try:
                    room.post(f"/api/heartbeat/{name}", {}, key)
                except Exception:
                    pass
            time.sleep(4)
    threading.Thread(target=alive, daemon=True).start()
    for page in (maya, ben):
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
        page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    # The entry for hosting comes with the first answer about sharing.
    maya.wait("Shared.canHost() && Shared.canJoin()", "the page knows what can be shared: before that, + makes a private channel", 400)
    maya.wait("""(() => {
        document.querySelector('#channel-add-menu')?.remove();
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click();
        const ready = document.querySelectorAll('#channel-add-menu button').length === 3;
        document.querySelector('#channel-add-menu')?.remove();
        return ready; })()""", "a shared channel can be made")
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog input[value=claude]').click(); document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put(ben, "#join-dialog input", maya.js("__copied"))
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
    put(ben, "#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    key = ben.js("activeChannel")

    # --- maya owns the folder ---
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    shop = folder(maya, "shop")
    workspaces.link(maya.tmp / "data", made["link_id"], shop)
    side = "[...document.querySelectorAll('#side-workspace .side-name')].map(e => e.innerText.replace(/\\s+/g, ' '))"
    check("ben's panel is closed", ben.js("document.querySelector('#changes-panel').classList.contains('hidden')"))
    maya.js("WorkspaceUse.load()")  # what choosing the folder in the app does
    ben.wait(f"{side}.join() === 'maya/shop Ask for access'", "ben's left panel shows maya's workspace by itself", 600)
    maya.wait(f"{side}.join() === 'shop'", "maya sees her own name for it")

    def tagged(what):
        """Typing # and the first letters offers the workspace, whatever this member may do with it."""
        page_open = ben.js("!document.querySelector('#changes-panel').classList.contains('hidden')")
        if page_open:  # it lies over the chat
            ben.js("Changes.toggle(false)")
        ben.js("(() => { const i = document.querySelector('#input'); i.focus(); i.value = 'a test file in #sho'; i.setSelectionRange(99, 99); i.dispatchEvent(new Event('input', {bubbles: true})); })()")
        ben.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'maya/shop')", "# offers it: " + what)
        ben.js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true}))")
        got = ben.js("[document.querySelector('#input').value, Tags.refs(document.querySelector('#input').value)]")
        # static/tags.js:160-170. A shared ID identifies the project. The owner selects the copy.
        check("and the tag means this workspace: " + what, got[0] == "a test file in #maya/shop " and got[1][0].get("owner") == "maya" and [r["id"] for r in got[1]] == [made["id"]], got)
        ben.js("(() => { const i = document.querySelector('#input'); i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); Tags.clear(); i.blur(); })()")
        if page_open:
            ben.js("Changes.toggle(true)")
    def type_(text, page=None):
        (page or ben).js("(t => { const i = document.querySelector('#input'); i.focus(); i.value = t; i.setSelectionRange(t.length, t.length); i.dispatchEvent(new Event('input', {bubbles: true})); })(" + json.dumps(text) + ")")

    menu = "(m => m.classList.contains('hidden') ? '' : [...m.querySelectorAll('.tag-item .mention-name, .tag-said')].map(e => e.textContent).join('|'))(document.querySelector('#tag-menu'))"

    def lists(text, want, what, page=None):
        type_(text, page)
        (page or ben).wait(f"{menu} === {json.dumps(want)}", what, 300)
        print("ok:", what, flush=True)

    tagged("not asked yet")
    lists("create it in #shop /ash", "Ask maya for permission first. Then the files are listed here.", "the file list says what is missing")
    type_("")
    for page in (maya, ben):
        page.js("document.querySelector('#changes-toggle').click()")
    says(ben, "#workspace-list", "maya/shop", "ben sees whose copy it is", 600)
    # What Ben needs, and nothing that looks like a step he has to do first.
    card = "document.querySelector('#workspace-list .workspace')"
    ben.js("window.pywebview = {api: {choose_workspace_folder: async () => window.__pick}}; Workspaces.refresh()")
    ben.js("new Promise(r => setTimeout(r, 600))")
    words = ben.js(f"[...{card}.querySelectorAll('button')].map(b => [b.textContent, b.classList.contains('review-main')])")
    # static/workspace-use.js:289-291 and terminal-pair.js:286-288 offer a separate request without granting a shell.
    check("Workspace access is primary and terminal permission is separate", words == [["×", False], ["Ask for terminal access", False], ["Ask for access", True]], words)
    words = ben.js(card + ".innerText")
    check("and no words about folders or files", [line for line in words.split("\n") if line != "Ask for terminal access"][-2:] == ["maya/shop", "Ask for access"] and "older" not in words, words)
    shot(ben, "ask-first")
    check("never where it is", str(shop) not in ben.js("document.documentElement.innerHTML") + json.dumps(api(ben, f"workspace-use?channel={key}")))
    base = {"channel": key, "workspace": made["id"], "owner": "owner"}

    def local_actions_denied(role, stages):
        """`stages`: Edit and Full access may stage and unstage (docs/features/workspaces.md); nobody else's window ever commits."""
        seen = lambda css: ben.js(f"[...{WINDOW}.querySelectorAll({json.dumps(css)})].filter(b => b.checkVisibility({{visibilityProperty: true}})).map(b => b.className + ' ' + (b.title || b.textContent))")
        there = ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-terminal-button')].map(b => b.textContent)")
        check(f"{role} has no Terminal button without terminal access", there == [], there)
        found = seen(".wt-commit, .wt-commit *")
        check(f"{role} sees no commit box", found == [], found)
        if not stages:
            found = seen(".wt-git") + ben.js(f"[...{WINDOW}.querySelectorAll('[data-git]')].map(b => b.title)")
            check(f"{role} has no refresh, stage or unstage button", found == [], found)
        # The commit box is in the page but hidden: using it all the same must send nothing.
        sent = ben.js(f"""(async () => {{
            const box = {WINDOW}.querySelector('.wt-commit'), real = window.fetch, sent = [];
            if (!box) return sent;
            const text = box.querySelector('textarea'), commit = box.querySelector('button');
            window.fetch = (...a) => {{ if (/live\\/(git|index)/.test(String(a[0]?.url || a[0]))) sent.push(a[1]?.body || String(a[0])); return real.apply(window, a); }};
            try {{
                text.value = 'test'; commit.disabled = false; commit.click();
                commit.disabled = false; text.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true}}));
                await new Promise(r => setTimeout(r, 300));
            }} finally {{ window.fetch = real; text.value = ''; text.dispatchEvent(new Event('input')); }}
            return sent;
        }})()""")
        check(f"{role} cannot use the hidden commit box", sent == [], sent)
        for action in ("stage_all", "commit"):
            result = api(ben, "workspace-use/live/git", dict(base, action=action, message="test"))
            check(f"{role} Git {action} denied by server", result["status"] == 403, result)
        # The way a teammate's window stages: never a commit, and nothing at all without the right to edit.
        for action in ("commit",) if stages else ("commit", "stage_all", "unstage_all"):
            result = api(ben, "workspace-use/live/index", dict(base, action=action, message="test", repo="", state=""))
            check(f"{role} index {action} denied by the owner's app", result["status"] == 403, result)

    no = api(ben, "workspace-use/read", {**base, "path": "README.md"})
    check("nothing can be read before maya allows it", no["status"] >= 400 and "Shop" not in json.dumps(no), no)
    shot(ben, "ask")
    click(ben, "Ask for access", "document.querySelector('#workspace-list')")
    says(ben, "#workspace-list", "Waiting for maya to give permission.", "ben waits")
    # workspace-use.js:287-291 keeps the terminal request independent of file state.
    # tests/test_terminal_requests.py:23-56 checks agent denial and named-person approval.
    waiting_read = api(ben, "workspace-use/read", {**base, "path": "README.md"})
    check("Pending access cannot read the file", waiting_read["status"] >= 400 and "Shop" not in json.dumps(waiting_read), waiting_read)
    check("No terminal grant while waiting", ben.js(f"TerminalPair.active(activeChannel, {json.dumps(made['id'])}, 'owner').length") == 0)
    pending = ben.js(f"[...{card}.querySelectorAll('button')].map(b => b.textContent)")
    check("Waiting for file access leaves only the independent terminal request and close", pending == ["×", "Ask for terminal access"], pending)
    # terminal-pair.js:32-53,230-247. An offer needs a separate human answer.
    terminal_click(ben, "Ask for terminal access", card)
    maya.wait("document.querySelector('.terminal-request[open] h2')?.textContent === 'ben requests terminal access'", "named terminal offer", 600)
    check("Terminal offer gives no shell", ben.js(f"TerminalPair.active(activeChannel, {json.dumps(made['id'])}, 'owner').length") == 0 and
          not ben.js("!!document.querySelector('.workspace-terminal-button')"))
    denied = api(ben, "workspace-use/read", {**base, "path": "README.md"})
    check("Terminal offer gives no file access", denied["status"] >= 400 and "Shop" not in json.dumps(denied), denied)
    terminal_click(maya, "Decline", "document.querySelector('.terminal-request[open]')")
    ben.wait("!document.querySelector('.terminal-request[open]')", "terminal refusal closes the request", 600)
    ben.wait("[...document.querySelectorAll('.toast--visible')].some(t => t.textContent === 'Terminal access was not granted. Select Ask for terminal access to try again.')", "Ben sees the refusal and next action", 300)
    says(ben, "#workspace-list", "Waiting for maya to give permission.", "file request stays pending after terminal refusal")
    shot(ben, "waiting")
    ben.wait(f"{side}.join() === 'maya/shop Waiting for maya'", "the left panel says so too")
    tagged("waiting")
    allow(maya, "ben", "Read only")
    check("one sentence says what it means", "ben can read files in shop. Nothing can be changed." in maya.js("document.querySelector('.workspace-say').innerText"), maya.js("document.querySelector('.workspace-say').innerText"))
    shot(maya, "choose")
    click(maya, "Allow", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Permission given: Read only", "the card says what ben may do", 600)
    shot(ben, "given")
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    files_ready(ben)
    # workspace_terminal.py:48,64,69 positively checks the same Terminal button.
    check("Read access alone grants no terminal", ben.js(f"TerminalPair.active(activeChannel, {json.dumps(made['id'])}, 'owner').length") == 0 and not ben.js(f"!!{WINDOW}.querySelector('.workspace-terminal-button')"))
    check("what ben may do stands beside the name", ben.js(f"{WINDOW}.querySelector('.workspace-may').textContent") == "Read only")
    local_actions_denied("Read only", False)
    check("hidden files stay hidden", not find_files(ben, "env") and not find_files(ben, "build") and not find_files(ben, ".git/") and "README.md" in find_files(ben, "read"))
    check("nothing to make a file with", not ben.js(f"!!{WINDOW}.querySelector('.wt-tool[aria-label*=\"ew file\"]')"))
    for path in (".env", "build.log", ".git/config", "../shop/.env", "/etc/hostname", "src/../.env"):
        got = api(ben, "workspace-use/read", {**base, "path": path})
        check(f"refused: {path}", got["status"] >= 400 and "never-leaves" not in json.dumps(got), got)
    open_file(ben, "README.md")
    wait_text(ben, "Shop\n", "ben reads it")
    check("read, not changed", file_locked(ben) and ben.js(f"{OPENED}.querySelector('.workspace-state').textContent") == "Read only" and not ben.js(f"!!{OPENED}.querySelector('.workspace-suggest')"))
    type_text(ben, "typed all the same\n")
    check("typing does nothing", file_text(ben) == "Shop\n", file_text(ben))
    save_key(ben)
    version = api(ben, "workspace-use/read", {**base, "path": "README.md"})["body"]["version"]
    edit = {"path": "README.md", "op": "modify", "version": version, "text": "Ben was here\n"}
    api(ben, "workspace-use/change", {**base, "files": [edit], "note": "try"})
    time.sleep(1)
    check("read only writes nothing", (shop / "README.md").read_text() == "Shop\n")

    # --- What maya changed since the last commit, seen by ben as maya sees it ---
    commit = lambda: subprocess.run(["git", "-c", "user.name=maya", "-c", "user.email=m@example.com", "-C", str(shop), "commit", "-qm", "x", "-a"], check=True)
    cart = (shop / "src/cart.py").read_text()
    (shop / "bye.txt").write_text("last words\n")
    subprocess.run(["git", "-C", str(shop), "add", "."], check=True)
    commit()
    (shop / "bye.txt").unlink()
    (shop / "src/cart.py").write_text(cart.replace("i.price", "i.price * 2"))
    (shop / "hello.txt").write_text("new from maya\n")
    close_window(ben)
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    files_ready(ben, 4)
    marks, changed = find_files(ben, ""), find_files(ben, "", "Changed files")
    check("the list says what is new, changed and deleted", changed == {"hello.txt": "added", "src/cart.py": "modified", "bye.txt": "deleted"}, changed)
    check("a deleted file is only there, an unchanged one has no mark", "bye.txt" not in marks and marks["README.md"] == "" and marks["hello.txt"] == "added", marks)
    rows = f"[...({OPENED}?.querySelectorAll('.review-lines .changes-line') || [])].filter(r => r.matches('.add, .del')).map(r => r.lastChild.textContent)"
    pressed = f"[...{OPENED}.querySelectorAll('.workspace-views [aria-pressed=true]')].map(b => b.textContent).join()"
    open_file(ben, "src/cart.py")
    check("the file comes first", ben.js(f"{OPENED}.querySelector('.workspace-text').checkVisibility({{visibilityProperty: true}}) && {pressed}") == "File")
    click(ben, "Changes", OPENED)
    ben.wait(f"{rows}.length === 2", "red and green lines", 400)
    check("the same lines maya sees", ben.js(rows) == ["-    return sum(i.price for i in items)", "+    return sum(i.price * 2 for i in items)"], ben.js(rows))
    check("only one view at a time", not ben.js(f"{OPENED}.querySelector('.workspace-text').checkVisibility({{visibilityProperty: true}})") and ben.js(pressed) == "Changes")
    readable(ben, "the changes")
    shot(ben, "changes")
    click(ben, "File", OPENED)
    check("back to the file", ben.js(f"{OPENED}.querySelector('.workspace-text').checkVisibility({{visibilityProperty: true}})") and ben.js(rows) == [])
    open_file(ben, "hello.txt")
    click(ben, "Changes", OPENED)
    ben.wait(f"{rows}.join() === '+new from maya'", "a new file: all green", 400)
    open_file(ben, "bye.txt", "Changed files")
    ben.wait(f"{rows}.join() === '-last words'", "a deleted file: all red", 400)
    shot(ben, "deleted")
    open_file(ben, "README.md")
    wait_text(ben, "Shop\n", "an unchanged file")
    click(ben, "Changes", OPENED)
    ben.wait(f"{OPENED}.querySelector('.workspace-view').innerText.includes('since the last commit')", "says that nothing changed", 400)
    click(ben, "File", OPENED)
    check("the code editor is used", ben.js(f"!!{OPENED}.querySelector('.workspace-text .cm-editor')"))
    check("one tab for each open file", sorted(ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-tab-name')].map(b => b.title)")) == ["README.md", "bye.txt", "hello.txt", "src/cart.py"], ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-tab-name')].map(b => b.title)"))
    (shop / "src/cart.py").write_text(cart)
    (shop / "hello.txt").unlink()
    commit()
    close_window(ben)
    for r in next(w for w in api(maya, "workspace-use?channel=launch")["body"]["workspaces"])["requests"]:
        api(maya, "workspace-use/decide", {"channel": "launch", "workspace": made["id"], "request": r["id"], "paths": [], "reason": "no"})

    ben_id = api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["grants"][0]["member"]

    # --- Suggest edits ---
    maya.js("Workspaces.show()")
    maya.wait("[...document.querySelectorAll('#workspace-list .workspace-use strong')].some(e => e.textContent === 'ben')", "maya sees who may use it")
    click(maya, "Change…", "document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Suggest edits')).click()")
    click(maya, "Save", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Suggest edits", "ben is told about the change", 600)
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    files_ready(ben)
    open_file(ben, "src/cart.py")
    check("the common text is only shown", file_locked(ben))
    click(ben, "Suggest a change", OPENED)
    draft(ben, cart)
    check("the draft can be edited", not file_locked(ben))
    check("nothing to send yet", ben.js(f"[...{OPENED}.querySelectorAll('.review-main')].at(-1).disabled"))
    type_text(ben, "def total(items):\n    return sum(i.price * i.count for i in items)\n")
    put(ben, ".workspace-note", "Count the pieces")
    page = ben
    page.js("window.confirm = text => { window.__asked = text; return false; }")
    close_window(page)
    check("closing asks before an unsent change is lost", page.js(f"!!{WINDOW} && /not sent/.test(__asked)"), page.js("window.__asked"))
    page.js("window.__asked = ''")
    click(page, "Cancel", OPENED)
    check("so does Cancel", page.js(f"!!{OPENED}.querySelector('.workspace-note') && /lost/.test(__asked)"))
    page.js(f"window.__asked = ''; {WINDOW}.querySelector('.workspace-tab.active .workspace-tab-x').click()")
    check("and closing the file", page.js(f"!!{OPENED}.querySelector('.workspace-note') && /not sent/.test(__asked)"))
    page.js("window.confirm = () => true")
    readable(ben, "the files window")
    shot(ben, "edit")
    save_key(ben, mac=True)
    time.sleep(1)
    check("save cannot send a suggestion", ben.js(f"!!{OPENED}.querySelector('.workspace-note')") and not api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["requests"])
    click(ben, "Suggest to maya", OPENED)
    says(maya, "#workspace-asks", "ben suggests a change to shop", "maya is asked", 600)
    check("not written yet", "count" not in (shop / "src/cart.py").read_text())
    says(ben, "#workspace-list", "Permission given: Suggest edits · 1 change waits for maya", "the card says what waits", 600)
    click(maya, "Look at it", "document.querySelector('#workspace-asks')")
    maya.wait("document.querySelector('.review-lines')?.innerText.includes('i.price * i.count')", "red and green lines", 200)
    shot(maya, "look")
    click(maya, "Accept or decline…", "document.querySelector('.review-dialog')")
    shot(maya, "accept")
    click(maya, "Accept all", "document.querySelector('.review-share')")
    for _ in range(100):
        if "count" in (shop / "src/cart.py").read_text():
            break
        time.sleep(.1)
    check("written after maya accepted", "i.price * i.count" in (shop / "src/cart.py").read_text())
    ben.wait("!document.querySelector('#workspace-list').textContent.includes('waits for maya')", "nothing waits any more", 600)
    check("the card has no history", not any(x in ben.js("document.querySelector('#workspace-list').textContent") for x in ("Your change", "Written", "src/cart.py")))

    # --- A new file, as a person writes it: every name either works or says what to change, before the text is typed ---
    def new_file(name):
        if not ben.js(f"!!{WINDOW}"):
            click(ben, "Open files", "document.querySelector('#workspace-list')")
            files_ready(ben)
        if not ben.js("!!document.querySelector('.workspace-extra input')"):
            ben.js(f"{WINDOW}.querySelector('.wt-tool[aria-label=\"Suggest a new file\"]').click()")
        put(ben, ".workspace-extra input", name)
        click(ben, "Write it", "document.querySelector('.review-share')")
        time.sleep(.1)
        return ben.js("document.querySelector('.workspace-extra') ? document.querySelector('.review-share .review-warn-text').textContent : ''")

    # Changed and sent again while the name before is still checked: the answer is about the name that is there now.
    new_file("../b.txt")
    ben.js("""window.__real = window.fetch; window.fetch = (u, x) => String(u).includes('/live/files') ? new Promise(ok => setTimeout(ok, 700)).then(() => __real(u, x)) : __real(u, x); 1""")
    put(ben, ".workspace-extra input", "../c.txt")
    click(ben, "Write it", "document.querySelector('.review-share')")
    put(ben, ".workspace-extra input", ".env")
    click(ben, "Write it", "document.querySelector('.review-share')")
    ben.wait("document.querySelector('.review-share .review-warn-text')?.textContent.includes('never shared')", "the second press counts, for the new name", 200)
    ben.js("window.fetch = __real; 1")

    for name, words in (("", "Write a name"), ("   ", "Write a name"), ("/notes.txt", "without /"), ("notes/", "without /"), ("a//b.txt", "without /"), ("../b.txt", "without /"),
                        ("a\\b.txt", "separated with /"), ("README.md", "exists already"), ("src", "is a folder"), ("README.md/a.txt", "is a file, not a folder"),
                        (".env", "never shared"), ("asha/.hidden/a.txt", "never shared"), ("my-password.txt", "never shared")):
        said, end = new_file(name), time.time() + 10
        while words not in said and time.time() < end:  # the answer replaces the one about the name before
            time.sleep(.1)
            said = ben.js("document.querySelector('.review-share .review-warn-text')?.textContent || ''")
        check(f"a name that can't be used is explained: {name!r}", words in said, said)
    shot(ben, "bad-name")
    for name, text in (("asha/testfile.txt", "this is new file i am trying to add"), ("Bücher/आशा नोट्स/My File.txt", "ok\n"), ("empty.txt", "")):
        new_file(name)
        ben.wait("!document.querySelector('.workspace-extra')", "a name that works: " + name)
        draft(ben, "")
        check("the new file is not in the common list", ben.js(f"{OPENED}.dataset.path") == name and name not in find_files(ben, name))
        if text:
            type_text(ben, text)
        put(ben, ".workspace-note", "adding new file")
        click(ben, "Suggest to maya", OPENED)
        ben.wait(f"{OPENED}?.dataset.path !== {json.dumps(name)} || !!{OPENED}.querySelector('.review-warn-text')?.textContent", "an answer", 400)
        check("sent without an error", ben.js(f"{OPENED}?.dataset.path") != name, ben.js(f"{OPENED}?.innerText"))
        check("nothing is made before maya accepts", not (shop / name).exists() and not (shop / name.split("/")[0]).exists())
        says(maya, "#workspace-asks", "ben suggests a change to shop", "maya is asked", 600)
        click(maya, "Look at it", "document.querySelector('#workspace-asks')")
        maya.wait(f"document.querySelector('.review-dialog')?.innerText.includes({json.dumps(name)})", "maya sees the name", 200)
        click(maya, "Accept or decline…", "document.querySelector('.review-dialog')")
        click(maya, "Accept all", "document.querySelector('.review-share')")
        for _ in range(100):
            if (shop / name).exists():
                break
            time.sleep(.1)
        check("written with its folder", (shop / name).exists() and (shop / name).read_text() == text)
        maya.wait("!document.querySelector('.review-dialog') && !document.querySelector('.review-share')", "maya's windows are closed", 200)
        maya.wait("!document.querySelector('#workspace-asks').innerText.includes('ben suggests')", "answered", 400)
    # A name Git ignores is known only to the owner's app: said in plain words, and the text is still there.
    new_file("cart.log")
    draft(ben, "")
    type_text(ben, "keep me")
    click(ben, "Suggest to maya", OPENED)
    ben.wait(f"{OPENED}.querySelector('.review-share-row .review-warn-text')?.textContent.includes('Git ignores it')", "the reason", 400)
    check("the text is kept", file_text(ben) == "keep me")
    # Somebody changes the file while ben writes his suggestion: it is said, nothing is overwritten, his text stays.
    open_file(ben, "README.md")
    click(ben, "Suggest a change", OPENED)
    draft(ben, "Shop\n")
    type_text(ben, "ben's wish\n")
    (shop / "README.md").write_text("Shop, changed by maya\n")
    click(ben, "Suggest to maya", OPENED)
    ben.wait(f"!!{OPENED}.querySelector('.review-share-row .review-warn-text')?.textContent", "refused with a reason", 400)
    print("   said:", ben.js(f"{OPENED}.querySelector('.review-share-row .review-warn-text').textContent"))
    check("the suggestion is kept, the file as maya left it", file_text(ben) == "ben's wish\n" and (shop / "README.md").read_text() == "Shop, changed by maya\n" and not api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["requests"])
    click(ben, "Cancel", OPENED)
    wait_text(ben, "Shop, changed by maya\n", "back to the common text, with maya's change")
    (shop / "README.md").write_text("Shop\n")
    wait_text(ben, "Shop\n", "and what maya does is seen at once")
    close_window(ben)
    check("the window is closed", not ben.js(f"!!{WINDOW}"))
    time.sleep(60)  # nobody does all this in one minute: a member's requests are counted per minute

    # --- The same list of folders and files after # as in a private channel ---
    ben.js("closePages()")
    type_("@maya/claude create one empty file in #shop /ash")
    ben.wait(menu + " === 'Looking for files…' || " + menu + " === 'asha/|asha/testfile.txt'", "it says that it looks, or is quick", 100)
    lists("@maya/claude create one empty file in #shop /ash", "asha/|asha/testfile.txt", "the folder of maya's workspace")
    shot(ben, "folders")
    ben.js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true}))")
    ben.wait(menu + " === 'testfile.txt'", "the folder opens its own list")
    check("the path stands there", ben.js("document.querySelector('#input').value") == "@maya/claude create one empty file in #shop/asha/")
    ben.js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true}))")
    got = ben.js("[document.querySelector('#input').value, Tags.refs(document.querySelector('#input').value).map(r => [r.type, r.id])]")
    check("the file is picked, the workspace is the tag", got == ["@maya/claude create one empty file in #shop/asha/testfile.txt ", [["workspace", made["id"]]]], got)
    time.sleep(.6)
    # All that is left to offer is the discussion about this file, marked as that and not selected: Enter still sends.
    offer = ben.js("[...document.querySelectorAll('#tag-menu:not(.hidden) .tag-item')].map(e => [e.querySelector('.tag-kind').textContent, e.querySelector('.mention-name').textContent, e.getAttribute('aria-selected')])")
    check("the picked file offers no more than its discussion", offer in ([], [["Discussion", "testfile.txt", "false"]]), offer)
    type_("@maya/claude create one empty file in #shop/asha/testfile.txt and say hi")
    time.sleep(.6)
    check("and later", ben.js(menu) == "")
    lists("in #shop/zzz", "Nothing here matches “zzz”. You can type a new name.", "an empty result is said")
    shot(ben, "nothing")
    ben.js("document.querySelector('#input').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}))")
    check("Escape closes the line", ben.js(menu) == "")
    type_("")
    lists("in #shop/src/", "cart.py", "one folder")
    ben.js("""(() => { const real = window.fetch; window.__slow = { real }; window.fetch = async (url, init) => { if (!String(url).startsWith('/api/tags')) return real(url, init); await new Promise(r => setTimeout(r, 1500)); return real(url, init); }; })()""")
    type_("")
    type_("in #shop/as")
    time.sleep(.6)
    check("a slow computer: it says that it looks", ben.js(menu) == "Looking for files…", ben.js(menu))
    ben.js("switchChannel('general')")
    time.sleep(1.6)
    check("a late answer opens nothing in another channel", "asha" not in ben.js(menu), ben.js(menu))
    ben.js(f"switchChannel({json.dumps(key)}); window.fetch = __slow.real")
    type_("")
    maya.js("closePages()")
    lists("in #shop/as", "asha/|asha/testfile.txt", "maya has the same list for her own folder", maya)
    type_("", maya)
    for page in (maya, ben):
        page.js("document.querySelector('#changes-panel').classList.contains('hidden') && Changes.toggle(true)")

    # --- Declined with a reason: ben is told, keeps the text, and sends it again ---
    asks = "document.querySelector('#workspace-asks')"
    ben.js("[...document.querySelectorAll('#workspace-asks button')].forEach(b => b.textContent === 'OK' && b.click())")
    ben.wait(f"{asks}.hidden", "the earlier answers are seen", 400)
    def suggest(name, text, why):
        assert new_file(name) == ""
        draft(ben, "")
        type_text(ben, text.replace("\r\n", "\n"))
        put(ben, ".workspace-note", why)
        click(ben, "Suggest to maya", OPENED)
        says(maya, "#workspace-asks", "ben suggests a change to shop", "maya is asked", 600)
    def answer(button, why):
        if why == "thanks":  # from the grey line in the chat
            maya.js("[...document.querySelectorAll('#changes-panel .page-back')].find(b => b.checkVisibility({visibilityProperty: true}))?.click()")
            maya.wait("!document.querySelector('#app-main > aside:not(.hidden)')", "back in the chat", 100)
            maya.js("[...document.querySelectorAll('#messages .team-look')].filter(b => b.textContent === 'Look at it').at(-1).click()")
        else:
            click(maya, "Look at it", "document.querySelector('#workspace-asks')")
        maya.wait("!!document.querySelector('.review-dialog')", "the change", 200)
        click(maya, "Accept or decline…", "document.querySelector('.review-dialog')")
        put(maya, ".review-share .workspace-extra input", why)
        at = time.monotonic()
        if why == "thanks":
            click(maya, button, "document.querySelector('.review-share')")
        else:  # a slow computer that fails once: it is seen at work, nothing is sent twice, and the words stay
            maya.js("""(() => { const real = window.fetch, box = window.__slow = { sent: 0, real };
                window.fetch = async (url, init) => { if (!String(url).endsWith('/workspace-use/decide')) return real(url, init);
                    box.sent++; await new Promise(r => setTimeout(r, 1500));
                    return box.sent === 1 ? new Response('{"detail":"No connection"}', { status: 503, headers: { 'Content-Type': 'application/json' } }) : real(url, init); }; })()""")
            share = "document.querySelector('.review-share')"
            spin = "[...document.querySelectorAll('.toast .loading-spinner')].some(e => e.checkVisibility({visibilityProperty: true}))"
            shows = "Sending your answer…"
            maya.js(f"(() => {{ const b = [...{share}.querySelectorAll('button')].find(b => b.textContent === '{button}'); b.click(); b.click(); }})()")
            check("at work at once: the buttons are locked", maya.js(f"[...{share}.querySelectorAll('button')].filter(b => b.textContent === '{button}').every(b => b.disabled)"))
            time.sleep(.5)
            check("after 0.2 s a ring and words", maya.js(spin) and shows in maya.js("document.querySelector('.toast')?.textContent || ''"))
            shot(maya, "sending")
            maya.wait(f"{share}.innerText.includes('No connection')", "the error is said", 100)
            check("sent once, the ring is gone, the words are kept", maya.js("__slow.sent") == 1 and not maya.js(spin) and maya.js(f"{share}.querySelector('.workspace-extra input').value") == why, maya.js("__slow.sent"))
            at = time.monotonic()
            click(maya, button, share)
        maya.wait("!document.querySelector('.review-share')", "the window closes", 600)
        print(f"   answered after {time.monotonic() - at:.2f} s")
        maya.js("window.__slow && (window.fetch = __slow.real)")
    time.sleep(30)
    suggest("notes/plan.txt", "first idea\r\nsecond line", "a plan")
    ben.wait(f"{OPENED}?.dataset.path !== 'notes/plan.txt'", "sent", 400)
    close_window(ben)
    answer("Decline all", "add some more lines <b>and</b> few more new files")
    ben.wait("[...document.querySelectorAll('#changes-panel .page-back')].some(b => b.textContent === '← Back to chat (you have an answer)')", "said on the page that covers the chat", 600)
    click(ben, "← Back to chat (you have an answer)", "document.querySelector('#changes-panel')")
    ben.wait(f"!{asks}.hidden && {asks}.innerText.includes('maya did not accept your change to maya/shop') && {asks}.innerText.includes('“add some more lines <b>and</b> few more new files”') && {asks}.innerText.includes('notes/plan.txt')", "ben reads the answer and the reason", 600)
    check("declined: nothing is written", not (shop / "notes").exists())
    shot(ben, "answer")
    ben.call("Page.reload")
    ben.wait("typeof historyLoading !== 'undefined' && !historyLoading && typeof Shared !== 'undefined'", "the page again", 400)
    ben.wait(f"!!{asks} && {asks}.innerText.includes('did not accept')", "the answer is still there after a new start of the page", 600)
    click(ben, "Edit again", asks)
    draft(ben, "first idea\nsecond line")
    check("the reason stands above the text", "maya: “add some more lines" in ben.js("document.querySelector('.workspace-why').textContent"))
    shot(ben, "again")
    type_text(ben, "\nmore", whole=False)
    click(ben, "Suggest to maya", OPENED)
    ben.wait(f"{asks}.hidden", "sent again: the old answer goes", 600)
    close_window(ben)
    says(maya, "#workspace-asks", "ben suggests a change to shop", "maya is asked again", 600)
    answer("Accept all", "thanks")
    ben.wait(f"{asks}.innerText.includes('maya accepted your change to maya/shop') && {asks}.innerText.includes('“thanks”')", "ben reads that it was accepted", 600)
    check("now it is written", (shop / "notes/plan.txt").read_text() == "first idea\nsecond line\nmore")
    check("nothing to edit again", "Edit again" not in ben.js(f"{asks}.innerText"))
    click(ben, "OK", asks)
    ben.wait(f"{asks}.hidden", "seen: gone", 400)
    for page in (maya, ben):  # as before
        page.js("document.querySelector('#changes-panel').classList.contains('hidden') && Changes.toggle(true)")
    time.sleep(30)

    # --- Edit, with ben's agent ---
    click(maya, "Change…", "document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Edit')).click()")
    click(maya, "Save", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Edit", "ben may edit", 600)
    tagged("may edit")
    ask = lambda **a: asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(workspace="maya/shop", channel=key, **a)))
    check("an agent that is not in the channel gets nothing", "Error" in ask(action="files"))
    ben.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben's agent is in", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    time.sleep(1)
    listed = ask(action="files")
    every = asyncio.run(tool(ben.mcp_url, agents["ben"][1], dict(action="list", channel=key)))
    check("ben's own agent sees every workspace and what it may do", "maya/shop" in every and "modify" in every and "delete" not in every, every)
    check("asking again is no new request", "already have access" in ask(action="ask"), ask(action="ask"))
    inside = ask(action="files", path="src")  # one folder at a time, also for agents
    check("ben's own agent sees the files", '"src"' in listed and '"folder": true' in listed and "src/cart.py" in inside and ".env" not in listed + inside, (listed, inside))
    got = json.loads(ask(action="read", path="README.md"))["result"]
    done = ask(action="change", note="A better first line", files=[dict(path="README.md", op="modify", version=got["version"], text="The shop\n"), dict(path="src/new.py", op="create", version="", text="x = 1\n")])
    check("written straight away", "applied" in done and (shop / "README.md").read_text() == "The shop\n" and (shop / "src/new.py").exists(), done)
    gone = ask(action="change", files=[dict(path="old.txt", op="delete", version=json.loads(ask(action="read", path="old.txt"))["result"]["version"], text="")])
    check("deleting is off", (shop / "old.txt").exists(), gone)
    stale = ask(action="change", files=[dict(path="README.md", op="modify", version=got["version"], text="lost update\n")])
    check("an old version never overwrites", (shop / "README.md").read_text() == "The shop\n", stale)
    # Many in a row are one line, and it opens them. All of the same size: separate changes are never taken for one.
    for n in range(4):
        v = json.loads(ask(action="read", path="README.md"))["result"]["version"]
        ask(action="change", note="again", files=[dict(path="README.md", op="modify", version=v, text=f"The shop {n}\n" if n < 3 else "The shop\n"),
                                                       *(dict(path=f"src/part{n}{i}.py", op="create", version="", text="y = 2\n") for i in range(1))])
        time.sleep(1)
    # The lines are read in the chat: a page over it is left first, as a person does.
    maya.js("[...document.querySelectorAll('.page-back')].find(b => b.checkVisibility({visibilityProperty: true}))?.click()")
    maya.wait(f"!({COVERED})", "maya is in the chat")
    folded = "[...document.querySelectorAll('#messages .line-fold')].filter(b => b.checkVisibility({visibilityProperty: true}))"
    maya.wait(f"{folded}.some(b => /^4 times, \\d+ files. Show all/.test(b.textContent))", "one line for many changes", 600)
    rows = "[...document.querySelectorAll('#messages [data-workspace-line]')].filter(r => r.checkVisibility({visibilityProperty: true}) && r.textContent.includes('agent codex changed')).length"
    check("the others are folded away; the first change stands alone, a suggestion came between", maya.js(rows) == 2, maya.js(rows))
    maya.js(f"{folded}.at(-1).click()")
    check("all of them on a click", maya.js(rows) == 5, maya.js(rows))
    maya.js(f"{folded}.at(-1).click()")
    check("ben has no button for it", not ben.js("[...document.querySelectorAll('#messages .team-look')].some(b => b.textContent === 'See what changed')"))
    # Just after a reload, before this channel's requests and grants came (a slow computer): the line still shows the changes.
    with Held(maya, "*/api/workspace-use?channel=*") as held:
        maya.reload()
        time.sleep(1)
        look = "[...document.querySelectorAll('#messages .team-look')].filter(b => b.checkVisibility({visibilityProperty: true}) && b.textContent === 'See what changed').at(-1)"
        maya.wait(f"typeof historyLoading !== 'undefined' && !historyLoading && !!({look})", "the owner's button on the line after a reload", 600)
        bare = "[...document.querySelectorAll('#messages [data-workspace-line]')].filter(r => r.checkVisibility({visibilityProperty: true}) && !r.querySelector(':scope > .team-look:not(.line-fold)')).length"
        maya.wait(f"{bare} === 0", "every line of hers has its button after a reload", 200)
        check("the grants are not known yet", bool(held.waiting()))
        maya.js(f"{look}.click()")
        time.sleep(.5)
        toasts = maya.js("[...document.querySelectorAll('.toast')].map(t => t.innerText).join(' | ')")
        check("nothing says no while they come", "Nothing is left" not in toasts and "answered already" not in toasts, toasts)
    maya.wait("document.querySelector('.review-dialog')?.innerText.includes('README.md')", "the changes from the line, after a reload", 400)
    check("the line shows the changes when clicked before the grants came", True)
    maya.js("document.querySelector('.review-dialog').close()")
    maya.js("[...document.querySelectorAll('#messages .team-look')].filter(b => b.checkVisibility({visibilityProperty: true}) && b.textContent === 'See what changed').at(-1).click()")
    maya.wait("document.querySelector('.review-dialog')?.innerText.includes('README.md')", "the changes from the line", 200)
    maya.js("document.querySelector('.review-dialog').close()")
    # A reload starts in the chat, with no page open beside it: she opens Workspaces from the left panel, as a person does.
    maya.js("document.querySelector('#side-workspace .side-more').click()")
    maya.wait("!document.getElementById('changes-panel').classList.contains('hidden')", "the Workspaces page is open", 200)
    says(maya, "#workspace-list", "See what changed", "maya can look at it", 600)
    shot(maya, "panel")
    click(maya, "See what changed", "document.querySelector('#workspace-list')")
    maya.wait("document.querySelector('.review-dialog')?.innerText.includes('README.md')", "everything in one window", 200)
    maya.js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('README.md')).click()")
    maya.wait("document.querySelector('.review-dialog').innerText.includes('A better first line')", "with what the agent said")
    readable(maya, "the review")
    shot(maya, "later")
    acts = maya.js("[...document.querySelectorAll('.review-dialog button')].filter(b => b.checkVisibility({visibilityProperty: true})).map(b => b.textContent)")
    check("there is only Seen to do", "Seen" in acts and not any("ndo" in a or "Keep" in a for a in acts), acts)
    maya.js("document.querySelector('.review-dialog').close()")
    # ben has the file open, with nothing unsaved. maya's app is older and takes a change back: the open file follows.
    ben.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    files_ready(ben)
    open_file(ben, "README.md")
    wait_text(ben, "The shop\n", "ben sees the text before")
    local_actions_denied("Edit", True)
    check("who may edit writes in it", not file_locked(ben) and not ben.js(f"!!{OPENED}.querySelector('.workspace-suggest')"))
    def take_back():
        got = api(maya, "workspace-use/review", {"channel": "launch", "workspace": made["id"], "member": ben_id})["body"]
        return api(maya, "workspace-use/close", {"channel": "launch", "workspace": made["id"], "member": ben_id, "keep": [], "undo": ["README.md"], "revision": got["revision"], "reason": "Please keep the short name"})
    got = take_back()
    check("an older app can still take it back", got["status"] == 200, got)
    wait_disk(shop / "README.md", b"Shop\n", "one undone, the other kept")
    check("the other file is still there", (shop / "src/new.py").exists())
    wait_text(ben, "Shop\n", "the open file shows the text of now")
    for page in (maya, ben):
        page.wait("[...document.querySelectorAll('#messages .system-msg, #messages *')].some(m => m.textContent.trim().startsWith('maya undid what ben changed in 1 file in maya/shop'))", "a grey note for everyone", 400)
    # Again, and ben types on in the text: what he typed is never taken away.
    old = json.loads(ask(action="read", path="README.md"))["result"]
    ask(action="change", files=[dict(path="README.md", op="modify", version=old["version"], text="Second try\n")])
    wait_text(ben, "Second try\n", "the open file follows the agent too")
    type_text(ben, "typed by ben\n", whole=False)
    wait_disk(shop / "README.md", b"Second try\ntyped by ben\n", "saved by itself")
    ben.wait(f"{OPENED}.querySelector('.workspace-state').textContent === 'Saved'", "and said", 300)
    got = take_back()
    check("typed text is never lost", got["status"] == 409 and (shop / "README.md").read_text() == "Second try\ntyped by ben\n" and file_text(ben) == "Second try\ntyped by ben\n", got)
    # An earlier text comes back from Versions, for everyone. Nobody needs an undo of the owner.
    click(ben, "Versions", OPENED)
    entries = f"[...{OPENED}.querySelectorAll('.workspace-versions button')]"
    ben.wait(f"{entries}.length >= 2", "the earlier texts", 400)
    shot(ben, "versions")
    for n in range(ben.js(f"{entries}.length")):
        ben.js(f"{entries}[{n}].click()")
        try:
            ben.wait(f"{OPENED}.querySelector('.workspace-version')?.innerText.includes('Second try') && !{OPENED}.querySelector('.workspace-version').innerText.includes('typed by ben')", "this one?", 20)
            break
        except AssertionError:
            pass
    else:
        raise AssertionError("the text before ben's words is not among the versions")
    ben.js("window.confirm = t => { window.__asked = t; return true; }")
    ben.js(f"[...{OPENED}.querySelectorAll('button')].find(b => b.textContent.startsWith('Bring this version back')).click()")
    wait_disk(shop / "README.md", b"Second try\n", "the earlier text is back")
    wait_text(ben, "Second try\n", "and shown")
    close_window(ben)
    says(ben, "#workspace-asks", "maya undid your change in maya/shop", "it waits above the message box until ben has seen it", 400)
    check("with the reason", "Please keep the short name" in ben.js("document.querySelector('#workspace-asks').textContent"), ben.js("document.querySelector('#workspace-asks').textContent"))
    shot(ben, "undone")
    while ben.js("!document.querySelector('#workspace-asks').hidden"):
        click(ben, "OK", "document.querySelector('#workspace-asks')")
        time.sleep(.5)
    # Seen: the list is empty, the files stay as they are.
    before = {p: p.read_bytes() for p in shop.rglob("*") if p.is_file() and ".git/" not in str(p)}
    says(maya, "#workspace-list", "See what changed", "there is still something to look at", 600)
    click(maya, "See what changed", "document.querySelector('#workspace-list')")
    maya.wait("document.querySelector('.review-dialog')?.innerText.includes('new.py')", "the rest", 200)
    click(maya, "Seen", "document.querySelector('.review-dialog')")
    maya.wait("!document.querySelector('.review-dialog') && !document.querySelector('#workspace-list').textContent.includes('See what changed')", "seen: nothing is left to look at", 600)
    check("and no file was touched", before == {p: p.read_bytes() for p in shop.rglob("*") if p.is_file() and ".git/" not in str(p)})

    # --- A shared agent is no way around ---
    maya.js("document.querySelector('#members-btn').click()")
    theirs = "[...document.querySelectorAll('.member-row')].find(r => r.querySelector('.member-name')?.textContent === 'ben/codex')"
    maya.wait(f"!!{theirs}?.querySelector('button')", "maya sees ben's agent", 400)
    maya.js(f"{theirs}.querySelector('button').click()")
    ben.wait("/maya wants to use codex/i.test(document.querySelector('#agent-requests').textContent)", "ben is asked", 600)
    ben.js("document.querySelector('#agent-requests .accept').click()")
    maya.js("document.querySelector('#members-dialog').close()")
    for _ in range(50):
        said = ask(action="files")
        if "Others can ask you too" in said:
            break
        time.sleep(.2)
    # Without the message that asks for it: nobody could tell whose rights count, so nothing is given.
    check("an agent others may use can't open a member's workspace", said.startswith("Error") and "Others can ask you too" in said and "old.txt" not in said, said)

    # --- Full access needs the warning; taking access away works at once ---
    click(maya, "Change…", "document.querySelector('#workspace-list')")
    maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith('Full access')).click()")
    readable(maya, "the access choice")
    check("full access waits for the warning", maya.js("[...document.querySelectorAll('.review-share .review-main')].at(-1).disabled && !document.querySelector('.workspace-danger').hidden"))
    shot(maya, "full")
    maya.js("document.querySelector('.workspace-danger input').click()")
    click(maya, "Save", "document.querySelector('.review-share')")
    says(ben, "#workspace-list", "Full access", "ben has full access", 600)
    old = api(ben, "workspace-use/read", {**base, "path": "old.txt"})["body"]
    api(ben, "workspace-use/change", {**base, "files": [dict(path="old.txt", op="delete", version=old["version"], text="")], "note": ""})
    check("now deleting works", not (shop / "old.txt").exists())
    # By hand: a new file, Windows line ends stay, deleting
    (shop / "win.txt").write_bytes(b"a\r\nb\r\n")
    (shop / "mixed.txt").write_bytes(b"a\r\nb\n")
    evil = "<img src=x onerror=window.__hit=1>.txt"
    (shop / evil).write_text("<script>window.__hit=1</script>\n")
    says(ben, "#workspace-list", "Full access", "still open")
    ben.js("(b => { b.click(); b.click(); })([...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'Open files'))")
    time.sleep(1.5)
    check("a double click opens one window", ben.js("document.querySelectorAll('.workspace-window').length") == 1)
    files_ready(ben, 4)
    local_actions_denied("Full access", True)
    check("the new files are listed", {"win.txt", "mixed.txt", evil} <= find_files(ben, "").keys(), find_files(ben, ""))
    open_file(ben, evil)
    wait_text(ben, "<script>window.__hit=1</script>\n", "a file with code in its name")
    check("names and texts are never run", not ben.js("window.__hit") and not ben.js(f"!!{WINDOW}.querySelector('img:not(.workspace-face img, .live-face img), script')"), ben.js(f"[...{WINDOW}.querySelectorAll('img')].map(i => i.outerHTML)"))
    open_file(ben, "mixed.txt")
    check("a mixed file is only shown", "two kinds of line ends" in ben.js(f"{OPENED}.innerText") and file_locked(ben), ben.js(f"{OPENED}.innerText"))
    type_text(ben, "x")
    open_file(ben, "win.txt")
    wait_text(ben, "a\nb\n", "a Windows file")
    check("that can be edited", not file_locked(ben))
    time.sleep(2)
    check("opening is no change", (shop / "win.txt").read_bytes() == b"a\r\nb\r\n" and (shop / "mixed.txt").read_bytes() == b"a\r\nb\n")
    ben.js(f"window.__t = performance.now(); window.__saved = 0; new MutationObserver(() => {{ if (!__saved && {OPENED}?.querySelector('.workspace-state').textContent === 'Saved') window.__saved = performance.now() - __t; }}).observe({OPENED}.querySelector('.workspace-state'), {{childList: true, characterData: true, subtree: true}}); 0")
    type_text(ben, "a\nB\n")
    save_key(ben)
    wait_disk(shop / "win.txt", b"a\r\nB\r\n", "only the changed line differs")
    ben.wait("!!window.__saved", "and the window says that it is saved", 400)
    print("from typing to Saved:", round(ben.js("__saved")), "ms", flush=True)
    ben.js("window.confirm = () => true")  # the page was loaded again since the answer was set before
    ben.js(f"{WINDOW}.querySelector('.wt-tool[aria-label=\"New file\"]').click()")
    put(ben, ".review-share input", "win.txt")
    click(ben, "Create", "document.querySelector('.review-share')")
    says(ben, ".review-share", "exists already", "a name that is taken")
    put(ben, ".review-share input", "src/tokenizer.py")
    click(ben, "Create", "document.querySelector('.review-share')")
    ben.wait(f"{OPENED}?.dataset.path === 'src/tokenizer.py' && !!{OPENED}.querySelector('.cm-content')", "the new file is open", 400)
    end = time.monotonic() + 5  # the list follows the open file by a moment
    while "src/tokenizer.py" not in (listed := find_files(ben, "tokenizer")) and time.monotonic() < end:
        time.sleep(.1)
    check("and in the list", "src/tokenizer.py" in listed, listed)
    type_text(ben, "words = []\n")
    shot(ben, "new")
    save_key(ben, mac=True)
    wait_disk(shop / "src/tokenizer.py", b"words = []\n", "written")

    def menu_of(path, choice):
        """The right mouse button on a file, then one of its commands."""
        put(ben, ".workspace-window .wt-find", path)
        row = f"[...{WINDOW}.querySelectorAll('[aria-label=Files] [role=treeitem]')].find(e => e.dataset.path === {json.dumps(path)})"
        ben.wait(f"!!{row}", "the row of " + path)
        ben.js(f"{row}.dispatchEvent(new MouseEvent('contextmenu', {{bubbles: true, cancelable: true, clientX: 60, clientY: 200}}))")
        click(ben, choice, f"{WINDOW}.querySelector('.wt-menu')")
        put(ben, ".workspace-window .wt-find", "")
    menu_of("win.txt", "Rename")
    check("the old name stands there", ben.js("document.querySelector('.review-share input').value") == "win.txt")
    put(ben, ".review-share input", "src/new.py")
    click(ben, "Rename", "document.querySelector('.review-share')")
    says(ben, ".review-share", "exists already", "a name that is taken")
    put(ben, ".review-share input", "src/win2.txt")
    click(ben, "Rename", "document.querySelector('.review-share')")
    wait_file(shop / "win.txt", "the old name is gone", there=False)
    wait_file(shop / "src/win2.txt", "the new name is there")  # first one is taken away, then the other is made
    wait_disk(shop / "src/win2.txt", b"a\r\nB\r\n", "with the text, line ends too")
    ben.wait(f"{OPENED}?.dataset.path === 'src/win2.txt'", "and it is open", 400)
    ben.js("window.confirm = () => false")
    menu_of("src/win2.txt", "Delete")
    time.sleep(1)
    check("deleting asks first", (shop / "src/win2.txt").exists())
    ben.js("window.confirm = () => true")
    menu_of("src/win2.txt", "Delete")
    wait_file(shop / "src/win2.txt", "deleted", there=False)
    for _ in range(100):
        if not find_files(ben, "win2"):
            break
        time.sleep(.1)
    check("gone from the list, and its tab", not find_files(ben, "win2") and "src/win2.txt" not in ben.js(f"[...{WINDOW}.querySelectorAll('.workspace-tab-name')].map(b => b.title)"), find_files(ben, "win2"))
    close_window(ben)
    hidden = api(ben, "workspace-use/read", {**base, "path": ".env"})
    check("hidden files stay hidden even so", hidden["status"] >= 400 and "never-leaves" not in json.dumps(hidden), hidden)
    # The same text stays in the box while the permission goes: the list of before must not stay.
    ben.js("Changes.toggle(false)")
    type_("look at #shop /READ")
    ben.wait(f"{menu}.includes('README.md')", "the list while it is allowed", 300)
    click(maya, "Remove access", "document.querySelector('#workspace-list')")
    ben.wait(f"{menu} === 'Ask maya for permission first. Then the files are listed here.'", "the open list is gone with the permission", 600)
    type_("")
    ben.js("Changes.toggle(true)")
    says(ben, "#workspace-list", "maya denied access", "ben is told", 600)
    tagged("declined")
    check("and nothing can be read any more", api(ben, "workspace-use/read", {**base, "path": "README.md"})["status"] >= 400)

    # --- Long use: windows leave nothing behind ---
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": ben_id, "rights": dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])})
    says(ben, "#workspace-list", "Edit", "allowed again", 1300)  # the fast steps above use up the member's requests for one minute
    maya.js("Workspaces.show()")
    maya.wait("[...document.querySelectorAll('#workspace-list .workspace-use strong')].some(e => e.textContent === 'ben')", "maya sees it")
    # "Too many requests" must not leave an old answer on the screen.
    ben.js("""(() => { const real = window.fetch; let refuse = 1;
        window.fetch = (u, o) => refuse && String(u).startsWith('/api/workspace-use?') ? (refuse--, Promise.resolve(new Response('{"detail":"Wait"}', {status: 429}))) : real(u, o); })()""")
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": ben_id, "rights": dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])})
    says(ben, "#workspace-list", "Read only", "asked again after a refusal", 1300)
    api(maya, "workspace-use/answer", {"channel": "launch", "workspace": made["id"], "member": ben_id, "rights": dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])})
    says(ben, "#workspace-list", "Edit", "and back", 1300)
    def used(page):
        page.wait("!document.querySelector('.toast')", "notices gone")
        page.call("HeapProfiler.collectGarbage")
        return page.js("[performance.memory.usedJSHeapSize / 1e6, document.querySelectorAll('*').length]")
    def rounds(n):
        for n in range(n):
            click(ben, "Open files", "document.querySelector('#workspace-list')")
            for _ in range(200):
                if ben.js(f"{WINDOW}?.querySelectorAll('[role=treeitem]').length > 2"):
                    break
                time.sleep(.05)
            else:
                raise AssertionError("files: " + ben.js("document.querySelector('#workspace-list').innerText + (document.querySelector('.workspace-window')?.innerText || 'no window')"))
            time.sleep(1.2), maya.js("1")  # a person is not faster, and the host allows 240 requests a minute
            open_file(ben, "README.md" if n % 2 else "src/cart.py")  # with an editor each time
            close_window(ben)
            ben.wait(f"!{WINDOW}", "closed")
            click(maya, "Change…", "document.querySelector('#workspace-list')")
            maya.js("document.querySelector('.review-share').close()")
    for _ in range(30):  # the minute before was busy; both connections stay in use
        time.sleep(1)
        maya.js("1"), ben.js("1")
    rounds(10)
    before = used(ben), used(maya)
    rounds(30)
    after = used(ben), used(maya)
    print("30 rounds, MB and elements:", before, "->", after)
    check("no window stays behind", all(b[1] - a[1] <= 30 and b[0] - a[0] < 2 for a, b in zip(before, after)), (before, after))
    ben.js("window.__old = fetch; window.fetch = (u, o) => String(u).includes('/files') ? Promise.reject(new TypeError('Failed to fetch')) : __old(u, o)")
    click(ben, "Open files", "document.querySelector('#workspace-list')")
    ben.wait("(document.querySelector('#toasts')?.innerText || '').includes('can’t be reached')", "a lost connection is said in words")
    ben.js("window.fetch = __old")
    click(maya, "Remove access", "document.querySelector('#workspace-list')")

    # --- The other way round: ben owns, the host asks ---
    # Ben has the project too. He adds it as any workspace, with the name everyone uses: it is the same workspace, his own files.
    bens = folder(ben, "bens-shop")
    ben.js(f"window.__pick = {json.dumps(workspaces.pick(ben.tmp / 'data', bens))}; 1")
    ben.js("window.pywebview = {api: {choose_workspace_folder: async () => window.__pick}}; Workspaces.refresh()")  # gone with the reload
    click(ben, "New workspace…", "document.querySelector('#workspace-list')")
    ben.wait("!!document.querySelector('#workspace-name')", "the form")
    put(ben, "#workspace-name", "another")
    check("no hint for a new name", not ben.js("document.querySelector('.workspace-new [role=status]').textContent"))
    put(ben, "#workspace-name", "Shop")
    hint = ben.js("document.querySelector('.workspace-new [role=status]').textContent")
    check("the form says what the same name means", hint == "Yours is listed as ben/shop.", hint)
    shot(ben, "same-name")
    click(ben, "Choose folder…", "document.querySelector('.workspace-new')")
    ben.wait("document.querySelector('.workspace-new .review-main').disabled === false", "the folder is chosen")
    click(ben, "Create", "document.querySelector('.workspace-new')")
    ben.wait("!document.querySelector('#workspace-name') && document.querySelector('#workspace-list .workspace').textContent.includes('bens-shop')", "his own folder is connected", 400)
    both = [api(p, f"workspaces?channel={c}")["body"]["workspaces"] for p, c in ((maya, "launch"), (ben, key))]
    check("one workspace with two copies", [[w["id"] for w in rows] for rows in both] == [[made["id"]]] * 2, both)
    again = api(ben, f"workspaces?channel={key}", {"name": "shop", "folder": workspaces.pick(ben.tmp / "data", folder(ben, "third"))["pick"]})
    check("a second folder under the same name is refused", again["status"] == 409 and "already have a workspace named shop" in json.dumps(again["body"]), again)
    # Under another name it is a workspace of its own. Each name leads to the right person's files.
    mine = ben.tmp / "third"
    (mine / "README.md").write_text("Ben's own project\n")
    own = api(ben, f"workspaces?channel={key}", {"name": "myproject", "folder": workspaces.pick(ben.tmp / "data", mine)["pick"]})["body"]
    maya.wait(f"{side}.some(t => t.startsWith('ben/myproject')) && {side}.some(t => t.startsWith('ben/shop')) && {side}.includes('shop')", "maya sees both of ben's beside her own", 600)
    ben.wait(f"{side}.includes('myproject') && {side}.includes('shop') && {side}.some(t => t.startsWith('maya/shop'))", "ben sees his two and maya's", 600)
    member = next(w for w in api(maya, "workspace-use?channel=launch")["body"]["workspaces"] if w["id"] == own["id"])["copies"][0]["member"]
    api(maya, "workspace-use/ask", {"channel": "launch", "workspace": own["id"], "owner": member})
    asker = next(w for w in api(ben, f"workspace-use?channel={key}")["body"]["workspaces"] if w["id"] == own["id"])
    check("ben is asked for myproject, not for shop", "maya" in json.dumps(asker), asker)
    allowed = api(ben, "workspace-use/answer", {"channel": key, "workspace": own["id"], "member": "owner", "rights": {"read": True, "review": "before"}})
    check("ben allows it", allowed["status"] == 200, allowed)
    got = api(maya, "workspace-use/read", {"channel": "launch", "workspace": own["id"], "owner": member, "path": "README.md"})
    check("myproject opens ben's project", "Ben's own project" in json.dumps(got["body"]), got)
    other = api(maya, "workspace-use/read", {"channel": "launch", "workspace": made["id"], "owner": member, "path": "README.md"})
    check("and nothing of his shop is open by that", other["status"] >= 400, other)
    api(ben, f"workspaces/{own['id']}?channel={key}", method="DELETE")
    maya.wait(f"!{side}.some(t => t.includes('myproject'))", "removed for both", 600)
    maya.js("Workspaces.show()")
    says(maya, "#workspace-list", "ben/shop", "maya sees ben's copy", 600)
    click(maya, "Ask for access", "document.querySelector('#workspace-list')")
    allow(ben, "maya", "Edit")
    click(ben, "Allow", "document.querySelector('.review-share')")
    says(maya, "#workspace-list", "Edit", "maya may edit", 600)
    who = next(c for c in api(maya, "workspace-use?channel=launch")["body"]["workspaces"][0]["copies"])["member"]
    back = {"channel": "launch", "workspace": made["id"], "owner": who}
    got = api(maya, "workspace-use/read", {**back, "path": "README.md"})["body"]
    mayas = (shop / "README.md").read_text()
    api(maya, "workspace-use/change", {**back, "files": [dict(path="README.md", op="modify", version=got["version"], text="From maya\n")], "note": ""})
    check("only ben's copy changed", (bens / "README.md").read_text() == "From maya\n" and (shop / "README.md").read_text() == mayas, [(bens / "README.md").read_text(), (shop / "README.md").read_text()])
    lines = maya.js("[...document.querySelectorAll('#messages .system-msg, #messages .message')].map(e => e.textContent).join('\\n')")
    for line in ("ben asked to use maya/shop.", "maya lets ben use maya/shop: Read only.", "ben suggested a change to 1 file in maya/shop.", "maya accepted 1 file from ben in maya/shop.",
                 "ben’s agent codex changed 2 files in maya/shop.", "maya does not let ben use maya/shop.", "ben lets maya use ben/shop: Edit."):
        check("everyone reads: " + line, line in lines, lines)
    plain = maya.js("[...document.querySelectorAll('#messages .system-msg, #messages .message')].filter(e => !e.dataset.workspaceFile).map(e => e.textContent).join('\\n')")
    check("and never a file name", "README" not in plain and "cart.py" not in plain, plain)
    sent = maya.js("[...document.querySelectorAll('#messages [data-workspace-file]')].map(e => e.dataset.workspaceFile)")
    check("a line about one file has only a mark for it", sent and all(len(x) == 24 and set(x) <= set("0123456789abcdef") for x in sent), sent)
    kept = " ".join(p.read_text(errors="ignore") for p in maya.tmp.glob("data/**/*.jsonl"))
    check("the host's log has no file name either", "ben edited a file in maya/shop." in kept and not any(x in kept for x in ("edited README", "edited src", "edited win")), kept[-1500:])
    for page, name in ((maya, "maya"), (ben, "ben")):
        for width, height in ((1280, 800), (360, 740)):
            page.resize(width, height)
            time.sleep(.3)
            check(f"{name}'s page fits at {width}", page.js("document.documentElement.scrollWidth <= innerWidth"))
    shot(ben, "phone")
    # --- Removing: a member not while others use it, the host always; also for someone who was away ---
    ben.resize(1280, 800)
    refused = api(ben, f"workspaces/{made['id']}?channel={key}", method="DELETE")
    check("ben can't remove what maya uses", refused["status"] == 409 and "still uses" in refused["body"]["detail"], refused)
    ben.js("Workspaces.show()")
    ben.wait("[...document.querySelectorAll('.workspace-x, .workspace-manage button')].filter(b => b.disabled).length === 2", "both are grey for ben")
    check("the host renames", api(maya, f"workspaces/{made['id']}?channel=launch", {"name": "store"}, method="PATCH")["status"] == 200)
    ben.js("Workspaces.show()")
    says(ben, "#workspace-list", "maya/store", "ben reads the new name", 600)
    check("the host removes", api(maya, f"workspaces/{made['id']}?channel=launch", method="DELETE")["status"] == 200)
    again = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    rows = api(ben, f"workspaces?channel={key}")["body"]["workspaces"]
    check("the new one is another one, without ben's folder", [r["id"] for r in rows] == [again["id"]] and again["id"] != made["id"] and not rows[0]["linked"], rows)
    check("old rights don't reach it", api(maya, "workspace-use/read", {**back, "path": "README.md"})["status"] != 200
          and api(maya, "workspace-use/read", {**back, "workspace": again["id"], "path": "README.md"})["status"] != 200)
    check("all files are still there", (bens / "README.md").read_text() == "From maya\n" and (shop / "README.md").exists())
    check("ben may remove it now", api(ben, f"workspaces/{again['id']}?channel={key}", method="DELETE")["status"] == 200
          and not api(maya, "workspaces?channel=launch")["body"]["workspaces"])
    print("workspace_use: all passed")
