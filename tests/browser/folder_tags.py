"""# goes through the folders of a workspace, also into submodules: with the mouse, with the keyboard and typed."""
import sys
from live_harness import LiveRoom, ROOT
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

ROWS = "[...document.querySelectorAll('#tag-menu .tag-item')].map(r => r.querySelector('.tag-kind').innerText + ' ' + r.querySelector('.mention-name').innerText)"

with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp)
    (folder / "My notes" / "week one").mkdir(parents=True)
    (folder / "My notes" / "week one" / "to do.txt").write_text("x")
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked)", "the workspace")
    value = lambda: js("document.querySelector('#input').value")

    def key(name, code, mods=0):
        for kind in ("keyDown", "keyUp"):
            room.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code, modifiers=mods)

    def write(text):
        js("document.querySelector('#input').focus()")
        for c in text:
            room.call("Input.insertText", text=c)

    def clear():
        js("(i=>{i.focus();i.value='';i.dispatchEvent(new Event('input',{bubbles:true}))})(document.querySelector('#input'))")

    def has(row):
        wait(f"{ROWS}.includes({row!r})", row)

    def click(row):
        has(row)
        x, y = js(f"(()=>{{const e=[...document.querySelectorAll('#tag-menu .tag-item')][{ROWS}.indexOf({row!r})]; e.scrollIntoView({{block:'nearest'}}); const r=e.getBoundingClientRect(); return [r.x+r.width/2,r.y+r.height/2]}})()")
        for kind in ("mousePressed", "mouseReleased"):
            room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    # The mouse, through a submodule and the submodule in it.
    write("@claude read #station/")
    for step in ("Folder apps/", "Folder firmware/", "Folder vendor/", "Folder sensor/"):
        click(step)
    click("File same.txt")
    wait("document.querySelector('#tag-menu').classList.contains('hidden')", "the list closes")
    path = "apps/firmware/vendor/sensor/same.txt"
    text = value()
    js("sendMessage()")
    wait("!!document.querySelector('#messages .msg-tag')", "the file is a tag in the message")
    assert "same.txt" in js("document.querySelector('#messages .msg-tag').innerText"), text

    # The keyboard: arrows and Enter; Backspace goes back out of the folder.
    clear()
    write("#station/")
    has("Folder apps/")
    key("ArrowDown", 40)
    while js("document.querySelector('#tag-menu .active .mention-name')?.innerText") != "apps/":
        key("ArrowDown", 40)
    key("Enter", 13)
    has("Folder firmware/")
    for _ in "apps/":
        key("Backspace", 8)
    has("Folder My notes/")

    # Folders and files with spaces, by click and typed.
    click("Folder My notes/")
    click("Folder week one/")
    click("File to do.txt")
    wait("document.querySelector('#tag-menu').classList.contains('hidden')", "closed again")
    js("sendMessage()")
    wait("[...document.querySelectorAll('#messages .msg-tag')].some(t=>t.innerText.includes('to do'))", "a name with spaces")

    # The whole submodule as a folder.
    clear()
    write("look at #station/apps/firmware/")
    click("Folder Use this folder: apps/firmware")
    js("sendMessage()")
    wait("[...document.querySelectorAll('#messages .msg-tag')].some(t=>/folder/i.test(t.innerText) && t.innerText.includes('firmware'))", "the submodule is a folder tag")
    print("folder tags passed")
