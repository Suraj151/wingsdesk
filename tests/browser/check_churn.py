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
          if(calls.length<=12) {
            const reply=await originalFetch(url,opt);
            if(!reply.ok)throw Error('open failed');
            Hub.emit('workspace_access',{channel:'general',removed:false});
            await new Promise(r=>setTimeout(r,20));
            return reply;
          }
        }
      }
      return originalFetch(url,opt);
    };void 0""")
    js("openFileNamed('todo.md')")
    wait("calls.length>=2", "fresh authorization")
    wait("document.querySelector('.workspace-file:not([hidden])')?.innerText.includes('Try again') || !!document.querySelector('.workspace-file:not([hidden]) .cm-content')", "bounded attempts",300)
    print(js("({opens:calls.length,leaves:leaves.length})"))
    assert not js(shown+"?.includes('Todo')"), "Stale reply displayed at retry limit"
    wait("calls.length===leaves.length", "all stale opens released")
    assert js("calls.length <= 12")
