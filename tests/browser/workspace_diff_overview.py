"""Git diff in a Rust workspace, long diffs and navigation."""
import base64
from pathlib import Path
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
    import subprocess
    path = "mod.rs"
    before = [f"pub mod item{i};" for i in range(400)]
    (folder / path).write_text("\n".join(before) + "\n")
    subprocess.run(["git", "add", path], cwd=folder, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                    "commit", "-qm", "rust modules"], cwd=folder, check=True)
    before[350:351] = []
    before[200] = "pub mod replacement;"
    before.insert(45, "pub mod added;")
    (folder / path).write_text("\n".join(before) + "\n")
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click('#side-workspace .side-name')
    open_file(room, path)
    desk.click((".workspace-window button", "Changes"))
    wait("!!document.querySelector('.diff-overview')", "marks")
    js("window.rail=document.querySelector('.diff-overview'); window.scroller=document.querySelector('.diff-scroll')")
    assert js("rail.getAttribute('aria-valuemax')") == "3"
    colors = js("""(() => {
        const pixels=rail.getContext('2d').getImageData(0,0,1,rail.height).data;
        const colors=new Set();
        for(let i=0;i<pixels.length;i+=4) if(pixels[i+3]) colors.add([...pixels.slice(i,i+3)].join(','));
        return [...colors];
    })()""")
    assert colors == ['39,156,81', '57,133,222', '225,78,71'], colors
    if "--shot" in sys.argv:
        target = Path(sys.argv[sys.argv.index("--shot") + 1])
        js("scroller.scrollTop=21*40")
        target.write_bytes(base64.b64decode(room.call("Page.captureScreenshot")["data"]))
    for width in (1280, 375):
        room.resize(width, 800)
        wait('rail.clientHeight>30 && rail.getBoundingClientRect().right<=innerWidth', 'visible')
        desk.click('.diff-overview')
        assert js("rail.getAttribute('aria-valuenow')") == '2'
        desk.key('ArrowDown')
        assert js("rail.getAttribute('aria-valuenow')") == '3'
        desk.key('ArrowUp')
        assert js("rail.getAttribute('aria-valuenow')") == '2'
    ms = js("""(() => {
        const start=performance.now();
        const diff='@@ -1,50000 +1,50000 @@\\n'+Array.from({length:50000},(_,i)=>i%2?' abc':'-text\\n+line'+i).join('\\n');
        Changes.workspaceDiff(scroller.closest('.workspace-view'), {diff}, 'mod.rs');
        window.rail=document.querySelector('.diff-overview');
        window.scroller=document.querySelector('.diff-scroll');
        return performance.now()-start;
    })()""")
    assert js("rail.getAttribute('aria-valuemax')") == '25000'
    desk.click('.diff-overview')
    assert js("scroller.scrollTop > 700000 && scroller.querySelectorAll('.changes-line').length <= 500")
    print("Workspace change overview passed, 75,000 rows in", ms, "ms")
