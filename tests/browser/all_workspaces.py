"""All workspaces: the cards of every channel, each with its channel, whatever was open before.

Run: ../../.tools/desktop-qt/bin/python all_workspaces.py    WD_SHOTS=folder keeps pictures.
"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

from live_harness import ROOT, LiveRoom, open_file
from panel_tools import Desk

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

CARDS = "[...document.querySelectorAll('#workspace-list .workspace')].filter(c => c.checkVisibility({visibilityProperty: true}))"


def check(what, good, more=""):
    assert good, f"{what}: {more}"
    print("ok:", what)


def main():
    with LiveRoom(1280, 800) as room:
        def call(path, body, channel, method="POST"):
            return desk.js(f"""fetch('/api/workspaces{path}?channel={channel}', {{method: '{method}', body: {json.dumps(json.dumps(body))},
                headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}}}}).then(r => r.json())""")

        def cards():
            return desk.js(CARDS + ".map(c => [c.querySelector('h3').textContent, c.querySelector('.workspace-channel').textContent])")

        def on(card, text):
            desk.click((f"[aria-label='Workspace {card}'] button, [aria-label^='Workspace {card} in #'] button", text))

        def shot(name):
            if os.environ.get("WD_SHOTS"):
                Path(os.environ["WD_SHOTS"], name + ".png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot")["data"]))

        desk = Desk(room)
        desk.open()
        for name in ("testchannel", "empty"):
            desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
            desk.wait(f"channelList.includes('{name}')", name)
        folder = room.tmp / "shop"
        folder.mkdir()
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=folder, check=True)
        (folder / "cart.py").write_text("total = 1\n")
        # First only a name, as from a teammate, then its folder: the row on the left leads to its card, and then to its files.
        late = call("", {"name": "late"}, "general")
        desk.js("switchChannel('general'); Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-workspace .side-name').length === 1", "a workspace without a folder")
        desk.click("#side-workspace .side-name")
        desk.wait("!document.querySelector('#changes-panel').classList.contains('hidden') && !document.querySelector('.workspace-window')", "its card")
        (room.tmp / "late").mkdir()
        workspaces.link(room.tmp / "data", late["link_id"], (room.tmp / "late").resolve())
        desk.js("closePages(); Tags.load('general')")
        desk.wait("tagWorkspaces()[0]?.linked", "it has a folder now")
        desk.click("#side-workspace .side-name")
        desk.wait("document.querySelector('.workspace-window h2')?.textContent === 'late'", "now its files")
        desk.js("document.querySelector('.workspace-window').dataset.same = '1'")
        desk.click("#side-workspace .side-name")
        check("another click keeps the very same window", desk.js("document.querySelector('.workspace-window')?.dataset.same") == "1")
        desk.js("document.querySelector('.workspace-window .review-x').click()")
        call(f"/{late['id']}", {}, "general", "DELETE")
        pick = workspaces.pick(room.tmp / "data", folder)["pick"]
        call("", {"name": "shop", "folder": pick}, "general")
        desk.js("switchChannel('general'); Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-workspace .side-name').length === 1", "shop on the left")

        # The owner's own steps: look at the changes in #general, go to another channel, click All workspaces.
        desk.click("#side-workspace .side-name")
        desk.wait("document.querySelector('.workspace-window h2')?.textContent === 'shop'", "one click opens its files")
        check("no page in between, and it is marked on the left", desk.js("document.querySelector('#changes-panel').classList.contains('hidden')") and desk.js("!!document.querySelector('#side-workspace .side-item.active')"))
        desk.click("#side-workspace .side-more")
        desk.wait("!document.querySelector('.workspace-window') && " + CARDS + ".length === 1", "All workspaces puts the window away and shows the cards")
        desk.wait("!document.querySelector('#side-workspace .side-item.active')", "the mark goes with it")
        desk.click("#side-workspace .side-name")
        desk.wait("document.querySelector('.workspace-window h2')?.textContent === 'shop'", "open again")
        for _ in range(3):
            desk.js("switchChannel('testchannel')")
            desk.click("#side-workspace .side-more")
            desk.wait(CARDS + ".length === 1", "the card of the other channel")
            check("All workspaces shows the cards, each with its channel", cards() == [["shop", "#general"]], cards())
            check("and nothing of the changes opened before", not desk.js("document.querySelector('#changes-body').innerText") and "cart.py" not in desk.text("#changes-panel"))
            check("it stays in the open channel", desk.js("activeChannel") == "testchannel")
            check("and says that this channel has none yet", "No workspace in #testchannel yet" in desk.text("#workspace-list") and not desk.js("!!document.querySelector('#workspace-name')"), desk.js("document.querySelector('#workspace-list').innerText"))
            desk.js("switchChannel('general')")
            desk.click("#side-workspace .side-name")
            desk.wait("document.querySelector('.workspace-window h2')?.textContent === 'shop'", "open again")

        # The open channel comes first. Both are there, also after a change from another window.
        desk.js("switchChannel('testchannel')")
        desk.click("#side-workspace .side-more")
        call("", {"name": "board"}, "testchannel")
        desk.wait(CARDS + ".length === 2", "a new one appears by itself")
        check("the open channel's own come first", cards() == [["board", "#testchannel"], ["shop", "#general"]], cards())
        call("", {"name": "third"}, "empty")
        desk.wait(CARDS + ".length === 3", "also one of another channel")
        shot("all-workspaces")
        names = desk.js("[...document.querySelectorAll('#side-workspace .side-name span')].map(e => e.textContent)")
        check("the left list still has only those of the open channel", names == ["board"], names)
        check("another channel's card has nothing that would act here", desk.js(CARDS + ".at(-1).querySelectorAll('button, input').length") in (1, 2) and not desk.js("!!document.querySelector('.workspace-other .workspace-x, .workspace-other .workspace-ask')"))

        for size in ((375, 720), (820, 760), (1526, 900), (1920, 1000)):
            room.resize(*size)
            check(f"nothing is cut off at {size[0]}", desk.js("[...document.querySelectorAll('#workspace-list .workspace, #workspace-list .workspace *')].every(e => e.getBoundingClientRect().right <= innerWidth + 1)"))
            layout = desk.js("""(() => {
                const list = document.querySelector('#workspace-list');
                const boxes = [...list.querySelectorAll(':scope > .workspace')].map(c => c.getBoundingClientRect());
                const width = list.clientWidth - 24;
                return [boxes.filter(b => b.top === boxes[0].top).length, width,
                        list.scrollWidth <= list.clientWidth, boxes.length];
            })()""")
            columns, width, fits, count = layout
            expected = min(count, max(1, (width + 10) // 290))
            check(f"cards use the panel width at {size[0]}", fits and columns == expected, layout)
            check("channel order is stable", cards()[0] == ["board", "#testchannel"])
            shot(f"all-workspaces-{size[0]}")
        room.resize(1280, 800)

        # Stress the actual panel width independently of window width (split view).
        check("a long name wraps and repeated resizing keeps all cards reachable", desk.js("""(() => {
            const list = document.querySelector('#workspace-list'), title = list.querySelector('.workspace h3');
            const name = title.textContent, style = list.style.width;
            try {
                title.textContent = 'workspace'.repeat(12);
                for (let i = 0; i < 100; ++i) {
                    list.style.width = (260 + (i * 137) % 740) + 'px';
                    const cards = [...list.querySelectorAll(':scope > .workspace')];
                    if (list.scrollWidth > list.clientWidth || cards.length !== 3 ||
                        cards.some(c => c.scrollWidth > c.clientWidth || !c.offsetHeight)) return false;
                }
                return true;
            } finally {
                title.textContent = name;
                list.style.width = style;
            }
        })()"""))

        # What is done with a card happens in its own channel.
        on("third", "Open in #empty")
        desk.wait("activeChannel === 'empty' && document.activeElement.closest?.('.workspace')?.querySelector('h3').textContent === 'third'", "its full card, with the keyboard there")
        check("its own card comes first there", cards()[0] == ["third", "#empty"] and len(cards()) == 3, cards())
        on("shop", "Open files")
        desk.wait("activeChannel === 'general' && document.querySelector('.workspace-window h2')?.textContent === 'shop'", "the files, in the channel they belong to")
        desk.click("#side-workspace .side-more")
        desk.wait(CARDS + ".length === 3", "all again")
        desk.wait("!!document.querySelector('#workspace-list [aria-label=\"Workspace shop\"]')", "the card in its own channel")
        on("shop", "Open files")
        desk.wait("document.querySelector('.workspace-window h2')?.textContent === 'shop'", "its files")
        open_file(room, "cart.py")
        desk.click((".workspace-window button", "Ask an agent"))
        check("a question lands in the channel of the workspace", desk.js("activeChannel") == "general" and "#shop" in desk.js("document.querySelector('#input').value"))

        # The other channels can't be asked: the open channel's list still works.
        desk.js("switchChannel('testchannel')")
        desk.net("(m,p) => p.includes('/elsewhere') ? [500,{error:'no'}] : null")
        desk.click("#side-workspace .side-more")
        desk.wait(CARDS + ".length === 1", "only its own")
        check("no error for what is not needed", not desk.text("#workspace-list [role=status]"))
        desk.net(None)
        # A channel with another name, changed while the list is open.
        desk.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'empty', new_name: 'plans'}))")
        desk.wait(CARDS + ".some(c => c.querySelector('.workspace-channel').textContent === '#plans')", "the new name on the card")
        # A channel that goes takes its cards along.
        desk.js("ws.send(JSON.stringify({type: 'channel_delete', name: 'plans'}))")
        desk.wait("!channelList.includes('plans')", "deleted")
        desk.wait(CARDS + ".length === 2", "its card is gone")
        check("no errors on the page", not desk.js("__errors"), desk.js("__errors"))
    print("all_workspaces: all passed")


if __name__ == "__main__":
    main()
