"""Everything around one workspace in many channels: what a person did before must still work, from every way in.

Workspaces are added, renamed, removed, linked, unlinked and tracked with Git from the left panel, the Workspaces page,
a # tag in a message, the search of All workspaces and the keyboard; with the page closed and open; while another
window (the other member's view of this computer) changes them; with two channels. Then deleting a channel that has
them, two-member mentions from every way a message is sent, and Help → Check for updates with the network answered
by the test. Real clicks and keys where a person uses them (see workflow_tools). A failed way does not stop the others.
Run: ../../.tools/desktop-qt/bin/python workflows_around.py [--only WORDS,WORDS] [--shots FOLDER]
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from live_harness import ROOT, LiveRoom
from panel_tools import Agent
from workflow_tools import User, run, same, way

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SPACE, FOLDER, GIT, CHANNEL, MENTION, UPDATE = ("Workspaces: add, rename, remove", "Link and unlink a folder", "Git track",
                                                "Delete a channel", "Two-member mentions", "Check for updates")
LIST = "#workspace-list"
CARD = LIST + " section.workspace:not(.workspace-other)[aria-label='Workspace {}']"
# The app's own folder window and update window. The page only gets a token, as from the real dialog.
BRIDGE = """window.__pick = null; window.__updateNow = '';
    window.pywebview = {api: {choose_workspace_folder: async () => window.__pick, update_now: async () => window.__updateNow}};
    window.__update = {state: 'current', current: '1.0', revision: 'aaaaaaa', install: 'git', steps: ['git pull --ff-only']};
    window.__versionAsked = 0;
    const realFetch = window.fetch.bind(window);
    window.fetch = (url, options) => {
        if (String(url).includes('/api/version_check')) {
            __versionAsked++;
            if (window.__update === 'offline') return Promise.reject(new TypeError('offline'));
            return Promise.resolve(new Response(JSON.stringify(window.__update), {headers: {'Content-Type': 'application/json'}}));
        }
        return realFetch(url, options);
    };"""


# A slow server for one search: the answer for WORD comes ~800 ms late, every other one at once.
SLOW_FIND = """(() => { const real = window.__fastFetch || (window.__fastFetch = window.fetch); window.__slowAsked = 0;
    window.fetch = function (url, init) {
        let text = null;
        try { text = init && init.method === 'POST' && String(url).includes('/api/find/') ? JSON.parse(init.body).text : null; } catch {}
        if (text !== 'WORD') return real.call(this, url, init);
        window.__slowAsked++;
        return new Promise(done => setTimeout(done, 800)).then(() => real.call(this, url, init));
    }; return 1; })()"""


# --- the other member, and the folders on this computer ---

def folder(w, name, git=False, files=("notes.txt",)):
    path = Path(w.tmp) / name
    path.mkdir(exist_ok=True)
    for f in files:
        (path / f).write_text(f"{f} of {name}\n")
    if git:
        g = lambda *a: subprocess.run(["git", "-C", str(path), "-c", "user.name=A", "-c", "user.email=a@example.com", *a], check=True, capture_output=True)
        g("init", "-q")
        g("add", ".")
        g("commit", "-qm", "first")
    return path


def pick(w, path):
    """The next "Choose folder…" answers with this folder."""
    w.user.js(f"window.__pick = {json.dumps(workspaces.pick(w.room.tmp / 'data', path))}; 1")


def other(w, method, path="", body=None, channel="general"):
    """What another window of this person does: the same calls, without this page's buttons."""
    return w.user.js(f"""fetch({json.dumps(f'/api/workspaces{path}?channel={channel}')}, {{method: {json.dumps(method)},
        headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
        body: {'undefined' if body is None else json.dumps(json.dumps(body))}}}).then(async r => [r.status, await r.json().catch(() => null)])""")


def made_by_other(w, name, path, channel="general"):
    status, row = other(w, "POST", body={"name": name, "folder": workspaces.pick(w.room.tmp / "data", path)["pick"]}, channel=channel)
    assert status == 200, (status, row)
    return row


def also(w, row, channel):
    """The workspace tagged with one more channel, as the channel field of its card does it."""
    status, said = other(w, "PUT", f"/own/{row['own_id']}/channels", {"channels": ["general", channel], "previous": ["general"]})
    assert status == 200 and not said.get("problems"), (status, said)


