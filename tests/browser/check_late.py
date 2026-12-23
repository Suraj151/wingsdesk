"""Re-enter an open workspace or reopen it after leaving Chat visible."""
import base64
import os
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
    (folder / "other.md").write_text("Other file")
    (folder / "todo.md").write_text("# Todo\nPrepare release notes\n")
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
    js("""window.openFileNamed = name => [...document.querySelectorAll('.workspace-window [role=treeitem]')].find(n=>n.textContent.includes(name)).dispatchEvent(new MouseEvent('click',{bubbles:true,detail:2})); void 0""")
    js("openFileNamed('other.md')")
    shown = "document.querySelector('.workspace-file:not([hidden]) .cm-content')?.innerText"
    wait(shown+"?.includes('Other file')", "first tab",300)
    js("""window.calls=[];window.leaves=[];window.originalFetch=window.fetch;
    window.fetch=async function(url,opt) {
      if(String(url).endsWith('/live/leave')) leaves.push(JSON.parse(opt.body).client);
      if(String(url).endsWith('/live/open')) {
        const data=JSON.parse(opt.body);
        if(data.path==='todo.md'){
          calls.push(data.client);
          if(calls.length===1) {
            const reply=await originalFetch(url,opt);
            if(!reply.ok)throw Error('open failed');
            setTimeout(()=>{document.querySelector('.workspace-tab.active .workspace-tab-x').click();openFileNamed('todo.md')},25);
            await new Promise(r=>setTimeout(r,450));
            return reply;
          }
        }
      }
      return originalFetch(url,opt);
    };void 0""")
    js("openFileNamed('todo.md')")
    wait(shown+"?.includes('Todo')","reopened tab",300)
    js("new Promise(r=>setTimeout(()=>r(true),900))")
    calls=js("calls")
    js("document.querySelector('.workspace-tab-name[title=\"other.md\"]').click()")
    wait(shown+"?.includes('Other file')","other tab still live")
    print("attempts",calls)
    assert len(calls)==2 and calls[0]!=calls[1], calls
    print("leaves",js("leaves"))
    assert calls[0] in js("leaves") and calls[1] not in js("leaves")
