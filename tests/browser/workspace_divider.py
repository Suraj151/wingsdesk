"""Drag and reset the workspace divider without replacing the open file."""
import sys
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp)
    path = 'hello.txt'
    (folder / path).write_text('hello')
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click('#side-workspace .side-name')
    open_file(room, path)
    js("window.divider=document.querySelector('.workspace-tree-divider'); window.pane=document.querySelector('.workspace-file')")
    def drag(amount, vertical=False, clicks=1):
        x,y = js('(()=>{const r=divider.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()')
        def mouse(kind, x, y):
            room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=clicks, buttons=int(kind != "mouseReleased"))
        mouse("mousePressed", x, y)
        if vertical:
            y += amount
        else:
            x += amount
        mouse("mouseMoved", x, y)
        mouse("mouseReleased", x, y)
    def size(px):
        wait(f"divider.previousElementSibling.offsetWidth === {px} && pane.isConnected", f"width {px}")
    size(280)
    drag(85)
    size(365)
    js("divider.focus()")
    for kind in ('keyDown', 'keyUp'):
        room.call('Input.dispatchKeyEvent', type=kind, key='ArrowRight', code='ArrowRight', windowsVirtualKeyCode=39)
    size(375)
    room.resize(420,760)
    wait("divider.getAttribute('aria-orientation')==='horizontal'", "stacked")
    old = js('divider.previousElementSibling.offsetHeight')
    drag(45, True)
    wait(f"divider.previousElementSibling.offsetHeight==={old+45}", "stacked drag")
    room.resize(1440,860)
    size(375)
    drag(0, clicks=2)
    size(280)
    print('workspace divider passed')
