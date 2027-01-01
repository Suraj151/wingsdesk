"""An agent explains a file nobody changed; the owner walks through it, asks about lines and makes a small edit.

A real agent call, a real folder, the real window. Run: ../../.tools/desktop-qt/bin/python explain_file.py [--shots FOLDER]
"""
import asyncio
import base64
import json
from pathlib import Path
import subprocess
import sys
import time

from change_review_live import show_changes
from diff_marks import marks
from layout_matrix import AUDIT, THEMES
from live_harness import LiveRoom, ROOT
from panel_tools import Desk, check

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
CODE = '''"""Pays an order. A failed payment is tried again."""
import time

WAITS = [1, 4, 10]  # seconds


def pay(order, bank):
    for wait in [*WAITS, None]:
        answer = bank.charge(order.id, order.total)
        if answer.ok:
            return answer.receipt
        if answer.declined or wait is None:
            raise PaymentFailed(order.id)
        time.sleep(wait)
'''
CODE += "\n\n" + "\n".join(f"def helper_{i}():\n    return {i}\n" for i in range(700))
STEPS = [dict(title="Start with the order", path="retry.py", start=7, end=8, note="Say a customer pays 20 euros. The loop makes up to four tries."),
         dict(title="It worked", path="retry.py", start=10, end=11, note="The bank said yes, so the receipt goes back at once."),
         dict(title="It failed for good", path="retry.py", start=12, end=13, note="A declined card is never tried again."),
         dict(title="Where the waits come from", path="retry.py", start=4, end=4, note="Three waits: 1, 4 and 10 seconds. <img src=x onerror=__hit++>")]
DIALOG = ".review-dialog"


def shot(room, name):
    if SHOTS:
        time.sleep(.4)
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


