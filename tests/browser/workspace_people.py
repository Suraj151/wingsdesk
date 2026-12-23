"""Exercise full and incremental participant updates on one file."""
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
    js("""(() => {
        const real = window.fetch;
        window.fetch = async (url, opts) => {
            const response = await real(url, opts);
            if (String(url).endsWith('/live/open')) {
                window.wantsDeltas = JSON.parse(opts.body).deltas;
                window.fileDoc = (await response.clone().json()).doc;
            }
            return response;
        };
    })()""")
    desk.click(side)
    wait("!!document.querySelector('.workspace-window [role=treeitem]')", "tree")
    desk.click('.workspace-window [role=treeitem]')
    wait("window.fileDoc && !!document.querySelector('.workspace-file .cm-content')", "editor ready")
    assert js("wantsDeltas")
    # Run the synthetic sequence in one turn, so a real pull cannot replace the fixture mid-check.
    result = js("""(() => {
        const update = event => Hub.emit('live_file', {doc:fileDoc, events:[event]});
        const person = (client, member=client) => ({client, member, name:member, writing:false});
        const faces = () => [...document.querySelectorAll('.workspace-face')].map(b=>b.title);
        const count = () => document.querySelectorAll('.workspace-crowd-row').length;
        const toggle = () => document.querySelector('.workspace-face.more').click();
        update({t:'people', people:[person('a'),person('b')]});
        update({t:'crowd', gone:['a'], set:[person('c'),person('d','b'),{...person('b'),writing:true}]});
        const first = faces();
        update({t:'crowd',gone:['b'],set:[]});
        const second = faces();
        update({t:'crowd',set:Array.from({length:1000},(_,i)=>person('p'+i))});
        const sizes = [count()];
        toggle();
        sizes.push(count());
        toggle();
        sizes.push(count());
        update({t:'people',people:[person('fresh')]});
        return [first,second,sizes,faces()];
    })()""")
    assert result == [['b · todo.md · writes','c · todo.md'], ['c · todo.md','b · todo.md'],
                      [0,1002,0], ['fresh · todo.md']], result
    assert not js('__errors'), js('__errors')
    print('PASS full list, incremental updates, multiple windows and 1002 synthetic participants')
