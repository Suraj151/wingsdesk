"""Explain file from a developer's seat. Only throwaway rooms and repositories."""
import asyncio
import subprocess
import sys

from live_harness import LiveRoom, ROOT, open_file, type_text, wait_text
from panel_tools import Agent, Desk, check
from change_review_live import show_changes

sys.path.insert(0, str(ROOT))
from wingsdesk.server import changes, workspaces

PATH = "src/cart total.py"
SOURCE = "# Cart totals\r\ndef total(items):\r\n    return sum(i.price for i in items)\r\n# End of cart\r\n"
EDIT = SOURCE.replace("i.price", "i.price * i.count")
GOAL = "How the cart total is calculated"
STEPS = [dict(title="Input", start=2, end=2, note="Each item has a price."),
         dict(title="Add prices", start=3, end=3, note="Each price counts once.")]


def git(root, *args):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(root), "-c",
                                    "user.name=Test", "-c", "user.email=test@example.org", *args])


def sample(room):
    root = (room.tmp / "shop").resolve()
    (root / "src").mkdir(parents=True)
    (root / PATH).write_bytes(SOURCE.encode())
    (root / "signing.key").write_text("fixture-only-do-not-display")
    (root / "large.py").write_bytes(b"# long example\n" * 100000)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-qm", "Sample files")
    changes.choose(room.tmp / "data", root)
    return root


def join(host, peer, agent):
    host.share("launch", agent.name)
    peer.js("[...document.querySelectorAll('#channel-sidebar-add,#channel-add-btn')].find(b=>b.checkVisibility({visibilityProperty: true})).click()")
    peer.click("#channel-add-menu button:nth-child(2)")
    peer.fill("#join-dialog input", host.js("__copied"))
    peer.wait("document.querySelector('#join-dialog').innerText.includes('Hosted by maya')", "invitation")
    peer.fill("#join-dialog .shared-card ~ label input", "ben")
    peer.click("#join-dialog .primary")
    peer.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    root = sample(host.room)
    made = host.api("workspaces?channel=launch", "POST", {"name": "shop"})
    workspaces.link(host.room.tmp / "data", made["link_id"], root)
    for page in (host, peer):
        page.js("document.querySelector('#changes-toggle').click()")
    peer.wait("document.querySelector('#workspace-list').innerText.includes('maya/shop')", "teammate workspace", 600)
    peer.click(("#workspace-list button", "Ask for access"))
    host.wait("document.querySelector('#workspace-asks').textContent.includes('ben wants')", "request", 600)
    host.js("showChat()")
    host.click(("#workspace-asks button", "Choose access…"))
    host.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r=>r.closest('label').innerText.startsWith('Suggest edits')).click()")
    host.click((".review-share button", "Allow"))
    peer.wait("document.querySelector('#workspace-list').innerText.includes('Suggest edits')", "suggestions enabled", 600)
    return root, made["id"], peer.js("activeChannel")


def teammate():
    with LiveRoom() as maya, LiveRoom() as ben:
        host, peer = Desk(maya), Desk(ben)
        host.open()
        peer.open()
        owner, agent = Agent(maya, "claude"), Agent(ben, "codex")
        host.wait("Object.values(agentConfig).some(a=>a.state==='active')", "agent ready")
        root, workspace, channel = join(host, peer, owner)
        check("source remains unchanged", (root / PATH).read_bytes() == SOURCE.encode())
        answer = explain(ben, agent.token, PATH, workspace, channel)
        check("teammate's copy cannot be explained as a local file", answer.startswith("Error:") and "sum(i.price" not in answer, answer)
        peer.click(("#workspace-list button", "Open files"))
        open_file(ben, PATH, tries=500)
        wait_text(ben, SOURCE.replace("\r", ""), "teammate's file")
        peer.click((".workspace-window button", "Suggest a change"))
        peer.wait("!!document.querySelector('.workspace-note')", "the own draft", 500)
        wait_text(ben, SOURCE.replace("\r", ""), "the draft starts with the file's text")
        type_text(ben, EDIT.replace("\r", ""))
        peer.click((".review-dialog button", "Suggest to maya"))
        host.wait("document.querySelector('#workspace-asks').innerText.includes('ben suggests')", "suggestion received", 600)
        check("not saved before owner acceptance", (root / PATH).read_bytes() == SOURCE.encode())
        host.click(("#workspace-asks button", "Look at it"))
        host.click((".review-dialog button", "Accept or decline…"))
        host.click((".review-share button", "Accept all"))
        host.until(lambda: (root / PATH).read_bytes() == EDIT.encode(), "owner acceptance preserves CRLF")
        check("owner accepted the exact edit", (root / PATH).read_bytes() == EDIT.encode())
        agent.on = owner.on = False


