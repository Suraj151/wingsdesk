"""A job's own copy of a project, as a person uses it: make, edit as the agent would, review, bring over, clash, remove.

Run: ../../.tools/desktop-qt/bin/python job_copy.py [--shots DIR]
"""
import base64
import json
import subprocess
import sys
import time
from pathlib import Path

from diff_marks import marks
from jobs_panel import back, card, make, open_job
from layout_matrix import AUDIT, THEMES
from live_harness import ROOT, LiveRoom
from panel_tools import Agent, Desk, check

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
BOX, START = "#job-copy", "#job-copy-start"


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.com", *args], cwd=folder, check=True, capture_output=True, text=True).stdout


def shot(desk, name):
    if SHOTS:
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png")["data"]))


def says(desk, words, what=None):
    desk.wait(f"document.querySelector('{BOX}').innerText.includes({json.dumps(words)})", what or words)


def button(desk, words):
    desk.wait(f"[...document.querySelectorAll('{BOX} button')].some(b => b.textContent === {json.dumps(words)} && !b.disabled)", words)
    desk.click((BOX + " button", words))


def tab_to(desk, words):
    """Only the keyboard."""
    for _ in range(60):
        if desk.js("document.activeElement.textContent.trim()") == words:
            return
        desk.key("Tab")
    raise AssertionError(f"Tab never reaches {words}")


