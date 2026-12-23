"""Workspace window refreshes on batched changes and immediately checks revocations."""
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
    js("""window.fileReads = 0; __net.rule = (method, url) => {
        if (url.endsWith('/live/files')) fileReads++;
    };""")
    def send(payload):
        return js(f"Hub.emit('workspace_access', {payload}); fileReads")
    assert send("{channel:'other',channels:['other','another'],removed:true}") == 0
    assert send("{channel:'other',channels:['other','general']}") == 0
    wait("fileReads === 1", "origin included later in the batch")
    assert send("{channel:'general'}") == 1
    wait("fileReads === 2", "legacy event")
    js("""__net.rule = (method,url) => {
        if (url.endsWith('/live/files')) {
            fileReads++;
            return new Promise(resolve => window.releaseOld = () => resolve([403,{error:'Old refusal'}]));
        }
    }""")
    send("{channel:'general'}")
    wait("!!window.releaseOld", "old request pending")
    js("__net.rule = (m,url) => { if(url.endsWith('/live/files')) fileReads++; }")
    assert send("{channel:'general',removed:true}") == 4
    js("releaseOld(); new Promise(resolve => setTimeout(resolve, 150))")
    assert js(f"!!{window}"), "stale refusal closed the window"
    assert send("{channel:'general',channels:['general']}") == 4
    js("""__net.rule = (method,url) => {
        if (url.endsWith('/live/files')) {
            fileReads++;
            return [403,{error:'Access revoked'}];
        }
    }""")
    assert send("{channel:'general',channels:['general'],removed:true}") == 5
    wait(f"!{window}", "revocation closes window")
    assert send("{channel:'general',removed:true}") == 5
    js("__net.rule = null")
    desk.click(side)
    wait(f"!!{window}?.querySelector('[role=treeitem]')", "reopened")
    js("""window.forgotten = []; const forget = WorkspaceTerminal.forget;
        WorkspaceTerminal.forget = (...args) => { forgotten.push(args); forget(...args); };
        window.detach = (channel, workspace) => Hub.emit('workspace-access-removed', {channel, workspace})""")
    js(f"detach('other', '{made['id']}'); detach('general', 'other'); detach('general', '{made['link_id']}')")
    assert js(f"!!{window} && !forgotten.length"), "removed a different channel, workspace or link token"
    js("""window.pairs = Array.from({length:10}, (_,i)=>({channel:'other'+i,workspace:'different'}));
        window.removeBatch = () => Hub.emit('workspace-access-removed', {...pairs[0],removed:pairs})""")
    js(f"pairs.push({{channel:'general',workspace:'different'}},{{channel:'other',workspace:'{made['id']}'}}); removeBatch()")
    assert js(f"!!{window} && !forgotten.length"), "channel and workspace must match in the same row"
    assert js(f"pairs.push({{channel:'general',workspace:'{made['id']}'}}); removeBatch(); !{window}"), "last row closes immediately"
    assert js("!![...document.querySelectorAll('.toast')].find(t => t.textContent === 'Access removed from #general.')")
    js(f"detach('general', '{made['id']}')")
    assert js("forgotten.length === 1 && forgotten[0][0] === 'general'"), "wrong terminal cleanup"
    assert not js("__errors"), js("__errors")
    print("workspace access events passed")