with LiveRoom() as room:
    repo = (room.tmp / "shop").resolve()
    repo.mkdir()
    subprocess.run(["git", "init", "-q", repo], check=True)
    (repo / "retry.py").write_text(CODE)
    (repo / "notes.txt").write_text("Windows\r\nlines\r\n", newline="")
    subprocess.run(["git", "-C", repo, "add", "."], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], check=True)
    desk = Desk(room)
    desk.open()
    js = room.js
    _, token = room.register("claude")
    desk.wait("Object.values(agentConfig).some(a => a.state === 'active')", "the agent")
    made = desk.api("workspaces?channel=general", "POST", dict(name="shop"))
    workspaces.link(room.tmp / "data", made["link_id"], repo)

    def explain(**args):
        return asyncio.run(show_changes(room.mcp_url, token, dict(dict(title="How a payment is tried again", summary="Pays an order and tries again when the bank does not answer.",
                                                                       steps=STEPS, channel="general", workspace=str(made["id"])), **args), tool="chat_explain_file"))

    # --- What an agent may open ---
    said = explain(steps=[dict(STEPS[0], path="../shop/retry.py")])
    check("no way out of the folder", "Error" in said, said)
    said = explain(steps=[dict(STEPS[0], start=99999, end=99999)])
    check("lines that don't exist are refused, with a hint", "has lines 1 to" in said, said)
    said = explain()
    check("the agent's call is accepted, its answer holds no code", "open for the owner" in said and "def pay" not in said, said)
    desk.wait("!document.querySelector('#review-card').hidden && document.querySelector('#review-card').innerText.toLowerCase().includes('explained file')", "its card says what it is")

    # --- Walking through it ---
    desk.click("#review-card .review-main")
    desk.wait("!!document.querySelector('.review-note:not([hidden])')", "the first explanation is open")
    check("the whole file is there", js("document.querySelector('.review-lines').textContent.includes('def helper_')") and js("!document.querySelector('.review-lines .add, .review-lines .del')"))
    check("the explained lines stand out", js("document.querySelectorAll('.review-lines .told').length") == 2)
    check("one column of line numbers", js("[...document.querySelectorAll('.review-lines .changes-line.ctx')][6].innerText.trim().startsWith('7')"), js("[...document.querySelectorAll('.review-lines .changes-line.ctx')][6].innerText"))
    shot(room, "explain-file")
    lines = CODE.split("\n")
    marks(room, lines[3], lines[6], "\n".join(lines[3:7]))
    desk.wait("document.querySelector('.review-ask-lines')?.textContent === 'Ask about line 7'", "asking about what was marked with the mouse")
    note = lambda: desk.text(".review-note:not([hidden])")
    seen = [note()]
    for _ in STEPS[1:]:
        desk.click((".review-file button", "Next"))
        desk.wait(f"document.querySelector('.review-note:not([hidden])') && document.querySelector('.review-note:not([hidden])').innerText !== {json.dumps(seen[-1])}", "the next one")
        seen.append(note())
    check("Next follows the agent's order, also back up in the file", all(s["title"] in t for s, t in zip(STEPS, seen)), seen)
    check("an agent's words stay words", js("window.__hit || 0") == 0 and "<img" in seen[-1])
    js(AUDIT)
    for name in THEMES:
        js(f"document.documentElement.dataset.theme = {json.dumps(name)}")
        time.sleep(.3)
        check(f"readable in {name}", not js("__contrast()"), js("__contrast()"))
    js("document.documentElement.dataset.theme = ''")

    # --- A question about marked lines ---
    js("""(() => { const rows = [...document.querySelectorAll('.review-lines .changes-line.ctx')], r = document.createRange();
        r.setStart(rows[8].querySelector('.tx'), 0); r.setEnd(rows[9].querySelector('.tx'), 1); getSelection().removeAllRanges(); getSelection().addRange(r); })()""")
    desk.wait("document.querySelector('.review-ask-lines')?.textContent === 'Ask about lines 9 to 10' && !document.querySelector('.review-ask-lines').hidden", "the marked lines")
    desk.click(".review-ask-lines")
    desk.wait("document.activeElement.matches('.review-asked input')", "ready to type")
    room.call("Input.insertText", text="What is bank?")
    desk.key("Enter")
    desk.until(lambda: any("What is bank?" in m["text"] and "`retry.py`, lines 9–10" in m["text"] and m["text"].startswith("@claude") for m in desk.api("messages?channel=general&limit=20")), "asked in the channel with its lines")

    # --- A small edit ---
    desk.click(".review-edit")
    check("the cursor is in the text", js("document.activeElement.className") == "review-editor")
    js("""(f => { f.value = f.value.replace('WAITS = [1, 4, 10]', '# Short, long, longer\\nWAITS = [1, 4, 20]'); f.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('.review-editor'))""")
    desk.click((f"{DIALOG} button", "See my change"))
    shown = desk.text(".review-preview")
    check("only the change is shown first", "-WAITS = [1, 4, 10]" in shown and "+WAITS = [1, 4, 20]" in shown and "helper_3" not in shown, shown)
    check("nothing is saved yet", (repo / "retry.py").read_text() == CODE)
    check("in colour too", js("!!document.querySelector('.review-preview .cn')"))
    shot(room, "explain-edit")
    desk.click(".review-save")
    desk.until(lambda: "WAITS = [1, 4, 20]" in (repo / "retry.py").read_text(), "saved")
    check("and nothing else changed", (repo / "retry.py").read_text() == CODE.replace("WAITS = [1, 4, 10]", "# Short, long, longer\nWAITS = [1, 4, 20]"))
    desk.wait("document.querySelectorAll('.review-side .review-num').length >= 4 && !!document.querySelector('.review-edit')", "back in the file")
    check("the explanations moved along, the one of the edited line is gone", js("[...document.querySelectorAll('.review-place .review-label')].map(b => b.textContent)") == [s["title"] for s in STEPS[:3]],
          js("[...document.querySelectorAll('.review-place .review-label')].map(b => b.textContent)"))
    check("at its new line", js("document.querySelector('.review-place').nextElementSibling.innerText.includes('def pay')"))
    desk.until(lambda: any(m["type"] == "system" and "edited retry.py in shop: 2 lines added, 1 removed" in m["text"] for m in desk.api("messages?channel=general&limit=20")), "a grey line says it")

    # --- Somebody else saves meanwhile ---
    desk.click(".review-edit")
    js("(f => { f.value = '# mine\\n' + f.value; f.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('.review-editor'))")
    other = (repo / "retry.py").read_text() + "# theirs\n"
    (repo / "retry.py").write_text(other)
    desk.click((f"{DIALOG} button", "See my change"))
    desk.click(".review-save")
    desk.wait(f"document.querySelector('{DIALOG} [role=alert]').textContent.includes('changed in the meantime')", "it says so")
    check("nothing is overwritten", (repo / "retry.py").read_text() == other)
    desk.click((f"{DIALOG} button", "Keep editing"))
    check("my text is still here", js("document.querySelector('.review-editor').value.startsWith('# mine')"))
    js("window.confirm = () => false")
    js("document.querySelector('.review-side .review-item').click()")
    js("document.querySelector('#channel-sidebar-list .channel-sidebar-row.active').click()")
    check("sidebar navigation respects an unsaved edit", js("document.querySelector('.review-editor').value.startsWith('# mine')"))
    check("leaving asks first", js("!!document.querySelector('.review-editor')"))
    js("window.confirm = () => true")
    desk.click((f"{DIALOG} button", "Cancel"))
    desk.wait("!document.querySelector('.review-head .review-warn').hidden", "the file is marked as changed since")
    check("without explanations at wrong lines", js("!document.querySelector('.review-place')"))
    js("document.querySelector('.review-head .review-x').click()")
    desk.wait(f"!document.querySelector('{DIALOG}')", "closed")

    # --- Line ends stay ---
    said = explain(title="Notes", steps=[dict(title="Words", path="notes.txt", start=1, end=1, note="Just words.")])
    desk.wait("document.querySelector('#review-card').innerText.includes('Notes')", "the second card")
    desk.click("#review-card .review-main")
    desk.wait("!!document.querySelector('.review-edit')", "open")
    desk.click(".review-edit")
    js("(f => { f.value = f.value.replace('lines', 'words'); })(document.querySelector('.review-editor'))")
    desk.click((f"{DIALOG} button", "See my change"))
    desk.click(".review-save")
    desk.until(lambda: (repo / "notes.txt").read_bytes() == b"Windows\r\nwords\r\n", "saved with its line ends")
    for width in (1280, 375):
        room.resize(width, 740)
        time.sleep(.4)
        js(AUDIT)
        check(f"fits at {width}", not js(f"__audit('{DIALOG}')"), js(f"__audit('{DIALOG}')"))
    check("no errors on the page", not js("(window.__errors || []).length"), js("window.__errors"))
print("all passed")