def server(w, channel="general"):
    return {r["name"]: r for r in other(w, "GET", channel=channel)[1]["workspaces"]}


def clean(w):
    """No workspace left in any channel, and the form empty, whatever the way before did."""
    for channel in w.user.js("channelList"):
        for row in other(w, "GET", channel=channel)[1].get("workspaces", []):
            other(w, "DELETE", f"/{row['id']}", channel=channel)
    w.user.js("window.__pick = null; 1")


def listed(u, name, what):
    """In the left panel and in the # list. The pages stand where the message box is: back to the chat first."""
    u.leave()
    u.shows("workspace", name, what)
    assert ("Workspace", name) in u.tags(name[:4]), f"# list: {what}: {u.tags(name[:4])}"


def unlisted(u, name, what):
    u.leave()
    u.hides("workspace", name, what)
    assert ("Workspace", name) not in u.tags(name[:4]), f"# list still has it: {what}"


def page(u):
    u.page("workspace")
    u.wait(f"!!document.querySelector('{LIST} > section, {LIST} form')", "the cards")


def card(u, name, what=""):
    u.wait(f"!!document.querySelector(\"{CARD.format(name)}\")", what or f"the card of {name}")
    return CARD.format(name)


def press(u, name, words, what=None):
    """A button of a card, by its words."""
    u.click((f"{card(u, name)} button", words))


def more(u, name):
    """The folded part of a card, where Unlink, Change folder… and Rename… are."""
    sel = card(u, name) + " details.workspace-more"
    if not u.js(f"document.querySelector(\"{sel}\").open"):
        u.click(sel + " > summary")
        u.wait(f"document.querySelector(\"{sel}\").open", "More is open")


def create(u, name, keyboard=False):
    """The form of a new workspace: a name, a folder from the app's window, Create (or Enter)."""
    u.wait("!!document.querySelector('#workspace-name')", "the form")
    u.click("#workspace-name")
    u.js("document.querySelector('#workspace-name').select()")
    u.type(name)
    u.click(("form.workspace-new button", "Choose folder…"))
    u.wait("document.querySelector('.workspace-picked').textContent !== 'No folder chosen'", "the folder is shown")
    u.click("#workspace-name")
    if keyboard:
        u.key("Enter")
    else:
        u.click(("form.workspace-new button", "Create"))
    card(u, name, "created")


# --- Workspaces: add, rename, remove ---

@way(SPACE, "the + in the left panel, with all pages closed")
def _(w):
    u = w.user
    pick(w, folder(w, "shop"))
    u.plus("workspace")
    create(u, "shop")
    listed(u, "shop", "made with +")
    same("the server has it once", list(server(w)), ["shop"])
    same("it is linked", server(w)["shop"]["linked"], True)
    u.leave()
    u.closed()


@way(SPACE, "New workspace… on the page, created with Enter; Cancel keeps nothing")
def _(w):
    u = w.user
    made_by_other(w, "first", folder(w, "first"))
    page(u)
    u.click((f"{LIST} button", "New workspace…"))
    u.wait("!!document.querySelector('#workspace-name')", "the form")
    u.type("dropped")
    u.click(("form.workspace-new button", "Cancel"))
    u.wait("!document.querySelector('#workspace-name')", "the form goes")
    u.click((f"{LIST} button", "New workspace…"))
    u.wait("!!document.querySelector('#workspace-name')", "the form again")
    same("Cancel kept nothing", u.js("document.querySelector('#workspace-name').value"), "")
    pick(w, folder(w, "keyed"))
    create(u, "keyed", keyboard=True)
    listed(u, "keyed", "made with Enter")
    u.leave()


@way(SPACE, "the same name twice is refused, and says why")
def _(w):
    u = w.user
    made_by_other(w, "twice", folder(w, "twice"))
    page(u)
    u.click((f"{LIST} button", "New workspace…"))
    pick(w, folder(w, "twice-b"))
    u.wait("!!document.querySelector('#workspace-name')", "the form")
    u.type("twice")
    u.click(("form.workspace-new button", "Choose folder…"))
    u.wait("document.querySelector('.workspace-picked').textContent !== 'No folder chosen'", "the folder is shown")
    u.click(("form.workspace-new button", "Create"))
    u.wait(f"document.querySelector('{LIST} .review-warn-text').textContent.trim().length > 0", "a reason")
    same("still one", [n for n in server(w) if n == "twice"], ["twice"])
    u.leave()