def git_state(root):
    return git(root, "rev-parse", "HEAD"), (root / ".git/index").read_bytes()


def inspect_source(desk, root):
    desk.wait("!!document.querySelector('.review-lines')", "source opened")
    lines = desk.text(".review-lines")
    check("beginning and end of unchanged file", "# Cart totals" in lines and "# End of cart" in lines)
    check("Python syntax", "def" in desk.texts(".review-lines .ck"))
    check("first note", STEPS[0]["note"] in desk.text(".review-dialog"))
    desk.click((".review-dialog button", "Next"))
    desk.wait("document.querySelector('.review-dialog').innerText.includes('Each price counts once.')", "next explanation")
    check("reading doesn't modify files", git(root, "status", "--porcelain") == b"")


def local():
    with LiveRoom() as room:
        root = sample(room)
        desk = Desk(room)
        desk.open()
        _, token = room.register("codex")
        space = desk.api("workspaces?channel=general", "POST", {"name": "shop"})
        workspaces.link(room.tmp / "data", space["link_id"], root)
        before = git_state(root)
        for path in ("signing.key", "large.py"):
            answer = explain(room, token, path, space["id"])
            check(f"{path} refused", "error" in answer.lower(), answer)
            check("no file contents in rejection", "fixture-only-do-not-display" not in answer and "# long example" not in answer)
            check("no rejected review saved", not desk.api("reviews?channel=general")["reviews"])
        answer = explain(room, token, PATH, space["id"])
        check("unchanged file accepted", "saved" in answer.lower(), answer)
        desk.wait("!document.querySelector('#review-card').hidden", "explanation card")
        desk.click("#review-card .review-main")
        inspect_source(desk, root)
        preview(desk)
        check("preview hasn't written", (root / PATH).read_bytes() == SOURCE.encode())
        external = SOURCE.replace("Cart totals", "Changed elsewhere").encode()
        (root / PATH).write_bytes(external)
        save_stale(desk)
        check("external change survives", (root / PATH).read_bytes() == external)
        check("branch and index unchanged", git_state(root) == before)
        check("no page errors", not desk.js("__errors.length"), desk.js("__errors"))


def explain(room, token, path, workspace, channel="general"):
    args = dict(title=GOAL, summary="Add prices", channel=channel, workspace=workspace,
                steps=[dict(step, path=path) for step in STEPS])
    return asyncio.run(show_changes(room.mcp_url, token, args, "chat_explain_file"))


def preview(desk):
    desk.click(".review-edit")
    check("editor starts with original", desk.js("document.querySelector('.review-editor').value") == SOURCE.replace("\r", ""))
    desk.fill(".review-editor", EDIT.replace("\r", ""))
    desk.click((".review-dialog button", "See my change"))
    seen = desk.text(".review-preview")
    check("preview shows both versions", "i.price for" in seen and "i.price * i.count" in seen, seen)


def save_stale(desk):
    desk.click(".review-save")
    desk.wait("document.querySelector('.review-dialog [role=alert]')?.textContent.includes('changed')", "stale save explained")
    desk.click((".review-dialog button", "Keep editing"))
    check("draft preserved after conflict", desk.js("document.querySelector('.review-editor').value") == EDIT.replace("\r", ""))


if __name__ == "__main__":
    local()
    teammate()
