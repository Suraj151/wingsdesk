"""#workspace/folder/file is written like a path: folder by folder with the list, or typed to the end. paths.py [--shots FOLDER]"""
import base64
import subprocess
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.server import workspaces

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
BOX = "document.querySelector('#input')"
ROWS = "[...document.querySelectorAll('#tag-menu:not(.hidden) .mention-name')].map(r => r.textContent)"
FILES = ("README.md", "src/app.py", "src/pages/cart.py", "src/pages/cart view.py", "src/pages/deep/er/total.py", "my docs/first steps.md", "2024/plan.md", ".env",
         *(f"images/photo{n}.txt" for n in range(30)))


def check(what, ok, seen=""):
    assert ok, (what, seen)
    print("ok:", what, flush=True)


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        Agent(room, "claude")
        shop = room.tmp / "shop"
        for name in FILES:
            (shop / name).parent.mkdir(parents=True, exist_ok=True)
            (shop / name).write_text("x\n")
        subprocess.run(["git", "init", "-q", shop], check=True)
        desk.js("""fetch('/api/workspaces?channel=general', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
            body: JSON.stringify({name: 'online-shop'})}).then(r => r.json())""")
        made = desk.js("fetch('/api/workspaces?channel=general', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")["workspaces"][0]
        workspaces.link(room.tmp / "data", made["link_id"], shop)
        desk.js("Tags.load('general')")
        desk.wait("tagWorkspaces().some(w => w.linked)", "the workspace")
        value = lambda: desk.js(f"{BOX}.value")
        refs = lambda: [(r["type"], r["name"]) for r in desk.js(f"Tags.refs({BOX}.value)")]
        rows = lambda want, what: desk.wait(f"JSON.stringify({ROWS}) === {str(want).replace(chr(39), chr(34))!r}.replaceAll(', ', ',')", what)

        def shot(name):
            if SHOTS:
                (SHOTS / f"paths-{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

        def clean():
            desk.js("Tags.clear()")
            desk.fill("#input", "")

        desk.fill("#input", "#online-shop/src/pages/cart.py#discussion")
        desk.wait(f"{BOX}.value.trim() === '#online-shop-discussion'", "discussion tag")
        mark = desk.js(f"Tags.refs({BOX}.value)[0]")
        check("only a mark and workspace for a private discussion", len(mark["file"]) == 24 and "cart.py" not in str(mark))
        check("opens the matching private file", desk.js(f"WorkspaceUse.fileOf({mark['owner']!r}, 'online-shop', {mark['file']!r}, 'general', 'Discussion').then(f=>f?.path)") == 'src/pages/cart.py')
        clean()

        # Enter before the server answers must not turn an exact path into plain text.
        desk.js("""window.originalPathFetch = fetch; window.fetch = async (url, options) => {
            if (String(url).startsWith('/api/tags?')) await new Promise(resolve => window.releasePath = resolve);
            return originalPathFetch(url, options);
        }""")
        desk.type("early #online-shop/src/pages/cart.py")
        desk.key("Enter")
        desk.wait("!!window.releasePath", "lookup held")
        check("draft waits for lookup", value().endswith("cart.py"))
        desk.js("releasePath(); window.releasePath = null")
        desk.wait("document.querySelector('#messages .msg-tag')?.textContent.includes('cart.py')", "early Enter tags the file")
        desk.type("slow #online-shop/src/app.py")
        desk.key("Enter")
        desk.wait("!!window.releasePath", "slow lookup held")
        time.sleep(1.1)
        desk.js("releasePath(); window.releasePath = null")
        desk.wait(f"{ROWS}.includes('app.py')", "late result")
        check("late result does not send", value().endswith("app.py"))
        clean()
        desk.type("edit #online-shop/src/app.py")
        desk.key("Enter")
        desk.wait("!!window.releasePath", "second lookup held")

        desk.js("window.fetch = originalPathFetch")
        desk.type("x")
        desk.js("releasePath()")
        time.sleep(.4)
        check("edited draft stays unsent", value().endswith("app.pyx") and desk.js("document.querySelectorAll('#messages .msg-tag').length") == 1)
        clean()

        # However long the answer takes, and if there is none: the Enter sends the tag, or the page says that it did not. Never neither.
        desk.js("""window.__told = []; window.__toast = window.showToast; window.showToast = (...a) => { __told.push(a[0]); return __toast(...a); };
            window.fetch = async (url, options) => {
                if (!String(url).startsWith('/api/tags?')) return originalPathFetch(url, options);
                await new Promise(resolve => setTimeout(resolve, __late));
                return window.__fail ? new Response('{}', {status: 500}) : originalPathFetch(url, options);
            }; 0""")
        sent = lambda: desk.js("document.querySelectorAll('#messages .message').length")
        tagged = lambda: desk.js("document.querySelectorAll('#messages .msg-tag').length")
        told = lambda: desk.js("__told")
        path = "#online-shop/src/pages/cart.py"

        def enter(words, late, fail=False):
            desk.type("x")  # an empty box that is emptied again tells the list nothing: it would know the path already
            clean()
            time.sleep(.3)
            desk.js(f"__told.length = 0; window.__late = {late}; window.__fail = {str(fail).lower()}; 0")
            desk.type(f"{words} {path}")
            desk.key("Enter")
            return sent(), tagged()

        for late in (0, 300, 700):
            before = enter(f"after {late}", late)
            desk.wait(f"document.querySelectorAll('#messages .msg-tag').length === {before[1] + 1}", f"sent with its tag after {late} ms")
            check(f"an answer after {late} ms: sent once, with its tag", value() == "" and sent() == before[0] + 1 and told() == [], (value(), told()))
        before = enter("after 1500", 1500)
        desk.wait("__told.length > 0", "the page says that it still checks")
        check("an answer after 1500 ms: the page says so within a second", told() == ["Still checking the path. Press Enter again to send as written."], told())
        time.sleep(1.2)
        check("and the late answer sends nothing", sent() == before[0] and value().endswith("cart.py") and len(told()) == 1, (value(), told()))
        desk.key("Enter")
        desk.wait(f"document.querySelectorAll('#messages .message').length === {before[0] + 1}", "the next Enter sends it")
        check("the next Enter sends it", value() == "", value())
        before = enter("no answer", 300, fail=True)
        desk.wait("__told.length > 0", "the page says that it was not sent")
        check("a lookup that failed: not sent, and the page says so", sent() == before[0] and told() == ["Check the path and press Enter again to send."], told())
        desk.key("Enter")
        desk.wait(f"document.querySelectorAll('#messages .message').length === {before[0] + 1}", "and the next Enter sends it as written")
        check("sent as written", value() == "" and tagged() == before[1], value())
        for late in (300, 1500):
            before = enter("cancelled", late)
            desk.key("Escape")
            time.sleep(late / 1000 + .8)
            check(f"Enter, then Escape ({late} ms): nothing is sent or said", sent() == before[0] and value().endswith("cart.py") and told() == [], (value(), told()))
        before = enter("elsewhere", 500)
        desk.js("document.querySelector('#input').blur()")
        time.sleep(1.2)
        check("the person went elsewhere: not sent, and the page says so", sent() == before[0] and value().endswith("cart.py") and len(told()) == 1, (value(), told()))
        desk.js("window.fetch = originalPathFetch; window.showToast = __toast; 0")
        clean()

        # With the list: folders first, arrows and Enter go in, and nothing is sent.
        desk.fill("#input", "@claude explain #online-shop/")
        rows(["2024/", "images/", "my docs/", "src/", "README.md"], "the first level")
        check("first level: folders first, no secret file", True)
        desk.key("ArrowDown", times=4)
        desk.key("Enter")
        rows(["Use this folder: src", "pages/", "app.py"], "inside src")
        check("Enter goes into the folder", value() == "@claude explain #online-shop/src/", value())
        shot("folder")
        desk.key("ArrowDown", times=2)
        desk.key("Enter")
        rows(["Use this folder: src/pages", "deep/", "cart view.py", "cart.py"], "inside pages")
        desk.key("Tab")
        rows(["Use this folder: src/pages/deep", "er/"], "Tab goes into the first folder")
        desk.key("Backspace", times=5)
        desk.wait(f"{ROWS}[0] === 'Use this folder: src/pages'", "Backspace goes up")
        desk.key("ArrowDown", times=4)
        desk.key("Enter")
        check("a file becomes the tag", value() == "@claude explain #cart-py " and refs() == [("file", "src/pages/cart.py")], (value(), refs()))
        check("and nothing was sent", not desk.js("document.querySelector('#messages').textContent.includes('explain')"))

        # A folder itself, and one whose name is a number.
        clean()
        desk.fill("#input", "look at #online-shop/2024/")
        desk.wait(f"{ROWS}[0] === 'Use this folder: 2024'", "the folder")
        desk.key("ArrowDown")
        desk.key("Enter")
        check("a folder is a tag", value() == "look at #folder-2024 " and refs() == [("folder", "2024")], (value(), refs()))

        # A part of a name, also further down; a full folder hides no other.
        clean()
        desk.fill("#input", "#online-shop/tot")
        rows(["src/pages/deep/er/total.py"], "found further down")
        desk.fill("#input", "#online-shop/images/")
        desk.wait(f"{ROWS}.length === 31", "all thirty files")
        check("long folders are complete", True)

        # Typed to the end, the list ignored.
        for text, left, tag in (("see #online-shop/src/pages/cart.py and tell me", "see #cart-py and tell me", ("file", "src/pages/cart.py")),
                                ("see #online-shop/src/pages/cart view.py please", "see #cart-view-py please", ("file", "src/pages/cart view.py")),
                                ("see #online-shop/my docs/first steps.md, then stop", "see #first-steps-md, then stop", ("file", "my docs/first steps.md")),
                                ("see #online-shop/src/pages/ now", "see #pages now", ("folder", "src/pages"))):
            clean()
            desk.type(text)
            desk.wait(f"{BOX}.value === {left!r}", f"tag in {text!r}: {value()!r}")
            check(f"typed: {text}", refs() == [tag] and desk.js(f"{BOX}.selectionStart") == len(left), refs())
        clean()
        desk.type("see #online-shop/src/app.py")
        desk.wait(f"{ROWS}.length === 2 && document.querySelector('#tag-menu').innerText.includes('Discussion')", "the file and its discussion")
        desk.key("Enter")
        desk.wait("[...document.querySelectorAll('#messages .msg-tag')].some(b => b.textContent.includes('app.py'))", "sent as a tag")
        check("the whole path and Enter sends the tag", value() == "", value())

        # The next answer is late: only what still fits can be picked.
        clean()
        desk.fill("#input", "#online-shop/src/pages/ca")
        desk.wait(f"{ROWS}.length === 2", "both files")
        desk.js("window.realFetch = window.fetch; window.fetch = (url, o) => String(url).includes('/api/tags') ? new Promise(() => {}) : realFetch(url, o)")
        desk.type("rt.py")
        desk.key("Tab")
        check("a late answer never gives the wrong file", refs() == [("file", "src/pages/cart.py")], (value(), refs()))
        desk.js("window.fetch = realFetch")
        clean()

        # From the left list, the slash comes after the tag and its space.
        desk.click("#side-workspace .side-hash")
        desk.type("/")
        desk.wait(f"{ROWS}.length === 5", "a slash after a picked workspace")
        desk.key("Escape")
        for other in ("and/or #nothing/here", "#online-shop/none.py is missing"):
            clean()
            desk.type(other)
            time.sleep(.4)
            check(f"stays text: {other}", value() == other and not desk.sees("#tag-menu") and not refs(), value())
        assert not (seen := [l for l in (room.server_log() if hasattr(room, "server_log") else "").splitlines() if "Traceback" in l]), seen
    print("paths: all passed")


if __name__ == "__main__":
    main()