@way(SPACE, "rename from the card with Enter; Escape takes the box back; the # list and left panel follow")
def _(w):
    u = w.user
    made_by_other(w, "oldname", folder(w, "oldname"))
    listed(u, "oldname", "made elsewhere")
    page(u)
    more(u, "oldname")
    press(u, "oldname", "Rename…")
    u.wait("document.activeElement.matches('.workspace-manage input')", "the name box has the keyboard")
    u.key("Escape")
    u.wait("!document.querySelector('.workspace-manage input')", "Escape gives the button back")
    same("the page is still open", u.sees("#changes-panel"), True)
    press(u, "oldname", "Rename…")
    u.js("document.activeElement.select()")
    u.type("new name")
    u.key("Enter")
    card(u, "new-name", "renamed, spaces as -")
    listed(u, "new-name", "renamed")
    unlisted(u, "oldname", "the old name")
    u.leave()


@way(SPACE, "remove with ×: Keep first, then Remove; the files stay")
def _(w):
    u = w.user
    path = folder(w, "gone")
    made_by_other(w, "gone", path)
    page(u)
    press(u, "gone", "×")
    u.wait("!!document.querySelector('.workspace-removal')", "it asks first")
    u.click((".workspace-removal button", "Keep"))
    u.wait("!document.querySelector('.workspace-removal')", "Keep")
    card(u, "gone", "kept")
    press(u, "gone", "×")
    u.key("Escape")
    u.wait("!document.querySelector('.workspace-removal')", "Escape is Keep")
    press(u, "gone", "×")
    u.click((".workspace-removal button", "Remove"))
    u.wait(f"!document.querySelector(\"{CARD.format('gone')}\")", "removed")
    unlisted(u, "gone", "removed")
    same("the files stay", (path / "notes.txt").exists(), True)
    u.leave()


@way(SPACE, "made, renamed and removed in another window: page closed, then open")
def _(w):
    u = w.user
    row = made_by_other(w, "afar", folder(w, "afar"))
    listed(u, "afar", "page closed")
    page(u)
    card(u, "afar", "on the page")
    other(w, "PATCH", f"/{row['id']}", {"name": "afar2"})
    card(u, "afar2", "renamed elsewhere, page open")
    u.shows("workspace", "afar2", "left panel follows")
    other(w, "DELETE", f"/{row['id']}")
    u.wait(f"!document.querySelector(\"{CARD.format('afar2')}\")", "removed elsewhere, page open")
    u.leave()
    unlisted(u, "afar2", "page closed again")


@way(SPACE, "renamed elsewhere while the rename box is open here: the box stays, then the news comes")
def _(w):
    u = w.user
    row = made_by_other(w, "typing", folder(w, "typing"))
    page(u)
    more(u, "typing")
    press(u, "typing", "Rename…")
    u.type("x")
    other(w, "PATCH", f"/{row['id']}", {"name": "typed-afar"})
    time.sleep(1)
    same("what is typed stays", u.js("document.querySelector('.workspace-manage input')?.value"), "x")
    u.key("Escape")
    card(u, "typed-afar", "the news after Escape")
    u.leave()


@way(SPACE, "two channels: each lists its own; All workspaces shows the other with its channel and opens it there")
def _(w):
    u = w.user
    made_by_other(w, "gen-one", folder(w, "gen-one"))
    made_by_other(w, "side-one", folder(w, "side-one"), channel="side")
    listed(u, "gen-one", "in general")
    unlisted(u, "side-one", "not in general")
    u.switch("side")
    listed(u, "side-one", "in side")
    unlisted(u, "gen-one", "not in side")
    page(u)
    u.wait(f"!!document.querySelector(\"{LIST} .workspace-other[aria-label='Workspace gen-one in #general']\")", "the other channel's card")
    u.click((f"{LIST} .workspace-other button", "Open in #general"))
    u.wait("activeChannel === 'general'", "it opens in its channel")
    card(u, "gen-one", "and its card")
    u.leave()


