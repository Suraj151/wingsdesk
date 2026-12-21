"""The marks beside a long diff with the mouse: a click shows that change, the wheel moves, the last line can be reached,
File and Changes switch back and forth, a new change shows after typing, the border can't hide either side."""
import subprocess
import sys

from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk, check

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

SEEN = """(() => { const box = document.querySelector('.diff-scroll').getBoundingClientRect();
    return [...document.querySelectorAll('.diff-scroll .changes-line')].filter(r => { const b = r.getBoundingClientRect(); return b.top >= box.top - 1 && b.bottom <= box.bottom + 1; })
        .map(r => [r.className.split(' ').pop(), r.querySelector('.tx').textContent]); })()"""

with LiveRoom(1440, 860) as room:
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    folder = nested(room.tmp)
    lines = [f"value_{i} = {i}" for i in range(4000)]
    (folder / "long.py").write_text("\n".join(lines) + "\n")
    subprocess.run(["git", "add", "long.py"], cwd=folder, check=True)
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-qm", "long"], cwd=folder, check=True)
    lines[3990] = "value_3990 = 'changed at the end'"
    del lines[2000:2003]
    lines.insert(10, "added_near_the_top = 1")
    (folder / "long.py").write_text("\n".join(lines) + "\n")
    for i in range(30):
        (folder / "new" / "deep").mkdir(parents=True, exist_ok=True)
        (folder / "new" / "deep" / f"part {i}.py").write_text("x")
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST', headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "workspace")
    d.click("#side-workspace .side-name")
    open_file(room, "long.py")
    changes = "[...document.querySelectorAll('.wt-changes .wt-row, .wt-changed .wt-row')]"
    wait("document.querySelector('.workspace-tree-box').textContent.includes('part 0.py')", "files of a new folder by name")
    d.click((".workspace-window button", "Changes"))
    wait("!!document.querySelector('.diff-overview')", "marks")

    def mark(kind):
        """Middle of the first mark of this colour, on the screen."""
        want = {"add": [39, 156, 81], "del": [225, 78, 71], "modified": [57, 133, 222]}[kind]
        return js(f"""(() => {{ const c = document.querySelector('.diff-overview'), p = c.getContext('2d').getImageData(0, 0, 1, c.height).data, b = c.getBoundingClientRect();
            let a = -1, z = -1; for (let i = 0; i < c.height; i++) if (p[i*4] === {want[0]} && p[i*4+1] === {want[1]} && p[i*4+3]) {{ if (a < 0) a = i; z = i; }} else if (a >= 0) break;
            return [b.x + b.width / 2, b.y + (a + z + 1) / 2 * b.height / c.height]; }})()""")

    for kind, words, cls in (("modified", "changed at the end", "add"), ("add", "added_near_the_top", "add"), ("del", "value_2000 = 2000", "del")):
        x, y = mark(kind)
        for event in ("mousePressed", "mouseReleased"):
            room.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)
        d.until(lambda: any(c == cls and words in t for c, t in js(SEEN)), f"{kind}: its lines are in view")
        check(f"click on {kind} shows it", True)
    before = js("document.querySelector('.diff-scroll').scrollTop")
    box = js("(b => [b.x + 200, b.y + 200])(document.querySelector('.diff-scroll').getBoundingClientRect())")
    room.call("Input.dispatchMouseEvent", type="mouseWheel", x=box[0], y=box[1], deltaX=0, deltaY=700)
    wait(f"document.querySelector('.diff-scroll').scrollTop > {before + 500}", "wheel")
    for _ in range(12):
        room.call("Input.dispatchMouseEvent", type="mouseWheel", x=box[0], y=box[1], deltaX=0, deltaY=12000)
    d.until(lambda: any("value_3999" in t for _, t in js(SEEN)), "last line reached")
    check("last line reached with the wheel", True)
    for _ in range(3):
        d.click((".workspace-window button", "File"))
        wait("!document.querySelector('.diff-overview')", "file again")
        d.click((".workspace-window button", "Changes"))
        wait("document.querySelectorAll('.diff-overview').length === 1", "one row of marks")
    (folder / "long.py").write_text("\n".join(["first = 0"] + lines) + "\n")
    d.click((".workspace-window button", "File"))
    d.click((".workspace-window button", "Changes"))
    wait("document.querySelector('.diff-overview')?.getAttribute('aria-valuemax') === '4'", "a new change is marked")
    line = js("(b => [b.x + b.width / 2, b.y + 300])(document.querySelector('.workspace-tree-divider').getBoundingClientRect())")
    for target in (5, 1435):
        for event, x in (("mousePressed", line[0]), ("mouseMoved", target), ("mouseReleased", target)):
            room.call("Input.dispatchMouseEvent", type=event, x=x, y=line[1], button="left", clickCount=1, buttons=int(event != "mouseReleased"))
        line = js("(b => [b.x + b.width / 2, b.y + 300])(document.querySelector('.workspace-tree-divider').getBoundingClientRect())")
        both = js("[document.querySelector('.workspace-window .review-side').offsetWidth, document.querySelector('.workspace-file').offsetWidth]")
        check(f"both sides stay when the border goes to {target}", both[0] >= 190 and both[1] >= 300, both)
    errors = js("window.__errors || []")
    check("no page errors", not errors, errors)
print("workspace_diff_mouse: all passed")
