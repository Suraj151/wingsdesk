"""Exercise Changed files in a disposable nested Git checkout."""
import json
import sys
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

with LiveRoom(1366, 900) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp)
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'shop'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click('#side-workspace .side-name')

    def click(path):
        row = json.dumps('[aria-label="Files"] [data-path="' + path + '"]')
        wait(f"!!document.querySelector({row})", path, 200)
        js(f"document.querySelector({row}).click()")

    def groups(path, expected):
        selector = json.dumps('[data-group][data-path="' + path + '"]')
        wait(f"Array.from(document.querySelectorAll({selector}), r=>r.dataset.group).sort().join(',') === {json.dumps(expected)}",
             path + ' in ' + expected, 120)

    click("apps")
    click("apps/firmware")
    fw = "apps/firmware/"
    groups(fw + "same.txt", "staged,unstaged")
    groups("same.txt", "")
    groups(fw + "remove.txt", "staged")
    groups(fw + "delete.txt", "unstaged")
    groups(fw + "fresh.txt", "unstaged")
    click(fw + "vendor")
    click(fw + "vendor/sensor")
    groups(fw + "vendor/sensor/same.txt", "unstaged")
    groups(fw + "same.txt", "")
    desk.click(".wt-back")
    groups("same.txt", "unstaged")
    open_file(room, fw + "src/code.py")
    groups(fw + "same.txt", "staged,unstaged")
    open_file(room, "same.txt")
    groups("same.txt", "unstaged")
    assert not js('__errors.length'), js('__errors')
    print("PASS folder navigation, nested repository, back, file navigation and mixed index state")