@way(SPACE, "the # beside it in the left panel, and the # tag in a sent message opens it")
def _(w):
    u = w.user
    made_by_other(w, "tagme", folder(w, "tagme"))
    u.shows("workspace", "tagme", "listed")
    u.write("look at")
    u.click("#side-workspace .side-hash[aria-label='Put tagme into your message']")
    same("the box", u.js("document.querySelector('#input').value"), "look at #tagme ")
    u.key("Enter")
    u.chat("look at")
    tag = u.message("look at") + " .msg-tag"
    u.click(tag)
    u.wait("document.querySelector('#changes-panel').checkVisibility({visibilityProperty: true})", "the page opens")
    u.wait(f"Workspaces.current() === String({json.dumps(server(w)['tagme']['id'])})", "on this workspace")
    u.leave()


@way(SPACE, "the # list with the keyboard: Tab takes it, the message keeps the tag")
def _(w):
    u = w.user
    row = made_by_other(w, "keyboard", folder(w, "keyboard"))
    u.shows("workspace", "keyboard", "listed")
    u.write("see #keyb")
    u.wait("[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].some(e => e.textContent === 'keyboard')", "offered")
    u.key("Tab")
    same("the box", u.js("document.querySelector('#input').value"), "see #keyboard ")
    u.key("Enter")
    u.chat("see")
    for _ in range(60):
        sent = [m for m in u.api("messages?limit=50") if m["text"].endswith("see #keyboard")]
        if sent:
            break
        time.sleep(.05)
    same("it travels as a tag", [(r["type"], str(r["id"])) for r in sent[-1]["metadata"]["refs"]], [("workspace", str(row["id"]))])


@way(SPACE, "the search of All workspaces finds one of another channel and opens it there")
def _(w):
    u = w.user
    for n in ("s-one", "s-two", "s-three"):
        made_by_other(w, n, folder(w, n))
    made_by_other(w, "needle", folder(w, "needle"), channel="side")
    page(u)
    u.wait("!document.querySelector('#workspace-find').hidden && !!document.querySelector('#workspace-find input')", "a search field over more than three")
    # A slow server for the whole word (~800 ms): ↓ goes onto a row drawn for the first letters, then the answer for the
    # whole word replaces the rows. The keyboard stays on a row (find-bar.js keeps it by the item), and Enter opens it.
    u.js(SLOW_FIND.replace("WORD", "needle"))
    u.click("#workspace-find input")
    u.type("n")
    u.wait("!!document.querySelector('#workspace-find .fb-row') && !document.querySelector('#workspace-find .find-bar').hasAttribute('aria-busy')", "rows for the first letter")
    u.type("eedle")
    u.wait("window.__slowAsked > 0", "the whole word is asked, slowly")
    u.key("ArrowDown")
    u.wait("(r => r.length === 1 && r[0].innerText.includes('needle'))([...document.querySelectorAll('#workspace-find .fb-row')])", "found, and only it")
    u.wait("document.activeElement.matches('#workspace-find .fb-row') && document.activeElement.innerText.includes('needle')", "the row kept the keyboard")
    shown = u.js("(r => [r.querySelector('.fb-title').textContent, r.querySelector('.fb-meta').textContent])(document.querySelector('#workspace-find .fb-row'))")
    same("the name once, its folder beside it (label and description)", shown, ["needle", "#side · Folder: needle"])
    u.key("Enter")
    u.js("window.fetch = window.__fastFetch || window.fetch; 1")
    u.wait("activeChannel === 'side'", "opened in its channel")
    card(u, "needle", "its card")
    u.leave()
    u.switch("general")


@way(SPACE, "kept after the server is started again; the page reopens on the list")
def _(w):
    u = w.user
    made_by_other(w, "lasting", folder(w, "lasting"))
    w.room.restart_server(same_address=True)
    u.start()
    w.mend(clean=False)
    listed(u, "lasting", "after the restart")
    page(u)
    card(u, "lasting", "on the page")
    u.leave()


@way(SPACE, "in a narrow window: + makes one, nothing sticks out")
def _(w):
    u = w.user
    u.phone()
    try:
        page(u)
        pick(w, folder(w, "narrow"))
        u.wait("!!document.querySelector('#workspace-name')", "no workspace anywhere: the form stands there at once")
        create(u, "narrow")
        same("nothing sticks out", u.fits("#changes-panel *"), [])
        u.leave()
    finally:
        u.desktop()


# --- Link and unlink a folder ---