def main():
    with LiveRoom(1280, 800) as room:
        shop = room.tmp / "shop"
        shop.mkdir()
        git(shop, "init", "-q", "-b", "main")
        (shop / "cart.py").write_text("def total(prices):\n    return sum(prices)\n")
        (shop / "README").write_text("read me\n")
        git(shop, "add", ".")
        git(shop, "commit", "-qm", "first")
        (shop / "notes.txt").write_text("mine, not committed\n")
        room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
        desk = Desk(room)
        desk.open()
        desk.click("#jobs-toggle")
        job, second = make(desk, "Fix the cart"), make(desk, "Write the help")
        open_job(desk, job)

        # --- nothing to copy yet ---
        desk.wait(f"document.querySelector('{START}')?.checkVisibility({{visibilityProperty: true}})", "the action")
        desk.click(START)
        says(desk, "This channel has no project yet")
        button(desk, "Cancel")
        check("Cancel puts it away", not desk.sees(BOX) and desk.sees(START))
        config = {"server": {"data_dir": str(room.tmp / "data")}}
        empty = room.tmp / "empty"
        empty.mkdir()
        for name, folder in (("shop", shop), ("empty", empty)):
            row = desk.api("workspaces?channel=general", "POST", {"name": name})
            workspaces.link(workspaces.directory(config), row["link_id"], folder)

        # --- make it, with the keyboard ---
        desk.js(f"document.querySelector('{START}').focus()")
        desk.key("Enter")
        says(desk, "Changes you have not committed yet are not in the copy.")
        says(desk, "The copy needs about 1 MB")
        check("what can't be copied says why", desk.js(f"[...document.querySelectorAll('{BOX} option')].map(o => [o.textContent, o.disabled])") == [["empty (start change tracking first)", True], ["shop", False]])
        check("the list has the keyboard", desk.js("document.activeElement.tagName") == "SELECT")
        shot(desk, "1-form")
        tab_to(desk, "Make the copy")
        desk.key("Enter", times=2)
        says(desk, "Separate copy of shop")
        says(desk, "Nothing in it waits")
        check("the action is gone, one copy is there", not desk.sees(START) and len(list((room.tmp / "data/job-copies").iterdir())) == 1)
        copy = Path(desk.api(f"jobs/{job}/copy")["copy"]["folder"])
        check("the full folder and the branch are shown", str(copy) in desk.text(BOX) and "wingsdesk/job-1-fix-the-cart" in desk.text(BOX), desk.text(BOX))
        check("nothing to bring yet", desk.js(f"[...document.querySelectorAll('{BOX} button')].find(b => b.textContent.startsWith('Bring')).disabled"))

        # --- the agent works in it ---
        claude = Agent(room, "claude")
        told = json.loads(claude.tool("chat_read", job_id=job))[0]["work_folder"]
        check("the agent is told the folder", told["folder"] == str(copy), told)
        (copy / "cart.py").write_text("def total(prices):\n    return sum(prices) * 2\n")
        (copy / "new.py").write_text("<img src=x onerror=__hit++>\n")
        desk.js("window.dispatchEvent(new Event('focus'))")
        says(desk, "2 changed files are not in the project yet.")
        shot(desk, "2-copy")
        button(desk, "Review changes")
        desk.wait("document.querySelectorAll('#changes-panel .changes-file').length === 2", "both files in the review page")
        desk.click(("#changes-panel .changes-path", "cart.py"))
        desk.wait("document.querySelector('.changes-lines')?.textContent.includes('sum(prices) * 2')", "the changed line")
        marks(room, "def total(prices):", "    return sum(prices) * 2", "def total(prices):\n    return sum(prices)\n    return sum(prices) * 2")
        shot(desk, "3-review")
        desk.click(("#changes-panel button", "Back to the job"))
        desk.wait(f"document.querySelector('{BOX}').checkVisibility({{visibilityProperty: true}}) && board.openId === {job}", "the job again")
        answer = claude.tool("chat_show_changes", title="Twice", problem="Too low", fix="Doubled", steps=[], tests=[], questions=[], channel="general", workspace=f"job-{job}")
        check("the agent can show them as a review", "saved" in answer, answer)

        # --- bring over ---
        button(desk, "Bring into the project…")
        desk.wait("!!document.querySelector('#ask-once[open]')", "the question")
        check("it names every file and the folder", all(w in desk.text("#ask-once") for w in ("cart.py (changed)", "new.py (new)", str(shop), "Nothing is committed")), desk.text("#ask-once"))
        shot(desk, "4-question")
        desk.click(("#ask-once button", "Cancel"))
        check("Cancel writes nothing", not (shop / "new.py").exists())
        button(desk, "Bring into the project…")
        desk.wait("!!document.querySelector('#ask-once[open]')", "the question again")
        (copy / "README").write_text("changed while the question was open\n")
        desk.sure("Bring over")
        says(desk, "since you looked")
        check("what was not shown is not written", not (shop / "new.py").exists())
        button(desk, "Bring into the project…")
        desk.sure("Bring over", "README (changed)")
        desk.told("3 files changed in shop. Nothing is committed.")
        check("the project has them, uncommitted", git(shop, "status", "--porcelain").split("\n")[:-1] == [" M README", " M cart.py", "?? new.py", "?? notes.txt"], git(shop, "status", "--porcelain"))
        says(desk, "Nothing in it waits")

        # --- a clash ---
        desk.clear_notices()
        (copy / "README").write_text("the copy says this\n")
        (shop / "README").write_text("the person says that\n")
        desk.js("window.dispatchEvent(new Event('focus'))")
        says(desk, "1 changed file is")
        button(desk, "Bring into the project…")
        says(desk, "README: It was changed in the project and in the copy, in the same place.")
        says(desk, "Make these files the same in both folders")
        check("nothing was written", (shop / "README").read_text() == "the person says that\n" and not desk.js("!!document.querySelector('#ask-once')"))
        shot(desk, "5-clash")

        # --- every theme and narrow windows, with the longest text ---
        for width, height in ((1280, 800), (320, 640)):
            room.resize(width, height)
            time.sleep(.2)
            check(f"nothing is cut off at {width} px", not desk.js("__audit('#jobs-panel')"), desk.js("__audit('#jobs-panel')"))
            for theme in THEMES:
                desk.js(f"document.documentElement.dataset.theme = '{theme}'")
                time.sleep(.25)
                check(f"readable: {theme}, {width} px", not desk.js("__contrast('#job-copy')"), desk.js("__contrast('#job-copy')"))
        shot(desk, "6-narrow")
        desk.js(f"document.documentElement.dataset.theme = '{THEMES[0]}'")
        desk.spot((BOX + " button", "Remove copy…"))
        room.resize(1280, 800)

        # --- other jobs, another channel, reload, restart ---
        back(desk)
        open_job(desk, second)
        desk.wait(f"document.querySelector('{START}')?.checkVisibility({{visibilityProperty: true}})", "the other job has none")
        check("the copy belongs to its job", not desk.sees(BOX))
        back(desk)
        desk.api(f"jobs/{job}", "PATCH", {"status": "archived"})
        desk.api(f"jobs/{job}?permanent=true", "DELETE")
        check("a job with work in its copy can't be deleted", any(j["id"] == job for j in desk.api("jobs")) and copy.exists())
        desk.api(f"jobs/{job}", "PATCH", {"status": "done"})
        desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'other'}))")
        desk.wait("channelList.includes('other')", "a second channel")
        desk.js("switchChannel('general'); document.querySelector('#jobs-panel').classList.contains('hidden') && toggleJobsPanel()")
        desk.wait(f"!!document.querySelector('{card(job)}')", "the first channel's jobs")
        open_job(desk, job)
        button(desk, "Review changes")
        desk.wait("document.querySelectorAll('#changes-panel .changes-file').length === 3", "everything since the copy was made")
        desk.go("other")
        desk.wait("!document.querySelector('#changes-body').textContent.includes('separate copy')", "the review stays in its channel")
        desk.js("closePages()")
        desk.click("#jobs-toggle")
        desk.go("other")
        third = make(desk, "Elsewhere", channel="other")
        desk.wait(f"!!document.querySelector('{card(third)}')", "the job of the other channel")
        check("the other channel does not show the first job", not desk.js(f"!!document.querySelector('{card(job)}')"))
        open_job(desk, third)
        desk.wait(f"document.querySelector('{START}')?.checkVisibility({{visibilityProperty: true}})", "the action there")
        desk.click(START)
        says(desk, "This channel has no project yet", "its workspaces are its own")
        check("no trace of the copy", "shop" not in desk.text(BOX))
        check("no error in the page", not desk.js("__errors.length + __hit"), desk.js("__errors"))
        claude.on = False
        room.restart_server()
        desk.open()
        desk.js("switchChannel('general')")
        desk.js("document.querySelector('#jobs-panel').classList.contains('hidden') && toggleJobsPanel()")
        desk.wait(f"!!document.querySelector('{card(job)}')", "the job after a restart")
        open_job(desk, job)
        says(desk, "1 changed file is not in the project yet.", "the copy after a restart")

        # --- remove ---
        button(desk, "Remove copy…")
        desk.sure("Cancel", "1 changed file is not in the project yet and will be lost.")
        check("Cancel keeps it", copy.exists())
        button(desk, "Remove copy…")
        desk.wait("!!document.querySelector('#ask-once[open]')", "waiting to remove")
        (copy / "README").write_text("the copy says that\n")
        desk.sure("Remove copy")
        says(desk, "since you looked")
        check("same-size edit survives", (copy / "README").read_text() == "the copy says that\n")
        button(desk, "Remove copy…")
        desk.sure("Remove copy")
        desk.told("The copy is removed.")
        desk.wait(f"document.querySelector('{START}')?.checkVisibility({{visibilityProperty: true}})", "a new copy can be made")
        check("folder and branch are gone, the project stays", not copy.exists() and git(shop, "branch", "--format=%(refname:short)") == "main\n" and (shop / "new.py").exists())
        check("no error in the page", not desk.js("__errors.length + __hit"), desk.js("__errors"))
    print("job_copy: all passed")


if __name__ == "__main__":
    main()
