"""Workspaces list: a change from elsewhere arrives while a draw the person asked for is on its way.

Every way into the list (panel button, New workspace…, Choose folder…, Create, Rename, Start change tracking,
View changes, closing the changes, a # tag, another channel, ×/Remove) is done once with a slow server, and a refresh
from elsewhere (another member, an agent) lands in the middle. What the person asked for must still be drawn: the
new form, the chosen folder, the new card, and above all a refusal, which nothing else would bring back.
Input is real mouse and keyboard, so the focus stays where a person leaves it (Enter in a field keeps it there).
Run: ../../.tools/desktop-qt/bin/python workspace_redraw_race.py
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from live_harness import ROOT, LiveRoom
from panel_tools import Desk, check

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

LIST = "#workspace-list"
CARD = "[...document.querySelectorAll('#workspace-list .workspace')].find(e => e.querySelector('h3')?.textContent === %s)"
# The next GET of the list waits 400 ms, and a refresh from elsewhere starts while it waits.
RACE = """(() => { window.__raced = 0; window.__net.rule = (m, p) => {
    if (m === 'GET' && p.startsWith('/api/workspaces?') && !window.__raced) {
        window.__raced = 1; setTimeout(() => { window.__raced = 2; Workspaces.refresh(); });
        return new Promise(r => setTimeout(r, 400));
    }
    return null; }; 1; })()"""


def main():
    with LiveRoom() as room, tempfile.TemporaryDirectory() as tmp:
        room.call("Page.addScriptToEvaluateOnNewDocument", source="window.pywebview = {api: {choose_workspace_folder: async () => window.__pick}}")
        d = Desk(room)
        d.open()
        d.js("ws.send(JSON.stringify({type: 'channel_create', name: 'launch'}))")
        d.wait("channelList.includes('launch')", "a second channel")
        folders = {}
        for name in ("plain", "repo", "third", "fourth"):
            folders[name] = Path(tmp).resolve() / name
            folders[name].mkdir()
            (folders[name] / "notes.txt").write_text("keep me\n")
        subprocess.run(["git", "-C", str(folders["repo"]), "init", "-q", "-b", "main"], check=True)

        def choose(name):
            d.js(f"window.__pick = {json.dumps(workspaces.pick(room.tmp / 'data', folders[name]))}; 1")

        def race():
            d.js(RACE)

        def raced(what, expr):
            d.wait(f"window.__raced === 2 && ({expr})", what)
            d.js("window.__net.rule = null; 1")
            print("ok:", what, flush=True)

        def card(name):
            return CARD % json.dumps(name)

        def press(name, words):
            d.js(f"(c => c.querySelector('.workspace-more')?.setAttribute('open', ''))({card(name)})")
            d.click((f"{LIST} [aria-label='Workspace {name}'] button", words))

        def make(name, folder, race_it=False):
            d.wait("!!document.querySelector('#workspace-name')", "the form")
            d.fill("#workspace-name", name)
            choose(folder)
            d.click((f"{LIST} .workspace-new button", "Choose folder…"))
            d.wait("document.querySelector('.workspace-picked')?.textContent.endsWith(%s)" % json.dumps(folder), "the folder")
            d.click("#workspace-name")
            d.key("Enter")

        # The first two, without any race.
        d.click("#changes-toggle")
        make("alpha", "plain")
        d.wait("!!(" + card("alpha") + ")", "alpha")
        d.click((f"{LIST} button", "New workspace…"))
        make("beta", "repo")
        d.wait("!!(" + card("beta") + ")", "beta")
        warn = f"document.querySelector('{LIST} p.review-warn-text')?.textContent || ''"

        # 1. The panel button.
        d.click("#app-main > aside:not(.hidden) .page-close")
        d.wait("document.querySelector('#changes-panel').classList.contains('hidden')", "closed")
        race()
        d.click("#changes-toggle")
        raced("panel button: both cards", f"document.querySelectorAll('{LIST} .workspace').length === 2")

        # 2. New workspace… while a name is half typed in another card (the list waits for that field).
        press("alpha", "Rename…")
        d.type("-half")
        race()
        d.click((f"{LIST} button", "New workspace…"))
        raced("New workspace…: the form", "!!document.querySelector('#workspace-name')")

        # 3. Choose folder… while a name is half typed in another card.
        d.fill("#workspace-name", "gamma")
        press("alpha", "Rename…")
        d.type("-half")
        choose("third")
        race()
        d.click((f"{LIST} .workspace-new button", "Choose folder…"))
        raced("Choose folder…: the chosen folder", "document.querySelector('.workspace-picked')?.textContent.endsWith('third')")
        if d.js("!!document.querySelector('.workspace-manage input')"):
            d.click((f"{LIST} .workspace-manage button", "Cancel"))
        d.wait("!document.querySelector('.workspace-manage input')", "rename put away")

        # 4. Create with Enter, refused: the focus stays in the field, and the refusal must show.
        d.fill("#workspace-name", "alpha")
        race()
        d.key("Enter")
        raced("Create refused: the refusal", warn + ".includes('already have a workspace named alpha')")
        check("what was typed stays", d.js("document.querySelector('#workspace-name')?.value") == "alpha")

        # 5. Create with Enter, accepted.
        d.fill("#workspace-name", "gamma")
        race()
        d.key("Enter")
        raced("Create: the new card", "!!(" + card("gamma") + ") && !document.querySelector('#workspace-name')")

        # 6. Rename with Enter.
        press("beta", "Rename…")
        d.type("betax")  # the old name is selected: typing replaces it
        race()
        d.key("Enter")
        raced("Rename: the new name", "!!(" + card("betax") + ")")

        # 7. Rename refused.
        press("betax", "Rename…")
        d.type("alpha")
        race()
        d.key("Enter")
        raced("Rename refused: the refusal", "(" + warn + ").length > 0")
        check("the name is kept", d.js("!!(" + card("betax") + ")"))
        d.js("Workspaces.refresh().then(() => true)")
        check("background refresh keeps the refusal", d.js("(" + warn + ").length > 0"))

        # 8. Check the channel switch immediately after a refusal.
        d.go("launch")
        d.wait("activeChannel === 'launch' && document.querySelector('#changes-panel').classList.contains('hidden')", "launch")
        race()
        d.click("#changes-toggle")
        raced("another channel: its own list", f"!document.querySelector('{LIST} .workspace:not(.workspace-other)') && !!document.querySelector('{LIST} .workspace-other')")
        check("refusal stays out of launch", d.js("(" + warn + ").length === 0"))
        d.go("general")
        d.wait("activeChannel === 'general'", "general")
        if d.js("document.querySelector('#changes-panel').classList.contains('hidden')"):
            race()
            d.click("#changes-toggle")
        else:
            d.js(RACE + " && Workspaces.channel()")
        raced("back: the cards of general", f"document.querySelectorAll('{LIST} .workspace:not(.workspace-other)').length === 3")

        check("returning clears the old refusal", d.js("(" + warn + ").length === 0"))

        # 9. Start change tracking while a name is half typed in another card.
        press("betax", "Rename…")
        d.type("-half")
        race()
        press("alpha", "Start change tracking")
        raced("Start change tracking: tracking is on", f"!({card('alpha')}).querySelector('.workspace-start')")
        if d.js("!!document.querySelector('.workspace-manage input')"):
            d.click((f"{LIST} .workspace-manage button", "Cancel"))
        d.wait("!document.querySelector('.workspace-manage input')", "rename put away")

        # 10. View changes, then closing them.
        race()
        press("alpha", "View changes")
        raced("View changes: the chosen card", "!!document.querySelector('.workspace.active')")
        race()
        d.click(".changes-title button")
        raced("closing the changes: the whole list", "!document.querySelector('.workspace.active') && document.querySelectorAll('#workspace-list .workspace').length === 3")

        # 11. A # tag in a message.
        wid = d.js("String(window.tagWorkspaces().find(w => w.name === 'gamma').id)")
        race()
        d.js(f"Workspaces.open({json.dumps(wid)}); 1")
        raced("# tag: the chosen card", "document.querySelector('.workspace.active h3')?.textContent === 'gamma'")
        d.click(".changes-title button")
        d.wait("!document.querySelector('.workspace.active')", "closed")

        # 12. × then Remove.
        d.click(f"{LIST} [aria-label='Workspace gamma'] .workspace-x")
        race()
        d.click((f"{LIST} [aria-label='Workspace gamma'] button", "Remove"))
        raced("Remove: the card is gone", "!(" + card("gamma") + ")")

        check("no browser errors", not d.js("__errors"), d.js("__errors"))
        print("Workspace redraw race passed (12 entry points)")


if __name__ == "__main__":
    main()