@way(FOLDER, "Unlink in More, then Choose folder… links it again; the name and # tag stay")
def _(w):
    u = w.user
    path = folder(w, "linked")
    made_by_other(w, "linked", path)
    page(u)
    more(u, "linked")
    press(u, "linked", "Unlink")
    u.wait(f"[...document.querySelectorAll(\"{CARD.format('linked')} button\")].some(b => b.textContent === 'Choose folder…')", "the card asks for a folder")
    same("the server", server(w)["linked"]["linked"], False)
    u.shows("workspace", "linked", "still in the left panel")
    same("the files stay", (path / "notes.txt").exists(), True)
    pick(w, path)
    press(u, "linked", "Choose folder…")
    u.wait(f"[...document.querySelectorAll(\"{CARD.format('linked')} button\")].some(b => b.textContent === 'Open files')", "linked again")
    same("the server", server(w)["linked"]["linked"], True)
    u.leave()


@way(FOLDER, "Change folder… moves it to another folder")
def _(w):
    u = w.user
    made_by_other(w, "moving", folder(w, "moving"))
    page(u)
    more(u, "moving")
    pick(w, folder(w, "moved-here", files=("moved.txt",)))
    press(u, "moving", "Change folder…")
    u.wait(f"document.querySelector(\"{CARD.format('moving')}\")?.innerText.includes('moved-here')", "the new folder on the card")
    u.leave()


@way(FOLDER, "unlinked and linked in another window while the card is open here")
def _(w):
    u = w.user
    path = folder(w, "flip")
    row = made_by_other(w, "flip", path)
    page(u)
    card(u, "flip")
    other(w, "DELETE", f"/{row['id']}/link")
    u.wait(f"![...document.querySelectorAll(\"{CARD.format('flip')} button\")].some(b => b.textContent === 'Open files')", "unlinked elsewhere")
    status, _ = other(w, "PUT", f"/{row['id']}/link", {"folder": workspaces.pick(w.room.tmp / "data", path)["pick"]})
    same("linked elsewhere", status, 200)
    u.wait(f"[...document.querySelectorAll(\"{CARD.format('flip')} button\")].some(b => b.textContent === 'Open files')", "linked elsewhere shows")
    u.leave()


@way(FOLDER, "the folder went away on the disk: the card says so, nothing breaks")
def _(w):
    u = w.user
    path = folder(w, "vanish")
    made_by_other(w, "vanish", path)
    for f in path.iterdir():
        f.unlink()
    path.rmdir()
    page(u)
    card(u, "vanish", "still listed")
    u.leave()
    listed(u, "vanish", "and taggable")


# --- Git track ---

@way(GIT, "Start change tracking on a plain folder; the files stay as they are")
def _(w):
    u = w.user
    path = folder(w, "plain-git", files=("a.txt", "b.txt"))
    made_by_other(w, "plain-git", path)
    page(u)
    same("not tracked yet", server(w)["plain-git"]["git"], False)
    press(u, "plain-git", "Start change tracking")
    u.wait(f"!document.querySelector(\"{CARD.format('plain-git')} .workspace-start\")", "the offer goes")
    same("the server", server(w)["plain-git"]["git"], True)
    same("the files stay", sorted(p.name for p in path.iterdir() if p.name != ".git"), ["a.txt", "b.txt"])
    more(u, "plain-git")
    press(u, "plain-git", "View changes")
    u.wait("!!Changes._state.space", "the changes of the workspace")
    u.leave()


@way(GIT, "a Git project offers no tracking button, and its changes show")
def _(w):
    u = w.user
    path = folder(w, "repo", git=True)
    made_by_other(w, "repo", path)
    (path / "notes.txt").write_text("changed\n")
    page(u)
    same("no offer", u.js(f"!!document.querySelector(\"{CARD.format('repo')} .workspace-start\")"), False)
    more(u, "repo")
    press(u, "repo", "View changes")
    u.wait("document.querySelector('#changes-panel').innerText.includes('notes.txt')", "the changed file")
    u.leave()


@way(GIT, "tracking started in another window while the page is open, in this channel and another one of the folder")
def _(w):
    u = w.user
    path = folder(w, "track-afar")
    row = made_by_other(w, "track-afar", path)
    also(w, row, "side")  # the same workspace, so the same folder, in a second channel
    page(u)
    card(u, "track-afar")
    status, _ = other(w, "POST", f"/{row['id']}/track")
    same("tracked elsewhere", status, 200)
    # The workspaces news reaches this window: the open page changes without being opened again (MC13).
    u.wait(f"!document.querySelector(\"{CARD.format('track-afar')} .workspace-start\")", "the offer goes on the open page", tries=60)
    u.leave()
    u.switch("side")
    page(u)
    u.wait(f"!document.querySelector(\"{CARD.format('track-afar')} .workspace-start\")", "and in the other channel of the folder", tries=60)
    u.leave()
    u.switch("general")


