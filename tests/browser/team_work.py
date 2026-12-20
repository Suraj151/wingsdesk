"""Two real installations, two real clones of one repository: who works on what, the same lines, and a commit.

Nothing is faked. Run: ../../.tools/desktop-qt/bin/python team_work.py [--shots FOLDER]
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
from live_harness import ROOT, LiveRoom

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
API = """fetch('/api/%s', {method: %s, headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}, body: %s})
    .then(async r => ({status: r.status, body: await r.json()}))"""
PANEL, DIALOG = "document.querySelector('#workspace-list')", "document.querySelector('.review-share')"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def api(page, path, body=None):
    return page.js(API % (path, "'POST'" if body is not None else "'GET'", f"JSON.stringify({json.dumps(body)})" if body is not None else "undefined"))


def shot(page, name):
    if SHOTS:
        time.sleep(.4)
        (SHOTS / f"team-{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def click(page, text, within="document"):
    page.wait(f"[...({within})?.querySelectorAll('button') || []].some(b => b.textContent === {json.dumps(text)} && b.checkVisibility() && !b.disabled)", "button " + text, 400)
    page.js(f"[...{within}.querySelectorAll('button')].find(b => b.textContent === {json.dumps(text)} && b.checkVisibility()).click()")


def put(page, selector, text):
    page.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


def says(page, selector, text, what, tries=900):
    page.wait(f"document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})", what, tries)


def silent(page, selector, text, what, tries=900):
    page.wait(f"!document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})", what, tries)


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def lines(changes=()):
    rows = [f"line {i}" for i in range(1, 61)]
    for number, text in dict(changes).items():
        rows[number - 1] = text
    return "\n".join(rows) + "\n"


def readable(page, what):
    page.js(AUDIT)
    before = page.js("document.documentElement.dataset.theme || ''")
    page.wait("!document.querySelector('.toast')", "notices gone", 900)
    for name in THEMES:
        page.js(f"document.documentElement.dataset.theme = {json.dumps(name)}")
        time.sleep(.3)
        bad = page.js("__contrast()")
        check(f"{what} is readable in {name}", not bad, bad)
    page.js(f"document.documentElement.dataset.theme = {json.dumps(before)}")


async def tool(url, token, name, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool(name, args)).content[0].text


def started(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
    page.open_page()
    page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history")
    page.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")


def joined(maya, ben):
    # The entry for hosting comes with the first answer about sharing.
    maya.wait("Shared.canHost() && Shared.canJoin()", "the page knows what can be shared: before that, + makes a private channel", 400)
    maya.wait("""(() => {
        document.querySelector('#channel-add-menu')?.remove();
        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility()).click();
        const ready = document.querySelectorAll('#channel-add-menu button').length === 3;
        document.querySelector('#channel-add-menu')?.remove();
        return ready; })()""", "a shared channel can be made")
    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility()).click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
    put(maya, "#new-shared-dialog input", "launch")
    maya.js("document.querySelector('#new-shared-dialog .primary').click()")
    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    if maya.js("username") == "user":
        put(maya, "#invite-dialog input", "maya")
    maya.js("document.querySelector('#invite-dialog .primary').click()")
    maya.wait("!!window.__copied", "invite copied", 400)
    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility()).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put(ben, "#join-dialog input", maya.js("__copied"))
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
    put(ben, "#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    return ben.js("activeChannel")


def grey(page):
    return page.js("[...document.querySelectorAll('#messages .system-msg')].map(m => m.textContent).join('\\n')")


with LiveRoom() as maya, LiveRoom() as ben:
    agent = ben.register("codex")

    def alive():
        while True:
            try:
                ben.post(f"/api/heartbeat/{agent[0]}", {}, agent[1])
            except Exception:
                pass
            time.sleep(4)
    threading.Thread(target=alive, daemon=True).start()
    for page in (maya, ben):
        started(page)
    key = joined(maya, ben)

    server = maya.tmp / "server.git"
    first = maya.tmp / "first"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(server)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(first)], check=True)
    (first / "cart.py").write_text(lines())
    (first / "notes.txt").write_text("notes\n")
    git(first, "add", "-A")
    git(first, "commit", "-qm", "Start")
    git(first, "remote", "add", "origin", str(server))
    git(first, "push", "-q", "origin", "main")
    copies = {}
    for page, name in ((maya, "maya"), (ben, "ben")):
        copies[name] = (page.tmp / "shop").resolve()
        subprocess.run(["git", "clone", "-q", str(server), str(copies[name])], check=True)
        git(copies[name], "checkout", "-q", "-b", name + "-work")
    made = api(maya, "workspaces?channel=launch", {"name": "shop"})["body"]
    workspaces.link(maya.tmp / "data", made["link_id"], copies["maya"])
    mine = {}
    ben.wait("typeof activeChannel === 'string'", "page")
    for _ in range(100):
        mine = next((w for w in api(ben, f"workspaces?channel={key}")["body"]["workspaces"] if w["name"] == "shop"), {})
        if mine:
            break
        time.sleep(.2)
    workspaces.link(ben.tmp / "data", mine["link_id"], copies["ben"])
    for page in (maya, ben):
        page.js("document.querySelector('#changes-toggle').click()")

    # --- Nothing is shared before the person says so ---
    (copies["maya"] / "cart.py").write_text(lines({10: "SECRET-CODE of maya", 11: "more of maya"}))
    (copies["maya"] / "api-token.txt").write_text("never-leaves\n")
    time.sleep(2)
    check("nothing is shared by itself", api(ben, f"team-work?channel={key}")["body"]["work"] == [])
    click(maya, "Show what I’m working on…", PANEL)
    maya.wait("!!document.querySelector('.team-preview')", "the preview", 400)
    seen = maya.js(DIALOG + ".innerText")
    check("the preview names what others will see", "cart.py · 2 lines" in seen and "maya-work" in seen and "Never your code" in seen, seen)
    check("secret names are left out", "api-token" not in seen, seen)
    check("the team's branch is found", maya.js(DIALOG + ".querySelector('select').value") == "origin/main")
    shot(maya, "preview")
    readable(maya, "the preview")
    put(maya, ".review-share input", "Online shop checkout")
    click(maya, "Show it to the channel", DIALOG)
    says(ben, "#workspace-list", "maya: Online shop checkout", "ben sees maya's card")
    says(ben, "#messages", "maya is working on “Online shop checkout” in shop", "a grey line says it")
    told = json.dumps(api(ben, f"team-work?channel={key}")["body"])
    check("never code, folders or secret names", "SECRET-CODE" not in told and str(copies["maya"]) not in told and "api-token" not in told, told)

    # --- Other lines of the same file are fine ---
    (copies["ben"] / "cart.py").write_text(lines({40: "ben"}))
    click(ben, "Show what I’m working on…", PANEL)
    ben.wait("!!document.querySelector('.team-preview')", "the preview", 400)
    put(ben, ".review-share input", "Payment errors & <retries>")
    click(ben, "Show it to the channel", DIALOG)
    says(maya, "#workspace-list", "ben: Payment errors & <retries>", "maya sees ben's card as text")
    time.sleep(4)
    check("other lines of one file are no warning", "same lines" not in grey(maya) + maya.js("document.querySelector('#team-asks').innerText"))

    # --- The same lines ---
    (copies["ben"] / "cart.py").write_text(lines({40: "ben", 11: "ben too"}))
    for page, who in ((maya, "ben"), (ben, "maya")):
        says(page, "#team-asks", f"You and {who} are changing the same lines", who + " warned", 1500)
        says(page, "#team-asks", "cart.py (line 11)", "where exactly")
    says(maya, "#messages", "are changing the same lines in shop: cart.py. Talk before you push.", "the channel knows")
    shot(maya, "clash")
    shot(ben, "clash-guest")
    readable(maya, "the warning")
    time.sleep(25)
    check("said once", grey(maya).count("are changing the same lines") == 1, grey(maya))
    click(ben, "Discuss", "document.querySelector('#team-asks')")
    check("Discuss prepares words and sends nothing", ben.js("document.querySelector('#input').value").startswith("@maya we are both changing cart.py (line 11)"), ben.js("document.querySelector('#input').value"))
    ben.js("document.querySelector('#input').value = ''")
    read = asyncio.run(tool(ben.mcp_url, agent[1], "chat_team_work", dict(channel=key)))
    check("an agent can look", "Online shop checkout" in read and '"met": [{' in read and "SECRET-CODE" not in read, read)
    click(ben, "Not a problem", "document.querySelector('#team-asks')")
    for page in (maya, ben):
        page.wait("document.querySelector('#team-asks').hidden", "quiet on both sides", 900)
    says(maya, "#messages", "ben says the overlap with maya in shop is not a problem.", "said openly")

    # --- A commit: first not pushed, then it goes together, then it clashes ---
    (copies["ben"] / "cart.py").write_text(lines({40: "ben"}))
    git(copies["ben"], "commit", "-qam", "Check payment errors")
    commit = git(copies["ben"], "rev-parse", "HEAD")
    says(maya, "#messages", "no longer change the same lines in shop", "the overlap is gone", 1500)
    click(ben, "Share a commit…", PANEL)
    ben.wait("!!document.querySelector('.team-commits')", "the list", 400)
    check("it says what is not pushed", "not pushed yet" in ben.js("document.querySelector('.team-commits').innerText"))
    put(ben, ".review-share .workspace-extra input", "Please try it")
    shot(ben, "commit")
    readable(ben, "the commit list")
    click(ben, "Share it", DIALOG)
    says(maya, "#workspace-list", f"ben shared {commit[:7]}: Check payment errors", "the card")
    before = {p: p.read_bytes() for p in sorted(copies["maya"].rglob("*")) if p.is_file() and ".git/" not in str(p)}, git(copies["maya"], "status", "--porcelain"), git(copies["maya"], "rev-parse", "HEAD")
    card = f"document.querySelector('[data-commit=\"{commit}\"]')"
    click(maya, "Try it with my files", card)
    says(maya, "#workspace-list", "Ask ben to push it", "not on the server yet")
    git(copies["ben"], "push", "-q", "origin", "ben-work")
    click(maya, "Try it with my files", card)
    says(maya, "#workspace-list", "It goes together with your files. 1 file would change.", "fetched and tried")
    shot(maya, "try")
    (copies["maya"] / "cart.py").write_text(lines({10: "SECRET-CODE of maya", 11: "more of maya", 40: "maya now too"}))
    click(maya, "Try it with my files", card)
    says(maya, "#workspace-list", "It clashes with your files in cart.py", "a clash is found before any merge")
    (copies["maya"] / "cart.py").write_text(lines({10: "SECRET-CODE of maya", 11: "more of maya"}))
    after = {p: p.read_bytes() for p in sorted(copies["maya"].rglob("*")) if p.is_file() and ".git/" not in str(p)}, git(copies["maya"], "status", "--porcelain"), git(copies["maya"], "rev-parse", "HEAD")
    check("trying changed nothing in the folder", before == after)
    ben.js("Changes.toggle(false)")
    ben.js("[...document.querySelectorAll('#messages .team-look')].at(-1).click()")
    ben.wait(f"!!{card}?.checkVisibility()", "from the grey line to the commit", 400)
    click(maya, "Review with my agent", card)
    check("the request is prepared, not sent", f"please review commit {commit[:7]}" in maya.js("document.querySelector('#input').value"))
    maya.js("document.querySelector('#input').value = ''")

    # --- Pausing, another branch, stopping ---
    git(copies["maya"], "checkout", "-q", "-b", "private-idea")
    says(maya, "#workspace-list", "You switched to branch private-idea.", "another branch pauses it", 1500)
    says(ben, "#workspace-list", "Paused", "ben sees only that it is paused")
    check("the new branch is not told", "private-idea" not in json.dumps(api(ben, f"team-work?channel={key}")["body"]))
    click(maya, "Stop showing", PANEL)
    silent(ben, "#workspace-list", "Online shop checkout", "the card is gone")
    says(ben, "#messages", "maya no longer shows their work in shop.", "said openly")
    click(ben, "Pause", PANEL)
    says(ben, "#workspace-list", "You paused it.", "paused")

    # --- What must be refused ---
    good = dict(channel=key, workspace=mine["id"])
    for path, body in (("share", dict(good, task="")), ("share", dict(good, task="x", team="--upload-pack=x")), ("preview", dict(good, workspace="0" * 32)),
                       ("commit", dict(good, commit="0" * 40)), ("try", dict(good, commit="--help")), ("quiet", dict(good, member="owner")),
                       ("stop", dict(channel="general", workspace=mine["id"])), ("share", dict(good, task=["x"]))):
        got = api(ben, "team-work/" + path, body)
        check(f"refused: {path} {sorted(body.items())[-1]}"[:70], (400 <= got["status"] < 500) or path == "try" and got["body"].get("state") == "missing", got)
    for size in ((375, 740), (1280, 800)):
        maya.call("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1], deviceScaleFactor=1, mobile=False)
        time.sleep(.4)
        maya.js(AUDIT)
        bad = maya.js("__audit('#changes-panel')")
        if bad:
            print("wide:", maya.js("[...document.querySelectorAll('body *')].filter(e => e.checkVisibility() && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.tagName + '#' + e.id + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right)).slice(0, 12)"))
        check(f"the panel fits at {size[0]}", not bad, bad)
    for room in (maya, ben):
        check("no server errors", "Traceback" not in (room.log() if callable(getattr(room, "log", None)) else ""))
print("all passed")
