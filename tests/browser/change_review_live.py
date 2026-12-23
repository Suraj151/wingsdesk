"""Change review from end to end: a real agent call, a real Git folder, the real window. change_review_live.py [--shots FOLDER]"""
import asyncio
import base64
import json
from pathlib import Path
import subprocess
import sys
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from live_harness import LiveRoom, ROOT

sys.path.insert(0, str(ROOT))
from wingsdesk.server import changes, workspaces

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
BEFORE = ["# Shop", "def total(items):", "    result = 0", "    for item in items:", "        result += item.price", "    return result", ""]
PAD = [f"def helper_{i}():\n    return {i}\n" for i in range(60)]


async def show_changes(url, token, args, tool="chat_show_changes"):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()
            return (await session.call_tool(tool, args)).content[0].text


def main():
    with LiveRoom() as room:
        repo = (room.tmp / "shop").resolve()
        repo.mkdir()
        git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        git("init", "-q")
        (repo / "shop.py").write_text("\n".join(BEFORE + PAD))
        (repo / "old.py").write_text("print('old')\n")
        git("add", "."), git("commit", "-qm", "base")
        (repo / "shop.py").write_text("\n".join(BEFORE + PAD).replace("result += item.price", "result += item.price * item.count").replace("return 40", "return 41"))
        (repo / "old.py").unlink()
        (repo / "new.py").write_text("print('new')\n")
        changes.choose(room.tmp / "data", repo)
        room.open_page()
        _, token = room.register("claude")
        js = room.js
        js("localStorage.setItem('help_seen','1'); window.closeHelp?.()")

        def check(what, ok, seen=""):
            assert ok, (what, seen)
            print("ok:", what, flush=True)

        def shot(name):
            if SHOTS:
                time.sleep(.4)
                (SHOTS / f"live-{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

        said = asyncio.run(show_changes(room.mcp_url, token, dict(
            title="The total counts every piece", problem="Three apples were charged as one.", fix="The total now multiplies the price by the number of pieces.",
            steps=[dict(title="Count the pieces", path="shop.py", start=5, end=5, note="Before, each item was added once. Now its price is multiplied by how many there are.")],
            tests=["Not run"], channel="general", chosen=True)))
        check("the agent's call is accepted", "saved" in said, said)
        text = lambda s: js(f"document.querySelector({s!r})?.innerText || ''")
        room.wait("!document.querySelector('#review-card').hidden", "the card appears by itself")
        js("document.querySelector('#review-card .review-main').click()")
        room.wait("!!document.querySelector('.review-note:not([hidden])')", "the first explanation is open")
        check("the explanation is at its line", "multiplied by how many" in text(".review-note:not([hidden])"))
        check("the whole file is there", js("[...document.querySelectorAll('.review-lines .tx')].some(l => l.textContent.includes('# Shop')) && [...document.querySelectorAll('.review-lines .tx')].some(l => l.textContent.includes('helper_59'))"))
        side = text(".review-side")
        check("changed, new and deleted files", all(w in side for w in ("Changed files (1)", "New files (1)", "Deleted files (1)")), side)
        check("the second change is not explained", "1 not explained" in side, side)
        shot("window")
        mark = "document.querySelector('.review-mark')"
        room.resize(320, 740)
        check("mark fits narrow review", js(mark + ".getBoundingClientRect().right <= innerWidth"))
        js(mark + ".focus()")
        for event in ("keyDown", "keyUp"):
            room.call("Input.dispatchKeyEvent", type=event, key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r" if event == "keyDown" else "")
        room.resize(1280, 800)
        check("reviewed version", js(mark + ".getAttribute('aria-pressed')") == "true")
        js("document.querySelector('.review-filter').click()")
        check("reviewed file and its steps hidden", "shop.py" not in text(".review-side") and "old.py" in text(".review-side"))
        js("document.querySelector('.review-filter').click()")
        js("document.querySelector('.review-head .review-x').click()")
        js("document.querySelector('#review-card .review-main').click()")
        room.wait(mark + "?.getAttribute('aria-pressed') === 'true'", "reviewed after reopening")
        js(mark + ".click()")
        check("mark is reversible", js(mark + ".getAttribute('aria-pressed')") == "false")
        js(mark + ".click()")
        check("no file names persisted", "shop.py" not in js("localStorage.getItem('wingsdesk.reviewed-files')"))
        js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('old.py')).click()")
        room.wait("document.querySelector('.review-file-view').innerText.includes(\"print('old')\")", "a deleted file shows what it was")
        js(mark + ".click()")
        js("document.querySelector('.review-filter').click()")
        js("document.querySelector('[aria-label=\"Next change\"]').click()")
        room.wait("document.querySelector('.review-file-view').innerText.includes(\"print('new')\")", "a new file")
        js(mark + ".click()")
        arrows = "[...document.querySelectorAll('.review-file .review-x')]"
        check("last file reviewed disables both arrows", js(arrows + ".filter(b => b.disabled).length") == 2)
        check("all reviewed explains how to resume", "Show all files" in text(".review-side") and "All files reviewed" in text(".review-side"))
        js(mark + ".click()")
        check("undo restores navigation", js(arrows + ".every(b => !b.disabled)"))
        js(mark + ".click()")
        js("document.querySelector('.review-filter').click()")
        check("show all restores navigation", js(arrows + ".every(b => !b.disabled)"))
        check("not out of date yet", "Out of date" not in text(".review-head"))
        (repo / "shop.py").write_text("\n".join(BEFORE + PAD).replace("result += item.price", "result = 1"))
        js("document.querySelector('.review-dialog .review-item').click()")
        room.wait("document.querySelector('.review-head').innerText.includes('Out of date')", "an edit while the window is open")
        check("new version needs review", js(mark + ".getAttribute('aria-pressed')") == "false")
        check("no explanation opens at a wrong place", js("!document.querySelector('.review-note:not([hidden])')"))
        js("document.querySelector('.review-head .review-x').click()")
        room.wait("!document.querySelector('.review-head')", "the window is closed")  # else its old words answer for the new one
        js("document.querySelector('#review-card .review-main').click()")
        room.wait("document.querySelector('.review-head')?.innerText.includes('Out of date')", "a later edit makes it out of date")

        # The same folder as a workspace: added in the panel, linked as the app's dialog does, tagged in a message.
        js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); Changes.toggle(true)")
        room.wait("!!document.querySelector('#workspace-list input')", "the Workspaces panel")
        js("(i => { i.value = 'my shop'; i.dispatchEvent(new Event('input')); i.form.requestSubmit(); })(document.querySelector('#workspace-name'))")
        room.wait("document.querySelector('.workspace')?.innerText.includes('my-shop')", "a new workspace")
        space = js("fetch('/api/workspaces?channel=general', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json()).then(r => r.workspaces[0])")
        workspaces.link(room.tmp / "data", space["link_id"], repo)
        js("Changes.show()")
        room.wait("document.querySelector('.workspace').textContent.includes('View changes')", "linked")
        check("the page never sees the path", str(repo) not in js("document.documentElement.innerHTML"))
        js("[...document.querySelectorAll('.workspace .workspace-row button')].find(b => b.textContent === 'View changes').click()")
        room.wait("document.querySelector('.changes-listbox')?.innerText.includes('shop.py')", "its changes without an agent")
        js("showChat(); (i => { i.focus(); i.value = '@claude show the changes in #my'; i.setSelectionRange(99, 99); i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))")
        room.wait("document.querySelector('#tag-menu .tag-item')?.innerText.includes('my-shop')", "the tag list")
        js("document.querySelector('#tag-menu .tag-item').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true})); sendMessage()")
        room.wait("document.querySelector('#messages .msg-tag')?.title === 'Workspace: my-shop'", "the tag in the message")
        read = asyncio.run(show_changes(room.mcp_url, token, dict(sender="claude", channel="general"), "chat_read"))
        refs = [r for m in json.loads(read) for r in m.get("refs", [])]  # what the agent reads, however the JSON is spaced
        check("the agent reads which workspace is meant", {"type": "workspace", "id": space["id"], "name": "my-shop", "label": "my-shop"} in refs, read)
        report = dict(title="One more", problem="p", fix="f", steps=[dict(title="t", path="shop.py", start=5, end=5, note="n")], channel="general")
        check("an unknown workspace is refused with the choices", "#my-shop" in asyncio.run(show_changes(room.mcp_url, token, dict(report, workspace="other"))))
        said = asyncio.run(show_changes(room.mcp_url, token, dict(report, workspace=space["id"])))
        check("a review of the tagged workspace", "saved" in said, said)
        room.wait("document.querySelector('#review-list').textContent.includes('my-shop')", "it names the workspace")
        shot("workspaces")
        print("Change review live passed", flush=True)


if __name__ == "__main__":
    main()