@way(GIT, "tracking started from #general while #side's page of the same folder is open")
def _(w):
    u = w.user
    path = folder(w, "track-side")
    row = made_by_other(w, "track-side", path)
    also(w, row, "side")
    u.switch("side")
    page(u)
    card(u, "track-side")
    status, _ = other(w, "POST", f"/{row['id']}/track")
    same("tracked from the other channel", status, 200)
    u.wait(f"!document.querySelector(\"{CARD.format('track-side')} .workspace-start\")", "the open page of #side changes at once", tries=60)
    u.leave()
    u.switch("general")


# --- Delete a channel ---

def delete_channel(u, name):
    u.hover(f"#channel-sidebar-list [data-channel='{name}'] .channel-sidebar-row-label")
    u.click(f"#channel-sidebar-list [data-channel='{name}'] button[title=Delete]")
    u.wait("!!document.querySelector('#ask-once[open]')", "it asks first")
    said = u.js("document.querySelector('#ask-once').innerText")
    assert "Your project folders stay as they are." in said, said
    u.click(("#ask-once button", "Delete channel"))
    u.wait(f"!channelList.includes('{name}')", "deleted")


@way(CHANNEL, "deleted from the left panel while its workspace page is open: general opens, its workspace goes everywhere")
def _(w):
    u = w.user
    u.new_channel("doomed")
    path = folder(w, "doomed-ws")
    made_by_other(w, "doomed-ws", path, channel="doomed")
    job = u.api("jobs", "POST", {"title": "Doomed job", "channel": "doomed", "created_by": "asha"})["id"]
    page(u)
    card(u, "doomed-ws")
    delete_channel(u, "doomed")
    u.wait("activeChannel === 'general'", "general opens")
    u.leave()
    page(u)
    u.wait(f"![...document.querySelectorAll(\"{LIST} [aria-label*='doomed-ws']\")].some(e => e.checkVisibility({{visibilityProperty: true}}))", "no card of it in general's page")
    u.leave()
    same("All workspaces has none of it", [r["name"] for r in other(w, "GET", "/elsewhere")[1]["workspaces"] if r["name"] == "doomed-ws"], [])
    assert ("Workspace", "doomed-ws") not in u.tags("doom"), "the # list"
    same("the files stay", (path / "notes.txt").exists(), True)
    same("its job moves to #general, as the question said", [j.get("channel") for j in u.api("jobs") if j.get("id") == job], ["general"])
    u.shows("job", "Doomed job", "in general's left panel")


@way(CHANNEL, "deleted in another window while it is open here, then a new one of the same name is empty")
def _(w):
    u = w.user
    u.new_channel("again")
    made_by_other(w, "again-ws", folder(w, "again-ws"), channel="again")
    listed(u, "again-ws", "in #again")
    from websockets.sync.client import connect
    with connect(w.room.base.replace("http", "ws") + "/ws", subprotocols=["wingsdesk", "session." + u.js("SESSION_TOKEN")], max_size=None) as win:
        win.send(json.dumps({"type": "channel_delete", "name": "again"}))
        u.wait("!channelList.includes('again') && activeChannel === 'general'", "gone here too")
    u.new_channel("again")
    same("the new #again has no workspace", list(server(w, "again")), [])
    u.hides("workspace", "again-ws", "left panel of the new one")
    delete_channel(u, "again")


# --- Two-member mentions ---

def addressed(u, text):
    return u.js(f"Recipients.address({json.dumps(text)}, Recipients.current({json.dumps(text)}))")


def in_pair(w, channel, agents):
    for agent in ("claude", "codex"):
        w.user.api("channel-agents", "POST", {"channel": channel, "agent": agent, "added": agent in agents})


def pair_channel(w):
    u = w.user
    if not u.js("channelList.includes('pair')"):
        u.new_channel("pair")
    in_pair(w, "pair", ["claude"])
    u.switch("pair")
    u.wait("Shared.agentsIn().join() === 'claude'", "only Claude in #pair")


