"""Change review from end to end: a real agent call, a real Git folder, the real window. change_review_live.py [--shots FOLDER]"""
import asyncio
import base64
from pathlib import Path
import subprocess
import sys
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from live_harness import LiveRoom, ROOT

sys.path.insert(0, str(ROOT))
from wingsdesk.server import changes

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
BEFORE = ["# Shop", "def total(items):", "    result = 0", "    for item in items:", "        result += item.price", "    return result", ""]
PAD = [f"def helper_{i}():\n    return {i}\n" for i in range(60)]


async def show_changes(url, token, args):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()
            return (await session.call_tool("chat_show_changes", args)).content[0].text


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
        js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('old.py')).click()")
        room.wait("document.querySelector('.review-file-view').innerText.includes(\"print('old')\")", "a deleted file shows what it was")
        js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('new.py')).click()")
        room.wait("document.querySelector('.review-file-view').innerText.includes(\"print('new')\")", "a new file")
        check("not out of date yet", "Out of date" not in text(".review-head"))
        (repo / "shop.py").write_text("\n".join(BEFORE + PAD).replace("result += item.price", "result = 1"))
        js("document.querySelector('.review-dialog .review-item').click()")
        room.wait("document.querySelector('.review-head').innerText.includes('Out of date')", "an edit while the window is open")
        check("no explanation opens at a wrong place", js("!document.querySelector('.review-note:not([hidden])')"))
        js("document.querySelector('.review-head .review-x').click()")
        js("document.querySelector('#review-card .review-main').click()")
        room.wait("document.querySelector('.review-head')?.innerText.includes('Out of date')", "a later edit makes it out of date")
        print("Change review live passed", flush=True)


if __name__ == "__main__":
    main()
