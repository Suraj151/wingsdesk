"""Re-enter an open workspace or reopen it after leaving Chat visible."""
import sys
from live_harness import LiveRoom, ROOT
from panel_tools import Desk

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces

with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = room.tmp / "notes"
    folder.mkdir()
    (folder / "todo.md").write_text("# Todo\n")
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'notes'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("localStorage.setItem('wingsdesk-window-chat','1'); Tags.load('general')")
    side = '#side-workspace .side-name'
    window = "document.querySelector('.workspace-window')"
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click(side)
    wait(f"!!{window}?.querySelector('[role=treeitem]')", "tree", 300)
    wide = """(() => {
        const w=document.querySelector('.workspace-window');
        return w && !w.classList.contains('with-chat') && w.querySelector('.workspace-chat').textContent==='Chat'
            && Math.abs(w.offsetWidth-document.querySelector('#app-main').offsetWidth)<3;
    })()"""
    wait(wide, "ignore saved split from an older version", 80)
    js(f"{window}.querySelector('[role=treeitem]').dispatchEvent(new MouseEvent('click',{{bubbles:true,detail:2}}))")
    file = "document.querySelector('.workspace-file:not([hidden]) .cm-content')?.innerText.includes('Todo')"
    wait(file, "file open", 300)
    for action in ('Chat', 'Ask an agent'):
        for close in (False, True):
            js(f"""[...{window}.querySelectorAll('button')].find(b=>b.checkVisibility() && b.textContent==='{action}').click()""")
            wait(f"{window}.classList.contains('with-chat')", action)
            draft = js("document.querySelector('#input').value")
            if close:
                desk.click('.workspace-window .review-x')
                wait(f"!{window}", "closed")
            desk.click(side)
            wait(wide + " && " + file, "full file view on return", 300)
            assert js("document.querySelector('#input').value") == draft
            print('PASS', action, 'close and reopen' if close else 'sidebar re-entry')
    assert not js('__errors.length'), js('__errors')