def last_raw(u, words):
    for _ in range(100):
        got = u.js(f"[...document.querySelectorAll('#messages > .message')].map(m => m.dataset.rawText || '').filter(t => t.includes({json.dumps(words)})).at(-1) || null")
        if got:
            return got
        time.sleep(.05)
    raise AssertionError(f"not in the chat: {words}")


@way(MENTION, "two members: Enter, the Send button and a reply all go to the other member")
def _(w):
    u = w.user
    pair_channel(w)
    u.send("pair by enter")
    same("Enter", last_raw(u, "pair by enter"), "@claude pair by enter")
    u.send("pair by button", button=True)
    same("Send button", last_raw(u, "pair by button"), "@claude pair by button")
    u.hover(u.message("pair by button"))
    u.click(u.message("pair by button") + " .reply-btn")
    u.wait("!!replyingTo", "replying")
    u.click("#input")
    u.type("pair reply")
    u.key("Enter")
    same("a reply", last_raw(u, "pair reply"), "@claude pair reply")
    u.send("@all pair everyone")
    same("@all typed stays", last_raw(u, "pair everyone"), "@all pair everyone")
    u.switch("general")


@way(MENTION, "three members: no name goes to @all; switching between a pair and a trio changes it at once")
def _(w):
    u = w.user
    pair_channel(w)
    u.switch("general")
    u.wait("Shared.agentsIn().length === 2", "two agents in general")
    same("trio", addressed(u, "hello"), "@all hello")
    u.switch("pair")
    same("pair", addressed(u, "hello"), "@claude hello")
    u.switch("general")
    same("trio again", addressed(u, "hello"), "@all hello")


@way(MENTION, "the other member is added and removed in another window while the channel is open")
def _(w):
    u = w.user
    pair_channel(w)
    in_pair(w, "pair", ["claude", "codex"])
    u.wait("Shared.agentsIn().length === 2", "Codex added elsewhere")
    same("now three: everyone", addressed(u, "hi"), "@all hi")
    in_pair(w, "pair", ["claude"])
    u.wait("Shared.agentsIn().join() === 'claude'", "Codex removed elsewhere")
    same("a pair again", addressed(u, "hi"), "@claude hi")
    u.switch("general")


@way(MENTION, "after loading the page again, and after the Jobs page was open")
def _(w):
    u = w.user
    pair_channel(w)
    u.start()
    u.switch("pair")
    u.wait("Shared.agentsIn().join() === 'claude'", "only Claude after the reload")
    u.page("job")
    u.leave()  # the page stands where the message box is
    u.send("pair with page")
    same("after a page was open", last_raw(u, "pair with page"), "@claude pair with page")
    u.switch("general")


@way(MENTION, "the only agent is stopped: the message is not addressed to a missing name")
def _(w):
    u = w.user
    pair_channel(w)
    w.claude.on = False
    w.room.post(f"/api/heartbeat/{w.claude.name}", {"active": False, "stopping": True}, w.claude.token)
    u.js(f"fetch('/api/agents/{w.claude.name}/offline', {{method: 'POST', headers: {{'X-Session-Token': SESSION_TOKEN}}}}).catch(() => 0); 0")
    got = addressed(u, "anyone")
    assert got in ("anyone", "@claude anyone"), got
    u.switch("general")


# --- Check for updates (the network is answered by the test) ---

def update_dialog(u):
    u.wait("document.querySelector('#update-dialog')?.open && !document.querySelector('#update-dialog').innerText.includes('Checking for updates')", "the answer")
    return u.js("document.querySelector('#update-dialog').innerText")


def help_item(u, words):
    u.click("#help-btn")
    u.wait("!document.querySelector('#help-menu').hidden", "the Help menu")
    u.click(("#help-menu .help-item", words))


@way(UPDATE, "Help → Check for updates: up to date, then an update, then offline; Check again asks again")
def _(w):
    u = w.user
    u.js("localStorage.removeItem('wingsdesk-dismissed-update'); __update = {state: 'current', current: '1.0', revision: 'aaaaaaa', install: 'git', steps: ['git pull --ff-only']}; 0")
    help_item(u, "Check for updates…")
    assert "up to date" in update_dialog(u), update_dialog(u)
    before = u.js("__versionAsked")
    u.js("__update = {state: 'update_available', available: true, current: '1.0', revision: 'aaaaaaa', latest: 'bbbbbbb', install: 'git', notes: 'Better.', steps: ['git pull --ff-only']}; 0")
    u.click(("#update-dialog button", "Check again"))
    u.wait(f"__versionAsked > {before}", "asked again")
    text = update_dialog(u)
    assert "Update available: aaaaaaa → bbbbbbb" in text and "git pull --ff-only" in text, text
    u.key("Escape")
    u.wait("!document.querySelector('#update-dialog').open", "closed with Escape")
    u.wait("!document.querySelector('#update-notice').hidden", "the notice at the bottom right")
    u.click(".update-notice-close")
    u.wait("document.querySelector('#update-notice').hidden", "dismissed")
    u.js("__update = 'offline'; 0")
    help_item(u, "Check for updates…")
    text = update_dialog(u)
    assert "Update available" not in text and "up to date" not in text, text
    u.key("Escape")
    same("dismissed stays dismissed", u.js("document.querySelector('#update-notice').hidden"), True)


@way(UPDATE, "the installed app: Update now opens the update window, or says why not")
def _(w):
    u = w.user
    u.js("__update = {state: 'update_available', available: true, current: '1.0', revision: 'aaaaaaa', latest: 'ccccccc', install: 'app', steps: ['x']}; 0")
    for answer, words in (("", "The update window is open"), ("running", "already running"), ("unsaved", "not saved yet")):
        u.js(f"__updateNow = {json.dumps(answer)}; 0")
        help_item(u, "Check for updates…")
        update_dialog(u)
        u.click(("#update-dialog button", "Update now"))
        u.wait(f"document.querySelector('#update-dialog').innerText.includes({json.dumps(words)})", f"Update now: {answer or 'opened'}")
        u.key("Escape")
        u.wait("!document.querySelector('#update-dialog').open", "closed")


@way(UPDATE, "from the keyboard, with a workspace page and another channel open")
def _(w):
    u = w.user
    u.switch("side")
    page(u)
    u.js("__update = {state: 'current', current: '1.0', revision: 'aaaaaaa', install: 'git'}; 0")
    u.js("document.querySelector('#help-btn').focus()")
    u.key("Enter")
    u.wait("!document.querySelector('#help-menu').hidden && document.activeElement.matches('#help-menu [role=menuitem]')", "the menu has the keyboard")
    for _ in range(3):
        if u.js("document.activeElement.textContent.startsWith('Check for updates')"):
            break
        u.key("ArrowDown")
    u.key("Enter")
    assert "up to date" in update_dialog(u)
    u.key("Escape")
    u.wait("!document.querySelector('#update-dialog').open", "closed")
    same("still in #side with the page", [u.js("activeChannel"), u.sees("#changes-panel")], ["side", True])
    u.leave()
    u.switch("general")


class World(SimpleNamespace):
    def mend(self, clean=True):
        """Both agents running, no session, no workspace, in #general with nothing open."""
        for session in self.user.api("sessions/active-all"):
            self.user.api(f"sessions/{session['id']}/end", "POST")
        for name in ("claude", "codex"):
            agent = getattr(self, name, None)
            try:
                assert agent and agent.on
                self.room.post(f"/api/heartbeat/{agent.name}", {}, agent.token)
            except Exception:
                if agent:
                    agent.on = False
                setattr(self, name, Agent(self.room, name))
        if clean and self.user.js("typeof channelList !== 'undefined'"):
            globals()["clean"](self)
            if self.user.js("activeChannel !== 'general'"):
                self.user.js("switchChannel('general')")


def main():
    with LiveRoom() as room, tempfile.TemporaryDirectory() as tmp:
        room.call("Page.addScriptToEvaluateOnNewDocument", source=BRIDGE)
        user = User(room)
        user.start()
        w = World(room=room, user=user, tmp=tmp)
        w.mend()
        user.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "two agents")
        user.new_channel("side")
        user.switch("general")
        # Every way starts clean: no workspace left from the one before.
        tools = __import__("workflow_tools")
        tools.WAYS[:] = [(wf, how, (lambda t: lambda world: (world.mend(), t(world)))(t)) for wf, how, t in tools.WAYS]
        run("workflows_around", w, {"user": user})


if __name__ == "__main__":
    main()
